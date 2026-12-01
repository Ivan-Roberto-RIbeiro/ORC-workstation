"""Verify how the ORC webcam canvas draws frames, without opening any camera.

Frames are synthetic ``QImage`` objects and the widget is rendered off screen.
"""

from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication, QMessageBox

from tiresias_workstation.presentation.orc_webcam import OrcWebcamRecorder, _VideoFrameCanvas


class VideoFrameCanvasTest(unittest.TestCase):
    """Preview and playback share one canvas that mirrors only what is displayed."""

    @classmethod
    def setUpClass(cls) -> None:
        """Share one Qt application, as required before building widgets."""
        cls.app = QApplication.instance() or QApplication([])

    def test_frame_is_displayed_mirrored_and_source_is_untouched(self) -> None:
        """A red left half appears on the right while the offered image stays as it was."""
        frame = QImage(320, 180, QImage.Format.Format_RGB32)
        frame.fill(QColor("blue"))
        painter = QPainter(frame)
        painter.fillRect(0, 0, 160, 180, QColor("red"))
        painter.end()
        canvas = _VideoFrameCanvas("sem vídeo")
        # Wider than 16:9, so the frame is also centered between side bars.
        canvas.resize(400, 180)
        canvas.set_frame_image(frame)

        shown = canvas.grab().toImage()
        scale = shown.width() / canvas.width()

        def color(x: int) -> str:
            return shown.pixelColor(int(x * scale), int(90 * scale)).name()

        self.assertEqual((color(60), color(340)), ("#0000ff", "#ff0000"))
        self.assertEqual(frame.pixelColor(10, 90).name(), "#ff0000")


class _FakeMediaRecorder:
    """Stand-in for ``QMediaRecorder`` that writes a marker file when recording starts."""

    def __init__(self) -> None:
        """Remember the requested output and the number of recordings begun."""
        self.output: Path | None = None
        self.count = 0

    def setOutputLocation(self, url) -> None:
        """Store the local file the next recording should create."""
        self.output = Path(url.toLocalFile())

    def record(self) -> None:
        """Create a file whose content identifies which recording produced it."""
        self.count += 1
        self.output.write_bytes(f"VIDEO-{self.count}".encode())

    def stop(self) -> None:
        """Accept a stop request; nothing is buffered."""

    def deleteLater(self) -> None:
        """Mirror ``QObject.deleteLater`` used when the recorder is torn down."""


