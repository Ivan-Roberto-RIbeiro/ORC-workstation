"""Pre-vectorization ``.mat`` builder, kept only as the reference for equality tests.

This is the per-sample Python algorithm ``OrcCapture.save_mat`` used before it
moved to NumPy (commit d917a9e). It is copied unchanged apart from being turned
into free functions that return the payload instead of writing a file, so the
tests can require the new builder to produce exactly the same arrays.
"""

import math
import struct

import numpy as np

from tiresias_workstation.domain.orc import IMU_RATE_HZ, MIC_SAMPLES
from tiresias_workstation.domain.orientation import wrap_degrees

RECORD_STRUCT = struct.Struct("<HHBhhhH40b60h")
RECORD6_HEAD = struct.Struct("<HHBhhhHBB")


def _interpolate_series_1d(knots_x, knots_y, total_len, valid_end, *, circular=False):
    """Connect measured (x, y) knots with straight lines across [knots_x[0], valid_end]."""
    out = [float("nan")] * total_len
    if not knots_x or total_len <= 0:
        return out
    first_x = max(0, int(knots_x[0]))
    last_x = min(total_len - 1, max(int(knots_x[-1]), valid_end))
    if len(knots_x) == 1:
        val = float(knots_y[0])
        for idx in range(first_x, last_x + 1):
            out[idx] = val
        return out
    seg = 0
    num_seg = len(knots_x) - 1
    for idx in range(first_x, last_x + 1):
        while seg < num_seg - 1 and idx > knots_x[seg + 1]:
            seg += 1
        x0, x1 = knots_x[seg], knots_x[seg + 1]
        y0, y1 = knots_y[seg], knots_y[seg + 1]
        if idx <= x0 or x1 <= x0:
            out[idx] = y0
        elif idx >= x1:
            out[idx] = y1
        else:
            delta = wrap_degrees(y1 - y0) if circular else y1 - y0
            value = y0 + delta * ((idx - x0) / (x1 - x0))
            out[idx] = wrap_degrees(value) if circular else value
    return out


def _iter_records(raw_bytes, layout):
    """Yield (missing, flags, pitch, roll, yaw, mic, semg interleaved 2 ch) per stored block."""
    if layout is None:
        end = len(raw_bytes) - (len(raw_bytes) % RECORD_STRUCT.size)
        for offset in range(0, end, RECORD_STRUCT.size):
            unpacked = RECORD_STRUCT.unpack_from(raw_bytes, offset)
            missing, _emg_gap, flags, pitch, roll, yaw, _age = unpacked[:7]
            yield missing, flags, pitch, roll, yaw, unpacked[7:47], unpacked[47:107]
        return
    offset = 0
    while offset + RECORD6_HEAD.size <= len(raw_bytes):
        missing, _emg_gap, flags, pitch, roll, yaw, _age, mic_n, semg_n = RECORD6_HEAD.unpack_from(
            raw_bytes, offset)
        offset += RECORD6_HEAD.size
        size = 2 * (mic_n + semg_n)
        if offset + size > len(raw_bytes):
            return
        values = struct.unpack_from(f"<{mic_n + semg_n}h", raw_bytes, offset)
        offset += size
        semg = tuple(v for sample in values[mic_n:] for v in (sample, 0))
        yield missing, flags, pitch, roll, yaw, values[:mic_n], semg


