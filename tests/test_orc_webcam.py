"""Verify how the ORC webcam canvas draws frames, without opening any camera.

Frames are synthetic ``QImage`` objects and the widget is rendered off screen.
"""

import unittest

from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from tiresias_workstation.presentation.orc_webcam import _VideoFrameCanvas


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


if __name__ == "__main__":
    unittest.main()
