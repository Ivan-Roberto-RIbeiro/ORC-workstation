"""Decode bounded ECO v4, Precision v5 and UART v6 packets without transport or Qt.

Each sensor block independently signals raw or LZ4 encoding. Version and
profile flag must agree before the receiver interprets rates and PCM widths.
Wire v6 (UART test mode) is self-describing: an 8-byte layout after the header
gives sample counts and bit widths of the bit-packed blocks.
"""

import struct

import lz4.block

from tiresias_workstation.domain.orc import (
    OrcDiag, OrcFeatures, OrcLayout, OrcPacket, OrcSemgDkFilter, OrcSemgDkGate, OrcSensorConfig, OrcSettings, packed_size,
)

ORC_SERVICE_UUID = "12345678-1234-5678-1234-56789abcdef0"
ORC_TELEMETRY_UUID = "12345678-1234-5678-1234-56789abcdef1"
ORC_FEATURES_UUID = "12345678-1234-5678-1234-56789abcdef3"
ORC_CONTROL_UUID = "12345678-1234-5678-1234-56789abcdef2"
ORC_SETTINGS_UUID = "12345678-1234-5678-1234-56789abcdef4"
HEADER = struct.Struct("<2sBBIIIHHHHhhHH")
HEADER_YAW = struct.Struct("<2sBBIIIHHHHbBhhH")
MIC_LZ4 = 0x10
SEMG_LZ4 = 0x20
IMU_YAW = 0x80


def _decode_block(data: bytes, expected: int, compressed: bool) -> bytes:
    """Validate one raw/LZ4 block with a bounded decompression allocation."""
    if compressed:
        if not 0 < len(data) < expected:
            raise ValueError("Invalid ORC compressed block size.")
        try:
            result = lz4.block.decompress(data, uncompressed_size=expected)
        except lz4.block.LZ4BlockError as error:
            raise ValueError("Invalid ORC LZ4 block.") from error
    else:
        result = data
    if len(result) != expected:
        raise ValueError("Unexpected ORC sample count.")
    return result


V6_MAX_SIZE = 32 + 8 + 160 + 100
LAYOUT = struct.Struct("<8B")


def unpack_bits(data: bytes, count: int, bits: int) -> tuple[int, ...]:
    """Unpack ``count`` signed ``bits``-wide values from an LSB-first bit stream."""
    value = int.from_bytes(data, "little")
    mask, sign, span = (1 << bits) - 1, 1 << (bits - 1), 1 << bits
    out = []
    for _ in range(count):
        item = value & mask
        value >>= bits
        out.append(item - span if item & sign else item)
    return tuple(out)


def _decode_v6(data: bytes) -> OrcPacket:
    """Validate and decode one self-describing UART wire v6 packet."""
    if not HEADER.size + LAYOUT.size < len(data) <= V6_MAX_SIZE:
        raise ValueError("Invalid ORC v6 packet size.")
    (magic, version, flags, seq, captured, first, mic_raw, emg_raw,
     mic_len, emg_len, pitch, age_raw, roll, yaw, session) = HEADER_YAW.unpack_from(data)
    layout_version, block_ms, mic_n, mic_bits, semg_n, semg_bits, channels, imu_rate = LAYOUT.unpack_from(data, 32)
    if (layout_version != 1 or block_ms != 20 or mic_n not in (40, 80) or not 8 <= mic_bits <= 16
            or not 5 <= semg_n <= 50 or not 8 <= semg_bits <= 16 or channels != 1
            or imu_rate not in (25, 50, 100)):
        raise ValueError("Invalid ORC v6 layout.")
    if not flags & 1 or not flags & IMU_YAW or (flags & 8 and not flags & 4):
        raise ValueError("Invalid ORC sensor flags.")
    if mic_raw != packed_size(mic_n, mic_bits) or not 0 < mic_len <= mic_raw:
        raise ValueError("Invalid ORC microphone block size.")
    has_emg = bool(flags & 2)
    if has_emg:
        if emg_raw != packed_size(semg_n * channels, semg_bits) or not 0 < emg_len <= emg_raw:
            raise ValueError("Invalid ORC sEMG block size.")
    elif emg_raw or emg_len or flags & SEMG_LZ4:
        raise ValueError("Unexpected ORC sEMG payload.")
    start = HEADER.size + LAYOUT.size
    if start + mic_len + emg_len != len(data):
        raise ValueError("Truncated ORC packet or trailing data.")
    if flags & 4:
        if age_raw > 100 or not -90 <= pitch <= 90 or not -180 <= roll <= 180 or not -180 <= yaw <= 180:
            raise ValueError("Invalid ORC IMU angles or sample age.")
        age = age_raw
    else:
        if age_raw != 255 or pitch or roll or yaw:
            raise ValueError("Missing IMU must use the unavailable age sentinel.")
        age = 65535
    mic = unpack_bits(_decode_block(data[start:start+mic_len], mic_raw, bool(flags & MIC_LZ4)), mic_n, mic_bits)
    emg = None
    if has_emg:
        diff = unpack_bits(_decode_block(data[start+mic_len:], emg_raw, bool(flags & SEMG_LZ4)), semg_n, semg_bits)
        # Keep the two-channel interleaved contract: channel 2 is absent (zero) on this board.
        emg = tuple(value for sample in diff for value in (sample, 0))
    layout = OrcLayout(block_ms, mic_n, mic_bits, semg_n, semg_bits, channels, imu_rate)
    return OrcPacket(seq, session, captured, first, mic, emg,
                     pitch if flags & 4 else None, roll if flags & 4 else None,
                     age, bool(flags & 8), 6, yaw if flags & 4 else None,
                     layout, start + mic_raw + emg_raw)


