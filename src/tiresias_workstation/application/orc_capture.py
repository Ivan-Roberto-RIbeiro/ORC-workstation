"""Buffer ORC display/recording data across BLE and Qt threads.

All mutable state is lock-protected. BLE owns ingestion; Qt copies snapshots
at display frequency. Recordings spill to a temporary file after 8 MiB, so a
long acquisition does not grow the GUI event queue or recording RAM forever.
"""

from collections import deque
from dataclasses import replace
import logging
from pathlib import Path
import struct
from tempfile import SpooledTemporaryFile
from threading import RLock
import time
import wave

from tiresias_workstation.adapters.atomic_file import atomic_destination
from tiresias_workstation.domain.orc import (
    BLOCK_MS, IMU_RATE_HZ, MIC_RATE_HZ, MIC_SAMPLES, OrcLayout, OrcPacket, OrcSnapshot,
)
from tiresias_workstation.domain.orientation import relative_angles, wrap_degrees

_LOG = logging.getLogger(__name__)

RECORD_STRUCT = struct.Struct("<HHBhhhH40b60h")
# Wire v6 take: fixed header, then mic_n native int16 and semg_n native int16 (L - R only).
RECORD6_HEAD = struct.Struct("<HHBhhhHBB")


# Samples processed per step when interpolating, bounding temporary memory to a
# few tens of megabytes whatever the recording length.
_INTERP_CHUNK = 1 << 20


def _wrap_degrees_array(np, angles):
    """Vectorized :func:`wrap_degrees`: same comparisons and the same single +/-360 step."""
    return np.where(angles > 180, angles - 360, np.where(angles < -180, angles + 360, angles))


def _interpolate_series(np, knots_x, knots_y, total_len: int, valid_end: int, *, circular: bool = False):
    """Connect measured (x, y) knots with straight lines across ``[knots_x[0], valid_end]``.

    Samples before the first knot, and after ``max(last knot, valid_end)``, stay
    NaN. Between the last knot and ``valid_end`` the last value is held. Each
    output value uses the same float64 operations, in the same order, as the
    earlier per-sample loop, so saved files are identical.

    Args:
        np: The NumPy module (imported lazily by the caller).
        knots_x: Increasing sample positions of the measured values (may be fractional).
        knots_y: Measured values at ``knots_x``.
        total_len: Length of the output in samples.
        valid_end: Last sample index that the final measurement still covers.
        circular: Treat values as angles in degrees and cross +/-180 by the short arc.

    Returns:
        float64 array of ``total_len`` samples.
    """
    out = np.full(total_len, np.nan)
    if len(knots_x) == 0 or total_len <= 0:
        return out
    kx = np.asarray(knots_x, dtype=np.float64)
    ky = np.asarray(knots_y, dtype=np.float64)
    first_x = max(0, int(kx[0]))
    last_x = min(total_len - 1, max(int(kx[-1]), valid_end))
    if last_x < first_x:
        return out
    if len(kx) == 1:
        out[first_x:last_x + 1] = float(ky[0])
        return out
    num_seg = len(kx) - 1
    for chunk_start in range(first_x, last_x + 1, _INTERP_CHUNK):
        idx = np.arange(chunk_start, min(last_x + 1, chunk_start + _INTERP_CHUNK), dtype=np.float64)
        # Segment whose right knot is the first one >= idx (the last segment past the end).
        seg = np.minimum(np.searchsorted(kx[1:], idx, side="left"), num_seg - 1)
        x0, x1, y0, y1 = kx[seg], kx[seg + 1], ky[seg], ky[seg + 1]
        delta = y1 - y0
        if circular:
            delta = _wrap_degrees_array(np, delta)
        with np.errstate(divide="ignore", invalid="ignore"):
            value = y0 + delta * ((idx - x0) / (x1 - x0))
        if circular:
            value = _wrap_degrees_array(np, value)
        out[chunk_start:chunk_start + len(idx)] = np.where(
            (idx <= x0) | (x1 <= x0), y0, np.where(idx >= x1, y1, value))
    return out


