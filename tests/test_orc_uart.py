"""Verify the ORC UART test-mode framing, DIAG decoding and status rules offline.

No serial port, Audio DK or GUI window is opened: frames are built in memory,
``evaluate_diag`` is a pure function and the status widget is never shown.
"""

import asyncio
import dataclasses
import struct
import unittest
import zlib

import lz4.block
from PySide6.QtWidgets import QApplication

from helpers.qt_app import qt_app
from tiresias_workstation.adapters.orc_protocol import (
    DIAG_V1, ORC_CONTROL_UUID, decode_orc_diag, decode_orc_packet, decode_orc_sensor_config,
    encode_orc_sensor_config, unpack_bits,
)
from tiresias_workstation.application.orc_capture import OrcCapture
from tiresias_workstation.domain.orc import OrcSensorConfig
from tiresias_workstation.adapters.orc_uart import (
    CMD_CONTROL_READ, CMD_CONTROL_WRITE, CMD_PING, HELLO, LINK_STATS_INTERVAL_S, MAGIC, UART_MAX_PAYLOAD, OrcUartTransport,
    _ResponseTimeout,
)
from tiresias_workstation.adapters.orc_usb import HEADER, FrameDecoder, encode_frame
from tiresias_workstation.presentation.orc_status_panel import (
    ERROR, IDLE, OK, ROW_NAMES, WARN, OrcStatusPanel, evaluate_diag,
)


def diag_bytes(**overrides) -> bytes:
    """Pack a healthy streaming DIAG v1; keyword names follow the firmware layout."""
    values = dict(version=1, flags=0b0111_1101, uptime=12_000, window=250, pga=20, gate=0, blocks=12, gaps=0,
                  peak=4000, rms=900, imu_ok=12, imu_bad=0, pitch=5, roll=-3, yaw=10, age=8, samples=375,
                  adc_errors=0, drops=0, l_last=900, l_min=880, l_max=930, r_last=905, r_min=890, r_max=925,
                  diff_last=-1600, diff_peak=8000, diff_sat=0, slab=0, tx=500, txd=0, rx=40, rxe=0)
    values.update(overrides)
    return DIAG_V1.pack(*values.values())


def diag_v2_bytes(overrun=0, line=0, crc=0, fmt=0, ring=0, rx_bytes=0, **overrides) -> bytes:
    """Pack a DIAG v2: the v1 layout with version 2 plus the six u32 host -> DK link counters."""
    overrides.setdefault("version", 2)
    return diag_bytes(**overrides) + struct.pack("<6I", overrun, line, crc, fmt, ring, rx_bytes)


class UartFramingTest(unittest.TestCase):
    """Frames must interoperate with firmware uart_link.c (OUT1 + IEEE CRC32)."""

    def test_roundtrip_with_noise_and_split_chunks(self) -> None:
        """Resynchronize after garbage and reassemble frames split across reads."""
        frame = encode_frame(0x84, 7, b"\x00\x00" + bytes(20), MAGIC)
        decoder = FrameDecoder(MAGIC)
        self.assertEqual(decoder.feed(b"\xffOU" + frame[:5]), [])
        self.assertEqual(decoder.feed(frame[5:]), [(0x84, 7, b"\x00\x00" + bytes(20))])

    def test_max_uart_payload_is_accepted(self) -> None:
        """A 320-byte telemetry frame (FRAME_MAX_PAYLOAD) decodes; the gateway limit stays 256."""
        payload = bytes(range(256)) + bytes(UART_MAX_PAYLOAD - 256)
        body = HEADER.pack(MAGIC, 0x90, 0, len(payload)) + payload
        frame = body + struct.pack("<I", zlib.crc32(body))
        self.assertEqual(FrameDecoder(MAGIC, UART_MAX_PAYLOAD).feed(frame), [(0x90, 0, payload)])
        gateway = FrameDecoder(MAGIC)
        self.assertEqual(gateway.feed(frame), [])
        self.assertGreater(gateway.corrupt, 0)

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

    def test_hello_and_v6_validation(self) -> None:
        """Accept only the protocol v2 HELLO and a wire v6 / 20 ms control layout."""
        self.assertEqual(HELLO, b"ORC-UART\x02")
        v6 = bytes((1, 3, 1, 0, 6, 20)) + struct.pack("<HH", 4000, 2000) + bytes((12, 14, 80, 40)) \
            + struct.pack("<HHH", 100, 200, 7)
        OrcUartTransport._validate_v6(v6)
        old = bytes((1, 3, 0, 0, 4, 20)) + v6[6:]
        with self.assertRaises(ValueError):
            OrcUartTransport._validate_v6(old)


