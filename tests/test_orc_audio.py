"""Verify Qt audio negotiation and streaming with fake outputs, never speakers."""

import struct
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QByteArray, QObject, Signal
from PySide6.QtMultimedia import QAudio, QAudioFormat, QtAudio
from PySide6.QtWidgets import QApplication

from tiresias_workstation.presentation.orc_audio_backend import QtAudioBackend as OrcAudio, PcmEncoder


class FakeDevice:
    """Advertise a native Float/stereo endpoint without accessing hardware."""

    def __init__(self, name="Fake speakers", identifier=b"speaker"):
        self.name, self.identifier = name, identifier

    def isNull(self):
        return False

    def id(self):
        return QByteArray(self.identifier)

    def description(self):
        return self.name

    def preferredFormat(self):
        fmt = QAudioFormat()
        fmt.setSampleRate(48000)
        fmt.setChannelCount(2)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Float)
        return fmt

    def isFormatSupported(self, _fmt):
        return True


class FakeOutput:
    """Collect writes, optionally accepting only part or rejecting them."""

    def __init__(self):
        self.data = bytearray()
        self.limit = 10**9
        self.result = None

    def isWritable(self):
        return True

    def write(self, data):
        count = min(len(data), self.limit) if self.result is None else self.result
        if count > 0:
            self.data.extend(data[:count])
        return count


class FakeSink(QObject):
    """Return native QtAudio enums like QAudioSink, without opening a device."""

    stateChanged = Signal(object)

    def __init__(self, device, fmt, parent):
        super().__init__(parent)
        self.device, self.fmt = device, fmt
        self.output = FakeOutput()
        self.error_value = QtAudio.Error.NoError
        self.state_value = QtAudio.State.IdleState
        self.free = 10**9
        self.reset_called = False
        self.volume = None

    def setBufferSize(self, size):
        self.buffer_size = size

    def setVolume(self, volume):
        self.volume = volume

    def start(self):
        return self.output

    def error(self):
        return self.error_value

    def state(self):
        return self.state_value

    def bytesFree(self):
        return self.free

    def reset(self):
        self.reset_called = True
        self.state_value = QtAudio.State.StoppedState
        self.stateChanged.emit(self.state_value)

    def resume(self):
        self.state_value = QtAudio.State.IdleState


class EncoderTests(unittest.TestCase):
    """Verify sign, level, duration and fractional-rate conversion."""

    def test_formats_and_saturation(self):
        for kind, code, expected in (
            ("Int16", "h", (-32768, 0, 32767)),
            ("Int32", "i", (-2147483648, 0, 2147483647)),
            ("UInt8", "B", (0, 128, 255)),
            ("Float", "f", (-1.0, 0.0, 1.0)),
        ):
            for sample, level in zip((-128, 0, 127), expected):
                with self.subTest(kind=kind, sample=sample):
                    # A held level settles to its exact value after the filter delay.
                    raw = PcmEncoder(2000, 2, kind).encode((sample,) * 80, gain=2)
                    values = struct.unpack("<160" + code, raw)
                    self.assertEqual(values[-2:], (level, level))

    def test_44100_phase_and_two_khz_duration_are_chunk_independent(self):
        source = tuple(range(-100, 100)) * 10
        continuous = PcmEncoder(44100, 2, "Float").encode(source)
        encoder = PcmEncoder(44100, 2, "Float")
        chunks = b"".join(encoder.encode(source[i:i+7]) for i in range(0, len(source), 7))
        self.assertEqual(chunks, continuous)
        self.assertEqual(len(continuous), 44100 * 2 * 4)

    def test_upsampling_adds_no_spurious_high_frequencies(self):
        for tone_hz in (300, 700):
            with self.subTest(tone_hz=tone_hz):
                source = np.rint(100 * np.sin(2 * np.pi * tone_hz * np.arange(4000) / 2000))
                raw = PcmEncoder(48000, 1).encode(tuple(int(v) for v in source))
                output = np.frombuffer(raw, "<i2").astype(float)[4800:-4800]
                power = np.abs(np.fft.rfft(output * np.hanning(len(output)))) ** 2
                frequencies = np.fft.rfftfreq(len(output), 1 / 48000)
                self.assertLess(power[frequencies > 1100].sum() / power.sum(), 0.001)
                # The tone itself keeps its level: 100/128 of full scale.
                self.assertAlmostEqual(np.abs(output).max() / 32768, 100 / 128, delta=0.03)

    def test_invalid_format_and_gain(self):
        for args in ((1000, 2), (48000, 0), (48000, 2, "Unknown")):
            with self.assertRaises(ValueError):
                PcmEncoder(*args)
        for gain in (float("nan"), 0, 17):
            with self.assertRaises(ValueError):
                PcmEncoder(48000, 2).encode((1,), gain)


