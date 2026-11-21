"""Define immutable ORC telemetry values without Qt, Bleak or codec dependencies."""

from dataclasses import dataclass

MIC_RATE_HZ = 2000
SEMG_RATE_HZ = 1500
MIC_SAMPLES = 40
SEMG_SAMPLES = 30
BLOCK_MS = 20
IMU_RATE_HZ = 1000 // BLOCK_MS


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
        pitch: Integer degrees, or ``None`` for unavailable IMU data.
        roll: Integer degrees, or ``None`` for unavailable IMU data.
        imu_age_ms: Age of the IMU reading in milliseconds.
        imu_new: Whether the packet carries a newly acquired IMU reading.
        version: Wire version, 4 for ECO or 5 for Precision.
        yaw: Relative yaw in integer degrees integrated from the gyroscope
            (no magnetometer), or ``None`` for legacy two-axis packets or
            unavailable IMU data.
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

    @property
    def mic_rate_hz(self) -> int:
        """Return microphone samples per second for this wire version."""
        return 4000 if self.version == 5 else 2000

    @property
    def semg_rate_hz(self) -> int:
        """Return samples per second per sEMG channel."""
        return 2500 if self.version == 5 else 1500

    @property
    def semg_samples(self) -> int:
        """Return pairs per notification, including when sEMG is absent."""
        return 25 if self.version == 5 else 30

    @property
    def block_ms(self) -> int:
        """Return the packet timeline period in milliseconds."""
        return 10 if self.version == 5 else 20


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


# SAADC scale with ADC_GAIN_1_6 and the 0.6 V internal reference (firmware app.overlay).
SAADC_FULL_SCALE_V = 3.6
SAADC_CODES = 4096
# Audio DK VDD; the A0/A3 inputs must never exceed it (VDD + 0.3 V absolute maximum).
AUDIO_DK_VDD_V = 1.8


@dataclass(frozen=True, slots=True)
class OrcDiag:
    """Per-sensor/per-channel status reported by the UART test-mode firmware (DIAG v1).

    Window counters cover ``window_ms`` before ``uptime_ms``. sEMG wire values are
    SAADC 12-bit codes (index 0 = wire L on A0/P0.04, 1 = wire R on A3/P0.07) and
    are zero when ``semg_samples`` is zero, because the SAADC only runs while streaming.
    Link counters (``tx_*``, ``rx_*``) are cumulative since DK reset.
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

    @staticmethod
    def code_to_volts(code: int) -> float:
        """Convert a SAADC code to volts at the pin (gain 1/6, 0.6 V reference)."""
        return code * SAADC_FULL_SCALE_V / SAADC_CODES
