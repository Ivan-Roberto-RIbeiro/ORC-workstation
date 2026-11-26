"""Exercise real child-process cancellation while Qt and fake BLE stay responsive."""

from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QTimer, QObject, QProcess, Signal
from PySide6.QtWidgets import QApplication

from tiresias_workstation.presentation.orc_audio import OrcAudio
from tiresias_workstation.presentation.orc_audio_worker import AudioWorker


class ProcessChecks:
    """Shared lifecycle checks for deterministic I/O and real fake children."""

    @classmethod
    def setUpClass(cls):
        """Share the suite's offscreen GUI, without opening audio hardware."""
        cls.app = QApplication.instance() or QApplication([])

    def make_audio(self, mode):
        """Create a short-deadline supervisor that can only launch the fake child."""
        helper = Path(__file__).parent / "helpers" / "orc_audio_child.py"
        audio = OrcAudio(worker_command=(sys.executable, "-u", str(helper), mode),
                         startup_timeout=1, heartbeat_timeout=.4)
        self.addCleanup(lambda: self.cleanup_audio(audio))
        return audio

    def cleanup_audio(self, audio):
        """Deliver child exit notifications so tests leave no processes running."""
        audio.stop()
        self.wait_until(lambda: not audio._retired, 3)

    def wait_until(self, predicate, timeout=3):
        """Pump Qt with a bounded deadline rather than blocking on child exit."""
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.002)
        self.assertTrue(predicate(), "Timed out while waiting for an asynchronous audio event")

    def test_hung_open_returns_immediately_and_gui_timer_keeps_running(self):
        """A backend that never returns must not freeze the UI event loop."""
        audio = self.make_audio("hang-open")
        errors, ticks = [], []
        audio.failed.connect(errors.append)
        timer = QTimer()
        timer.setInterval(10)
        timer.timeout.connect(lambda: ticks.append(1))
        timer.start()
        self.addCleanup(timer.stop)
        begin = time.monotonic()
        self.assertTrue(audio.start())
        self.assertLess(time.monotonic() - begin, .3)
        self.wait_until(lambda: bool(errors))
        self.assertGreater(len(ticks), 20)
        self.assertIn("timed out", errors[0])
        self.assertIsNone(audio._process)

    def test_cancel_hung_open_and_repeated_start_never_wait_on_driver(self):
        """Cancel before/after launch and ignore stale events from old helpers."""
        audio = self.make_audio("hang-open")
        errors, opened = [], []
        audio.failed.connect(errors.append)
        audio.opened.connect(opened.append)
        for _ in range(4):
            audio.start()
            begin = time.monotonic()
            audio.stop()
            self.assertLess(time.monotonic() - begin, .3)
            self.app.processEvents()
        audio.start()
        self.wait_until(lambda: audio._stage == "fake native open")
        begin = time.monotonic()
        audio.stop()
        self.assertLess(time.monotonic() - begin, .3)
        self.wait_until(lambda: not audio._retired)
        self.assertFalse(opened)
        self.assertFalse(errors)

    def test_hung_feed_keeps_samples_and_ipc_bounded_then_times_out(self):
        """Driver backpressure must not grow buffers or stop Qt event handling."""
        audio = self.make_audio("hang-feed")
        errors = []
        audio.failed.connect(errors.append)
        audio.start()
        self.wait_until(lambda: audio._ready)
        for _ in range(100):
            audio.feed((10,) * 40)
        self.assertLessEqual(len(audio._pending), 400)
        self.assertIsNotNone(audio._inflight)
        self.assertLess(audio._process.bytesToWrite(), 8192)
        self.wait_until(lambda: bool(errors))
        self.assertIn("stopped responding", errors[-1])
        self.assertFalse(audio._ready)

    def test_heartbeat_cannot_hide_missing_acknowledgments(self):
        """Reject a child that stays alive but never accepts submitted samples."""
        audio = self.make_audio("no-ack")
        errors = []
        audio.failed.connect(errors.append)
        audio.start()
        self.wait_until(lambda: audio._ready)
        audio.feed((1,) * 40)
        self.wait_until(lambda: bool(errors))
        self.assertIn("stopped responding", errors[-1])

    def test_success_ack_and_device_enumeration_are_asynchronous(self):
        """Deliver successful lifecycle events without opening a real endpoint."""
        audio = self.make_audio("success")
        opened, outputs, errors = [], [], []
        audio.opened.connect(opened.append)
        audio.outputs_ready.connect(outputs.append)
        audio.failed.connect(errors.append)
        audio.start("61")
        self.assertFalse(opened)
        self.wait_until(lambda: bool(opened))
        audio.feed((-8, 8) * 20)
        self.wait_until(lambda: audio._inflight is None)
        audio.outputs()
        self.wait_until(lambda: bool(outputs))
        self.assertEqual(outputs, [[["61", "Fake speakers"]]])
        self.assertIsNone(audio._process)
        self.assertFalse(errors)

    def test_list_outputs_has_the_same_timeout_protection(self):
        """Enumeration must not call potentially blocked drivers on the GUI."""
        audio = self.make_audio("hang-open")
        errors = []
        audio.failed.connect(errors.append)
        audio.outputs()
        self.wait_until(lambda: bool(errors))
        self.assertIn("timed out", errors[-1])

    def test_bad_helper_exit_launch_and_protocol_are_reported(self):
        """Recover from crashes, malformed output and missing helper executables."""
        for mode in ("crash", "invalid"):
            audio = self.make_audio(mode)
            errors = []
            audio.failed.connect(errors.append)
            audio.start()
            self.wait_until(lambda: bool(errors))
            self.assertIsNone(audio._process)
        audio = self.make_audio("success")
        audio._command = (str(Path(__file__).parent / "missing-audio-helper.exe"),)
        errors = []
        audio.failed.connect(errors.append)
        audio.start()
        self.wait_until(lambda: bool(errors))
        self.assertIn("Audio helper", errors[-1])

    def test_default_command_uses_same_interpreter_and_supports_packaged_entry(self):
        """Use a fixed program/argument list, never shell command interpolation."""
        audio = self.make_audio("success")
        audio._command = None
        with patch("tiresias_workstation.presentation.orc_audio.QProcess.start"):
            audio.start()
            self.assertEqual(audio._process.program(), sys.executable)
            self.assertIn("tiresias_workstation.presentation.orc_audio_worker",
                          audio._process.arguments())
            audio.stop()
            with patch.object(sys, "frozen", True, create=True):
                audio.start()
                self.assertEqual(audio._process.arguments(), ["--orc-audio-worker"])
            audio.stop()


