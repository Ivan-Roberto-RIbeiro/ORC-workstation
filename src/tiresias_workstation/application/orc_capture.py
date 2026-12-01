"""Buffer ORC display/recording data across BLE and Qt threads.

All mutable state is lock-protected. BLE owns ingestion; Qt copies snapshots
at display frequency. Recordings spill to a temporary file after 8 MiB, so a
long acquisition does not grow the GUI event queue or recording RAM forever.
"""

from collections import deque
from dataclasses import replace
import math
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

RECORD_STRUCT = struct.Struct("<HHBhhhH40b60h")
# Wire v6 take: fixed header, then mic_n native int16 and semg_n native int16 (L - R only).
RECORD6_HEAD = struct.Struct("<HHBhhhHBB")


def _interpolate_series_1d(knots_x: list[float], knots_y: list[float],
                           total_len: int, valid_end: int, *, circular: bool = False) -> list[float]:
    """Connect measured (x, y) knots with straight lines across [knots_x[0], valid_end].

    Args:
        circular: Treat values as angles in degrees and cross +/-180 by the short arc.
    """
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

    def stop_recording(self) -> None:
        """Freeze the current take without discarding it."""
        with self._lock:
            self._recording = False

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
            ValueError: If the recording is active or empty.
            OSError: If opening/writing the destination fails; the take is kept.
        """
        with self._lock:
            if self._saving or self._recording or not self._recorded:
                raise ValueError("Stop a nonempty recording before saving.")
            self._saving = True
            version = self._recording_version
            mic_rate = self._recording_rate
            layout = self._recording_layout
            reference = self._recording_reference
        if layout is not None:
            semg_rate, semg_pairs, block_ms = layout.semg_rate_hz, layout.semg_samples, layout.block_ms
            mic_block = layout.mic_samples
        else:
            semg_rate = 2500 if version == 5 else 1500
            semg_pairs = 25 if version == 5 else 30
            block_ms = 10 if version == 5 else 20
            mic_block = MIC_SAMPLES
        try:
            import numpy as np
            from scipy.io import savemat

            self._blocks.seek(0)
            raw_bytes = self._blocks.read()
            mic_samples: list[int] = []
            imu_raw_blocks: list[tuple[float, float, float]] = []
            imu_knots_x: tuple[list[float], list[float], list[float]] = ([], [], [])
            imu_knots_y: tuple[list[float], list[float], list[float]] = ([], [], [])
            imu_valid_end = [-1, -1, -1]
            semg_ch_raw: tuple[list[float], list[float]] = ([], [])
            semg_knots_x: tuple[list[float], list[float]] = ([], [])
            semg_knots_y: tuple[list[float], list[float]] = ([], [])
            semg_valid_end = -1
            block_index = 0
            for missing, flags, pitch, roll, yaw, mic, semg in self._iter_records(raw_bytes, layout):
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
            # DK (pitch, roll, yaw) that reads as zero in this take; empty without a zero.
            payload["imu_reference_deg"] = np.asarray(reference or (), dtype=np.int16).reshape(1, -1)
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

    @staticmethod
    def _iter_records(raw_bytes: bytes, layout: OrcLayout | None):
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