def pack_bits(values, bits: int) -> bytes:
    """Mirror of firmware uart_link.c pack_bits() for already-quantized values."""
    acc = filled = 0
    out = bytearray()
    for value in values:
        acc |= (value & ((1 << bits) - 1)) << filled
        filled += bits
        while filled >= 8:
            out.append(acc & 0xff)
            acc >>= 8
            filled -= 8
    if filled:
        out.append(acc & 0xff)
    return bytes(out)


def v6_packet(mic, mic_bits, emg, emg_bits, *, seq=7, session=99, mic_lz4=False, imu_rate=50) -> bytes:
    """Build a wire v6 telemetry payload like firmware telemetry_encode()."""
    mic_raw, emg_raw = pack_bits(mic, mic_bits), pack_bits(emg, emg_bits)
    mic_wire = lz4.block.compress(mic_raw, store_size=False) if mic_lz4 else mic_raw
    flags = 0x01 | 0x02 | 0x04 | 0x80 | (0x10 if mic_lz4 else 0)
    header = struct.pack("<2sBBIIIHHHHbBhhH", b"TS", 6, flags, seq, 1000, seq * len(emg), len(mic_raw),
                         len(emg_raw), len(mic_wire), len(emg_raw), 5, 10, -3, 12, session)
    layout = bytes((1, 20, len(mic), mic_bits, len(emg), emg_bits, 1, imu_rate))
    return header + layout + mic_wire + emg_raw