def reference_payload(raw_bytes, *, version, mic_rate, layout, reference):
    """Return the payload dict the old ``save_mat`` passed to ``savemat``."""
    if layout is not None:
        semg_rate, semg_pairs, block_ms = layout.semg_rate_hz, layout.semg_samples, layout.block_ms
        mic_block = layout.mic_samples
    else:
        semg_rate = 2500 if version == 5 else 1500
        semg_pairs = 25 if version == 5 else 30
        block_ms = 10 if version == 5 else 20
        mic_block = MIC_SAMPLES
    mic_samples = []
    imu_raw_blocks = []
    imu_knots_x = ([], [], [])
    imu_knots_y = ([], [], [])
    imu_valid_end = [-1, -1, -1]
    semg_ch_raw = ([], [])
    semg_knots_x = ([], [])
    semg_knots_y = ([], [])
    semg_valid_end = -1
    block_index = 0
    for missing, flags, pitch, roll, yaw, mic, semg in _iter_records(raw_bytes, layout):
        for _ in range(missing):
            mic_samples.extend((0,) * mic_block)
            imu_raw_blocks.append((float("nan"), float("nan"), float("nan")))
            semg_ch_raw[0].extend([float("nan")] * semg_pairs)
            semg_ch_raw[1].extend([float("nan")] * semg_pairs)
            block_index += 1
        sample_start = block_index * mic_block
        mic_samples.extend(mic)
        has_emg = bool(flags & 1)
        imu_valid = bool(flags & 2)
        imu_new = bool(flags & 4)
        has_yaw = bool(flags & 8)
        angles = (
            float(pitch) if imu_valid else float("nan"),
            float(roll) if imu_valid else float("nan"),
            float(yaw) if (imu_valid and has_yaw) else float("nan"),
        )
        imu_raw_blocks.append(angles)
        for axis, val in enumerate(angles):
            if math.isfinite(val):
                if imu_new or not imu_knots_x[axis]:
                    imu_knots_x[axis].append(float(sample_start))
                    imu_knots_y[axis].append(val)
                imu_valid_end[axis] = sample_start + mic_block - 1
        if has_emg:
            active = semg[:semg_pairs * 2]
            for ch in range(2):
                vals = active[ch::2]
                semg_ch_raw[ch].extend(float(v) for v in vals)
                for idx, v in enumerate(vals):
                    pos = sample_start + idx * (mic_block / semg_pairs)
                    semg_knots_x[ch].append(pos)
                    semg_knots_y[ch].append(float(v))
            semg_valid_end = sample_start + mic_block - 1
        else:
            semg_ch_raw[0].extend([float("nan")] * semg_pairs)
            semg_ch_raw[1].extend([float("nan")] * semg_pairs)
        block_index += 1

    total_mic = len(mic_samples)
    t_s = (np.arange(total_mic, dtype=np.float64) / mic_rate).reshape(-1, 1)
    mic_col = np.asarray(mic_samples, dtype=np.int16 if layout is not None else np.int8).reshape(-1, 1)
    mic_name = f"mic_pcm{layout.mic_bits}" if layout is not None else "mic_pcm8"
    imu_cols = [
        np.asarray(
            _interpolate_series_1d(imu_knots_x[a], imu_knots_y[a], total_mic, imu_valid_end[a],
                                   circular=True),
            dtype=np.float32,
        ).reshape(-1, 1)
        for a in range(3)
    ]
    semg_cols = [
        np.asarray(
            _interpolate_series_1d(semg_knots_x[ch], semg_knots_y[ch], total_mic, semg_valid_end),
            dtype=np.float32,
        ).reshape(-1, 1)
        for ch in range(2)
    ]
    imu_block_raw = np.asarray(imu_raw_blocks, dtype=np.float32).reshape(-1, 3)
    imu_block_interp = imu_block_raw.copy()
    for axis in range(3):
        bx = [float(i) for i, row in enumerate(imu_raw_blocks) if math.isfinite(row[axis])]
        by = [float(row[axis]) for row in imu_raw_blocks if math.isfinite(row[axis])]
        if bx:
            imu_block_interp[:, axis] = np.asarray(
                _interpolate_series_1d(bx, by, len(imu_raw_blocks), int(bx[-1]), circular=True),
                dtype=np.float32,
            )
    data_aligned = np.hstack((
        t_s.astype(np.float32),
        mic_col.astype(np.float32),
        semg_cols[0],
        semg_cols[1],
        imu_cols[0],
        imu_cols[1],
        imu_cols[2],
    ))
    payload = {
        "profile": "UART_V6" if layout is not None else "PRECISION" if version == 5 else "ECO",
        "mic_rate_hz": int(mic_rate),
        "semg_rate_hz": int(semg_rate),
        "imu_rate_hz": int(layout.imu_rate_hz if layout is not None else IMU_RATE_HZ),
        "imu_block_rate_hz": int(1000 // block_ms),
        "mic_bits": int(layout.mic_bits if layout is not None else 8),
        "semg_bits": int(layout.semg_bits if layout is not None else 16 if version == 5 else 12),
        "block_ms": int(block_ms),
        "mic_group_delay_ms": 44,
        "column_names": np.asarray(
            ["t_s", mic_name, "semg_ch1", "semg_ch2", "pitch_deg", "roll_deg", "yaw_deg"],
            dtype=object,
        ),
        "t_s": t_s,
        mic_name: mic_col,
        "semg_ch1": semg_cols[0],
        "semg_ch2": semg_cols[1],
        "pitch_deg": imu_cols[0],
        "roll_deg": imu_cols[1],
        "yaw_deg": imu_cols[2],
        "imu_angles_deg": np.hstack(imu_cols),
        "data_aligned": data_aligned,
        "imu_block_t_s": (np.arange(len(imu_raw_blocks), dtype=np.float64) * (block_ms / 1000.0)).reshape(-1, 1),
        "imu_block_deg": imu_block_interp,
        "imu_block_raw_deg": imu_block_raw,
        "semg_t_s": (np.arange(len(semg_ch_raw[0]), dtype=np.float64) / semg_rate).reshape(-1, 1),
        "semg_raw": np.column_stack((
            np.asarray(semg_ch_raw[0], dtype=np.float32),
            np.asarray(semg_ch_raw[1], dtype=np.float32),
        )),
    }
    payload["imu_reference_deg"] = np.asarray(reference or (), dtype=np.int16).reshape(1, -1)
    return payload
