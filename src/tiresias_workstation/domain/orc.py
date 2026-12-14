"""Define immutable ORC telemetry values without Qt, Bleak or codec dependencies."""

from dataclasses import dataclass

MIC_RATE_HZ = 2000
SEMG_RATE_HZ = 1500
MIC_SAMPLES = 40
SEMG_SAMPLES = 30
BLOCK_MS = 20
IMU_RATE_HZ = 1000 // BLOCK_MS
# UART test mode (wire v6): J-Link VCOM line rate and 8N1 framing (10 bits per byte).
UART_BAUD = 115200
UART_BYTES_PER_S = UART_BAUD // 10


def packed_size(count: int, bits: int) -> int:
    """Return the bytes of ``count`` values bit-packed at ``bits`` each."""
    return (count * bits + 7) // 8


@dataclass(frozen=True, slots=True)
class OrcLayout:
    """Self-described layout of one wire v6 packet (UART test mode).

    Attributes:
        block_ms: Packet period in milliseconds (20).
        mic_samples: Microphone samples per packet (40 or 80).
        mic_bits: Signed microphone sample width on the wire (8..16).
        semg_samples: sEMG samples per channel per packet (5..50).
        semg_bits: Signed sEMG sample width on the wire (8..16).
        semg_channels: Transmitted sEMG channels (1: L - R).
        imu_rate_hz: BMI270 polling rate (the packet carries the latest reading).
    """

    block_ms: int
    mic_samples: int
    mic_bits: int
    semg_samples: int
    semg_bits: int
    semg_channels: int
    imu_rate_hz: int

    @property
    def mic_rate_hz(self) -> int:
        """Return microphone samples per second."""
        return self.mic_samples * 1000 // self.block_ms

    @property
    def semg_rate_hz(self) -> int:
        """Return sEMG samples per second per channel."""
        return self.semg_samples * 1000 // self.block_ms


@dataclass(frozen=True, slots=True)
class OrcPacket:
    """Represent one decoded ECO v4 or Precision v5 notification.

    Attributes:
        sequence: Unsigned 32-bit packet counter within a session.
        session: Unsigned 16-bit stream generation identifier.
        captured_ms: Firmware readout uptime in milliseconds.
        semg_first: First per-channel sEMG sample index, modulo 2**32.
        mic: Forty signed PCM8 microphone samples at the profile rate.
        semg: Interleaved signed PCM12 (ECO) or PCM16 (Precision) values,
            or ``None`` when future sEMG acquisition is inactive.
        pitch: Integer degrees, or ``None`` for unavailable IMU data. Packets
            kept by the capture are relative to the user's IMU zero, if set.
        roll: Integer degrees, or ``None`` for unavailable IMU data.
        imu_age_ms: Age of the IMU reading in milliseconds.
        imu_new: Whether the packet carries a newly acquired IMU reading.
        version: Wire version, 4 for ECO or 5 for Precision.
        yaw: Relative yaw in integer degrees integrated from the gyroscope
            (no magnetometer), or ``None`` for legacy two-axis packets or
            unavailable IMU data.
        layout: Wire v6 layout (UART test mode), ``None`` for v4/v5.
        raw_size: Packet bytes before LZ4 (header + layout + bit-packed blocks).
    """

    sequence: int
    session: int
    captured_ms: int
    semg_first: int
    mic: tuple[int, ...]
    semg: tuple[int, ...] | None
    pitch: int | None
    roll: int | None
    imu_age_ms: int
    imu_new: bool
    version: int = 4
    yaw: int | None = None
    layout: OrcLayout | None = None
    raw_size: int = 0

    @property
    def mic_rate_hz(self) -> int:
        """Return microphone samples per second for this wire version."""
        if self.layout is not None:
            return self.layout.mic_rate_hz
        return 4000 if self.version == 5 else 2000

    @property
    def semg_rate_hz(self) -> int:
        """Return samples per second per sEMG channel."""
        if self.layout is not None:
            return self.layout.semg_rate_hz
        return 2500 if self.version == 5 else 1500

    @property
    def semg_samples(self) -> int:
        """Return pairs per notification, including when sEMG is absent."""
        if self.layout is not None:
            return self.layout.semg_samples
        return 25 if self.version == 5 else 30

    @property
    def block_ms(self) -> int:
        """Return the packet timeline period in milliseconds."""
        if self.layout is not None:
            return self.layout.block_ms
        return 10 if self.version == 5 else 20

    @property
    def mic_bits(self) -> int:
        """Return the signed microphone sample width (PCM8 for v4/v5)."""
        return self.layout.mic_bits if self.layout is not None else 8

    @property
    def semg_bits(self) -> int:
        """Return the signed sEMG sample width (PCM12 ECO, PCM16 Precision)."""
        if self.layout is not None:
            return self.layout.semg_bits
        return 16 if self.version == 5 else 12


