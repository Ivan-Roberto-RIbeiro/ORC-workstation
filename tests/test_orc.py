"""Verify ORC decoding, capture and Qt integration without Bluetooth/audio I/O."""

import math
import os
from pathlib import Path
import random
import struct
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import wave

import lz4.block
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QMessageBox

from helpers.qt_app import qt_app
from tiresias_workstation.adapters.orc_protocol import (
    HEADER, HEADER_YAW, IMU_YAW, ORC_CONTROL_UUID, ORC_SERVICE_UUID, ORC_TELEMETRY_UUID, decode_orc_packet,
)
from tiresias_workstation.application.orc_capture import OrcCapture
from tiresias_workstation.application.orc_controller import OrcController
from tiresias_workstation.application.default_prescriptions import create_default_prescription_services
from tiresias_workstation.domain.devices import DiscoveredDevice
from tiresias_workstation.presentation.main_window import MainWindow
from tiresias_workstation.presentation.orc_audio import playback_bytes
from tiresias_workstation.presentation.orc_screen import OrcScreen
from tiresias_workstation.presentation.orc_waveform import OrcWaveform
from tiresias_workstation.presentation.theme import apply_light_theme
from test_device_discovery_screen import FakeController


def pack12(values):
    """Pack signed channel pairs according to the documented v4 byte order."""
    output = bytearray()
    for a, b in zip(values[::2], values[1::2]):
        a, b = a & 4095, b & 4095
        output.extend((a & 255, (a >> 8) | ((b & 15) << 4), b >> 4))
    return bytes(output)


def frame(sequence=0, *, session=1, emg=False, imu=False, mic=None,
          semg=None, raw_only=False, pitch=-15, roll=25, yaw=None,
          yaw_packet=False, imu_age=0, version=4):
    """Encode ECO v4 or Precision v5, choosing raw fallback for incompressible blocks."""
    precision = version == 5
    raw = bytes(range(40)) if mic is None else mic
    if emg:
        if precision:
            emg_vals = tuple(range(-25, 25)) if semg is None else semg
            emg_raw = struct.pack('<50h', *emg_vals)
        else:
            emg_raw = pack12(tuple(range(-30, 30)) if semg is None else semg)
    else:
        emg_raw = b''
    compressed = lz4.block.compress(raw, store_size=False)
    emg_compressed = lz4.block.compress(emg_raw, store_size=False) if emg else b''
    use_yaw = yaw is not None or yaw_packet
    flags = (1 | (2 if emg else 0) | (12 if imu else 0)
             | (0x40 if precision else 0) | (IMU_YAW if use_yaw else 0))
    if not raw_only and len(compressed) < len(raw):
        flags |= 16
    else:
        compressed = raw
    if emg and not raw_only and len(emg_compressed) < len(emg_raw):
        flags |= 32
    else:
        emg_compressed = emg_raw
    step_ms = 10 if precision else 20
    emg_step = 25 if precision else 30
    if use_yaw:
        header = HEADER_YAW.pack(
            b'TS', version, flags,
            sequence, (sequence * step_ms) & 0xffffffff, (sequence * emg_step) & 0xffffffff,
            len(raw), len(emg_raw), len(compressed), len(emg_compressed),
            pitch if imu else 0, imu_age if imu else 255,
            roll if imu else 0, (0 if yaw is None else yaw) if imu else 0, session)
    else:
        header = HEADER.pack(
            b'TS', version, flags,
            sequence, (sequence * step_ms) & 0xffffffff, (sequence * emg_step) & 0xffffffff,
            len(raw), len(emg_raw), len(compressed), len(emg_compressed),
            pitch, roll, imu_age if imu else 65535, session)
    return header + compressed + emg_compressed