class WireV6Test(unittest.TestCase):
    """UART v6 packets are self-describing: counts and bit widths come from the layout."""

    def test_bit_unpack_all_widths(self) -> None:
        """Signed LSB-first values round-trip for 8..16 bits, including extremes."""
        for bits in range(8, 17):
            values = [-(1 << (bits - 1)), (1 << (bits - 1)) - 1, 0, -1, 5, -7] * 7
            self.assertEqual(unpack_bits(pack_bits(values, bits), len(values), bits), tuple(values))

    def test_decode_4khz_with_lz4(self) -> None:
        """80 mic samples at 12 bits (LZ4) and 30 sEMG samples at 10 bits."""
        mic = [0] * 80
        emg = [(i * 11) % 500 - 250 for i in range(30)]
        packet = decode_orc_packet(v6_packet(mic, 12, emg, 10, mic_lz4=True))
        self.assertEqual(packet.mic, tuple(mic))
        self.assertEqual(packet.semg[0::2], tuple(emg))
        self.assertEqual(set(packet.semg[1::2]), {0})
        self.assertEqual((packet.mic_rate_hz, packet.semg_rate_hz, packet.mic_bits, packet.semg_bits),
                         (4000, 1500, 12, 10))
        self.assertEqual((packet.pitch, packet.roll, packet.yaw, packet.imu_age_ms), (5, -3, 12, 10))
        self.assertEqual(packet.raw_size, 32 + 8 + 120 + 38)

    def test_rejects_bad_layout_and_sizes(self) -> None:
        """Unknown layout values or a raw size that disagrees with the layout are refused."""
        good = bytearray(v6_packet([1] * 40, 8, [2] * 30, 12))
        bad_bits = bytearray(good)
        bad_bits[32 + 3] = 7
        bad_size = bytearray(good)
        bad_size[16] += 1
        for data in (bytes(bad_bits), bytes(bad_size), bytes(good[:-1])):
            with self.assertRaises(ValueError):
                decode_orc_packet(data)

    def test_config_roundtrip_and_ranges(self) -> None:
        """CONFIG v1 is 16 bytes and rejects out-of-range values before sending."""
        config = OrcSensorConfig(4000, 12, 20, -3, 2000, 14, 250, 100, 4, 500)
        data = encode_orc_sensor_config(config)
        self.assertEqual(len(data), 16)
        self.assertEqual(decode_orc_sensor_config(data), config)
        for bad in (dict(mic_rate_hz=3000), dict(semg_rate_hz=1525), dict(semg_gain=0), dict(gyro_range_dps=300)):
            with self.assertRaises(ValueError):
                encode_orc_sensor_config(dataclasses.replace(config, **bad))

    def test_link_budget(self) -> None:
        """Default layout fits the 115200 baud link; 4 kHz/16 bit plus 2.5 kHz/16 bit does not."""
        self.assertLess(OrcSensorConfig().link_load(), 0.85)
        self.assertGreater(OrcSensorConfig(4000, 16, 20, 0, 2500, 16).link_load(), 1.0)

    def test_capture_adapts_to_layout_and_records_pcm16(self) -> None:
        """A layout change resizes histories; a v6 take stores PCM16 and native-width blocks."""
        capture = OrcCapture()
        try:
            capture.reset_stream(version=6)
            first = decode_orc_packet(v6_packet([100] * 80, 12, [50] * 25, 12, seq=1))
            self.assertTrue(capture.ingest(first, payload_bytes=200))
            capture.begin_recording()
            self.assertTrue(capture.ingest(decode_orc_packet(v6_packet([100] * 80, 12, [50] * 25, 12, seq=2)),
                                           payload_bytes=200))
            snapshot = capture.snapshot()
            self.assertEqual(snapshot.recording_rate_hz, 4000)
            self.assertEqual(snapshot.recording_bytes, 80)
            self.assertGreater(snapshot.raw_bitrate_bps, 0)
            other = decode_orc_packet(v6_packet([1] * 40, 8, [2] * 30, 12, seq=1, session=100))
            capture.ingest(other, payload_bytes=100)
            self.assertFalse(capture.snapshot().recording)
        finally:
            capture.close()


