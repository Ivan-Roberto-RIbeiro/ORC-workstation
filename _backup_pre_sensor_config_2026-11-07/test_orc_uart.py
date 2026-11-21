"""Verify the ORC UART test-mode framing, DIAG decoding and status rules offline.

No serial port, Audio DK or GUI window is opened: frames are built in memory and
``evaluate_diag`` is a pure function.
"""

import dataclasses
import struct
import unittest

from tiresias_workstation.adapters.orc_protocol import DIAG_V1, decode_orc_diag
from tiresias_workstation.adapters.orc_uart import HELLO, MAGIC, OrcUartTransport
from tiresias_workstation.adapters.orc_usb import FrameDecoder, encode_frame
from tiresias_workstation.presentation.orc_status_panel import ERROR, IDLE, OK, ROW_NAMES, WARN, evaluate_diag


def diag_bytes(**overrides) -> bytes:
    """Pack a healthy streaming DIAG v1; keyword names follow the firmware layout."""
    values = dict(version=1, flags=0b0111_1101, uptime=12_000, window=250, pga=20, gate=0, blocks=12, gaps=0,
                  peak=4000, rms=900, imu_ok=12, imu_bad=0, pitch=5, roll=-3, yaw=10, age=8, samples=375,
                  adc_errors=0, drops=0, l_last=900, l_min=880, l_max=930, r_last=905, r_min=890, r_max=925,
                  diff_last=-1600, diff_peak=8000, diff_sat=0, slab=0, tx=500, txd=0, rx=40, rxe=0)
    values.update(overrides)
    return DIAG_V1.pack(*values.values())


class UartFramingTest(unittest.TestCase):
    """Frames must interoperate with firmware uart_link.c (OUT1 + IEEE CRC32)."""

    def test_roundtrip_with_noise_and_split_chunks(self) -> None:
        """Resynchronize after garbage and reassemble frames split across reads."""
        frame = encode_frame(0x84, 7, b"\x00\x00" + bytes(20), MAGIC)
        decoder = FrameDecoder(MAGIC)
        self.assertEqual(decoder.feed(b"\xffOU" + frame[:5]), [])
        self.assertEqual(decoder.feed(frame[5:]), [(0x84, 7, b"\x00\x00" + bytes(20))])

    def test_gateway_magic_is_rejected(self) -> None:
        """A gateway OGW1 frame must never be parsed as a UART frame."""
        self.assertEqual(FrameDecoder(MAGIC).feed(encode_frame(0x81, 1, b"\x00\x00ORC-GW\x03")), [])

    def test_corrupt_crc_is_counted(self) -> None:
        """A flipped payload bit is dropped and counted as corrupt."""
        frame = bytearray(encode_frame(0x92, 0, diag_bytes(), MAGIC))
        frame[20] ^= 1
        decoder = FrameDecoder(MAGIC)
        self.assertEqual(decoder.feed(bytes(frame)), [])
        self.assertGreater(decoder.corrupt, 0)

    def test_hello_and_eco_validation(self) -> None:
        """Accept only the 9-byte HELLO and the ECO v4 control layout."""
        self.assertEqual(HELLO, b"ORC-UART\x01")
        eco = bytes((1, 3, 0, 0, 4, 20)) + struct.pack("<HH", 2000, 1500) + bytes((8, 12, 40, 30)) \
            + struct.pack("<HHH", 50, 162, 7)
        OrcUartTransport._validate_eco(eco)
        precision = bytes((1, 3, 1, 0, 5, 10)) + eco[6:]
        with self.assertRaises(ValueError):
            OrcUartTransport._validate_eco(precision)


class DiagDecodeTest(unittest.TestCase):
    """DIAG v1 is 72 bytes and maps flags/wires to named fields."""

    def test_decode_fields(self) -> None:
        """Decode flags, IMU angles and per-wire codes."""
        diag = decode_orc_diag(diag_bytes())
        self.assertTrue(diag.streaming and diag.codec_ready and diag.semg_ready and diag.imu_valid)
        self.assertFalse(diag.precision or diag.semg_simulated)
        self.assertEqual((diag.pitch, diag.roll, diag.yaw), (5, -3, 10))
        self.assertEqual(diag.wire_min, (880, 890))
        self.assertAlmostEqual(diag.code_to_volts(2048), 1.8)

    def test_rejects_bad_size_version_and_range(self) -> None:
        """Reject truncated, future-version and out-of-range payloads."""
        for data in (diag_bytes()[:-1], diag_bytes(version=2), diag_bytes(l_max=5000)):
            with self.assertRaises(ValueError):
                decode_orc_diag(data)


class StatusRulesTest(unittest.TestCase):
    """Per-sensor/per-channel severities shown by the status panel."""

    def levels(self, **overrides) -> dict[str, str]:
        """Return severity by row name for a fresh DIAG."""
        rows = evaluate_diag(decode_orc_diag(diag_bytes(**overrides)), 0.1, True)
        self.assertEqual([row.name for row in rows], list(ROW_NAMES))
        return {row.name: row.level for row in rows}

    def test_healthy_stream(self) -> None:
        """All active sensors are OK and the unused channel is idle."""
        levels = self.levels()
        self.assertEqual([levels[name] for name in ROW_NAMES[:-1]], [OK] * 6)
        self.assertEqual(levels[ROW_NAMES[-1]], IDLE)

    def test_wire_faults(self) -> None:
        """Flag a rail-level, a grounded and a flat electrode wire."""
        self.assertEqual(self.levels(l_max=2048)[ROW_NAMES[3]], ERROR)
        self.assertEqual(self.levels(r_min=0, r_max=3, r_last=1)[ROW_NAMES[4]], WARN)
        self.assertEqual(self.levels(l_min=900, l_max=901)[ROW_NAMES[3]], WARN)

    def test_semg_idle_while_stopped(self) -> None:
        """Without Play the SAADC has no samples: idle, not an error."""
        levels = self.levels(flags=0b0110_1100, samples=0, l_last=0, l_min=0, l_max=0, r_last=0, r_min=0, r_max=0)
        self.assertEqual({levels[name] for name in ROW_NAMES[3:]}, {IDLE})

    def test_mic_imu_and_saturation(self) -> None:
        """Flag missing IMU, mic silence and saturated L-R difference."""
        self.assertEqual(self.levels(flags=0b0001_1101)[ROW_NAMES[2]], ERROR)
        self.assertEqual(self.levels(peak=0, rms=0)[ROW_NAMES[1]], WARN)
        self.assertEqual(self.levels(diff_sat=4)[ROW_NAMES[5]], WARN)

    def test_stale_and_disconnected(self) -> None:
        """Stale DIAG is a link error; disconnected rows are idle."""
        diag = decode_orc_diag(diag_bytes())
        self.assertEqual(evaluate_diag(diag, 2.0, True)[0].level, ERROR)
        self.assertEqual({row.level for row in evaluate_diag(diag, 0.1, False)}, {IDLE})

    def test_new_link_errors(self) -> None:
        """Growing RX error counters raise a link warning."""
        before = decode_orc_diag(diag_bytes())
        after = dataclasses.replace(before, rx_errors=3)
        self.assertEqual(evaluate_diag(after, 0.1, True, before)[0].level, WARN)


if __name__ == "__main__":
    unittest.main()