@dataclass(frozen=True, slots=True)
class OrcSnapshot:
    """Carry a bounded display snapshot copied under the capture lock.

    Attributes:
        mic: Latest five seconds of microphone samples, including gap markers.
        semg: Two channels of the latest five seconds; NaN denotes absence.
        packet: Latest valid packet or ``None`` before reception.
        received: Accepted packet count since connection, including sessions.
        lost: Missing packet count inferred within sessions, not I2S loss count.
        invalid: Rejected malformed notification count.
        last_received: Monotonic receive time in seconds, zero before reception.
        recording: Whether microphone samples are appended to the recording.
        recording_bytes: Number of recorded PCM8 samples/bytes.
        unsaved: Whether a nonempty recording still needs saving.
        truncated_gaps: Number of gaps capped to five seconds in the recording.
        imu: Pitch, roll and relative yaw history in degrees on the profile
            packet timeline (50/100 Hz; IMU acquisition stays 50 Hz);
            NaN marks missing, legacy-unreported or invalid readings.
        recording_rate_hz: Sample rate belonging to the retained WAV take.
        bitrate_bps: Accepted ORC payload bits in the last second, excluding
            BLE/USB framing and retransmissions; compressed sizes are counted.
        raw_bitrate_bps: The same packets before LZ4 (bit-packed, uncompressed).
        imu_reference: DK ``(pitch, roll, yaw)`` in degrees currently shown as
            zero, or ``None`` when the angles are the DK's own.
    """

    mic: tuple[float, ...]
    semg: tuple[tuple[float, ...], tuple[float, ...]]
    packet: OrcPacket | None
    received: int
    lost: int
    invalid: int
    last_received: float
    recording: bool
    recording_bytes: int
    unsaved: bool
    truncated_gaps: int
    imu: tuple[tuple[float, ...], tuple[float, ...], tuple[float, ...]] = ((), (), ())
    recording_rate_hz: int = 2000
    bitrate_bps: float = 0.0
    raw_bitrate_bps: float = 0.0
    imu_reference: tuple[int, int, int] | None = None


@dataclass(frozen=True, slots=True)
class OrcFeatures:
    """Carry the DK-confirmed physical-button state, separate from sample packets.

    Attributes:
        gate_enabled: Whether the calibrated noise gate processes microphone PCM.
        gate_calibrating: Whether the DK is collecting its 500 ms reference.
        imu_zeroed: Whether a reference orientation has been captured since boot.
        imu_valid: Whether the DK has a valid IMU reading at most 100 ms old.
        gate_open: Whether the gate currently targets full gain.
        gate_error: Whether calibration failed due to capture loss or clipping.
        threshold: Peak absolute PCM16 amplitude measured before PCM8 conversion.
        calibration_ms: Captured calibration duration, from zero to 500 ms.
        revision: Wrapping state-change counter, not a sample sequence number.
    """

    gate_enabled: bool
    gate_calibrating: bool
    imu_zeroed: bool
    imu_valid: bool
    gate_open: bool
    gate_error: bool
    threshold: int
    calibration_ms: int
    revision: int



ORC_LOWER_CUTS_HZ = (0, 100, 150, 200, 250, 300)
ORC_UPPER_CUTS_HZ = ((500, 600, 700, 940), (500, 600, 700, 940, 1200, 1500))


@dataclass(frozen=True, slots=True)
class OrcSettings:
    """Hold confirmed volatile microphone settings from the Audio DK.

    Attributes:
        profile: 0 for ECO, 1 for Precision.
        low_hz: Lower cutoff in Hz; zero disables the high-pass portion.
        high_hz: Upper cutoff in Hz, constrained by the selected sample rate.
        gate_percent: Percentage of the calibrated 500 ms peak, from 1 to 100.
        revision: Device's 16-bit settings revision.
        session: Device's 16-bit capture generation at readback.
    """

    profile: int
    low_hz: int
    high_hz: int
    gate_percent: int
    revision: int = 0
    session: int = 0

    def validate(self) -> None:
        """Reject unsupported profiles/cutoffs/percentages before writing."""
        if (self.profile not in (0, 1)
                or self.low_hz not in ORC_LOWER_CUTS_HZ
                or self.high_hz not in ORC_UPPER_CUTS_HZ[self.profile]
                or not 1 <= self.gate_percent <= 100):
            raise ValueError("Configuração de filtro/gate fora dos valores suportados.")


