"""Verify that failed exports leave an existing destination file untouched."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave

from tiresias_workstation.adapters.atomic_file import atomic_destination
from tiresias_workstation.adapters.orc_protocol import decode_orc_packet
from tiresias_workstation.application.orc_capture import OrcCapture
from test_orc import frame


def _leftovers(directory: Path, keep: set[str]) -> list[str]:
    """Return names in ``directory`` that are neither expected nor in ``keep``."""
    return sorted(entry.name for entry in directory.iterdir() if entry.name not in keep)


class AtomicDestinationTest(unittest.TestCase):
    """The helper publishes a file only after the whole write succeeded."""

    def setUp(self) -> None:
        """Provide a scratch directory for each case."""
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.directory = Path(self._directory.name)

    def test_success_replaces_destination(self) -> None:
        """A completed write replaces the old content and leaves no temporary file."""
        target = self.directory / "out.bin"
        target.write_bytes(b"old")
        with atomic_destination(target) as temporary:
            self.assertNotEqual(temporary, target)
            temporary.write_bytes(b"new")
            self.assertEqual(target.read_bytes(), b"old")
        self.assertEqual(target.read_bytes(), b"new")
        self.assertEqual(_leftovers(self.directory, {"out.bin"}), [])

    def test_failure_keeps_destination_and_removes_temporary(self) -> None:
        """An exception inside the block never touches the destination."""
        target = self.directory / "out.bin"
        target.write_bytes(b"old")
        with self.assertRaises(OSError):
            with atomic_destination(target) as temporary:
                temporary.write_bytes(b"partial")
                raise OSError("disk full")
        self.assertEqual(target.read_bytes(), b"old")
        self.assertEqual(_leftovers(self.directory, {"out.bin"}), [])

    def test_failure_without_destination_creates_nothing(self) -> None:
        """A failed first export leaves no half-written file behind."""
        target = self.directory / "new.bin"
        with self.assertRaises(OSError):
            with atomic_destination(target) as temporary:
                temporary.write_bytes(b"partial")
                raise OSError("disk full")
        self.assertEqual(_leftovers(self.directory, set()), [])

    def test_body_that_writes_nothing_is_an_error(self) -> None:
        """Forgetting to write is reported instead of silently keeping old data."""
        target = self.directory / "out.bin"
        target.write_bytes(b"old")
        with self.assertRaises(OSError):
            with atomic_destination(target):
                pass
        self.assertEqual(target.read_bytes(), b"old")


class CaptureSaveAtomicityTest(unittest.TestCase):
    """A write error while saving a take must not damage an earlier file."""

    def setUp(self) -> None:
        """Hold one stopped take and a scratch directory."""
        self.capture = OrcCapture()
        self.addCleanup(self.capture.close)
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.directory = Path(self._directory.name)
        self.capture.begin_recording()
        self.capture.ingest(decode_orc_packet(frame(0, emg=True, imu=True)))
        self.capture.ingest(decode_orc_packet(frame(2, emg=True, imu=True)))
        self.capture.stop_recording()

    def test_wav_write_error_keeps_existing_file_and_take(self) -> None:
        """A failure while writing frames leaves the old WAV readable."""
        target = self.directory / "take.wav"
        with wave.open(str(target), "wb") as old:
            old.setnchannels(1)
            old.setsampwidth(1)
            old.setframerate(2000)
            old.writeframes(b"\x80" * 10)
        before = target.read_bytes()
        with patch.object(wave.Wave_write, "writeframesraw", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.capture.save_wav(target)
        self.assertEqual(target.read_bytes(), before)
        self.assertEqual(_leftovers(self.directory, {"take.wav"}), [])
        self.assertTrue(self.capture.snapshot().unsaved)

    def test_mat_write_error_keeps_existing_file_and_take(self) -> None:
        """A failure while writing the .mat leaves the old file byte for byte."""
        target = self.directory / "take.mat"
        target.write_bytes(b"previous good session")

        def partial_then_fail(output, *_args, **_kwargs) -> None:
            output.write(b"truncated")
            raise OSError("disk full")

        with patch("scipy.io.savemat", side_effect=partial_then_fail):
            with self.assertRaises(OSError):
                self.capture.save_mat(target)
        self.assertEqual(target.read_bytes(), b"previous good session")
        self.assertEqual(_leftovers(self.directory, {"take.mat"}), [])
        self.assertTrue(self.capture.snapshot().unsaved)

    def test_successful_save_publishes_complete_files(self) -> None:
        """A normal save still produces readable output and clears the unsaved flag."""
        import scipy.io

        mat = self.directory / "take.mat"
        self.capture.save_mat(mat)
        self.assertIn("data_aligned", scipy.io.loadmat(str(mat)))
        self.assertEqual(_leftovers(self.directory, {"take.mat"}), [])
        self.assertFalse(self.capture.snapshot().unsaved)


if __name__ == "__main__":
    unittest.main()