class DiagDecodeTest(unittest.TestCase):
    """DIAG v1 is 72 bytes and maps flags/wires to named fields."""

    def test_decode_fields(self) -> None:
        """Decode flags, IMU angles and per-wire codes."""
        diag = decode_orc_diag(diag_bytes())
        self.assertTrue(diag.streaming and diag.codec_ready and diag.semg_ready and diag.imu_valid)
        self.assertFalse(diag.precision or diag.semg_simulated)
        self.assertEqual((diag.pitch, diag.roll, diag.yaw), (5, -3, 10))
        self.assertEqual(diag.wire_min, (880, 890))

    def test_rejects_bad_size_version_and_range(self) -> None:
        """Reject truncated, future-version and out-of-range payloads."""
        for data in (diag_bytes()[:-1], diag_bytes(version=2), diag_bytes(version=3), diag_bytes(l_max=5000),
                     diag_v2_bytes()[:-1], diag_v2_bytes(version=1), b""):
            with self.assertRaises(ValueError):
                decode_orc_diag(data)

    def test_v1_has_no_link_split(self) -> None:
        """A v1 DIAG from older firmware leaves the v2 link counters unknown."""
        diag = decode_orc_diag(diag_bytes(rxe=5))
        self.assertEqual(diag.rx_errors, 5)
        self.assertIsNone(diag.rx_overrun)
        self.assertIsNone(diag.rx_bytes)

    def test_v2_decodes_link_split(self) -> None:
        """v2 keeps every v1 field and appends the host -> DK error split and byte count."""
        diag = decode_orc_diag(diag_v2_bytes(overrun=3, line=1, crc=7, fmt=2, ring=0, rx_bytes=123_456, rxe=13))
        self.assertTrue(diag.streaming)
        self.assertEqual(diag.wire_min, (880, 890))
        self.assertEqual(diag.rx_errors, 13)
        self.assertEqual((diag.rx_overrun, diag.rx_line_other, diag.rx_crc_errors, diag.rx_format_errors,
                          diag.rx_ring_overflow, diag.rx_bytes), (3, 1, 7, 2, 0, 123_456))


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
        self.assertEqual([levels[name] for name in ROW_NAMES[:-1]], [OK] * 4)
        self.assertEqual(levels[ROW_NAMES[-1]], IDLE)

    def test_semg_idle_while_stopped(self) -> None:
        """Without Play the sEMG has no samples: idle, not an error."""
        levels = self.levels(flags=0b0110_1100, samples=0, l_last=0, l_min=0, l_max=0, r_last=0, r_min=0, r_max=0)
        self.assertEqual({levels[name] for name in ROW_NAMES[3:]}, {IDLE})

    def test_mic_imu_and_saturation(self) -> None:
        """Flag missing IMU, mic silence and saturated L-R difference."""
        self.assertEqual(self.levels(flags=0b0001_1101)[ROW_NAMES[2]], ERROR)
        self.assertEqual(self.levels(peak=0, rms=0)[ROW_NAMES[1]], WARN)
        self.assertEqual(self.levels(diff_sat=4)[ROW_NAMES[3]], WARN)

    def test_no_samples_message_tells_stalled_capture_from_stopped_timer(self) -> None:
        """With the stream active, the running flag decides which fault is reported."""
        empty = dict(samples=0, l_last=0, l_min=0, l_max=0, r_last=0, r_min=0, r_max=0)
        for flags, text in ((0b0111_1101, "captura parou"), (0b0110_1101, "não iniciou")):
            rows = evaluate_diag(decode_orc_diag(diag_bytes(flags=flags, **empty)), 0.1, True)
            self.assertEqual(rows[3].level, ERROR)
            self.assertIn(text, rows[3].detail)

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


def control_state(streaming: bool) -> bytes:
    """Return a CONTROL_READ value (20 bytes after the status) with the streaming flag."""
    return bytes((1, 3, 0, 1 if streaming else 0, 6, 20)) + bytes(14)