MIC_RATES_HZ = (2000, 4000)
IMU_RATES_HZ = (25, 50, 100)
ACCEL_RANGES_G = (2, 4, 8, 16)
GYRO_RANGES_DPS = (125, 250, 500, 1000, 2000)


@dataclass(frozen=True, slots=True)
class OrcSensorConfig:
    """Per-sensor configuration of the UART test-mode firmware (CONFIG v1, 16 bytes).

    Gains apply immediately, even while streaming; rates, bit widths and IMU
    ranges require the stream stopped. Values are volatile (lost on DK reset).

    Attributes:
        mic_rate_hz: 2000 (ECO FIR chain) or 4000 (Precision chain).
        mic_bits: Signed microphone width on the wire, 8..16.
        line_pga_db: CS47L63 LINE IN analog PGA (sEMG TIP and RING), 0..29 dB.
        mic_digital_db: PDM microphone digital gain, -20..+20 dB (VOL+/VOL- also change it).
        semg_rate_hz: sEMG rate, 250..2500 Hz in 50 Hz steps.
        semg_bits: Signed (L - R) width on the wire, 8..16.
        semg_gain: Digital (L - R) multiplier after the PGA, 1..1000.
        imu_rate_hz: BMI270 polling rate, 25/50/100 Hz.
        accel_range_g: Accelerometer full scale, +-2/4/8/16 g.
        gyro_range_dps: Gyroscope full scale, +-125..2000 dps.
    """

    mic_rate_hz: int = 2000
    mic_bits: int = 8
    line_pga_db: int = 25
    mic_digital_db: int = 0
    semg_rate_hz: int = 1500
    semg_bits: int = 12
    semg_gain: int = 1
    imu_rate_hz: int = 50
    accel_range_g: int = 8
    gyro_range_dps: int = 1000

    def validate(self) -> None:
        """Reject values the firmware would refuse (same ranges as orc_profile.c)."""
        if (self.mic_rate_hz not in MIC_RATES_HZ or not 8 <= self.mic_bits <= 16
                or not 0 <= self.line_pga_db <= 29 or not -20 <= self.mic_digital_db <= 20
                or not 250 <= self.semg_rate_hz <= 2500 or self.semg_rate_hz % 50
                or not 8 <= self.semg_bits <= 16 or not 1 <= self.semg_gain <= 1000
                or self.imu_rate_hz not in IMU_RATES_HZ or self.accel_range_g not in ACCEL_RANGES_G
                or self.gyro_range_dps not in GYRO_RANGES_DPS):
            raise ValueError("Configuração de sensores fora das faixas suportadas.")

    def structural(self) -> tuple:
        """Return the fields that need a stopped stream (everything except gains)."""
        return (self.mic_rate_hz, self.mic_bits, self.semg_rate_hz, self.semg_bits,
                self.imu_rate_hz, self.accel_range_g, self.gyro_range_dps)

    def link_bytes_per_s(self) -> float:
        """Estimate UART bytes/s before LZ4: 50 telemetry frames + DIAG at 4 Hz + PING."""
        packets = 1000 / BLOCK_MS
        mic = packed_size(self.mic_rate_hz * BLOCK_MS // 1000, self.mic_bits)
        semg = packed_size(self.semg_rate_hz * BLOCK_MS // 1000, self.semg_bits)
        telemetry = packets * (13 + 32 + 8 + mic + semg)
        # DIAG v2 payload is 96 bytes (v1 was 72); the larger one keeps the estimate safe.
        return telemetry + 4 * (13 + 96) + 2 * 15

    def link_load(self) -> float:
        """Return the estimated fraction of the 115200 baud link (1.0 = full)."""
        return self.link_bytes_per_s() / UART_BYTES_PER_S


@dataclass(frozen=True, slots=True)
class OrcSemgDkFilter:
    """Filters the UART test-mode firmware applies to (L - R) before the digital gain.

    They change the samples sent by the DK, and therefore recordings. Values are
    volatile: the DK boots with both filters on and 20..450 Hz.

    Attributes:
        bandpass: 4th order Butterworth high-pass at ``low_hz`` and low-pass at ``high_hz``.
        notch: 60 Hz mains rejection.
        low_hz: Lower cut-off, 1..1248 Hz.
        high_hz: Upper cut-off, above ``low_hz`` and at most 1249 Hz. A cut-off at or
            above 0.49 of the sample rate is left out by the DK.
    """

    bandpass: bool = True
    notch: bool = True
    low_hz: int = 20
    high_hz: int = 450

    def validate(self) -> None:
        """Reject values the firmware would refuse (same ranges as semg_filter.h)."""
        if not 1 <= self.low_hz < self.high_hz <= 1249:
            raise ValueError("Filtro sEMG: use 1 Hz <= corte inferior < corte superior <= 1249 Hz.")


@dataclass(frozen=True, slots=True)
class OrcSemgDkGate:
    """RMS gate the UART test-mode firmware applies to sEMG after the digital gain.

    While closed the DK sends zeros, so recordings lose those samples. Values are
    volatile: the DK boots with the gate off.

    Attributes:
        enabled: Whether the gate is applied.
        threshold: RMS over 100 ms in PCM16 units after the gain, 1..32767.
            The default equals 220 counts of PCM12.
    """

    enabled: bool = False
    threshold: int = 3520

    def validate(self) -> None:
        """Reject values the firmware would refuse."""
        if not 1 <= self.threshold <= 32767:
            raise ValueError("Gate sEMG: use um limiar entre 1 e 32767 (PCM16).")


# CS47L63 single-ended full scale at 0 dB PGA: 0.5 Vrms sine (DS1249F2, Table 3-3).
LINE_FULL_SCALE_MV = 500 * 2 ** 0.5


def line_full_scale_mv(pga_db: int) -> float:
    """Return the peak input in millivolts, per LINE IN wire, that clips at ``pga_db``."""
    return LINE_FULL_SCALE_MV / 10 ** (pga_db / 20)


@dataclass(frozen=True, slots=True)
class OrcDiag:
    """Per-sensor/per-channel status reported by the UART test-mode firmware (DIAG v1 or v2).

    Window counters cover ``window_ms`` before ``uptime_ms``. The sEMG only runs
    while streaming. ``wire_*`` keep the DIAG layout and are zero: LINE IN is not read per wire.
    Link counters (``tx_*``, ``rx_*``) are cumulative since DK reset.

    Attributes:
        rx_overrun: v2 only (``None`` for v1). Host -> DK UARTE overruns: the DK
            re-armed its 1-byte RX DMA too late, so the loss happened on the DK.
        rx_line_other: v2 only. Framing, parity or break errors on the DK's RX line.
        rx_crc_errors: v2 only. Host frames rejected by CRC32.
        rx_format_errors: v2 only. Host frames with an impossible length or garbage
            that filled the parser buffer.
        rx_ring_overflow: v2 only. Times the DK's 512-byte RX ring was full.
        rx_bytes: v2 only. Bytes the DK's UARTE delivered, modulo 2**32; compare with
            the bytes the PC wrote to locate losses before the nRF.
    """

    streaming: bool
    precision: bool
    codec_ready: bool
    semg_ready: bool
    semg_running: bool
    imu_present: bool
    imu_valid: bool
    semg_simulated: bool
    uptime_ms: int
    window_ms: int
    pga_db: int
    gate_flags: int
    audio_blocks: int
    audio_gaps: int
    mic_peak: int
    mic_rms: int
    imu_valid_count: int
    imu_invalid_count: int
    pitch: int
    roll: int
    yaw: int
    imu_age_ms: int
    semg_samples: int
    semg_adc_errors: int
    semg_drops: int
    wire_last: tuple[int, int]
    wire_min: tuple[int, int]
    wire_max: tuple[int, int]
    diff_last: int
    diff_peak: int
    diff_saturated: int
    slab_drops: int
    tx_frames: int
    tx_dropped: int
    rx_frames: int
    rx_errors: int
    rx_overrun: int | None = None
    rx_line_other: int | None = None
    rx_crc_errors: int | None = None
    rx_format_errors: int | None = None
    rx_ring_overflow: int | None = None
    rx_bytes: int | None = None
