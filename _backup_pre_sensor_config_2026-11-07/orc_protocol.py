"""Decode bounded ECO v4 and Precision v5 packets without transport or Qt.

Each sensor block independently signals raw or LZ4 encoding. Version and
profile flag must agree before the receiver interprets rates and PCM widths.
"""

import struct

import lz4.block

from tiresias_workstation.domain.orc import OrcDiag, OrcFeatures, OrcPacket, OrcSettings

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
    if len(data) >= 3 and data[:2] == b"TS" and data[2] not in (4, 5):
        raise ValueError("ORC firmware v4 (ECO) or v5 (Precision) required.")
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
                     yaw if (flags & 4 and has_yaw) else None)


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
DIAG_V1 = struct.Struct("<BBIHBBHHHHHHhhhHHHH6HhHHHIIII")


def decode_orc_diag(data: bytes) -> OrcDiag:
    """Decode the 72-byte DIAG v1 payload of the UART test-mode firmware.

    Raises:
        ValueError: For another size or version, or out-of-range SAADC codes.
    """
    if len(data) != DIAG_V1.size:
        raise ValueError("DIAG ORC UART deve ter 72 bytes.")
    (version, flags, uptime, window, pga, gate_flags, blocks, gaps, peak, rms, imu_ok, imu_bad,
     pitch, roll, yaw, age, samples, adc_errors, drops, l_last, l_min, l_max, r_last, r_min, r_max,
     diff_last, diff_peak, diff_sat, slab_drops, tx_frames, tx_dropped, rx_frames, rx_errors) = DIAG_V1.unpack(data)
    if version != 1:
        raise ValueError("Versão de DIAG ORC UART não suportada.")
    if max(l_last, l_min, l_max, r_last, r_min, r_max) > 4095 or pga > 29:
        raise ValueError("DIAG ORC UART fora da faixa.")
    return OrcDiag(*(bool(flags & (1 << bit)) for bit in range(8)), uptime, window, pga, gate_flags, blocks, gaps,
                   peak, rms, imu_ok, imu_bad, pitch, roll, yaw, age, samples, adc_errors, drops,
                   (l_last, r_last), (l_min, r_min), (l_max, r_max), diff_last, diff_peak, diff_sat, slab_drops,
                   tx_frames, tx_dropped, rx_frames, rx_errors)