class WebcamTakeLifecycleTest(unittest.TestCase):
    """A video take belongs to exactly one sensor recording and is never reused."""

    @classmethod
    def setUpClass(cls) -> None:
        """Share one Qt application, as required before building widgets."""
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        """Build a recorder with a fake QtMultimedia recorder and no camera."""
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.directory = Path(self._directory.name)
        self.recorder = OrcWebcamRecorder()
        self.addCleanup(self.recorder.shutdown)
        self.recorder.show()
        self.fake = _FakeMediaRecorder()
        self.recorder._recorder = self.fake
        self.set_preview(True)

    def set_preview(self, on: bool) -> None:
        """Pretend the preview is on or off without opening any camera."""
        self.recorder.preview_btn.blockSignals(True)
        self.recorder.preview_btn.setChecked(on)
        self.recorder.preview_btn.blockSignals(False)
        self.recorder._preview_ready = on

    def record_and_stop(self) -> bool:
        """Run one start/stop cycle and return whether video recording began."""
        started = self.recorder.start_take()
        self.recorder.stop_take()
        return started

    def test_take_without_video_never_receives_previous_video(self) -> None:
        """A take recorded with the preview off must not get the earlier take's .mp4."""
        self.assertTrue(self.record_and_stop())
        first = self.recorder.save_take_alongside(self.directory / "first.mat")
        self.assertEqual(first.read_bytes(), b"VIDEO-1")

        self.set_preview(False)
        self.assertFalse(self.record_and_stop())
        self.assertIsNone(self.recorder.save_take_alongside(self.directory / "second.mat"))
        self.assertFalse((self.directory / "second.mp4").exists())

    def test_unsaved_video_is_dropped_when_next_take_has_no_video(self) -> None:
        """Starting a new take without video leaves nothing for the Dashboard to pick up."""
        self.assertTrue(self.record_and_stop())
        self.assertIsNotNone(self.recorder.latest_video_path())
        self.set_preview(False)
        self.assertFalse(self.recorder.start_take())
        self.assertIsNone(self.recorder.latest_video_path())

    def test_saved_video_from_older_take_is_not_offered_for_new_take(self) -> None:
        """The last saved .mp4 does not stand in for a new recording without video."""
        self.assertTrue(self.record_and_stop())
        self.recorder.save_take_alongside(self.directory / "first.mat")
        self.assertIsNotNone(self.recorder.latest_video_path())
        self.set_preview(False)
        self.assertFalse(self.recorder.start_take())
        self.assertIsNone(self.recorder.latest_video_path())

    def test_disabled_sync_also_clears_previous_take(self) -> None:
        """Turning video sync off must not leave the previous take attached."""
        self.assertTrue(self.record_and_stop())
        self.recorder.sync_checkbox.setChecked(False)
        self.assertFalse(self.recorder.start_take())
        self.assertIsNone(self.recorder.save_take_alongside(self.directory / "plain.mat"))

    def test_one_saved_take_is_not_copied_twice(self) -> None:
        """After saving, the temporary video is consumed and cannot be attached again."""
        self.assertTrue(self.record_and_stop())
        self.assertIsNotNone(self.recorder.save_take_alongside(self.directory / "a.mat"))
        self.assertIsNone(self.recorder.save_take_alongside(self.directory / "b.mat"))
        self.assertFalse((self.directory / "b.mp4").exists())

    def test_existing_video_is_kept_unless_user_confirms(self) -> None:
        """An unrelated .mp4 with the same name is replaced only after an explicit yes."""
        target = self.directory / "ferias.mp4"
        target.write_bytes(b"family holiday")
        self.assertTrue(self.record_and_stop())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            self.assertIsNone(self.recorder.save_take_alongside(self.directory / "ferias.mat"))
        self.assertEqual(target.read_bytes(), b"family holiday")

        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            saved = self.recorder.save_take_alongside(self.directory / "ferias.mat")
        self.assertEqual(saved, target)
        self.assertEqual(target.read_bytes(), b"VIDEO-1")

    def test_declined_overwrite_keeps_video_for_another_destination(self) -> None:
        """Saying no must not throw the recorded video away."""
        (self.directory / "ferias.mp4").write_bytes(b"family holiday")
        self.assertTrue(self.record_and_stop())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            self.assertIsNone(self.recorder.save_take_alongside(self.directory / "ferias.mat"))
        saved = self.recorder.save_take_alongside(self.directory / "other.mat")
        self.assertEqual(saved.read_bytes(), b"VIDEO-1")

    def test_video_never_replaces_the_sensor_file_itself(self) -> None:
        """A sensor file named ``.mp4`` is left alone rather than overwritten by the video."""
        sensor = self.directory / "dados.mp4"
        sensor.write_bytes(b"sensor data")
        self.assertTrue(self.record_and_stop())
        self.assertIsNone(self.recorder.save_take_alongside(sensor))
        self.assertEqual(sensor.read_bytes(), b"sensor data")

    def test_copy_failure_keeps_existing_video(self) -> None:
        """A write error while copying leaves the existing file intact."""
        target = self.directory / "ferias.mp4"
        target.write_bytes(b"family holiday")
        self.assertTrue(self.record_and_stop())

        def partial_copy(_source, destination, *args, **kwargs):
            Path(destination).write_bytes(b"VI")
            raise OSError("disk full")

        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
             patch.object(shutil, "copy2", side_effect=partial_copy):
            self.assertIsNone(self.recorder.save_take_alongside(self.directory / "ferias.mat"))
        self.assertEqual(target.read_bytes(), b"family holiday")
        self.assertEqual(sorted(p.name for p in self.directory.iterdir()), ["ferias.mp4"])
        self.assertIsNotNone(self.recorder.latest_video_path())


if __name__ == "__main__":
    unittest.main()
