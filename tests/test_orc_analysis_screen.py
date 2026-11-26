"""Exercise the ORC Dashboard layout offscreen, without BLE, camera or user settings."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

# The offscreen Windows backend ships no fonts and draws oversized boxes instead,
# which would invalidate the geometry checks. Must be set before QApplication exists.
if sys.platform == "win32":
    os.environ.setdefault(
        "QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))

import numpy as np
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QWidget

from tiresias_workstation.application.default_prescriptions import (
    create_default_prescription_services,
)
from tiresias_workstation.application.orc_ml_analyzer import (
    OrcAnalysisDataset,
    OrcLabeledSegment,
)
from tiresias_workstation.presentation.main_window import MainWindow
from tiresias_workstation.presentation.orc_analysis_screen import OrcAnalysisScreen
from tiresias_workstation.presentation.orc_webcam import OrcWebcamPlayer
from tiresias_workstation.presentation.theme import apply_light_theme
from test_device_discovery_screen import FakeController


class OrcDashboardTestCase(unittest.TestCase):
    """Isolate Qt, the theme and the Dashboard's persisted settings."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_light_theme(cls.app)

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        # The screen persists the class palette; keep it out of the real user settings.
        settings = patch(
            "tiresias_workstation.presentation.orc_analysis_screen.QSettings",
            side_effect=lambda *_args: QSettings(
                str(self.tmp / "settings.ini"), QSettings.Format.IniFormat),
        )
        settings.start()
        self.addCleanup(settings.stop)

    def window(self):
        """Build the main window over a fake controller; nothing scans."""
        workbench, catalog = create_default_prescription_services(self.tmp / "library")
        window = MainWindow(FakeController(), catalog, workbench)
        self.addCleanup(window.close)
        return window


class HeaderVisibilityTests(OrcDashboardTestCase):
    def test_header_hidden_only_on_dashboard(self):
        window = self.window()
        window._orc_analysis_button.click()
        self.assertTrue(window._connection_header.isHidden())
        window._devices_button.click()
        self.assertFalse(window._connection_header.isHidden())


class VideoPlayerStateTests(OrcDashboardTestCase):
    def player(self):
        """Return a player whose multimedia backend is a fake, so none is started."""
        player = OrcWebcamPlayer()
        self.addCleanup(player.deleteLater)
        player._player = MagicMock()
        player._player.duration.return_value = 0
        return player

    def test_player_reports_video_state(self):
        player = self.player()
        seen = []
        player.video_changed.connect(seen.append)
        self.assertFalse(player.load_video(self.tmp / "missing.mp4"))
        empty = self.tmp / "empty.mp4"
        empty.touch()
        self.assertFalse(player.load_video(empty))
        video = self.tmp / "take.mp4"
        video.write_bytes(b"x")
        self.assertTrue(player.load_video(video))
        self.assertTrue(player.has_video())
        player.clear_video()
        self.assertFalse(player.has_video())
        self.assertEqual(seen, [True, False])

    def test_player_pause_stops_playback(self):
        player = self.player()
        player.pause()
        player._player.pause.assert_called_once()