def decode_orc_packet(data: bytes) -> OrcPacket:
    """Validate and decode a complete ORC notification, at most 172 bytes.

    Args:
        data: Characteristic value including the fixed 32-byte v4/v5 header.

    Returns:
        Signed PCM8 and PCM12/PCM16 values and integer-degree orientation
        (pitch, roll, and relative gyro-integrated yaw when ``flags & 0x80``),
        with ``None`` for absent sensors or legacy two-axis packets.

    Raises:
        ValueError: For old firmware, invalid flags/lengths, or corrupt LZ4.
    """
    if len(data) >= 3 and data[:2] == b"TS" and data[2] == 6:
        return _decode_v6(data)
    if len(data) >= 3 and data[:2] == b"TS" and data[2] not in (4, 5):
        raise ValueError("ORC firmware v4 (ECO), v5 (Precision) or v6 (UART) required.")
    if not HEADER.size < len(data) <= 172:
        raise ValueError("Invalid ORC packet size.")
    has_yaw = bool(data[3] & IMU_YAW)
    if has_yaw:
        (magic, version, flags, seq, captured, first, mic_raw, emg_raw,
         mic_len, emg_len, pitch, age_raw, roll, yaw, session) = HEADER_YAW.unpack_from(data)
    else:
        (magic, version, flags, seq, captured, first, mic_raw, emg_raw,
         mic_len, emg_len, pitch, roll, age_raw, session) = HEADER.unpack_from(data)
        yaw = None
    if magic != b"TS" or version not in (4, 5):
        raise ValueError("Unsupported ORC firmware: expected ECO v4 or Precision v5.")
    precision = version == 5
    if bool(flags & 0x40) != precision or len(data) > (172 if precision else 162):
        raise ValueError("ORC version/profile/size mismatch.")
    emg_size = 100 if precision else 90
    if not flags & 1 or (flags & 8 and not flags & 4):
        raise ValueError("Invalid ORC sensor flags.")
    if mic_raw != 40 or not 0 < mic_len <= 40:
        raise ValueError("Invalid ORC microphone block size.")
    has_emg = bool(flags & 2)
    if has_emg:
        if emg_raw != emg_size or not 0 < emg_len <= emg_size:
            raise ValueError("Invalid ORC sEMG block size.")
    elif emg_raw or emg_len or flags & SEMG_LZ4:
        raise ValueError("Unexpected ORC sEMG payload.")
    if HEADER.size + mic_len + emg_len != len(data):
        raise ValueError("Truncated ORC packet or trailing data.")
    if flags & 4:
        if (age_raw > 100 or not -90 <= pitch <= 90 or not -180 <= roll <= 180
                or (has_yaw and not -180 <= yaw <= 180)):
            raise ValueError("Invalid ORC IMU angles or sample age.")
        age = age_raw
    elif has_yaw:
        if age_raw != 255 or pitch or roll or yaw:
            raise ValueError("Missing IMU must use the unavailable age sentinel.")
        age = 65535
    elif age_raw != 65535:
        raise ValueError("Missing IMU must use the unavailable age sentinel.")
    else:
        age = 65535
    mic = _decode_block(data[32:32+mic_len], 40, bool(flags & MIC_LZ4))
    emg = None
    if has_emg:
        raw = _decode_block(data[32+mic_len:], emg_size, bool(flags & SEMG_LZ4))
        if precision:
            emg = struct.unpack("<50h", raw)
        else:
            values = []
            for offset in range(0, 90, 3):
                a = raw[offset] | ((raw[offset+1] & 15) << 8)
                b = (raw[offset+1] >> 4) | (raw[offset+2] << 4)
                values.extend((a - 4096 if a & 2048 else a,
                               b - 4096 if b & 2048 else b))
            emg = tuple(values)
    return OrcPacket(seq, session, captured, first, struct.unpack("<40b", mic), emg,
                     pitch if flags & 4 else None, roll if flags & 4 else None,
                     age, bool(flags & 8), version,
                     yaw if (flags & 4 and has_yaw) else None,
                     None, HEADER.size + 40 + (emg_size if has_emg else 0))


