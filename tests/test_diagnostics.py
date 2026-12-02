"""Check the field diagnostics: stall detection, stack dumps and event logging.

Uses short thresholds and a temporary log folder; nothing touches a device.
"""

import asyncio
import gc
import logging
from pathlib import Path
import tempfile
import threading
import time
import unittest

from tiresias_workstation.adapters.orc_protocol import decode_orc_packet
from tiresias_workstation.application.orc_capture import OrcCapture
from tiresias_workstation.diagnostics import Diagnostics
from test_orc import frame


def _wait_for(predicate, timeout: float = 5.0) -> bool:
    """Poll ``predicate`` until it is true or ``timeout`` seconds pass."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


class DiagnosticsTest(unittest.TestCase):
    """A private Diagnostics instance per test, writing into a temporary folder."""

    def setUp(self) -> None:
        """Start diagnostics with thresholds short enough for a unit test."""
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.directory = Path(self._directory.name)
        self.diag = Diagnostics(self.directory, stall_s=0.3, poll_s=0.05, slow_gc_ms=1e9)
        self.addCleanup(self.diag.close)

    def log_text(self) -> str:
        """Return what has been written to the main log so far."""
        for handler in self.diag.logger.handlers:
            handler.flush()
        return (self.directory / "orc_diag.log").read_text(encoding="utf-8")

    def test_header_records_where_and_what(self) -> None:
        """The log starts with process id and the versions that matter for a hang."""
        text = self.log_text()
        self.assertIn("pid=", text)
        self.assertIn("python=", text)
        self.assertIn("pyside6=", text)
        self.assertTrue((self.directory / "orc_crash.log").exists())

    def test_stalled_channel_is_reported_with_all_thread_stacks(self) -> None:
        """A channel that stops beating is logged once, with every thread's stack, then its recovery."""
        self.diag.beat("gui")

        def stuck_in_here() -> None:
            time.sleep(0.8)

        helper = threading.Thread(target=stuck_in_here, name="helper-thread")
        helper.start()
        self.assertTrue(_wait_for(lambda: "STALL gui" in self.log_text()))
        helper.join()
        text = self.log_text()
        # The dumped stacks quote this test's source, so count the log line itself.
        self.assertEqual(text.count("STALL gui: no heartbeat"), 1)
        self.assertIn("helper-thread", text)
        self.assertIn("stuck_in_here", text)
        self.diag.beat("gui")
        self.assertTrue(_wait_for(lambda: "RECOVERED gui" in self.log_text()))

    def test_blocked_asyncio_loop_is_caught_with_the_blocking_call(self) -> None:
        """A loop busy in a blocking call shows that call in the dumped stack."""
        loop = asyncio.new_event_loop()
        thread = threading.Thread(target=loop.run_forever, name="fake-orc-asyncio", daemon=True)
        thread.start()
        def stop_loop() -> None:
            # Cancel the heartbeat task first, as the controllers do at shutdown.
            loop.call_soon_threadsafe(lambda: [task.cancel() for task in asyncio.all_tasks(loop)])
            loop.call_soon_threadsafe(loop.stop)
            thread.join(2)
            loop.run_until_complete(asyncio.sleep(0))
            loop.close()

        self.addCleanup(stop_loop)
        self.diag.watch_loop(loop, "orc-asyncio")
        self.assertTrue(_wait_for(lambda: self.diag.age("orc-asyncio") is not None))

        def blocking_handler() -> None:
            time.sleep(1.0)

        loop.call_soon_threadsafe(blocking_handler)
        self.assertTrue(_wait_for(lambda: "STALL orc-asyncio" in self.log_text()))
        text = self.log_text()
        self.assertIn("fake-orc-asyncio", text)
        self.assertIn("blocking_handler", text)
        self.assertTrue(_wait_for(lambda: "RECOVERED orc-asyncio" in self.log_text()))

    def test_slow_garbage_collection_is_logged(self) -> None:
        """Collections above the threshold are recorded with their duration and thread."""
        self.diag.close()
        diag = Diagnostics(self.directory, stall_s=10, poll_s=0.05, slow_gc_ms=0)
        self.addCleanup(diag.close)
        self.diag = diag
        gc.collect()
        self.assertIn("slow gc", self.log_text())
        self.assertIn("MainThread", self.log_text())

    def test_application_loggers_reach_the_file(self) -> None:
        """Warnings from the application packages are written to the diagnostics log."""
        logging.getLogger("tiresias_workstation.adapters.orc_uart").warning("probe line 123")
        self.assertIn("probe line 123", self.log_text())


class RecordingStopReasonTest(unittest.TestCase):
    """Every end of a take is logged with its reason, including the silent ones."""

    def setUp(self) -> None:
        """Hold one capture with a take in progress."""
        self.capture = OrcCapture()
        self.addCleanup(self.capture.close)
        self.capture.ingest(decode_orc_packet(frame(0)))
        self.capture.begin_recording()

    def test_explicit_stop_logs_its_reason(self) -> None:
        """A stop caused by a lost link says so."""
        with self.assertLogs("tiresias_workstation.application.orc_capture", "INFO") as logs:
            self.capture.stop_recording(reason="link lost")
        self.assertTrue(any("link lost" in line for line in logs.output))

    def test_stop_when_idle_logs_nothing(self) -> None:
        """Stopping an idle capture is not an event."""
        self.capture.stop_recording()
        with self.assertNoLogs("tiresias_workstation.application.orc_capture", "INFO"):
            self.capture.stop_recording(reason="again")


if __name__ == "__main__":
    unittest.main()
