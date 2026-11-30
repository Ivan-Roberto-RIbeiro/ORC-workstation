"""Exercise Dashboard playback and timeline scrolling with a fake audio helper and clock."""

from unittest.mock import MagicMock, patch
import unittest

import numpy as np
from PySide6.QtCore import QObject, Signal

from tiresias_workstation.application.orc_ml_analyzer import OrcLabeledSegment
from tiresias_workstation.presentation.orc_playback import OrcPlayback, playback_pcm8
from tiresias_workstation.presentation.orc_webcam import OrcWebcamPlayer
import test_orc_analysis_screen as dashboard


class FakeAudio(QObject):
    """Record what the playback sends instead of opening an audio device."""

    failed = Signal(str)
    opened = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rate = None
        self.chunks = []
        self.stops = 0
        self.gain = 1.0

    def start(self, device_id=None, *, source_rate=2000):
        self.rate = source_rate
        return True

    def feed(self, samples):
        self.chunks.append(samples)

    def stop(self):
        self.stops += 1


class Clock:
    """Provide a manually advanced monotonic time in seconds."""

    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class PcmConversionTests(unittest.TestCase):
    def test_scales_bit_depth_to_pcm8_and_clips(self):
        mic = np.array([1600.0, -1600.0, 5000.0, -5000.0], dtype=np.float32)
        samples, rate = playback_pcm8(mic, 2000, 12)
        self.assertEqual(rate, 2000)
        self.assertEqual(samples.tolist(), [100, -100, 127, -128])

    def test_unsupported_rate_is_resampled_to_4000_hz(self):
        samples, rate = playback_pcm8(np.zeros(800, dtype=np.float32), 8000, 8)
        self.assertEqual((rate, len(samples)), (4000, 400))


class PlaybackTests(dashboard.OrcDashboardTestCase):
    def playback(self):
        clock = Clock()
        playback = OrcPlayback(audio=FakeAudio(), clock=clock)
        self.addCleanup(playback.stop)
        self.positions, self.states, self.messages = [], [], []
        playback.position_changed.connect(self.positions.append)
        playback.playing_changed.connect(self.states.append)
        playback.message.connect(self.messages.append)
        return playback, playback._audio, clock

    def test_sound_and_cursor_advance_together_after_the_device_opens(self):
        playback, audio, clock = self.playback()
        samples = (np.arange(20000) % 100).astype(np.int8)
        playback.play(samples, 2000, 1.0, 3.0)
        clock.now += 2.0  # opening the device must not consume the recording
        playback.tick()
        self.assertEqual((audio.rate, audio.chunks, playback.position_s), (2000, [], 1.0))
        audio.opened.emit("speakers")
        for _ in range(25):
            clock.now += 0.02
            playback.tick()
        self.assertAlmostEqual(playback.position_s, 1.5)
        sent = [value for chunk in audio.chunks for value in chunk]
        self.assertEqual(sent, samples[2000:2000 + len(sent)].tolist())
        self.assertTrue(1000 <= len(sent) <= 1200, len(sent))
        self.assertLessEqual(max(map(len, audio.chunks)), 400)

    def test_stops_at_the_end_of_the_range(self):
        playback, audio, clock = self.playback()
        playback.play(np.zeros(2000, dtype=np.int8), 2000, 0.0, 0.5)
        audio.opened.emit("speakers")
        for _ in range(50):
            clock.now += 0.02
            playback.tick()
        self.assertFalse(playback.is_playing)
        self.assertEqual(self.states, [True, False])
        self.assertEqual(self.positions[-1], 0.5)
        self.assertEqual(sum(map(len, audio.chunks)), 1000)
        self.assertGreaterEqual(audio.stops, 1)

    def test_cursor_keeps_moving_when_audio_fails(self):
        playback, audio, clock = self.playback()
        playback.play(np.zeros(4000, dtype=np.int8), 2000, 0.0, 2.0)
        audio.failed.emit("no output")
        clock.now += 0.5
        playback.tick()
        self.assertAlmostEqual(playback.position_s, 0.5)
        self.assertIn("no output", self.messages[-1])
        self.assertEqual(audio.chunks, [])