def decode_orc_features(data: bytes) -> OrcFeatures:
    """Decode the optional eight-byte read-only physical-control status.

    Args:
        data: A complete response from the features characteristic (UUID def3).

    Returns:
        DK-confirmed state, including when the sample stream is stopped.

    Raises:
        ValueError: If version, flags, size or numeric bounds are invalid.
    """
    if len(data) != 8:
        raise ValueError("Invalid ORC controls status size.")
    version, flags, threshold, duration, revision = struct.unpack("<BBHHH", data)
    if (version != 1 or flags & ~0x3f or threshold > 32768 or duration > 500
            or flags & 1 and flags & 0x22 or flags & 0x10 and not flags & 1):
        raise ValueError("Invalid ORC controls status.")
    return OrcFeatures(*(bool(flags & (1 << bit)) for bit in range(6)), threshold, duration, revision)



def decode_orc_settings(data: bytes) -> OrcSettings:
    """Decode the optional 12-byte v1 filter/gate readback; reject reserved flags."""
    if len(data) != 12:
        raise ValueError("Resposta de configuração ORC deve ter 12 bytes.")
    version, profile, percent, flags, low, high, revision, session = struct.unpack("<BBBBHHHH", data)
    if version != 1 or flags != 0:
        raise ValueError("Versão/flags de configuração ORC incompatíveis.")
    settings = OrcSettings(profile, low, high, percent, revision, session)
    settings.validate()
    return settings


def encode_orc_settings(settings: OrcSettings) -> bytes:
    """Encode one atomic eight-byte filter/gate request for the selected profile."""
    settings.validate()
    return struct.pack("<BBHHBB", 1, settings.profile, settings.low_hz,
                       settings.high_hz, settings.gate_percent, 0)


# Not a GATT UUID: key used by the UART test-mode transport for unsolicited DIAG frames.
ORC_DIAG_KEY = "orc-uart-diag"
# Not a GATT UUID: UART test-mode per-sensor configuration (CONFIG_READ/CONFIG_WRITE).
ORC_CONFIG_KEY = "orc-uart-config"
# Not a GATT UUID: UART test-mode sEMG filters (SEMG_FILTER_READ/SEMG_FILTER_WRITE).
ORC_SEMG_FILTER_KEY = "orc-uart-semg-filter"
SEMG_FILTER_V1 = struct.Struct("<BBHH")
# Not a GATT UUID: UART test-mode sEMG RMS gate (SEMG_GATE_READ/SEMG_GATE_WRITE).
ORC_SEMG_GATE_KEY = "orc-uart-semg-gate"
SEMG_GATE_V1 = struct.Struct("<BBH")
CONFIG_V1 = struct.Struct("<BBHBbBBHHBBH")


def encode_orc_sensor_config(config: OrcSensorConfig) -> bytes:
    """Encode the 16-byte CONFIG v1 request after range validation."""
    config.validate()
    return CONFIG_V1.pack(1, config.mic_bits, config.mic_rate_hz, config.line_pga_db, config.mic_digital_db,
                          config.semg_bits, config.imu_rate_hz, config.semg_rate_hz, config.semg_gain,
                          config.accel_range_g, 0, config.gyro_range_dps)


def encode_orc_semg_filter(config: OrcSemgDkFilter) -> bytes:
    """Encode the 6-byte sEMG filter v1 request after range validation."""
    config.validate()
    flags = (1 if config.bandpass else 0) | (2 if config.notch else 0)
    return SEMG_FILTER_V1.pack(1, flags, config.low_hz, config.high_hz)