class SimulatedProcessTests(ProcessChecks, unittest.TestCase):
    """Always exercise deadlines and cancellation, even under restricted IPC."""

    def setUp(self):
        """Model only QProcess; use the real supervisor and Qt event loop."""
        from helpers.orc_audio_process_fake import FakeProcess
        replacement = patch("tiresias_workstation.presentation.orc_audio.QProcess", FakeProcess)
        replacement.start()
        self.addCleanup(replacement.stop)


class AudioProcessTests(ProcessChecks, unittest.TestCase):
    """Run the same checks with real children where local Qt pipes are allowed."""

    @classmethod
    def setUpClass(cls):
        """Probe process support; restricted hosts still run all simulated checks."""
        super().setUpClass()
        process = QProcess(cls.app)
        errors = []
        process.errorOccurred.connect(lambda _error: errors.append(process.errorString()))
        process.start(sys.executable, ["-c", "pass"])
        deadline = time.monotonic() + 3
        while process.state() != QProcess.ProcessState.NotRunning and time.monotonic() < deadline:
            cls.app.processEvents()
            time.sleep(.002)
        if process.state() != QProcess.ProcessState.NotRunning:
            process.kill()
        process.deleteLater()
        if errors:
            raise unittest.SkipTest("Host cannot create Qt process pipes: " + errors[0])