class DashboardPlaybackTests(dashboard.OrcDashboardTestCase):
    def setUp(self):
        super().setUp()
        self.clock = Clock()
        for target, value in (
            ("tiresias_workstation.presentation.orc_playback.OrcAudio", FakeAudio),
            ("tiresias_workstation.presentation.orc_playback.time.monotonic", self.clock),
        ):
            patcher = patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def screen(self, segments=()):
        screen = dashboard.DashboardLayoutTests.screen(self)
        screen._apply_dataset(dashboard.DashboardLayoutTests.dataset(segments=segments), None)
        return screen

    def run_for(self, screen, seconds):
        """Open the fake device if needed and advance playback by ``seconds``."""
        screen.playback._audio.opened.emit("speakers")
        for _ in range(round(seconds / 0.02)):
            self.clock.now += 0.02
            screen.playback.tick()

    def test_play_needs_a_recording(self):
        screen = dashboard.DashboardLayoutTests.screen(self)
        self.assertFalse(screen.play_button.isEnabled())

    def test_play_pause_and_resume_move_the_cursor(self):
        screen = self.screen()
        screen.timeline.time_picked.emit(2.0)
        screen.play_button.click()
        self.assertEqual(screen.play_button.text(), "⏸ Pausar")
        self.run_for(screen, 1.0)
        self.assertAlmostEqual(screen.timeline._cursor_s, 3.0)
        screen.play_button.click()
        self.assertEqual(screen.play_button.text(), "▶ Play")
        self.assertFalse(screen.playback.is_playing)
        screen.play_button.click()
        self.run_for(screen, 0.5)
        self.assertAlmostEqual(screen.timeline._cursor_s, 3.5)

    def test_play_covers_only_the_selected_range(self):
        screen = self.screen(segments=[OrcLabeledSegment(4.0, 4.5, "Repouso")])
        screen.timeline.set_active_segment(0)
        screen.play_button.click()
        self.run_for(screen, 2.0)
        self.assertFalse(screen.playback.is_playing)
        self.assertAlmostEqual(screen.timeline._cursor_s, 4.5)

    def test_new_pick_new_recording_and_leaving_the_page_stop_playback(self):
        screen = self.screen()
        screen.play_button.click()
        screen.timeline.time_picked.emit(5.0)
        self.assertFalse(screen.playback.is_playing)
        screen.play_button.click()
        screen._apply_dataset(dashboard.DashboardLayoutTests.dataset(), None)
        self.assertFalse(screen.playback.is_playing)
        screen.show()
        screen.play_button.click()
        screen.hide()
        self.assertFalse(screen.playback.is_playing)

    def test_open_video_follows_playback(self):
        screen = self.screen()
        screen.video_toggle_button.setChecked(True)
        player = screen.video_player
        with patch.object(player, "has_video", return_value=True), \
                patch.object(player, "play_from") as play_from, \
                patch.object(player, "pause") as pause:
            screen.timeline.time_picked.emit(2.0)
            pause.reset_mock()
            screen.play_button.click()
            play_from.assert_called_once_with(2.0)
            self.run_for(screen, 0.5)
            # The video clock must not fight the audio cursor.
            player.position_changed.emit(9.0)
            self.assertAlmostEqual(screen.timeline._cursor_s, 2.5)
            screen.play_button.click()
            pause.assert_called()

    def test_scrollbar_drags_a_zoomed_timeline(self):
        screen = self.screen()
        bar, timeline = screen.timeline_scrollbar, screen.timeline
        self.assertFalse(bar.isEnabled())
        timeline.zoom(0.2, pivot_s=0.0)
        self.assertTrue(bar.isEnabled())
        self.assertEqual((bar.maximum(), bar.pageStep()), (8000, 2000))
        bar.setValue(3000)
        np.testing.assert_allclose(timeline.view(), (3.0, 5.0))
        timeline.set_cursor(9.5)
        self.assertGreater(bar.value(), 3000)
        screen.reset_zoom_button.click()
        self.assertFalse(bar.isEnabled())

    def test_scrollbar_resets_when_the_new_recording_matches_the_old_zoom(self):
        screen = self.screen()
        screen.timeline.zoom(0.5, pivot_s=0.0)
        shorter = dashboard.DashboardLayoutTests.dataset()
        for name in ("t_s", "mic", "semg_ch1", "semg_ch2", "pitch_deg", "roll_deg", "yaw_deg",
                     "mic_rms_env", "semg1_rms_env", "semg2_rms_env", "imu_vel_env"):
            setattr(shorter, name, getattr(shorter, name)[:500])
        screen._apply_dataset(shorter, None)
        self.assertFalse(screen.timeline_scrollbar.isEnabled())

    def test_moving_the_cursor_does_not_redraw_the_signals(self):
        screen = self.screen(segments=[OrcLabeledSegment(1.0, 2.0, "Repouso")])
        timeline = screen.timeline
        timeline.resize(700, 360)
        with patch.object(timeline, "_paint_static", wraps=timeline._paint_static) as render:
            for step in range(5):
                timeline.set_cursor(4.0 + step * 0.1)
                image = timeline.grab().toImage()
            self.assertEqual(render.call_count, 1)
            x = round(timeline._t_to_x(4.4) * image.devicePixelRatio())
            column = [image.pixelColor(x + dx, image.height() // 2) for dx in (-1, 0, 1)]
            self.assertTrue(any(c.red() > 180 and c.green() < 110 for c in column))
            # Anything else that changes the picture renders it again.
            screen._dataset.segments[0].end_s = 3.0
            timeline.grab()
            timeline.zoom(0.5, pivot_s=4.0)
            timeline.grab()
            timeline.clear_selection()
            timeline.set_active_segment(0)
            timeline.grab()
            timeline.resize(650, 360)
            timeline.grab()
            self.assertEqual(render.call_count, 5)

    def test_video_buttons_are_disabled_without_a_video(self):
        player = OrcWebcamPlayer()
        self.addCleanup(player.deleteLater)
        buttons = (player.play_segment_btn, player.play_all_btn, player.pause_btn)
        self.assertFalse(any(button.isEnabled() for button in buttons))
        player._player = MagicMock()
        player._player.duration.return_value = 0
        video = self.tmp / "take.mp4"
        video.write_bytes(b"x")
        player.load_video(video)
        self.assertTrue(all(button.isEnabled() for button in buttons))


if __name__ == "__main__":
    unittest.main()