class DashboardLayoutTests(OrcDashboardTestCase):
    def screen(self):
        """Build a standalone Dashboard with no live session behind it."""
        screen = OrcAnalysisScreen()
        self.addCleanup(screen.deleteLater)
        return screen

    @staticmethod
    def dataset(name="teste.mat", segments=()):
        """Return a synthetic 10 s recording with all channels at 100 Hz."""
        t_s = np.arange(1000, dtype=np.float64) / 100.0
        wave = np.sin(t_s * 7.0).astype(np.float32) * 40.0
        return OrcAnalysisDataset(
            name=name, profile="ECO", mic_rate_hz=100, semg_rate_hz=100, imu_rate_hz=50,
            mic_bits=8, semg_bits=12, t_s=t_s, mic=wave, semg_ch1=wave, semg_ch2=wave,
            pitch_deg=wave, roll_deg=wave, yaw_deg=wave, mic_rms_env=np.abs(wave),
            semg1_rms_env=np.abs(wave), semg2_rms_env=np.abs(wave), imu_vel_env=np.abs(wave),
            segments=list(segments),
        )

    def assert_no_overlap(self, page):
        """Check that visible sibling widgets under ``page`` are neither crossed nor squeezed."""
        for parent in (page, *page.findChildren(QWidget)):
            if isinstance(parent, QAbstractScrollArea) or parent.layout() is None:
                continue
            if not parent.isVisible():
                continue
            children = [
                child for child in parent.findChildren(
                    QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
                if child.isVisible() and not child.isWindow()
            ]
            for index, child in enumerate(children):
                self.assertGreaterEqual(
                    child.height(), child.minimumSizeHint().height(),
                    f"{type(child).__name__} squeezed")
                for other in children[index + 1:]:
                    self.assertFalse(
                        child.geometry().intersects(other.geometry()),
                        f"{type(child).__name__} overlaps {type(other).__name__}")

    def test_tabs_and_events_table(self):
        screen = self.screen()
        self.assertEqual(
            [screen.tabs.tabText(i) for i in range(screen.tabs.count())],
            ["Revisar", "Eventos", "Machine Learning", "Exportar"])
        self.assertTrue(screen.tabs.widget(1).isAncestorOf(screen.feature_table))

    def test_double_click_on_event_returns_to_review(self):
        screen = self.screen()
        screen._apply_dataset(
            self.dataset(segments=[OrcLabeledSegment(1.0, 2.0, "Repouso")]), None)
        screen.tabs.setCurrentIndex(1)
        screen.feature_table.cellDoubleClicked.emit(0, 0)
        self.assertEqual(screen.tabs.currentIndex(), 0)
        self.assertEqual(screen.timeline.current_selection(), (1.0, 2.0))

    def test_remove_acts_on_label_clicked_in_timeline(self):
        screen = self.screen()
        screen._apply_dataset(self.dataset(segments=[
            OrcLabeledSegment(1.0, 2.0, "Repouso"),
            OrcLabeledSegment(3.0, 4.0, "Repouso")]), None)
        screen.timeline.segment_selected.emit(1)
        screen.delete_label_button.click()
        self.assertEqual([s.start_s for s in screen._dataset.segments], [1.0])

    def test_video_panel_closed_by_default_and_toggles(self):
        screen = self.screen()
        self.assertTrue(screen.video_player.isHidden())
        self.assertEqual(screen.video_toggle_button.text(), "🎬 Vídeo")
        screen.video_player.video_changed.emit(True)
        self.assertTrue(screen.video_player.isHidden())
        self.assertEqual(screen.video_toggle_button.text(), "🎬 Vídeo ●")
        screen.video_toggle_button.click()
        self.assertFalse(screen.video_player.isHidden())
        with patch.object(screen.video_player, "pause") as pause:
            screen.video_toggle_button.click()
        pause.assert_called_once()
        self.assertTrue(screen.video_player.isHidden())
        screen.video_player.video_changed.emit(False)
        self.assertEqual(screen.video_toggle_button.text(), "🎬 Vídeo")

    def test_minimum_window_geometry(self):
        window = self.window()
        window._orc_analysis_button.click()
        screen = window.orc_analysis_screen
        screen._apply_dataset(
            self.dataset(name="gravacao_" * 20 + ".mat",
                         segments=[OrcLabeledSegment(1.0, 2.0, "Repouso")]), None)
        window.resize(960, 680)
        window.show()
        preview = os.environ.get("TIRESIAS_UI_PREVIEW_DIR")
        for opened in (False, True):
            screen.video_toggle_button.setChecked(opened)
            self.app.processEvents()
            if preview:
                Path(preview).mkdir(parents=True, exist_ok=True)
                name = "dashboard-video.png" if opened else "dashboard-closed.png"
                self.assertTrue(window.grab().save(str(Path(preview) / name)))
            self.assertEqual((window.width(), window.height()), (960, 680))
            self.assertGreaterEqual(screen.timeline.height(), 300)
            self.assert_no_overlap(screen.tabs.widget(0))
        # The scrub slider has to stay draggable in the narrowest video panel.
        self.assertGreaterEqual(screen.video_player.position_slider.width(), 90)


if __name__ == "__main__":
    unittest.main()