def decode_orc_semg_filter(data: bytes) -> OrcSemgDkFilter:
    """Decode and validate the DK's sEMG filter v1 readback.

    Raises:
        ValueError: For a wrong size, version, unknown flag or out-of-range cut-off.
    """
    if len(data) != SEMG_FILTER_V1.size:
        raise ValueError("Filtro sEMG do DK deve ter 6 bytes.")
    version, flags, low, high = SEMG_FILTER_V1.unpack(data)
    if version != 1 or flags & ~3:
        raise ValueError("Versão de filtro sEMG do DK não suportada.")
    config = OrcSemgDkFilter(bool(flags & 1), bool(flags & 2), low, high)
    config.validate()
    return config


def encode_orc_semg_gate(config: OrcSemgDkGate) -> bytes:
    """Encode the 4-byte sEMG gate v1 request after range validation."""
    config.validate()
    return SEMG_GATE_V1.pack(1, 1 if config.enabled else 0, config.threshold)


def decode_orc_semg_gate(data: bytes) -> OrcSemgDkGate:
    """Decode and validate the DK's sEMG gate v1 readback.

    Raises:
        ValueError: For a wrong size, version, unknown flag or out-of-range threshold.
    """
    if len(data) != SEMG_GATE_V1.size:
        raise ValueError("Gate sEMG do DK deve ter 4 bytes.")
    version, flags, threshold = SEMG_GATE_V1.unpack(data)
    if version != 1 or flags & ~1:
        raise ValueError("Versão de gate sEMG do DK não suportada.")
    config = OrcSemgDkGate(bool(flags & 1), threshold)
    config.validate()
    return config


def decode_orc_sensor_config(data: bytes) -> OrcSensorConfig:
    """Decode and validate the DK's 16-byte CONFIG v1 readback."""
    if len(data) != CONFIG_V1.size:
        raise ValueError("Configuração de sensores ORC deve ter 16 bytes.")
    (version, mic_bits, mic_rate, pga, digital, semg_bits, imu_rate, semg_rate, gain, accel,
     reserved, gyro) = CONFIG_V1.unpack(data)
    if version != 1 or reserved:
        raise ValueError("Versão de configuração de sensores ORC não suportada.")
    config = OrcSensorConfig(mic_rate, mic_bits, pga, digital, semg_rate, semg_bits, gain, imu_rate, accel, gyro)
    config.validate()
    return config
DIAG_V1 = struct.Struct("<BBIHBBHHHHHHhhhHHHH6HhHHHIIII")
# v2 appends six u32 link counters: overrun, other line errors, CRC, format, RX ring overflow, RX bytes.
DIAG_V2_LINK = struct.Struct("<6I")
DIAG_V2_SIZE = DIAG_V1.size + DIAG_V2_LINK.size


def decode_orc_diag(data: bytes) -> OrcDiag:
    """Decode a DIAG payload of the UART test-mode firmware.

    v1 is 72 bytes. v2 (96 bytes) keeps the v1 layout and appends the host -> DK
    link counters; for v1 those fields stay ``None``.

    Raises:
        ValueError: For a size that does not match its version, an unknown version,
            or out-of-range SAADC codes.
    """
    sizes = {1: DIAG_V1.size, 2: DIAG_V2_SIZE}
    if not data or sizes.get(data[0]) != len(data):
        raise ValueError("DIAG ORC UART deve ter 72 bytes (v1) ou 96 bytes (v2).")
    version = data[0]
    link = DIAG_V2_LINK.unpack_from(data, DIAG_V1.size) if version == 2 else (None,) * 6
    (_, flags, uptime, window, pga, gate_flags, blocks, gaps, peak, rms, imu_ok, imu_bad,
     pitch, roll, yaw, age, samples, adc_errors, drops, l_last, l_min, l_max, r_last, r_min, r_max,
     diff_last, diff_peak, diff_sat, slab_drops, tx_frames, tx_dropped, rx_frames,
     rx_errors) = DIAG_V1.unpack_from(data)
    if max(l_last, l_min, l_max, r_last, r_min, r_max) > 4095 or pga > 29:
        raise ValueError("DIAG ORC UART fora da faixa.")
    return OrcDiag(*(bool(flags & (1 << bit)) for bit in range(8)), uptime, window, pga, gate_flags, blocks, gaps,
                   peak, rms, imu_ok, imu_bad, pitch, roll, yaw, age, samples, adc_errors, drops,
                   (l_last, r_last), (l_min, r_min), (l_max, r_max), diff_last, diff_peak, diff_sat, slab_drops,
                   tx_frames, tx_dropped, rx_frames, rx_errors, *link)