def _parse_records(np, raw_bytes: bytes, layout: "OrcLayout | None", mic_block: int, semg_pairs: int):
    """Decode stored take records into per-record arrays.

    Args:
        np: The NumPy module.
        raw_bytes: Concatenated ``RECORD_STRUCT`` (v4/v5) or v6 records.
        layout: v6 layout of the take, or ``None`` for v4/v5.
        mic_block: Microphone samples per block.
        semg_pairs: sEMG samples per channel per block.

    Returns:
        ``(missing, flags, angles_int, mic, semg)`` where ``angles_int`` has shape
        ``(records, 3)``, ``mic`` ``(records, mic_block)`` and ``semg``
        ``(records, 2, semg_pairs)``. A trailing incomplete record is ignored.

    Raises:
        ValueError: If v6 records do not all have the layout's block sizes.
    """
    head = [("missing", "<u2"), ("emg_gap", "<u2"), ("flags", "u1"),
            ("pitch", "<i2"), ("roll", "<i2"), ("yaw", "<i2"), ("age", "<u2")]
    if layout is None:
        dtype = np.dtype(head + [("mic", "i1", (40,)), ("semg", "<i2", (60,))])
        records = np.frombuffer(raw_bytes, dtype=dtype, count=len(raw_bytes) // dtype.itemsize)
        semg = np.stack((records["semg"][:, 0:2 * semg_pairs:2], records["semg"][:, 1:2 * semg_pairs:2]), axis=1)
        mic = records["mic"]
    else:
        dtype = np.dtype(head + [("mic_n", "u1"), ("semg_n", "u1"),
                                 ("mic", "<i2", (mic_block,)), ("semg", "<i2", (semg_pairs,))])
        records = np.frombuffer(raw_bytes, dtype=dtype, count=len(raw_bytes) // dtype.itemsize)
        # Every record of one take is written with the same layout; anything else
        # would make the fixed-size view above misread the data.
        if len(records) and (np.any(records["mic_n"] != mic_block) or np.any(records["semg_n"] != semg_pairs)):
            raise ValueError("The recording mixes block sizes and cannot be saved as .mat; save it as WAV.")
        mic = records["mic"]
        # v6 carries one sEMG channel (L - R); the second column stays zero as before.
        semg = np.stack((records["semg"], np.zeros_like(records["semg"])), axis=1)
    angles = np.stack((records["pitch"], records["roll"], records["yaw"]), axis=1)
    return records["missing"].astype(np.int64), records["flags"], angles, mic, semg


def build_mat_payload(raw_bytes: bytes, *, version: int, mic_rate: int, layout: "OrcLayout | None",
                      reference: tuple[int, int, int] | None) -> dict:
    """Build the variables of a synchronized ``.mat`` file from a stored take.

    Lost blocks (``missing``) become zero microphone samples and NaN raw sensor
    values. IMU angles and sEMG are resampled to the microphone rate with
    straight lines between measurements; IMU angles cross +/-180 by the short arc.

    Args:
        raw_bytes: The take's block records.
        version: Wire version of a v4/v5 take (selects ECO or PRECISION rates).
        mic_rate: Microphone sample rate in Hz.
        layout: v6 layout, or ``None`` for v4/v5.
        reference: DK angles in degrees that read as zero in this take, if any.

    Returns:
        Mapping of MATLAB variable names to NumPy arrays and scalars.

    Raises:
        ValueError: If v6 records do not match the layout's block sizes.
    """
    import numpy as np

    if layout is not None:
        semg_rate, semg_pairs, block_ms = layout.semg_rate_hz, layout.semg_samples, layout.block_ms
        mic_block = layout.mic_samples
    else:
        semg_rate = 2500 if version == 5 else 1500
        semg_pairs = 25 if version == 5 else 30
        block_ms = 10 if version == 5 else 20
        mic_block = MIC_SAMPLES
    missing, flags, angles_int, mic, semg = _parse_records(np, raw_bytes, layout, mic_block, semg_pairs)
    # Each record is preceded by its lost blocks; this is the record's own block index.
    block_of_record = np.cumsum(missing + 1) - 1
    blocks = int(block_of_record[-1]) + 1 if len(block_of_record) else 0
    sample_start = block_of_record * mic_block
    total_mic = blocks * mic_block

    mic_blocks = np.zeros((blocks, mic_block), dtype=np.int16 if layout is not None else np.int8)
    mic_blocks[block_of_record] = mic
    mic_col = mic_blocks.reshape(-1, 1)

    has_emg = (flags & 1).astype(bool)
    imu_valid = (flags & 2).astype(bool)
    imu_new = (flags & 4).astype(bool)
    has_yaw = (flags & 8).astype(bool)
    angles = angles_int.astype(np.float64)
    angles[~imu_valid, :] = np.nan
    angles[~has_yaw, 2] = np.nan

    imu_raw = np.full((blocks, 3), np.nan)
    imu_raw[block_of_record] = angles
    imu_cols = []
    for axis in range(3):
        finite = np.isfinite(angles[:, axis])
        if finite.any():
            first, last = int(np.argmax(finite)), int(len(finite) - 1 - np.argmax(finite[::-1]))
            # A new reading starts a knot; the first valid reading always does.
            knot = finite & imu_new
            knot[first] = True
            column = _interpolate_series(np, sample_start[knot].astype(np.float64), angles[knot, axis],
                                         total_mic, int(sample_start[last]) + mic_block - 1, circular=True)
        else:
            column = np.full(total_mic, np.nan)
        imu_cols.append(column.astype(np.float32).reshape(-1, 1))

    semg_raw = np.full((blocks, 2, semg_pairs), np.nan)
    semg_raw[block_of_record[has_emg]] = semg[has_emg]
    semg_cols = []
    emg_records = np.flatnonzero(has_emg)
    if len(emg_records):
        starts = sample_start[emg_records]
        positions = (starts[:, None] + np.arange(semg_pairs)[None, :] * (mic_block / semg_pairs)).reshape(-1)
        valid_end = int(starts[-1]) + mic_block - 1
    for ch in range(2):
        if len(emg_records):
            values = semg[emg_records, ch, :].astype(np.float64).reshape(-1)
            column = _interpolate_series(np, positions, values, total_mic, valid_end)
        else:
            column = np.full(total_mic, np.nan)
        semg_cols.append(column.astype(np.float32).reshape(-1, 1))

    imu_block_raw = imu_raw.astype(np.float32)
    imu_block_interp = imu_block_raw.copy()
    for axis in range(3):
        finite_blocks = np.flatnonzero(np.isfinite(imu_raw[:, axis]))
        if len(finite_blocks):
            imu_block_interp[:, axis] = _interpolate_series(
                np, finite_blocks.astype(np.float64), imu_raw[finite_blocks, axis], blocks,
                int(finite_blocks[-1]), circular=True).astype(np.float32)

    t_s = (np.arange(total_mic, dtype=np.float64) / mic_rate).reshape(-1, 1)
    mic_name = f"mic_pcm{layout.mic_bits}" if layout is not None else "mic_pcm8"
    data_aligned = np.hstack((
        t_s.astype(np.float32), mic_col.astype(np.float32), semg_cols[0], semg_cols[1],
        imu_cols[0], imu_cols[1], imu_cols[2],
    ))
    semg_flat = semg_raw.transpose(1, 0, 2).reshape(2, -1)
    return {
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
            ["t_s", mic_name, "semg_ch1", "semg_ch2", "pitch_deg", "roll_deg", "yaw_deg"], dtype=object),
        "t_s": t_s,
        mic_name: mic_col,
        "semg_ch1": semg_cols[0],
        "semg_ch2": semg_cols[1],
        "pitch_deg": imu_cols[0],
        "roll_deg": imu_cols[1],
        "yaw_deg": imu_cols[2],
        "imu_angles_deg": np.hstack(imu_cols),
        "data_aligned": data_aligned,
        "imu_block_t_s": (np.arange(blocks, dtype=np.float64) * (block_ms / 1000.0)).reshape(-1, 1),
        "imu_block_deg": imu_block_interp,
        "imu_block_raw_deg": imu_block_raw,
        "semg_t_s": (np.arange(blocks * semg_pairs, dtype=np.float64) / semg_rate).reshape(-1, 1),
        "semg_raw": np.column_stack((semg_flat[0].astype(np.float32), semg_flat[1].astype(np.float32))),
        # DK (pitch, roll, yaw) that reads as zero in this take; empty without a zero.
        "imu_reference_deg": np.asarray(reference or (), dtype=np.int16).reshape(1, -1),
    }


class OrcCapture:
    """Own five-second graphs and one recoverable mono PCM8 recording."""

    def __init__(self) -> None:
        """Create empty graph, playback and recording buffers."""
        self._lock = RLock()
        self._recording = False
        self._saved = True
        self._saving = False
        self._recorded = 0
        self._recording_rate = MIC_RATE_HZ
        self._recording_version = 4
        self._recording_layout: OrcLayout | None = None
        self._layout: OrcLayout | None = None
        self._record = SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b")
        self._blocks = SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b")
        self._playback: deque[tuple[int, ...]] = deque(maxlen=200 // BLOCK_MS)
        self._listening = False
        # IMU zero set by the user: it outlives streams, not DK connections.
        self._imu_reference: tuple[int, int, int] | None = None
        self._recording_reference: tuple[int, int, int] | None = None
        self.reset_stream()

    def reset_stream(self, version: int = 4) -> None:
        """Reset connection statistics while retaining any unsaved recording."""
        if version not in (4, 5, 6):
            raise ValueError("Unsupported ORC profile.")
        with self._lock:
            self._version = version
            self._layout = None
            # v6 starts at the default UART layout and adapts to each packet's layout.
            self._configure_rates(4000 if version == 5 else 2000, 2500 if version == 5 else 1500,
                                  10 if version == 5 else 20)
            self._packet: OrcPacket | None = None
            self._imu_sensor: tuple[int, int, int | None] | None = None
            self._received = self._lost = self._invalid = self._truncated = 0
            self._last_received = 0.0
            self._traffic: deque[tuple[float, int, int]] = deque(maxlen=1000)

    def _configure_rates(self, mic_rate: int, semg_rate: int, block_ms: int) -> None:
        """Size the five-second display histories for one layout; caller holds the lock."""
        self._mic_rate = mic_rate
        self._semg_rate = semg_rate
        self._block_ms = block_ms
        self._mic: deque[float] = deque(maxlen=self._mic_rate * 5)
        self._semg = (deque(maxlen=self._semg_rate * 5), deque(maxlen=self._semg_rate * 5))
        imu_len = 5000 // self._block_ms
        self._imu = (deque(maxlen=imu_len), deque(maxlen=imu_len), deque(maxlen=imu_len))
        self._imu_last: list[float | None] = [None, None, None]
        self._imu_gaps: list[int] = [0, 0, 0]
        self._playback = deque(maxlen=200 // self._block_ms)

    def zero_imu(self) -> tuple[int, int, int]:
        """Make the current orientation read 0 degrees in pitch, roll and yaw.

        The reference is applied by this application to displayed and recorded
        angles; the DK is not commanded. IMU plot histories restart.

        Returns:
            The DK ``(pitch, roll, yaw)`` in degrees taken as the new reference.

        Raises:
            ValueError: While recording, or without a valid reading from the
                last second.
        """
        with self._lock:
            if self._recording:
                raise ValueError("Pare a gravação antes de zerar a IMU.")
            if self._imu_sensor is None or time.monotonic() - self._last_received > 1.0:
                raise ValueError("Sem leitura recente da IMU para usar como referência.")
            pitch, roll, yaw = self._imu_sensor
            self._imu_reference = (pitch, roll, yaw or 0)
            self._packet = replace(self._packet, pitch=0, roll=0, yaw=None if yaw is None else 0)
            for channel in self._imu:
                channel.clear()
            self._imu_last = [None, None, None]
            self._imu_gaps = [0, 0, 0]
            return self._imu_reference

    def clear_imu_reference(self) -> None:
        """Return to the DK angles; used when a new connection invalidates the zero."""
        with self._lock:
            self._imu_reference = None

    def _apply_imu_reference(self, packet: OrcPacket) -> OrcPacket:
        """Return the packet with angles relative to the zero; caller holds the lock."""
        if self._imu_reference is None or packet.pitch is None:
            return packet
        pitch, roll, yaw = relative_angles((packet.pitch, packet.roll, packet.yaw or 0),
                                           self._imu_reference)
        return replace(packet, pitch=round(pitch), roll=round(roll),
                       yaw=None if packet.yaw is None else round(yaw))

    def reject(self) -> None:
        """Count one malformed notification without appending fake samples."""
        with self._lock:
            self._invalid += 1

    def ingest(self, packet: OrcPacket, *, payload_bytes: int = 0, raw_bytes: int = 0) -> bool:
        """Append a packet on the BLE thread, ignoring duplicates/stale values.

        Args:
            packet: Validated ten- or twenty-millisecond decoded notification.
            payload_bytes: Encoded ORC notification size before decompression.
            raw_bytes: The same packet before LZ4 (defaults to ``packet.raw_size``).

        Returns:
            Whether a new packet was accepted. Sequence gaps are represented
            by NaN in microphone/sEMG plots and silence in WAV, capped to five
            seconds per gap. IMU points are connected with straight lines
            between consecutive valid measurements.
        """
        with self._lock:
            if packet.version != self._version:
                raise ValueError("Packet profile differs from the selected transport profile.")
            if packet.layout is not None and packet.layout != self._layout:
                # New rates/bit widths: new histories; a take never mixes two layouts.
                self._layout = packet.layout
                self._configure_rates(packet.mic_rate_hz, packet.semg_rate_hz, packet.block_ms)
                self._packet = None
                if self._recording:
                    self._recording = False
                    # Silent for the user until now; the log records why the take ended.
                    _LOG.warning("recording stopped: wire layout changed to %s", packet.layout)
            max_gap = 5000 // packet.block_ms
            mic_n = len(packet.mic)
            previous = self._packet
            missing = 0
            if previous is not None and previous.session == packet.session:
                delta = (packet.sequence - previous.sequence) & 0xffffffff
                if delta == 0 or delta >= 0x80000000:
                    return False
                missing = delta - 1
            else:
                self._mic.clear()
                for channel in (*self._semg, *self._imu):
                    channel.clear()
                self._imu_last = [None, None, None]
                self._imu_gaps = [0, 0, 0]
                self._playback.clear()
            self._imu_sensor = ((packet.pitch, packet.roll, packet.yaw)
                                if packet.pitch is not None and packet.imu_age_ms <= 100 else None)
            packet = self._apply_imu_reference(packet)
            self._received += 1
            self._lost += missing
            self._truncated += int(missing > max_gap)
            capped_missing = min(missing, max_gap)
            self._mic.extend([float("nan")] * (capped_missing * mic_n))
            self._mic.extend(packet.mic)
            valid_imu = packet.imu_age_ms <= 100
            for axis, (history, angle) in enumerate(zip(self._imu, (packet.pitch, packet.roll, packet.yaw))):
                history.extend([float("nan")] * capped_missing)
                if self._imu_last[axis] is not None:
                    self._imu_gaps[axis] += capped_missing
                valid_angle = angle is not None and valid_imu
                is_anchor = valid_angle and (packet.imu_new or self._imu_last[axis] is None)
                if is_anchor:
                    gap = self._imu_gaps[axis]
                    if self._imu_last[axis] is not None and gap > 0:
                        start_val = self._imu_last[axis]
                        step = wrap_degrees(float(angle) - start_val) / (gap + 1)
                        fill_count = min(gap, len(history))
                        for k in range(1, fill_count + 1):
                            history[-fill_count - 1 + k] = wrap_degrees(
                                start_val + step * (gap - fill_count + k))
                    history.append(float(angle))
                    self._imu_last[axis] = float(angle)
                    self._imu_gaps[axis] = 0
                else:
                    history.append(float(angle) if valid_angle else float("nan"))
                    if self._imu_last[axis] is not None:
                        self._imu_gaps[axis] += 1
            emg_gap = missing * packet.semg_samples
            if (previous is not None and previous.session == packet.session
                    and previous.semg is not None and packet.semg is not None):
                step = (packet.semg_first - previous.semg_first) & 0xffffffff
                if step < 0x80000000:
                    emg_gap = max(emg_gap, max(0, step - packet.semg_samples))
            capped_emg_gap = min(emg_gap, packet.semg_rate_hz * 5)
            for ch in range(2):
                self._semg[ch].extend([float("nan")] * capped_emg_gap)
                self._semg[ch].extend(packet.semg[ch::2] if packet.semg is not None
                                      else [float("nan")] * packet.semg_samples)
            if self._recording and packet.layout is not None:
                self._record_v6(packet, capped_missing, capped_emg_gap, valid_imu)
            elif self._recording:
                raw = b"\x80" * (capped_missing * MIC_SAMPLES) + bytes(x + 128 for x in packet.mic)
                self._record.write(raw)
                rec_flags = (
                    (1 if packet.semg is not None else 0)
                    | (2 if (packet.pitch is not None and valid_imu) else 0)
                    | (4 if packet.imu_new else 0)
                    | (8 if (packet.yaw is not None and valid_imu) else 0)
                )
                emg_padded = ((packet.semg + (0,) * (60 - len(packet.semg)))
                              if packet.semg is not None else (0,) * 60)
                self._blocks.write(RECORD_STRUCT.pack(
                    capped_missing,
                    capped_emg_gap,
                    rec_flags,
                    packet.pitch if packet.pitch is not None else 0,
                    packet.roll if packet.roll is not None else 0,
                    packet.yaw if packet.yaw is not None else 0,
                    min(packet.imu_age_ms, 65535),
                    *packet.mic,
                    *emg_padded,
                ))
                self._recorded += len(raw)
                self._saved = False
            if self._listening:
                shift = packet.mic_bits - 8
                self._playback.append(packet.mic if not shift else
                                      tuple(max(-128, min(127, (x + (1 << (shift - 1))) >> shift))
                                            for x in packet.mic))
            self._packet = packet
            self._last_received = time.monotonic()
            self._traffic.append((self._last_received, max(0, payload_bytes),
                                  max(0, raw_bytes or packet.raw_size or payload_bytes)))
            self._prune_traffic(self._last_received)
            return True

    def _record_v6(self, packet: OrcPacket, missing: int, emg_gap: int, valid_imu: bool) -> None:
        """Append one v6 packet to the take: PCM16 WAV stream plus a native-width block record."""
        mic_n = len(packet.mic)
        shift = 16 - packet.mic_bits
        pcm16 = [x << shift for x in packet.mic]
        self._record.write(b"\x00\x00" * (missing * mic_n) + struct.pack(f"<{mic_n}h", *pcm16))
        semg = packet.semg[0::2] if packet.semg is not None else (0,) * packet.semg_samples
        flags = ((1 if packet.semg is not None else 0)
                 | (2 if (packet.pitch is not None and valid_imu) else 0)
                 | (4 if packet.imu_new else 0)
                 | (8 if (packet.yaw is not None and valid_imu) else 0))
        self._blocks.write(RECORD6_HEAD.pack(
            missing, emg_gap, flags,
            packet.pitch if packet.pitch is not None else 0,
            packet.roll if packet.roll is not None else 0,
            packet.yaw if packet.yaw is not None else 0,
            min(packet.imu_age_ms, 65535), mic_n, len(semg)))
        self._blocks.write(struct.pack(f"<{mic_n}h{len(semg)}h", *packet.mic, *semg))
        self._recorded += (missing + 1) * mic_n
        self._saved = False

    def _prune_traffic(self, now: float) -> None:
        """Expire payload accounting older than one second while holding the lock."""
        while self._traffic and now - self._traffic[0][0] >= 1.0:
            self._traffic.popleft()

    def snapshot(self) -> OrcSnapshot:
        """Copy display values under the lock; safe to call from Qt at 20 Hz."""
        with self._lock:
            self._prune_traffic(time.monotonic())
            return OrcSnapshot(tuple(self._mic), (tuple(self._semg[0]), tuple(self._semg[1])),
                               self._packet, self._received, self._lost, self._invalid,
                               self._last_received, self._recording, self._recorded,
                               bool(self._recorded and not self._saved), self._truncated,
                               (tuple(self._imu[0]), tuple(self._imu[1]), tuple(self._imu[2])),
                               self._recording_rate,
                               float(sum(size for _, size, _ in self._traffic) * 8),
                               float(sum(raw for _, _, raw in self._traffic) * 8),
                               self._imu_reference)

    def begin_recording(self) -> None:
        """Start a new take only after the previous one was saved/discarded.

        Raises:
            ValueError: If an unsaved take would be replaced.
        """
        with self._lock:
            if self._saving or self._recorded and not self._saved:
                raise ValueError("Save or discard the previous recording first.")
            self._record.seek(0)
            self._record.truncate()
            self._blocks.seek(0)
            self._blocks.truncate()
            self._recorded = 0
            self._saved = True
            self._recording_rate = self._mic_rate
            self._recording_version = self._version
            self._recording_layout = self._layout
            self._recording_reference = self._imu_reference
            self._recording = True
            rate, version, layout = self._mic_rate, self._version, self._layout
        _LOG.info("recording started: v%d mic %d Hz layout=%s", version, rate, layout)

    def stop_recording(self, *, reason: str = "") -> None:
        """Freeze the current take without discarding it.

        Args:
            reason: Why the take ends, written to the diagnostics log only when a
                take was actually running.
        """
        with self._lock:
            was_recording, self._recording = self._recording, False
            recorded = self._recorded
        if was_recording:
            _LOG.info("recording stopped: %s (%d samples)", reason or "unspecified", recorded)

    def discard_recording(self) -> None:
        """Explicitly discard a stopped take after a user's decision."""
        with self._lock:
            if self._saving:
                raise ValueError("Wait for the recording to finish saving.")
            self._recording = False
            self._saved = True
            self._recorded = 0
            self._record.seek(0)
            self._record.truncate()
            self._blocks.seek(0)
            self._blocks.truncate()

    def save_recording(self, path: Path) -> None:
        """Save the frozen take as synchronized MATLAB .mat or mono PCM8 .wav."""
        if Path(path).suffix.lower() == ".mat":
            self.save_mat(Path(path))
        else:
            self.save_wav(Path(path))

    def save_wav(self, path: Path) -> None:
        """Write mono PCM8 WAV (v4/v5) or PCM16 WAV (UART v6) on a worker, preserving data on error.

        Args:
            path: Destination chosen by the user.

        Raises:
            ValueError: If the recording is active or empty.
            OSError: If opening/writing the destination fails; the take is kept.
        """
        with self._lock:
            if self._saving or self._recording or not self._recorded:
                raise ValueError("Stop a nonempty recording before saving.")
            self._saving = True
        # A frozen take has a single writer. Do not hold the display lock during
        # disk I/O: both BLE ingestion and Qt snapshot polling must stay live.
        try:
            self._record.seek(0)
            # A write error must not truncate a WAV the user already had at this path.
            with atomic_destination(Path(path)) as temporary:
                with wave.open(str(temporary), "wb") as output:
                    output.setnchannels(1)
                    output.setsampwidth(2 if self._recording_layout is not None else 1)
                    output.setframerate(self._recording_rate)
                    while block := self._record.read(65536):
                        output.writeframesraw(block)
            with self._lock:
                self._saved = True
        finally:
            self._record.seek(0, 2)
            with self._lock:
                self._saving = False

    def save_mat(self, path: Path) -> None:
        """Write synchronized MATLAB .mat with straight-line interpolated IMU.

        Args:
            path: Destination .mat file chosen by the user.

        Raises:
            ValueError: If the recording is active or empty, or its v6 blocks do
                not all match the take's layout.
            OSError: If opening/writing the destination fails; the take is kept.

        The arrays are built with NumPy (see :func:`build_mat_payload`), so a
        20-minute take no longer needs a Python object per sample.
        """
        with self._lock:
            if self._saving or self._recording or not self._recorded:
                raise ValueError("Stop a nonempty recording before saving.")
            self._saving = True
            version = self._recording_version
            mic_rate = self._recording_rate
            layout = self._recording_layout
            reference = self._recording_reference
        try:
            from scipy.io import savemat

            self._blocks.seek(0)
            # The take is frozen (_saving blocks new writes), so reading it without
            # the lock keeps BLE ingestion and Qt snapshots live during the save.
            payload = build_mat_payload(self._blocks.read(), version=version, mic_rate=mic_rate,
                                        layout=layout, reference=reference)
            # Same guarantee as save_wav: the previous .mat survives any write error.
            with atomic_destination(Path(path)) as temporary:
                with open(temporary, "wb") as output:
                    savemat(output, payload, do_compression=True)
            with self._lock:
                self._saved = True
        finally:
            self._blocks.seek(0, 2)
            with self._lock:
                self._saving = False

    def set_listening(self, enabled: bool) -> None:
        """Enable playback buffering and clear stale samples on transitions."""
        with self._lock:
            self._listening = enabled
            self._playback.clear()

    def take_playback(self) -> tuple[int, ...]:
        """Drain at most 200 ms of PCM8 for the UI-owned Qt audio sink."""
        with self._lock:
            samples = tuple(x for block in self._playback for x in block)
            self._playback.clear()
            return samples

    def close(self) -> None:
        """Release the temporary recording after BLE and save workers stop."""
        with self._lock:
            self._record.close()
            self._blocks.close()