class UartStartRecoveryTest(unittest.IsolatedAsyncioTestCase):
    """A lost START answer must not leave the DK streaming while the PC ignores it."""

    def transport(self, script):
        """Return a ready transport whose requests are answered by ``script``.

        ``script`` maps each call, in order, to a result: ``"timeout"`` raises the
        transport's response timeout, bytes are returned as the response value.
        """
        transport = OrcUartTransport()
        transport._ready = True
        transport._address = "COM7"
        calls = []
        answers = iter(script)

        async def fake_exchange(kind, payload=b"", *, timeout=3):
            calls.append((kind, payload))
            answer = next(answers)
            if answer == "timeout":
                raise _ResponseTimeout("lost")
            return answer

        transport._exchange = fake_exchange
        return transport, calls

    async def test_started_dk_is_accepted_when_only_the_answer_was_lost(self) -> None:
        """If the DK reports it is streaming, START succeeds without sending it again."""
        transport, calls = self.transport(["timeout", control_state(True)])
        with self.assertLogs("tiresias_workstation.adapters.orc_uart", "WARNING") as logs:
            await transport.write_characteristic(ORC_CONTROL_UUID, b"\x01", response=True)
        self.assertEqual(calls, [(CMD_CONTROL_WRITE, b"\x01"), (CMD_CONTROL_READ, b"")])
        self.assertTrue(any("already streaming" in line for line in logs.output))

    async def test_start_is_resent_when_the_dk_is_still_stopped(self) -> None:
        """A START that never arrived is sent again; it is idempotent in the firmware."""
        transport, calls = self.transport(["timeout", control_state(False), b""])
        await transport.write_characteristic(ORC_CONTROL_UUID, b"\x01", response=True)
        self.assertEqual([kind for kind, _ in calls], [CMD_CONTROL_WRITE, CMD_CONTROL_READ, CMD_CONTROL_WRITE])

    async def test_state_query_lost_too_still_retries(self) -> None:
        """When the state query is also lost, the next attempt resends START."""
        transport, calls = self.transport(["timeout", "timeout", b""])
        await transport.write_characteristic(ORC_CONTROL_UUID, b"\x01", response=True)
        self.assertEqual([kind for kind, _ in calls], [CMD_CONTROL_WRITE, CMD_CONTROL_READ, CMD_CONTROL_WRITE])

    async def test_gives_up_after_three_attempts(self) -> None:
        """A DK that never answers still fails, after a bounded number of tries."""
        transport, calls = self.transport(["timeout", control_state(False)] * 3)
        with self.assertRaises(_ResponseTimeout):
            await transport.write_characteristic(ORC_CONTROL_UUID, b"\x01", response=True)
        self.assertEqual(sum(kind == CMD_CONTROL_WRITE for kind, _ in calls), 3)

    async def test_stop_is_not_retried(self) -> None:
        """STOP on an idle DK starts a new session, so its timeout is reported as before."""
        transport, calls = self.transport(["timeout"])
        with self.assertRaises(_ResponseTimeout):
            await transport.write_characteristic(ORC_CONTROL_UUID, b"\x02", response=True)
        self.assertEqual(calls, [(CMD_CONTROL_WRITE, b"\x02")])


class UartLinkStatsTest(unittest.TestCase):
    """Link quality is written to the diagnostics log at a fixed interval."""

    def test_stats_line_has_pc_and_dk_counters(self) -> None:
        """The line combines PC-side frame/response counters with the DK's DIAG counters."""
        transport = OrcUartTransport()
        transport._address = "COM7"
        transport._frames_ok = 1200
        transport._decoder.corrupt = 4
        transport.missed_responses = 2
        transport.last_diag = diag_bytes(tx=900, txd=3, rx=55, rxe=1)
        line = transport.link_stats_line()
        for text in ("COM7", "frames_ok=1200", "corrupt=4", "responses_missed=2",
                     "dk_tx_frames=900", "dk_tx_dropped=3", "dk_rx_frames=55", "dk_rx_errors=1"):
            self.assertIn(text, line)
        self.assertNotIn("dk_rx_overrun", line)

    def test_stats_line_has_v2_link_split_and_pc_bytes(self) -> None:
        """With DIAG v2 the line adds the DK's error split and bytes on both ends."""
        transport = OrcUartTransport()
        transport._address = "COM7"
        transport.tx_bytes = 1300
        transport.last_diag = diag_v2_bytes(overrun=4, line=1, crc=6, fmt=2, ring=0, rx_bytes=1250, rxe=13)
        line = transport.link_stats_line()
        for text in ("pc_tx_bytes=1300", "dk_rx_bytes=1250", "dk_rx_overrun=4", "dk_rx_line=1",
                     "dk_rx_crc=6", "dk_rx_format=2", "dk_rx_ring=0", "dk_rx_errors=13"):
            self.assertIn(text, line)

    def test_stats_line_has_semg_capture_state(self) -> None:
        """The log records whether the DK's sEMG capture is running and producing samples."""
        transport = OrcUartTransport()
        transport._address = "COM7"
        transport.last_diag = diag_bytes(samples=0, adc_errors=2, drops=1)
        line = transport.link_stats_line()
        for text in ("dk_streaming=1", "semg_ready=1", "semg_running=1", "semg_samples=0",
                     "semg_adc_errors=2", "semg_drops=1"):
            self.assertIn(text, line)

    def test_stats_line_has_semg_wire_range_and_saturation(self) -> None:
        """The log shows whether a wire hits an ADC rail or only the amplified L - R clips."""
        transport = OrcUartTransport()
        transport._address = "COM7"
        transport.last_diag = diag_bytes()
        diag = decode_orc_diag(transport.last_diag)
        line = transport.link_stats_line()
        for text in (f"semg_wire_l={diag.wire_min[0]}..{diag.wire_max[0]}",
                     f"semg_wire_r={diag.wire_min[1]}..{diag.wire_max[1]}",
                     f"semg_diff_peak={diag.diff_peak}", f"semg_diff_saturated={diag.diff_saturated}"):
            self.assertIn(text, line)

    def test_exchange_counts_written_request_bytes(self) -> None:
        """Every request frame handed to the serial worker adds its full size to tx_bytes."""
        transport = OrcUartTransport()
        written = []

        class Worker:
            class command:
                emit = staticmethod(lambda message: written.append(message["data"]))

        async def run() -> None:
            transport._loop = asyncio.get_running_loop()
            transport._worker = Worker()
            with self.assertRaises(_ResponseTimeout):
                await transport._exchange(CMD_PING, timeout=0.01)

        asyncio.run(run())
        self.assertEqual(transport.tx_bytes, len(written[0]))
        self.assertEqual(transport.tx_bytes, 13)

    def test_logged_once_per_interval(self) -> None:
        """Calls inside the interval are silent; the next one after it logs again."""
        transport = OrcUartTransport()
        logger = "tiresias_workstation.adapters.orc_uart"
        with self.assertLogs(logger, "INFO") as logs:
            transport._maybe_log_stats(100.0)
            transport._maybe_log_stats(105.0)
            transport._maybe_log_stats(100.0 + LINK_STATS_INTERVAL_S)
        self.assertEqual(len(logs.output), 2)