class ProtocolCaptureTests(unittest.TestCase):
    """Cover wire validation, missing data, bounded buffers and WAV recovery."""

    def setUp(self):
        """Own a temporary recording for each test."""
        self.capture = OrcCapture()
        self.addCleanup(self.capture.close)

    def test_incompressible_and_signed_extremes_round_trip(self):
        """Do not assume LZ4 always reduces the 40-byte microphone block."""
        rng = random.Random(81)
        for _ in range(100):
            raw = bytes([128, 255, 0, 127] + [rng.randrange(256) for _ in range(36)])
            packet = decode_orc_packet(frame(emg=True, imu=True, mic=raw))
            self.assertEqual(packet.mic, struct.unpack('<40b', raw))
            self.assertEqual(packet.semg, tuple(range(-30, 30)))
            self.assertEqual((packet.pitch, packet.roll), (-15, 25))

    def test_absent_sensors_have_no_fabricated_values(self):
        """Missing acquisition flags map to None rather than valid zeros."""
        packet = decode_orc_packet(frame())
        self.assertIsNone(packet.semg)
        self.assertIsNone(packet.pitch)
        self.assertIsNone(packet.roll)

    def test_malformed_packets_are_rejected(self):
        """Reject incompatible metadata, truncated payloads and corrupt LZ4."""
        data = frame(emg=True, imu=True)
        fields = list(HEADER.unpack_from(data))
        compressed = frame(emg=True, mic=bytes(40), semg=(0,) * 60)
        bad = [b'', data[:-1], data + b'\0', compressed[:32] + bytes(len(compressed) - 32)]
        for index, value in ((0, b'XX'), (1, 3), (2, 64), (2, 9), (6, 80),
                             (7, 99), (8, 0), (10, 91), (11, 181), (12, 101)):
            changed = fields.copy()
            changed[index] = value
            bad.append(HEADER.pack(*changed) + data[32:])
        for value in bad:
            with self.subTest(packet=value[:32]), self.assertRaises(ValueError):
                decode_orc_packet(value)

    def test_sequence_loss_duplicates_and_wrap(self):
        """Represent losses but ignore duplicate/older sequence numbers."""
        for sequence in (0xfffffffe, 0xffffffff, 0, 2):
            self.assertTrue(self.capture.ingest(decode_orc_packet(frame(sequence))))
        self.assertFalse(self.capture.ingest(decode_orc_packet(frame(2))))
        self.assertFalse(self.capture.ingest(decode_orc_packet(frame(1))))
        snapshot = self.capture.snapshot()
        self.assertEqual((snapshot.received, snapshot.lost), (4, 1))
        self.assertEqual(sum(math.isnan(x) for x in snapshot.mic), 40)

    def test_session_restart_does_not_create_huge_loss(self):
        """Firmware START can reset sequence numbers with a new session ID."""
        self.capture.ingest(decode_orc_packet(frame(600)))
        self.capture.ingest(decode_orc_packet(frame(0, session=2)))
        self.assertEqual(self.capture.snapshot().lost, 0)
        self.assertEqual(len(self.capture.snapshot().mic), 40)

    def test_graphs_and_playback_are_bounded(self):
        """Simulate a suspended UI without accumulating unbounded data."""
        self.capture.set_listening(True)
        for sequence in range(700):
            self.capture.ingest(decode_orc_packet(frame(sequence, emg=True)))
        snapshot = self.capture.snapshot()
        self.assertEqual(len(snapshot.mic), 10000)
        self.assertEqual(len(snapshot.semg[0]), 7500)
        self.assertEqual(len(self.capture.take_playback()), 400)
        self.assertFalse(self.capture.take_playback())

    def test_wav_preserves_unsigned_pcm_and_silence_for_loss(self):
        """WAV PCM8 uses an unsigned midpoint whereas the wire is signed."""
        self.capture.begin_recording()
        self.capture.ingest(decode_orc_packet(frame(mic=bytes([128, 255, 0, 127]) * 10)))
        self.capture.ingest(decode_orc_packet(frame(2)))
        self.capture.stop_recording()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'capture.wav'
            self.capture.save_wav(path)
            with wave.open(str(path), 'rb') as source:
                self.assertEqual((source.getnchannels(), source.getsampwidth(), source.getframerate()), (1, 1, 2000))
                raw = source.readframes(1000)
                self.assertEqual(raw[:40], bytes([0, 127, 128, 255]) * 10)
                self.assertEqual(raw[40:80], b'\x80' * 40)
                self.assertEqual(len(raw), 120)
        self.assertFalse(self.capture.snapshot().unsaved)

    def test_failed_save_keeps_take_and_blocks_replacement(self):
        """A permission error must not erase a recording or mark it saved."""
        self.capture.begin_recording()
        self.capture.ingest(decode_orc_packet(frame()))
        self.capture.stop_recording()
        with patch('tiresias_workstation.application.orc_capture.wave.open', side_effect=PermissionError('denied')):
            with self.assertRaises(PermissionError):
                self.capture.save_wav(Path('unwritable.wav'))
        self.assertTrue(self.capture.snapshot().unsaved)
        with self.assertRaises(ValueError):
            self.capture.begin_recording()
        self.capture.discard_recording()
        self.capture.begin_recording()
        self.assertEqual(self.capture.snapshot().recording_bytes, 0)

    def test_large_gaps_are_capped_and_reported(self):
        """A bad sequence jump cannot allocate gigabytes of silence."""
        self.capture.begin_recording()
        self.capture.ingest(decode_orc_packet(frame()))
        self.capture.ingest(decode_orc_packet(frame(1000000)))
        snapshot = self.capture.snapshot()
        self.assertEqual(snapshot.truncated_gaps, 1)
        self.assertEqual(snapshot.recording_bytes, 10080)
        self.assertEqual(len(snapshot.mic), 10000)

    def test_playback_mapping_and_duration(self):
        """Keep signal polarity, stereo channels and 2 kHz timing intact."""
        for sample, level in ((-128, -32768), (0, 0), (127, 32512)):
            raw = playback_bytes((sample,) * 80, 48000, 2)
            samples = struct.unpack('<3840h', raw)
            # The last millisecond is past the interpolation delay.
            self.assertEqual(samples[-96:], (level,) * 96)
        self.assertEqual(len(playback_bytes((0,) * 40, 44100, 1)), 882 * 2)

    def test_imu_history_preserves_gaps_absence_and_session_boundaries(self):
        """Connect valid IMU points with straight lines while keeping unanchored gaps NaN."""
        self.capture.ingest(decode_orc_packet(frame(imu=True, pitch=0, roll=-180)))
        self.capture.ingest(decode_orc_packet(frame(2, imu=True, pitch=90, roll=180, yaw=-180)))
        history = self.capture.snapshot().imu
        self.assertEqual((history[0][0], history[1][0]), (0, -180))
        self.assertTrue(math.isnan(history[2][0]))
        # -180 and +180 are one direction, so the filled roll point stays there.
        self.assertEqual((history[0][1], abs(history[1][1])), (45.0, 180.0))
        self.assertTrue(math.isnan(history[2][1]))
        self.assertEqual((history[0][2], history[1][2], history[2][2]), (90, 180, -180))
        self.capture.ingest(decode_orc_packet(frame(3, yaw_packet=True)))
        self.assertTrue(math.isnan(self.capture.snapshot().imu[1][-1]))
        self.assertTrue(math.isnan(self.capture.snapshot().imu[2][-1]))
        self.capture.ingest(decode_orc_packet(frame(0, session=2, imu=True, yaw=40)))
        self.assertEqual(self.capture.snapshot().imu, ((-15,), (25,), (40,)))
        for index in range(1, 400):
            self.capture.ingest(decode_orc_packet(frame(index, session=2, imu=True, yaw=40)))
        self.assertEqual([len(ch) for ch in self.capture.snapshot().imu], [250, 250, 250])
        self.capture.reset_stream()
        self.assertEqual(self.capture.snapshot().imu, ((), (), ()))

    def test_mat_recording_saves_synchronized_straight_line_imu(self):
        """Export a synchronized .mat with straight-line interpolated IMU and sEMG."""
        import scipy.io

        self.capture.begin_recording()
        self.capture.ingest(decode_orc_packet(frame(0, emg=True, imu=True, pitch=0, roll=-100, yaw=20)))
        self.capture.ingest(decode_orc_packet(frame(2, emg=True, imu=True, pitch=80, roll=100, yaw=100)))
        self.capture.stop_recording()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'capture.mat'
            self.capture.save_recording(path)
            mat = scipy.io.loadmat(str(path))
            self.assertEqual(mat['data_aligned'].shape, (120, 7))
            self.assertAlmostEqual(float(mat['pitch_deg'][0, 0]), 0.0)
            self.assertAlmostEqual(float(mat['pitch_deg'][40, 0]), 40.0)
            self.assertAlmostEqual(float(mat['pitch_deg'][80, 0]), 80.0)
            self.assertAlmostEqual(float(mat['pitch_deg'][119, 0]), 80.0)
            self.assertAlmostEqual(float(mat['yaw_deg'][40, 0]), 60.0)
        self.assertFalse(self.capture.snapshot().unsaved)

    def test_three_axis_yaw_packet_extremes_and_validation(self):
        """Decode compact 3-axis IMU header (0x80) within unchanged payload budgets."""
        for version, limit in ((4, 162), (5, 172)):
            wire = frame(emg=True, imu=True, raw_only=True,
                         pitch=-90, roll=-180, yaw=180, imu_age=100, version=version)
            self.assertEqual(len(wire), limit)
            packet = decode_orc_packet(wire)
            self.assertEqual((packet.pitch, packet.roll, packet.yaw, packet.imu_age_ms),
                             (-90, -180, 180, 100))
        absent = decode_orc_packet(frame(yaw_packet=True))
        self.assertEqual((absent.pitch, absent.roll, absent.yaw, absent.imu_age_ms),
                         (None, None, None, 65535))
        valid = frame(emg=True, imu=True, yaw=0)
        fields = list(HEADER_YAW.unpack_from(valid))
        for index, value in ((10, -91), (10, 91), (11, 101), (12, -181), (13, 181), (13, -181)):
            changed = fields.copy()
            changed[index] = value
            with self.subTest(index=index, value=value), self.assertRaises(ValueError):
                decode_orc_packet(HEADER_YAW.pack(*changed) + valid[32:])
        missing = frame(yaw_packet=True)
        missing_fields = list(HEADER_YAW.unpack_from(missing))
        for index, value in ((10, 1), (11, 100), (12, 1), (13, 1)):
            changed = missing_fields.copy()
            changed[index] = value
            with self.subTest(missing_index=index, value=value), self.assertRaises(ValueError):
                decode_orc_packet(HEADER_YAW.pack(*changed) + missing[32:])

    def test_pcm12_byte_order_extremes_and_raw_fallback(self):
        """Use a hand-derived wire vector; every signed extreme is preserved."""
        values = (-2048, 2047, -1, 0, 1, -2) * 10
        wire = frame(emg=True, imu=True, semg=values, raw_only=True)
        self.assertEqual(wire[72:81], bytes.fromhex('00 f8 7f ff 0f 00 01 e0 ff'))
        self.assertEqual(len(wire), 162)
        self.assertEqual(decode_orc_packet(wire).semg, values)

    def test_independent_lz4_flags_and_random_payload_budget(self):
        """Mixed raw/compressed blocks fit the link without assumed compression."""
        rng = random.Random(123)
        for mic_zero in (False, True):
            for emg_zero in (False, True):
                mic = bytes(40) if mic_zero else bytes(rng.randrange(256) for _ in range(40))
                emg = (0,) * 60 if emg_zero else tuple(rng.randrange(-2048, 2048) for _ in range(60))
                data = frame(emg=True, imu=True, mic=mic, semg=emg)
                self.assertEqual(bool(data[3] & 16), mic_zero)
                self.assertEqual(bool(data[3] & 32), emg_zero)
                packet = decode_orc_packet(data)
                self.assertEqual(packet.semg, emg)
                self.assertEqual(packet.mic, struct.unpack('<40b', mic))
        for seq in range(1000):
            data = frame(seq, emg=True, imu=True,
                         mic=bytes(rng.randrange(256) for _ in range(40)),
                         semg=tuple(rng.randrange(-2048, 2048) for _ in range(60)))
            self.assertLessEqual(len(data), 162)
            self.assertEqual(len(decode_orc_packet(data).semg), 60)

    def test_legacy_and_inconsistent_encoding_flags_rejected(self):
        """Never accept v3 at 2 kHz or infer raw/LZ4 encoding from payload bytes."""
        data = frame(emg=True, raw_only=True)
        legacy = bytearray(data)
        legacy[2] = 3
        with self.assertRaisesRegex(ValueError, r'firmware v4 .* required'):
            decode_orc_packet(bytes(legacy))
        for bit in (16, 32, 64):
            changed = bytearray(data)
            changed[3] |= bit
            with self.assertRaises(ValueError):
                decode_orc_packet(bytes(changed))
        absent = bytearray(frame())
        absent[3] |= 32
        with self.assertRaises(ValueError):
            decode_orc_packet(bytes(absent))

    def test_imu_signed_limits_age_and_semg_sample_gap(self):
        """Validate real tilt metadata and retain missing sEMG time at 1.5 kHz."""
        packet = decode_orc_packet(frame(emg=True, imu=True, pitch=-90, roll=180, imu_age=100))
        self.assertEqual((packet.pitch, packet.roll, packet.imu_age_ms), (-90, 180, 100))
        self.capture.ingest(packet)
        self.capture.ingest(decode_orc_packet(frame(2, emg=True)))
        snapshot = self.capture.snapshot()
        self.assertEqual(sum(math.isnan(v) for v in snapshot.semg[0]), 30)
        self.assertIsNone(snapshot.packet.pitch)


