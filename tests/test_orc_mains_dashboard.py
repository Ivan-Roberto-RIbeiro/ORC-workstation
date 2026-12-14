"""Verify the Dashboard's mains removal with synthetic clipped hum, fully offline."""

import math
import unittest

import numpy as np

from helpers.qt_app import qt_app
from tiresias_workstation.application.orc_ml_analyzer import OrcAnalysisDataset
from tiresias_workstation.application.orc_semg_filter import remove_mains
from tiresias_workstation.presentation.orc_analysis_widgets import TimelineWidget

RATE = 2000


def seconds(duration: float = 4.0) -> np.ndarray:
    """Return a time axis in seconds sampled at ``RATE`` Hz."""
    return np.arange(int(duration * RATE)) / RATE


def clipped_hum(t: np.ndarray) -> np.ndarray:
    """Return 60 Hz hum cut off asymmetrically, like a saturated PCM12 capture."""
    return np.clip(900 + 3000 * np.sin(2 * math.pi * 60 * t), -900, 2047)


def recording() -> OrcAnalysisDataset:
    """Return a four-second dataset whose sEMG is clipped mains hum."""
    t = seconds()
    zeros = np.zeros(len(t), dtype=np.float32)
    hum = clipped_hum(t).astype(np.float32)
    return OrcAnalysisDataset("teste", "UART_V6", RATE, 1500, 50, 8, 12, t, zeros, hum, zeros.copy(),
                              zeros, zeros, zeros, zeros, np.abs(hum), zeros, zeros)


def middle_rms(values: np.ndarray) -> float:
    """Return the RMS away from the edges."""
    return float(np.sqrt(np.mean(values[RATE:-RATE] ** 2)))


class RemoveMainsTests(unittest.TestCase):
    """Offset, 60 Hz and its harmonics go away; other content stays."""

    def test_removes_clipped_hum_with_offset_and_harmonics(self) -> None:
        hum = clipped_hum(seconds())
        self.assertLess(middle_rms(remove_mains(hum, RATE, 750)), 0.03 * middle_rms(hum))

    def test_keeps_content_between_harmonics(self) -> None:
        tone = 500 * np.sin(2 * math.pi * 95 * seconds())
        self.assertAlmostEqual(middle_rms(remove_mains(tone, RATE, 750)), 500 / math.sqrt(2), delta=15)

    def test_keeps_length_and_input_untouched(self) -> None:
        hum = clipped_hum(seconds(0.02))
        original = hum.copy()
        self.assertEqual(len(remove_mains(hum, RATE, 750)), len(hum))
        np.testing.assert_array_equal(hum, original)
        self.assertEqual(len(remove_mains(np.zeros(0), RATE, 750)), 0)


class TimelineDisplayTests(unittest.TestCase):
    """The timeline can draw filtered sEMG without changing the dataset."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = qt_app()

    def test_override_changes_only_the_drawing_and_is_dropped_with_the_dataset(self) -> None:
        dataset = recording()
        original = dataset.semg_ch1.copy()
        timeline = TimelineWidget()
        timeline.set_dataset(dataset)
        full_range = timeline._ranges[1]
        quiet = np.zeros_like(dataset.semg_ch1)
        timeline.set_semg_display((quiet, quiet, quiet, quiet))
        self.assertEqual(timeline._ranges[1], 100.0)
        self.assertIs(timeline._semg_series()[0], quiet)
        np.testing.assert_array_equal(dataset.semg_ch1, original)
        timeline.set_semg_display(None)
        self.assertEqual(timeline._ranges[1], full_range)
        timeline.set_semg_display((quiet, quiet, quiet, quiet))
        timeline.set_dataset(dataset)
        self.assertIs(timeline._semg_series()[0], dataset.semg_ch1)


if __name__ == "__main__":
    unittest.main()