class FakeBackend(QObject):
    """Implement the worker-facing sink API without importing Qt Multimedia."""

    opened, failed, progress = Signal(str), Signal(str), Signal(str)

    def __init__(self, parent):
        """Record feed calls in the child worker's ownership context."""
        super().__init__(parent)
        self.calls = []
        self.gain = 1

    def start(self, device, *, source_rate):
        """Confirm a synthetic output immediately."""
        self.opened.emit("Fake output")
        return True

    def outputs(self):
        """Return a deterministic synthetic device list."""
        return [("61", "Fake output")]

    def feed(self, samples):
        """Capture submitted PCM and monitoring gain."""
        self.calls.append((samples, self.gain))


class AudioWorkerTests(unittest.TestCase):
    """Verify the real worker's protocol separately from native sound hardware."""

    def setUp(self):
        """Inject a fake backend and collect framed worker output."""
        self.app = QApplication.instance() or QApplication([])
        self.events = []
        self.worker = AudioWorker(backend_factory=FakeBackend, send=self.events.append)
        self.addCleanup(self.worker._pump.stop)
        self.addCleanup(self.worker._heartbeat.stop)

    def test_open_feed_ack_and_gain(self):
        """Send bounded signed samples exactly once with the selected gain."""
        self.worker.handle({"cmd": "start", "device": None})
        self.worker.handle({"cmd": "feed", "id": 8, "samples": [-128, 0, 127], "gain": 4})
        self.assertEqual(self.worker._backend.calls, [((-128, 0, 127), 4)])
        self.assertEqual(self.events[-1], {"event": "ack", "id": 8})
        self.worker._drain()
        self.assertEqual(self.worker._backend.calls[-1], ((), 4))

    def test_invalid_frames_never_reach_backend(self):
        """Reject oversized, out-of-range and out-of-order feed messages."""
        self.worker.handle({"cmd": "feed", "id": 1, "samples": [0], "gain": 1})
        self.assertEqual(self.events[-1]["event"], "error")
        self.worker.handle({"cmd": "start", "device": None})
        for samples in ([0] * 401, [128], ["1"], []):
            self.worker._ready = True
            self.worker.handle({"cmd": "feed", "id": 1, "samples": samples, "gain": 1})
            self.assertEqual(self.events[-1]["event"], "error")
        self.assertFalse(self.worker._backend.calls)

    def test_packaged_dispatch_does_not_open_main_window(self):
        """Dispatch the helper before constructing any workstation GUI."""
        from tiresias_workstation.main import main
        with patch.object(sys, "argv", ["workstation", "--orc-audio-worker"]), \
             patch("tiresias_workstation.presentation.orc_audio_worker.main", return_value=0) as helper:
            self.assertEqual(main(), 0)
            helper.assert_called_once()

    def test_exception_during_drain_is_reported(self):
        """A Python exception in the timer must not become silent lost playback."""
        self.worker.handle({"cmd": "start", "device": None})
        with patch.object(self.worker._backend, "feed", side_effect=RuntimeError("driver failed")):
            self.worker._drain()
        self.assertEqual(self.events[-1], {"event": "error", "message": "driver failed"})
        self.assertFalse(self.worker._pump.isActive())


class NativeLaunchFailureTests(unittest.TestCase):
    """Check real Qt failure cleanup even on hosts that deny local pipe creation."""

    def test_failed_to_start_releases_process_without_waiting(self):
        """Handle errorOccurred in Starting followed by NotRunning, without finished."""
        app = QApplication.instance() or QApplication([])
        audio = OrcAudio(worker_command=(str(Path(__file__).parent / "missing-audio-helper.exe"),))
        errors = []
        audio.failed.connect(errors.append)
        audio.start()
        deadline = time.monotonic() + 2
        while (not errors or audio._retired) and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.002)
        self.assertTrue(errors)
        self.assertIsNone(audio._process)
        self.assertFalse(audio._retired)