class FakeOrcTransport:
    """Expose a deterministic peripheral on the real controller's owner loop."""

    def __init__(self):
        """Keep call history and independently injectable failure modes."""
        self.calls = []
        self.fail_start = self.fail_subscribe = self.lose_on_start = False
        self.notify = self.lost = None

    async def scan(self, on_device, *, timeout):
        """Return ORC and DSP advertisers without opening a Bluetooth adapter."""
        self.calls.append('scan')
        return [DiscoveredDevice('orc', 'Tiresias_DK', -40, (ORC_SERVICE_UUID,)),
                DiscoveredDevice('dsp', 'Tiresias DK', -50)]

    async def connect(self, address, on_disconnected, *, timeout):
        """Register the connection-loss callback."""
        self.calls.append(('connect', address))
        self.lost = on_disconnected

    async def disconnect(self):
        """Record cleanup without emulating an unsolicited loss."""
        self.calls.append('disconnect')

    async def start_notifications(self, uuid, callback):
        """Retain the callback or fail after connection for rollback testing."""
        self.calls.append(('subscribe', uuid))
        if self.fail_subscribe:
            raise RuntimeError('Subscription failed')
        self.notify = callback

    async def stop_notifications(self, uuid):
        """Record unsubscribe ordering."""
        self.calls.append(('unsubscribe', uuid))

    async def write_characteristic(self, uuid, value, *, response):
        """Emulate START rejection or link loss before its ATT response."""
        self.calls.append(('write', uuid, value, response))
        if value == b'\x01':
            if self.fail_start:
                raise RuntimeError('MTU too small')
            if self.lose_on_start:
                self.lost('orc')