class AudioSinkTests(unittest.TestCase):
    """Exercise native negotiation, errors, partial writes and lifecycle."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.device = FakeDevice()
        self.devices = [self.device, FakeDevice("Other speakers", b"other")]
        self.sinks = []
        self.media = patch("PySide6.QtMultimedia.QMediaDevices").start()
        self.media.defaultAudioOutput.return_value = self.device
        self.media.audioOutputs.return_value = self.devices
        self.addCleanup(patch.stopall)
        self.factory = patch("PySide6.QtMultimedia.QAudioSink", side_effect=self.new_sink).start()
        self.audio = OrcAudio()
        self.addCleanup(self.audio.stop)
        self.errors, self.opened = [], []
        self.audio.failed.connect(self.errors.append)
        self.audio.opened.connect(self.opened.append)

    def new_sink(self, device, fmt, parent):
        sink = FakeSink(device, fmt, parent)
        self.sinks.append(sink)
        return sink

    def test_preferred_float_stereo_is_used_and_has_nonzero_samples(self):
        self.assertTrue(self.audio.start(), self.errors)
        sink = self.sinks[-1]
        self.assertEqual(sink.fmt.sampleFormat(), QAudioFormat.SampleFormat.Float)
        self.assertEqual(sink.fmt.channelCount(), 2)
        self.assertEqual(sink.volume, 1)
        self.audio.feed((-64,) * 40)
        self.assertEqual(len(sink.output.data), 960 * 2 * 4)
        self.assertEqual(struct.unpack("<f", sink.output.data[-4:]), (-.5,))
        self.assertIn("Fake speakers", self.opened[-1])
        self.assertFalse(self.errors)

    def test_both_enum_namespaces_handle_open_active_suspend_and_stop(self):
        """Accept native and legacy enums without mistaking NoError for failure."""
        for namespace in (QtAudio, QAudio):
            with self.subTest(namespace=namespace.__name__):
                def factory(device, fmt, parent):
                    sink = self.new_sink(device, fmt, parent)
                    sink.error_value = namespace.Error.NoError
                    sink.state_value = namespace.State.IdleState
                    return sink
                self.factory.side_effect = factory
                self.errors.clear()
                self.assertTrue(self.audio.start(), self.errors)
                sink = self.sinks[-1]
                self.assertFalse(sink.reset_called)
                sink.state_value = namespace.State.ActiveState
                self.audio.feed((-12, 12) * 20)
                self.assertTrue(sink.output.data)
                sink.state_value = namespace.State.SuspendedState
                with patch.object(sink, "resume") as resume:
                    self.audio.feed(())
                    resume.assert_called_once()
                self.assertFalse(self.errors)
                sink.state_value = namespace.State.StoppedState
                self.audio.feed(())
                self.assertIn("audio output stopped", self.errors[-1])

    def test_no_error_without_a_ready_output_explains_the_state(self):
        """Report a missing/non-writable output or stopped sink, not NoError alone."""
        for kind in ("missing", "not-writable", "stopped"):
            with self.subTest(kind=kind):
                def factory(device, fmt, parent):
                    sink = self.new_sink(device, fmt, parent)
                    if kind == "missing":
                        sink.output = None
                    elif kind == "not-writable":
                        sink.output.isWritable = lambda: False
                    else:
                        sink.state_value = QtAudio.State.StoppedState
                    return sink
                self.factory.side_effect = factory
                self.errors.clear()
                self.assertFalse(self.audio.start())
                self.assertIn("output not ready", self.errors[-1])
                self.assertNotIn(": NoError.", self.errors[-1])

    def test_selected_output_and_unplugged_selection(self):
        self.assertEqual(self.audio.outputs()[1], (b"other".hex(), "Other speakers"))
        self.assertTrue(self.audio.start(b"other".hex()))
        self.assertEqual(self.sinks[-1].device.description(), "Other speakers")
        self.assertFalse(self.audio.start("missing"))
        self.assertIn("unavailable", self.errors[-1])

    def test_failed_native_open_tries_next_supported_format(self):
        def factory(device, fmt, parent):
            sink = self.new_sink(device, fmt, parent)
            if len(self.sinks) == 1:
                sink.error_value = QtAudio.Error.OpenError
                sink.state_value = QtAudio.State.StoppedState
            return sink
        self.factory.side_effect = factory
        self.assertTrue(self.audio.start())
        self.assertTrue(self.sinks[0].reset_called)
        self.assertEqual(self.sinks[-1].fmt.sampleFormat(), QAudioFormat.SampleFormat.Int16)
        self.assertFalse(self.errors)

    def test_all_open_failures_report_device_and_error(self):
        """Expose the failure that previously only returned the button to Listen."""
        def factory(device, fmt, parent):
            sink = self.new_sink(device, fmt, parent)
            sink.error_value = QtAudio.Error.OpenError
            sink.state_value = QtAudio.State.StoppedState
            return sink
        self.factory.side_effect = factory
        self.assertFalse(self.audio.start())
        self.assertIsNone(self.audio._sink)
        self.assertEqual(len(self.errors), 1)
        self.assertIn("Fake speakers: OpenError", self.errors[0])
        self.assertTrue(all(s.reset_called for s in self.sinks))

    def test_partial_writes_are_drained_with_no_new_packets(self):
        self.assertTrue(self.audio.start())
        sink = self.sinks[-1]
        sink.output.limit = 64
        source = (-8, 9) * 20
        expected = PcmEncoder(48000, 2, "Float").encode(source)
        self.audio.feed(source)
        for _ in range(130):
            self.audio.feed(())
        self.assertEqual(sink.output.data, expected)
        self.assertFalse(self.audio._pending)
        self.assertFalse(self.errors)

    def test_backpressure_is_bounded_and_stall_is_reported(self):
        self.assertTrue(self.audio.start())
        sink = self.sinks[-1]
        sink.free = 0
        for _ in range(15):
            self.audio.feed((1,) * 40)
        self.assertEqual(len(self.audio._pending), 48000 * 8 // 5)
        with patch("tiresias_workstation.presentation.orc_audio_backend.time.monotonic",
                   return_value=self.audio._last_progress + 2):
            self.audio.feed(())
        self.assertIn("not accepting", self.errors[-1])
        self.assertTrue(sink.reset_called)

    def test_write_error_and_async_device_error_release_sink(self):
        self.assertTrue(self.audio.start())
        sink = self.sinks[-1]
        sink.output.result = -1
        self.audio.feed((4,) * 40)
        self.assertIn("write failed", self.errors[-1])
        self.assertIsNone(self.audio._sink)
        self.assertTrue(self.audio.start())
        sink = self.sinks[-1]
        sink.error_value = QtAudio.Error.IOError
        sink.state_value = QtAudio.State.StoppedState
        sink.stateChanged.emit(sink.state_value)
        self.app.processEvents()
        self.assertIn("IOError", self.errors[-1])
        self.assertIsNone(self.audio._sink)

    def test_underrun_recovers_and_stop_discards_old_audio(self):
        self.assertTrue(self.audio.start())
        sink = self.sinks[-1]
        sink.error_value = QtAudio.Error.UnderrunError
        self.audio.feed((3,) * 40)
        self.assertTrue(sink.output.data)
        self.assertFalse(self.errors)
        self.audio.stop()
        self.app.processEvents()
        self.assertTrue(sink.reset_called)
        self.assertFalse(self.audio._pending)
        self.assertTrue(self.audio.start())
        self.audio.feed(())
        self.assertFalse(self.sinks[-1].output.data)