class StatusPanelLayoutTest(unittest.TestCase):
    """The widget lists only active rows, split into two columns."""

    @classmethod
    def setUpClass(cls) -> None:
        """Share one Qt application, as required before building widgets."""
        cls.app = qt_app()

    def cells(self, panel: OrcStatusPanel) -> dict[str, tuple[int, int]]:
        """Map each visible row name to its (grid row, grid column)."""
        positions = {}
        for index in range(panel.grid.count()):
            widget = panel.grid.itemAt(index).widget()
            if not widget.isHidden():
                row, column, _, _ = panel.grid.getItemPosition(index)
                positions[widget.accessibleName()] = (row, column)
        return positions

    def test_disconnected_shows_only_link(self) -> None:
        """Without a session every sensor is inactive, but the link row stays."""
        panel = OrcStatusPanel()
        panel.show_diag(None, 0.0, False)
        self.assertEqual(self.cells(panel), {ROW_NAMES[0]: (0, 0)})

    def test_active_rows_fill_two_columns(self) -> None:
        """Four active rows fill two per column and the disabled channel is hidden."""
        panel = OrcStatusPanel()
        panel.show_diag(decode_orc_diag(diag_bytes()), 0.1, True)
        self.assertEqual(self.cells(panel), {name: (i % 2, i // 2) for i, name in enumerate(ROW_NAMES[:-1])})

    def test_rows_reflow_and_faults_stay_visible(self) -> None:
        """Stopping the stream drops idle sEMG rows; an IMU error stays on screen."""
        panel = OrcStatusPanel()
        panel.show_diag(decode_orc_diag(diag_bytes()), 0.1, True)
        stopped = diag_bytes(flags=0b0000_1100, samples=0, l_last=0, l_min=0, l_max=0,
                             r_last=0, r_min=0, r_max=0)
        panel.show_diag(decode_orc_diag(stopped), 0.1, True)
        self.assertEqual(self.cells(panel),
                         {ROW_NAMES[0]: (0, 0), ROW_NAMES[1]: (1, 0), ROW_NAMES[2]: (0, 1)})


if __name__ == "__main__":
    unittest.main()