class OrcQtTests(unittest.TestCase):
    """Exercise asynchronous ownership and shell navigation with fake transport."""

    @classmethod
    def setUpClass(cls):
        """Share the offscreen Qt application used by the existing suite."""
        cls.app = qt_app()

    def setUp(self):
        """Create an idle worker and isolate recording settings from the user."""
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.transport = FakeOrcTransport()
        self.controller = OrcController(transport_factory=lambda: self.transport)
        self.addCleanup(self.controller.shutdown)
        self.errors = []
        self.controller.error.connect(self.errors.append)

    def settle(self):
        """Wait for the current fake operation and queued Qt lifecycle signals."""
        deadline = time.monotonic() + 3
        while self.controller.status.busy and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.002)
        self.app.processEvents()
        self.assertFalse(self.controller.status.busy)

    def use_fake_board(self):
        """Rebuild the controller with a probe that only logs into the transport calls."""
        calls = self.transport.calls

        class FakeBoard:
            find_error = None

            def find_audio_dk(self):
                calls.append('find')
                if self.find_error:
                    raise self.find_error
                return '1050'

            def reset(self, serial):
                calls.append(('reset', serial))

        board = FakeBoard()
        self.controller.shutdown()
        self.controller = OrcController(transport_factory=lambda: self.transport, board_reset=board)
        self.addCleanup(self.controller.shutdown)
        self.controller.error.connect(self.errors.append)
        return board

    def connect_stream(self):
        """Establish a fake connection with notification-before-START ordering."""
        self.assertTrue(self.controller.connect('orc'))
        self.settle()
        self.assertTrue(self.controller.start())
        self.settle()

    def screen(self, **kwargs):
        """Inject the fake-backed controller and a temporary INI settings file."""
        settings = QSettings(str(Path(self.directory.name) / 'settings.ini'), QSettings.Format.IniFormat)
        with patch('tiresias_workstation.presentation.orc_screen.QSettings', return_value=settings):
            page = OrcScreen(self.controller, **kwargs)
        self.addCleanup(page.shutdown)
        self.addCleanup(page.close)
        return page

    def test_no_backend_io_until_explicit_action_and_scan_filter(self):
        """Opening the screen neither scans nor opens sound output."""
        self.screen()
        self.assertEqual(self.transport.calls, [])
        found = []
        self.controller.devices_found.connect(found.append)
        self.controller.scan()
        self.settle()
        self.assertEqual([d.address for d in found[0]], ['orc'])

    def test_idle_state_is_queued_before_busy_clears(self):
        """Whoever sees busy == False already has the final state in the Qt queue.

        A slow publish on the worker thread used to let the GUI process events
        between the flag change and the queued snapshot, so screens (and the
        shell's Connected flag) lagged one step behind.
        """
        seen = []
        self.controller.state_changed.connect(seen.append)
        original = self.controller._publish

        def slow_publish():
            if threading.current_thread() is not threading.main_thread():
                time.sleep(0.05)
            original()

        self.controller._publish = slow_publish
        self.assertTrue(self.controller.connect('orc'))
        self.settle()
        self.assertTrue(seen)
        self.assertFalse(seen[-1].busy)
        self.assertTrue(seen[-1].connected)

    def test_connect_start_stop_and_cleanup_order(self):
        """Use the ORC UUIDs and confirmed control writes on a worker."""
        self.connect_stream()
        self.transport.notify(frame())
        self.assertEqual(self.controller.capture.snapshot().received, 1)
        self.controller.disconnect()
        self.settle()
        self.assertFalse(self.controller.status.connected)
        self.assertEqual(self.transport.calls, [
            ('connect', 'orc'), ('subscribe', ORC_TELEMETRY_UUID),
            ('write', ORC_CONTROL_UUID, b'\x01', True),
            ('write', ORC_CONTROL_UUID, b'\x02', True),
            ('unsubscribe', ORC_TELEMETRY_UUID), 'disconnect'])

    def test_start_button_distinguishes_ack_data_pause_and_restart(self):
        """Exercise actual Qt clicks; ATT acknowledgement is not reception."""
        page = self.screen()
        page.show_page('graphs')  # Plots only repaint while visible.
        page.show()
        self.controller.connect('orc')
        self.settle()
        page.start_button.click()
        self.settle()
        self.assertIn(('write', ORC_CONTROL_UUID, b'\x01', True), self.transport.calls)
        self.assertIn('waiting for valid packets', page.connection_label.text())
        self.assertNotIn('receiving packets', page.connection_label.text())
        self.transport.notify(frame())
        page._refresh()
        self.assertIn('receiving packets', page.connection_label.text())
        self.assertIn('sEMG absent from received packet', page.sensor_label.text())
        self.transport.notify(frame(1, emg=True, imu=True))
        page._refresh()
        self.assertIn('CH1 [-30, 28]', page.sensor_label.text())
        self.assertIn('CH2 [-29, 29]', page.sensor_label.text())
        self.assertTrue(page.plots[1]._available)
        page.stop_button.click()
        self.settle()
        self.assertIn('paused', page.connection_label.text())
        self.assertIn('Stream paused', page.notice.text())
        self.assertIn('not live', page.sensor_label.text())
        self.assertTrue(page.plots[1]._available)
        self.assertTrue(page.plots[2]._available)
        self.assertIn('not live', page.plots[1].title)
        page.start_button.click()
        self.settle()
        self.assertIn('waiting for valid packets', page.connection_label.text())
        self.transport.notify(frame(0, session=2, emg=True))
        page._refresh()
        self.assertIn('receiving packets', page.connection_label.text())

    def test_zero_semg_is_different_from_missing_or_stale_semg(self):
        """Zero PCM is valid payload; lack of notifications is a separate state."""
        page = self.screen()
        self.connect_stream()
        data = frame(emg=True)
        fields = list(HEADER.unpack_from(data))
        compressed = lz4.block.compress(bytes(90), store_size=False)
        fields[9] = len(compressed)
        fields[2] |= 32
        self.transport.notify(HEADER.pack(*fields) + data[32:32+fields[8]] + compressed)
        page._refresh()
        self.assertIn('CH1 [0, 0]', page.sensor_label.text())
        self.assertIn('All sEMG samples', page.sensor_label.text())
        self.assertNotIn('absent', page.sensor_label.text())
        last = self.controller.capture.snapshot().last_received
        with patch('tiresias_workstation.presentation.orc_screen.time.monotonic', return_value=last + 3):
            page._refresh()
        self.assertIn('Stream stalled', page.connection_label.text())
        self.assertIn('not live', page.sensor_label.text())

    def test_eco_ui_and_real_imu_readout_expire_without_packets(self):
        """Display current signed orientation, clearing stale/absent readings safely."""
        page = self.screen()
        self.connect_stream()
        self.transport.notify(frame(imu=True, emg=True, yaw=-40))
        page._refresh()
        self.assertEqual(page.pitch_label.text(), 'Pitch: -15°')
        self.assertEqual(page.roll_label.text(), 'Roll: +25°')
        self.assertEqual(page.yaw_label.text(), 'Yaw: -40°')
        self.assertIn('real', page.imu_label.text())
        self.assertEqual([p.rate for p in page.plots], [2000, 1500, 1500])
        self.assertEqual(page.emg_scale.maximum(), 2048)
        last = self.controller.capture.snapshot().last_received
        with patch('tiresias_workstation.presentation.orc_screen.time.monotonic', return_value=last + .2):
            page._refresh()
        self.assertEqual(page.pitch_label.text(), 'Pitch: —')
        self.assertEqual(page.yaw_label.text(), 'Yaw: —')
        self.transport.notify(frame(1, imu=True, emg=True))
        page._refresh()
        self.assertEqual(page.yaw_label.text(), 'Yaw: —')
        self.transport.notify(frame(2, emg=True, yaw_packet=True))
        page._refresh()
        self.assertEqual(page.roll_label.text(), 'Roll: —')
        self.assertIn('no current reading', page.imu_label.text())

    def test_graph_status_messages_share_one_row(self):
        """Audio, link and BMI270 messages sit side by side above the plots."""
        page = self.screen()
        page.show_page('graphs')
        page.resize(1280, 800)
        page.show()
        self.app.processEvents()
        labels = (page.audio_status, page.link_label, page.imu_label, page.pitch_label)
        centers = [label.geometry().center().y() for label in labels]
        self.assertLessEqual(max(centers) - min(centers), 1)
        for left, right in zip(labels, labels[1:]):
            self.assertLess(left.geometry().right(), right.geometry().left())

    def test_imu_uses_one_plot_with_two_colors_and_shared_time_axis(self):
        """Render pitch, roll and yaw in degrees without hiding the original signals."""
        page = self.screen()
        page.show_page('graphs')  # Plots only repaint while visible.
        page.show()
        self.connect_stream()
        self.transport.notify(frame(imu=True, emg=True, yaw=35))
        page._refresh()
        self.assertEqual(len(page.plots), 3)
        self.assertEqual(page.imu_plot.rate, 50)
        self.assertEqual(page.imu_plot.amplitude, 180)
        self.assertEqual([s[0] for s in page.imu_plot._series], ["Pitch", "Roll", "Yaw"])
        self.assertEqual(len({s[1].name() for s in page.imu_plot._series}), 3)
        page.time_scale.setValue(2)
        page._refresh()
        self.assertEqual(page.imu_plot.seconds, 2)
        self.controller.stop()
        self.settle()
        self.assertIn("Last received", page.imu_plot.title)
        self.assertTrue(page.imu_plot._available)

    def test_listen_failure_is_visible_and_toggle_resets_without_reentry(self):
        """Keep the specific backend failure visible while BLE remains active."""
        page = self.screen()
        self.connect_stream()
        def fail(_device, *, source_rate):
            page._audio.failed.emit("Fake output: OpenError")
            return False
        with patch.object(page._audio, "start", side_effect=fail) as start:
            page.listen_button.click()
        self.assertEqual(start.call_count, 1)
        self.assertFalse(page.listen_button.isChecked())
        self.assertFalse(page._listening)
        self.assertFalse(page._audio_timer.isActive())
        self.assertIn("OpenError", page.audio_status.text())
        self.assertTrue(self.controller.status.streaming)
        with patch.object(page._audio, "start", side_effect=RuntimeError("backend unavailable")):
            page.listen_button.click()
        self.assertIn("backend unavailable", page.audio_status.text())

    def test_listen_pumps_separately_and_stops_on_disconnect(self):
        """Feed audio without painting plots, and preserve recording amplitude."""
        page = self.screen()
        self.connect_stream()
        self.controller.capture.begin_recording()
        with patch.object(page._audio, "start", return_value=True), \
             patch.object(page._audio, "feed") as feed:
            page.listen_button.click()
            self.assertEqual(page.listen_button.text(), "Cancel audio")
            self.assertFalse(page._listening)
            page._audio.opened.emit("Fake output")
            self.assertEqual(page.listen_button.text(), "Mute")
            self.assertTrue(page._audio_timer.isActive())
            page.listen_gain.setValue(4)
            self.assertEqual(page._audio.gain, 4)
            self.transport.notify(frame(mic=bytes([2]) * 40))
            page._pump_audio()
            self.assertEqual(feed.call_args.args, ((2,) * 40,))
            self.assertEqual(self.controller.capture.snapshot().mic, (2,) * 40)
            self.assertEqual(self.controller.capture.snapshot().recording_bytes, 40)
            self.controller.disconnect()
            self.settle()
        self.assertFalse(page._listening)
        self.assertFalse(page._audio_timer.isActive())
        self.assertFalse(self.controller.capture.take_playback())

    def test_stop_stream_cancels_pending_audio_and_ignores_late_open(self):
        """A late device-open signal must never start playback after STOP."""
        page = self.screen()
        self.connect_stream()
        with patch.object(page._audio, "start", return_value=True):
            page.listen_button.click()
            self.assertTrue(page._audio_pending)
            self.controller.stop()
            self.settle()
            self.assertFalse(page._audio_pending)
            page._audio.opened.emit("Late output")
        self.assertFalse(page._listening)
        self.assertFalse(page._audio_timer.isActive())
        self.assertFalse(page.listen_button.isChecked())

    def test_audio_list_is_applied_only_after_async_result(self):
        """Keep device refresh responsive and preserve an explicit selection."""
        page = self.screen()
        with patch.object(page._audio, "outputs", return_value=True):
            page.audio_refresh.click()
            self.assertFalse(page.audio_refresh.isEnabled())
            page._audio.outputs_ready.emit([["61", "Fake output"]])
        self.assertTrue(page.audio_refresh.isEnabled())
        self.assertEqual(page.audio_outputs.itemText(1), "Fake output")

    def test_hung_listen_preserves_reception_recording_and_imu_plot(self):
        """Keep 50 Hz notifications and plotted angles live through audio timeout."""
        from PySide6.QtCore import QTimer
        from helpers.orc_audio_process_fake import FakeProcess
        page = self.screen()
        page.show_page('graphs')  # Plots only repaint while visible.
        page.show()
        self.connect_stream()
        self.controller.capture.begin_recording()
        page._audio._command = ("fake-audio", "hang-open")
        page._audio._startup_timeout = .5
        received = []

        def notify():
            sequence = len(received)
            self.transport.notify(frame(sequence, imu=True, pitch=sequence, roll=-sequence))
            received.append(sequence)

        timer = QTimer()
        timer.setInterval(20)
        timer.timeout.connect(notify)
        self.addCleanup(timer.stop)
        with patch("tiresias_workstation.presentation.orc_audio.QProcess", FakeProcess):
            page.listen_button.click()
            timer.start()
            deadline = time.monotonic() + 2
            while page._audio_pending and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(.002)
            timer.stop()
            page._refresh()
            self.assertIn("timed out", page.audio_status.text())
            self.assertEqual(page.listen_button.text(), "Listen")
            self.assertTrue(self.controller.status.streaming)
            snapshot = self.controller.capture.snapshot()
            self.assertGreater(snapshot.received, 15)
            self.assertEqual(snapshot.lost, 0)
            self.assertEqual(snapshot.recording_bytes, snapshot.received * 40)
            self.assertEqual(snapshot.imu[0][-1], received[-1])
            self.assertEqual(snapshot.imu[1][-1], -received[-1])
            self.assertTrue(page.imu_plot._available)

    def test_start_button_failure_is_visible_and_retry_remains_available(self):
        """A rejected control command must not look like successful streaming."""
        page = self.screen()
        self.controller.connect('orc')
        self.settle()
        self.transport.fail_start = True
        page.start_button.click()
        self.settle()
        self.assertIn('MTU too small', page.notice.text())
        self.assertIn('paused', page.connection_label.text())
        self.assertTrue(page.start_button.isEnabled())
        self.assertFalse(page.stop_button.isEnabled())
        self.transport.fail_start = False
        page.start_button.click()
        self.settle()
        self.assertIn('waiting for valid packets', page.connection_label.text())

    def test_start_failure_does_not_report_streaming(self):
        """Rejected START remains connected and recoverable."""
        self.transport.fail_start = True
        self.connect_stream()
        self.assertTrue(self.controller.status.connected)
        self.assertFalse(self.controller.status.streaming)
        self.assertIn('MTU too small', self.errors)
        self.transport.notify(frame())
        self.assertEqual(self.controller.capture.snapshot().received, 0)

    def test_subscription_failure_disconnects(self):
        """Release the BLE client after partial connection setup."""
        self.transport.fail_subscribe = True
        self.controller.connect('orc')
        self.settle()
        self.assertFalse(self.controller.status.connected)
        self.assertIsNone(self.controller.status.address)
        self.assertIn('disconnect', self.transport.calls)

    def test_disconnect_during_start_does_not_resurrect_stream(self):
        """A delayed START result cannot override an intervening link loss."""
        self.transport.lose_on_start = True
        self.connect_stream()
        self.assertFalse(self.controller.status.connected)
        self.assertFalse(self.controller.status.streaming)

    def test_old_callbacks_cannot_affect_new_connection(self):
        """Backend callbacks are scoped to their original connection generation."""
        self.connect_stream()
        old_notify, old_lost = self.transport.notify, self.transport.lost
        self.controller.disconnect()
        self.settle()
        self.connect_stream()
        old_lost('orc')
        old_notify(frame())
        self.assertTrue(self.controller.status.streaming)
        self.assertEqual(self.controller.capture.snapshot().received, 0)
        self.transport.notify(frame())
        self.assertEqual(self.controller.capture.snapshot().received, 1)

    def test_corrupt_packet_count_and_recording_survives_disconnect(self):
        """A link failure freezes, but never discards, microphone data."""
        self.connect_stream()
        self.controller.capture.begin_recording()
        self.transport.notify(frame())
        self.transport.notify(b'bad')
        self.transport.lost('orc')
        snapshot = self.controller.capture.snapshot()
        self.assertEqual(snapshot.invalid, 1)
        self.assertFalse(snapshot.recording)
        self.assertTrue(snapshot.unsaved)

    def test_cancelled_save_and_close_preserve_take(self):
        """Cancel means that the page and recoverable recording remain open."""
        page = self.screen()
        self.connect_stream()
        self.controller.capture.begin_recording()
        self.transport.notify(frame())
        self.controller.capture.stop_recording()
        with patch.object(QFileDialog, 'getSaveFileName', return_value=('', '')):
            self.assertFalse(page._save())
        with patch.object(page, '_unsaved_choice', return_value=QMessageBox.StandardButton.Cancel):
            self.assertFalse(page.prepare_close())
        self.assertTrue(self.controller.capture.snapshot().unsaved)

    def test_video_stops_when_sensor_recording_ends_without_user_action(self):
        """A dropped link ends the sensor take, so the video take must end with it."""
        page = self.screen()
        self.connect_stream()

        class FakeMediaRecorder:
            def setOutputLocation(self, url):
                self.output = Path(url.toLocalFile())

            def record(self):
                self.output.write_bytes(b'VIDEO')

            def stop(self):
                pass

            def deleteLater(self):
                pass

        webcam = page.webcam_recorder
        webcam._recorder = FakeMediaRecorder()
        webcam._preview_ready = True
        webcam.preview_btn.blockSignals(True)
        webcam.preview_btn.setChecked(True)
        webcam.preview_btn.blockSignals(False)
        page.show_page('graphs')
        page.show()
        webcam.show()
        self.assertTrue(webcam.isVisible())
        self.controller.capture.begin_recording()
        self.assertTrue(webcam.start_take())
        self.assertTrue(webcam._is_recording_video)

        self.controller.disconnect()
        self.settle()
        self.assertFalse(self.controller.capture.snapshot().recording)
        page._refresh()
        self.assertFalse(webcam._is_recording_video)

    def test_async_save_finishes_deferred_close(self):
        """Save-on-close waits for successful disk I/O before allowing shutdown."""
        page = self.screen()
        self.connect_stream()
        self.controller.capture.begin_recording()
        self.transport.notify(frame())
        ready = []
        page.close_ready.connect(lambda: ready.append(True))
        path = str(Path(self.directory.name) / 'saved.wav')
        with patch.object(page, '_unsaved_choice', return_value=QMessageBox.StandardButton.Save), \
             patch.object(QFileDialog, 'getSaveFileName', return_value=(path, '')):
            self.assertFalse(page.prepare_close())
        self.settle()
        self.app.processEvents()
        self.assertTrue(ready)
        self.assertTrue(page.prepare_close())
        self.assertTrue(Path(path).exists())

    def test_graphs_page_hides_header_title_and_summary(self):
        """Only RECORD → Gráficos drops the mode header, page title and rate summary."""
        workbench, catalog = create_default_prescription_services(Path(self.directory.name) / 'library')
        window = MainWindow(FakeController(), catalog, workbench)
        self.addCleanup(window.close)
        page_factory = lambda **kwargs: self.screen(**kwargs)
        with patch('tiresias_workstation.presentation.orc_screen.OrcScreen', side_effect=page_factory):
            window._orc_graphs_button.click()
        page = window.orc_screen
        removed = (window._connection_header, page.page_title, page.subtitle)
        self.assertEqual([widget.isHidden() for widget in removed], [True, True, True])
        window._orc_record_button.click()
        self.assertEqual([widget.isHidden() for widget in removed], [False, False, False])
        window._orc_graphs_button.click()
        self.assertEqual([widget.isHidden() for widget in removed], [True, True, True])
        window._devices_button.click()
        self.assertFalse(window._connection_header.isHidden())

    def test_graph_checkboxes_choose_which_plots_show(self):
        """A row of checkboxes selects the plots; the packet counters line is gone."""
        page = self.screen()
        page.show_page('graphs')
        plots = (page.plots[0], page.plots[1], page.imu_plot)
        hidden = lambda: [plot.isHidden() for plot in plots]
        self.assertEqual([box.text() for box in page.graph_checks], ['Microfone', 'sEMG', 'IMU'])
        self.assertEqual([box.isChecked() for box in page.graph_checks], [True, True, True])
        self.assertEqual(hidden(), [False, False, False])
        page.graph_checks[1].click()
        self.assertEqual(hidden(), [False, True, False])
        page.show_page('record')
        page.show_page('graphs')
        page._refresh()
        self.assertEqual(hidden(), [False, True, False])
        page.graph_checks[0].click()
        page.graph_checks[2].click()
        self.assertEqual(hidden(), [True, True, True])
        page.graph_checks[1].click()
        self.assertEqual(hidden(), [True, False, True])
        # The second sEMG channel is not part of the differential L - R profile.
        self.assertTrue(page.plots[2].isHidden())
        texts = [label.text() for label in page.graphs_page.findChildren(QLabel)]
        self.assertEqual([text for text in texts if text.startswith(('Recebidos', 'RX '))], [])

    def test_zero_imu_button_sits_beside_reset_and_zeroes_the_readouts(self):
        """The button needs a live reading and shows 0 degrees on all three axes."""
        page = self.screen()
        page.show_page('graphs')
        page.show()
        row = page.reset_button.parentWidget().layout()
        buttons = []
        for index in range(row.count()):
            layout = row.itemAt(index).layout()
            if layout is not None and layout.indexOf(page.reset_button) >= 0:
                buttons = [layout.indexOf(page.zero_imu_button), layout.indexOf(page.reset_button)]
        self.assertEqual(buttons[1] - buttons[0], 1)
        self.connect_stream()
        page._refresh()
        self.assertFalse(page.zero_imu_button.isEnabled())
        self.transport.notify(frame(0, imu=True, pitch=-15, roll=25, yaw=40))
        page._refresh()
        self.assertTrue(page.zero_imu_button.isEnabled())
        page.zero_imu_button.click()
        self.assertEqual([page.pitch_label.text(), page.roll_label.text(), page.yaw_label.text()],
                         ['Pitch: +0°', 'Roll: +0°', 'Yaw: +0°'])
        self.assertIn('referência', page.notice.text())
        self.assertIn('zero no app', page.imu_label.text())
        self.controller.capture.begin_recording()
        page._refresh()
        self.assertFalse(page.zero_imu_button.isEnabled())
        self.assertEqual(page.imu_plot.wrap, 360)

    def test_new_connection_drops_the_imu_reference(self):
        """A reconnected DK restarts its orientation, so the old reference is invalid."""
        self.connect_stream()
        self.transport.notify(frame(0, imu=True, pitch=-15, roll=25, yaw=40))
        self.controller.capture.zero_imu()
        self.controller.disconnect()
        self.settle()
        self.connect_stream()
        self.assertIsNone(self.controller.capture.snapshot().imu_reference)

    def test_imu_plot_breaks_the_trace_at_the_wrap(self):
        """No vertical stroke crosses the chart when an angle passes +/-180 degrees."""
        plot = OrcWaveform('IMU', 50, color='#16834a', amplitude=180)
        self.addCleanup(plot.close)
        plot.wrap = 360
        plot.resize(600, 240)
        for count in (200, 2000):
            plot.rate = count // 5
            plot.set_series((('Yaw', '#16834a', (170.0,) * (count // 2) + (-170.0,) * (count // 2)),))
            image = plot.grab().toImage()
            middle = range(image.height() // 2 - 30, image.height() // 2 + 30)
            drawn = [(x, y) for y in middle for x in range(60, image.width() - 20)
                     if image.pixelColor(x, y).name() == '#16834a']
            self.assertEqual(drawn, [], f'{count} samples')

    def test_reset_disconnects_between_finding_and_resetting_the_dk(self):
        """The session ends only once the probe is found, and before the reset."""
        self.use_fake_board()
        done = []
        self.controller.reset_done.connect(done.append)
        self.connect_stream()
        self.transport.calls.clear()
        self.assertTrue(self.controller.reset_board())
        self.settle()
        self.assertEqual(self.transport.calls, [
            'find', ('write', ORC_CONTROL_UUID, b'\x02', True), ('unsubscribe', ORC_TELEMETRY_UUID),
            'disconnect', ('reset', '1050')])
        self.assertFalse(self.controller.status.connected)
        self.assertEqual(done, ['1050'])
        self.assertEqual(self.errors, [])

    def test_reset_without_a_probe_keeps_the_session(self):
        """A missing tool or board reports an error and leaves streaming alone."""
        board = self.use_fake_board()
        board.find_error = RuntimeError('Nenhum Audio DK')
        self.connect_stream()
        self.transport.calls.clear()
        self.controller.reset_board()
        self.settle()
        self.assertEqual(self.transport.calls, ['find'])
        self.assertTrue(self.controller.status.streaming)
        self.assertEqual(self.errors, ['Nenhum Audio DK'])

    def test_reset_button_works_connected_or_not_and_releases_the_shell(self):
        """The graphs page resets the DK and the shell returns to Not connected."""
        self.use_fake_board()
        workbench, catalog = create_default_prescription_services(Path(self.directory.name) / 'library')
        window = MainWindow(FakeController(), catalog, workbench)
        self.addCleanup(window.close)
        page_factory = lambda **kwargs: self.screen(**kwargs)
        with patch('tiresias_workstation.presentation.orc_screen.OrcScreen', side_effect=page_factory):
            window._orc_graphs_button.click()
        page = window.orc_screen
        self.assertEqual(page.reset_button.text(), '↻ Reset DK')
        self.assertTrue(page.reset_button.isEnabled())
        page.reset_button.click()
        self.assertFalse(page.reset_button.isEnabled())
        self.settle()
        self.assertIn('DK reiniciado (S/N 1050)', page.notice.text())
        self.assertTrue(window._connections.scan())
        self.settle()
        self.assertTrue(window._connections.connect('orc'))
        self.settle()
        self.assertTrue(window._connections.connected)
        page.reset_button.click()
        self.settle()
        self.assertFalse(window._connections.connected)
        self.assertEqual(window._connection_badge.text(), 'Not connected')
        self.assertTrue(window._mode_slider.isEnabled())
        self.assertIn('DK reiniciado', page.notice.text())

    def test_shell_navigation_guards_and_optional_preview(self):
        """Open ORC in the existing stack and keep DSP navigation independent."""
        workbench, catalog = create_default_prescription_services(Path(self.directory.name) / 'library')
        original = FakeController()
        window = MainWindow(original, catalog, workbench)
        self.addCleanup(window.close)
        page_factory = lambda **kwargs: self.screen(**kwargs)
        with patch('tiresias_workstation.presentation.orc_screen.OrcScreen', side_effect=page_factory):
            window._orc_button.click()
        page = window.orc_screen
        self.assertIs(window._content_stack.currentWidget(), page)
        # The header hosts the mode slider, so it stays visible on ORC pages.
        self.assertFalse(window._connection_header.isHidden())
        original.scan_started.emit()
        # Devices owns discovery; the embedded page offers no scan of its own.
        self.assertTrue(page.scan_button.isHidden())
        self.assertEqual(self.transport.calls, [])
        original.scan_finished.emit([])
        self.connect_stream()
        # Devices hosts disconnect for both receivers, so it must stay usable.
        self.assertTrue(window.device_discovery_screen.isEnabled())
        original.disconnected.emit('dsp')
        self.assertIs(window._content_stack.currentWidget(), page)
        window._devices_button.click()
        self.assertFalse(window._connection_header.isHidden())
        window._orc_button.click()
        for index in range(500):
            mic = bytes(int(25 * math.sin(2 * math.pi * 60 * (index * 40 + x) / 2000)) & 255 for x in range(40))
            self.transport.notify(frame(index, emg=True, imu=True, mic=mic,
                                        pitch=int(55 * math.sin(index / 32)),
                                        roll=int(110 * math.cos(index / 45))))
        apply_light_theme(self.app)
        window.resize(1280, 920)
        window.show()
        self.app.processEvents()
        page.time_scale.setValue(5)
        mic = bytes(int(25 * math.sin(2 * math.pi * 60 * (20000 + x) / 2000)) & 255 for x in range(40))
        self.transport.notify(frame(500, emg=True, imu=True, mic=mic))
        page._refresh()
        self.assertIn('Pitch -15', page.sensor_label.text())
        preview = os.environ.get('TIRESIAS_UI_PREVIEW_DIR')
        if preview:
            Path(preview).mkdir(parents=True, exist_ok=True)
            self.assertTrue(window.grab().save(str(Path(preview) / 'orc-workstation.png')))
        window.resize(960, 680)
        self.app.processEvents()
        self.assertLessEqual(window.width(), 960)
        self.assertLessEqual(window.height(), 680)
        self.controller.disconnect()
        self.settle()
        self.assertTrue(window.device_discovery_screen.isEnabled())


if __name__ == '__main__':
    unittest.main()
