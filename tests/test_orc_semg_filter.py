"""Verify the adjustable sEMG band-pass used for the live plot, fully offline.

Signals are synthetic and the Qt widgets are driven offscreen; no device,
serial port or user settings are touched.
"""

import math
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QSettings

from helpers.qt_app import qt_app
from tiresias_workstation.application import orc_semg_filter
from tiresias_workstation.application.orc_controller import OrcController
from tiresias_workstation.application.orc_semg_filter import bandpass_samples, effective_band, filter_samples
from tiresias_workstation.presentation.orc_screen import OrcScreen
from tiresias_workstation.presentation.orc_semg_filter_panel import OrcSemgFilterPanel

RATE = 1500


def tone(hz: float, amplitude: float = 1000.0, offset: float = 0.0, seconds: float = 2.0) -> tuple[float, ...]:
    """Return a sine in PCM units sampled at ``RATE`` Hz."""
    t = np.arange(int(seconds * RATE)) / RATE
    return tuple(offset + amplitude * np.sin(2 * math.pi * hz * t))


def settled_rms(values) -> float:
    """Return the RMS of the second half, after the start-up transient."""
    tail = np.asarray(values)[len(values) // 2:]
    return float(np.sqrt(np.mean(tail ** 2)))


class BandpassTests(unittest.TestCase):
    """The filter keeps the selected band and removes offset and out-of-band tones."""

    def test_keeps_in_band_and_rejects_out_of_band(self) -> None:
        reference = 1000 / math.sqrt(2)
        self.assertAlmostEqual(settled_rms(bandpass_samples(tone(100), RATE, 20, 450)), reference, delta=15)
        self.assertLess(settled_rms(bandpass_samples(tone(2), RATE, 20, 450)), 0.02 * reference)
        self.assertLess(settled_rms(bandpass_samples(tone(600), RATE, 20, 200)), 0.02 * reference)

    def test_constant_offset_gives_zero_without_start_transient(self) -> None:
        output = bandpass_samples((1500.0,) * 600, RATE, 20, 450)
        self.assertLess(max(abs(v) for v in output), 1e-6)

    def test_gaps_stay_gaps_and_segments_are_filtered_separately(self) -> None:
        nan = float("nan")
        samples = (500.0,) * 100 + (nan,) * 10 + (-700.0,) * 100
        output = bandpass_samples(samples, RATE, 20, 450)
        self.assertEqual(len(output), len(samples))
        self.assertTrue(all(math.isnan(v) for v in output[100:110]))
        self.assertLess(max(abs(v) for v in output[:100] + output[110:]), 1e-6)

    def test_empty_input(self) -> None:
        self.assertEqual(bandpass_samples((), RATE, 20, 450), ())

    def test_upper_edge_is_limited_below_nyquist(self) -> None:
        self.assertEqual(effective_band(1500, 20, 450), (20, 450))
        self.assertEqual(effective_band(500, 20, 450), (20, 249))
        self.assertIsNone(effective_band(250, 200, 450))
        self.assertIsNone(effective_band(1500, 300, 300))


class NotchTests(unittest.TestCase):
    """The 60 Hz notch removes the mains tone without a visible start-up transient."""

    def test_removes_mains_from_the_first_sample_on(self) -> None:
        for phase in (0.0, 1.3):
            mains = tuple(300 + 1000 * np.sin(2 * math.pi * 60 * np.arange(3000) / RATE + phase))
            output = np.asarray(filter_samples(mains, RATE, notch=True))
            self.assertLess(float(np.max(np.abs(output - 300))), 20, phase)

    def test_keeps_neighbouring_frequencies_and_offset(self) -> None:
        reference = 1000 / math.sqrt(2)
        for hz in (40, 100, 180):
            self.assertAlmostEqual(settled_rms(filter_samples(tone(hz), RATE, notch=True)), reference,
                                   delta=20, msg=hz)
        flat = filter_samples((700.0,) * 600, RATE, notch=True)
        self.assertLess(max(abs(v - 700) for v in flat), 1e-6)

    def test_combines_with_the_band_and_keeps_gaps(self) -> None:
        nan = float("nan")
        samples = tone(60, offset=500) + (nan,) * 10 + tone(60, offset=-200, seconds=0.05)
        output = np.asarray(filter_samples(samples, RATE, band=(20, 450), notch=True))
        self.assertEqual(len(output), len(samples))
        self.assertTrue(np.all(np.isnan(output[3000:3010])))
        self.assertLess(settled_rms(output[:3000]), 10)
        self.assertTrue(np.all(np.isfinite(output[3010:])))

    def test_without_any_stage_returns_the_input(self) -> None:
        samples = tone(60)
        self.assertIs(filter_samples(samples, RATE), samples)

    def test_rate_that_cannot_hold_the_notch_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            filter_samples(tone(10), 100, notch=True)


class LibraryLoadingTests(unittest.TestCase):
    """Loading SciPy takes seconds, so it must not run on the calling thread."""

    def test_first_request_loads_on_another_thread_and_only_once(self) -> None:
        release, names = threading.Event(), []

        def slow_import() -> None:
            names.append(threading.current_thread().name)
            release.wait(5)

        loader = orc_semg_filter.LibraryLoader(slow_import)
        self.assertEqual(loader.request(), "loading")
        self.assertEqual(loader.request(), "loading")
        release.set()
        loader.wait(5)
        self.assertEqual(loader.request(), "ready")
        self.assertEqual(len(names), 1)
        self.assertNotEqual(names[0], threading.current_thread().name)

    def test_failed_load_is_reported_and_not_retried(self) -> None:
        calls = []

        def broken_import() -> None:
            calls.append(1)
            raise ImportError("sem scipy")

        loader = orc_semg_filter.LibraryLoader(broken_import)
        with self.assertLogs(orc_semg_filter.__name__, "ERROR"):
            loader.request()
            loader.wait(5)
        self.assertEqual(loader.request(), "failed")
        self.assertEqual(len(calls), 1)


class FilterPanelTests(unittest.TestCase):
    """The controls choose the band and leave the samples untouched while disabled."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = qt_app()

    def test_disabled_by_default_and_passes_samples_through(self) -> None:
        panel = OrcSemgFilterPanel()
        samples = tone(2)
        self.assertFalse(panel.enabled_check.isChecked())
        self.assertEqual((panel.low.value(), panel.high.value()), (20, 450))
        values, suffix = panel.process(samples, RATE)
        self.assertIs(values, samples)
        self.assertEqual(suffix, "")

    def test_shows_raw_while_the_library_loads_or_fails(self) -> None:
        panel = OrcSemgFilterPanel()
        panel.enabled_check.setChecked(True)
        samples = tone(2)
        for state, suffix in (("loading", " · carregando o filtro (mostrando bruto)"),
                              ("failed", " · filtro indisponível (mostrando bruto)")):
            with patch.object(orc_semg_filter.SCIPY_LOADER, "request", return_value=state):
                values, text = panel.process(samples, RATE)
            self.assertIs(values, samples)
            self.assertEqual(text, suffix)

    def test_enabled_filters_and_names_the_band(self) -> None:
        orc_semg_filter.SCIPY_LOADER.request()
        orc_semg_filter.SCIPY_LOADER.wait(60)
        panel = OrcSemgFilterPanel()
        panel.enabled_check.setChecked(True)
        panel.low.setValue(30)
        panel.high.setValue(400)
        values, suffix = panel.process(tone(2), RATE)
        self.assertLess(settled_rms(values), 20)
        self.assertEqual(suffix, " · passa-banda 30–400 Hz")

    def test_impossible_band_shows_raw_and_says_why(self) -> None:
        panel = OrcSemgFilterPanel()
        panel.enabled_check.setChecked(True)
        panel.low.setValue(300)
        panel.high.setValue(200)
        samples = tone(2)
        values, suffix = panel.process(samples, RATE)
        self.assertIs(values, samples)
        self.assertEqual(suffix, " · filtro inválido (mostrando bruto)")


class NotchPanelTests(unittest.TestCase):
    """The notch has its own switch, usable alone or together with the band-pass."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = qt_app()
        orc_semg_filter.SCIPY_LOADER.request()
        orc_semg_filter.SCIPY_LOADER.wait(60)

    def test_notch_alone_and_with_the_band(self) -> None:
        panel = OrcSemgFilterPanel()
        self.assertFalse(panel.notch_check.isChecked())
        panel.notch_check.setChecked(True)
        values, suffix = panel.process(tone(60, offset=400), RATE)
        self.assertEqual(suffix, " · notch 60 Hz")
        self.assertAlmostEqual(float(np.mean(values)), 400, delta=5)
        panel.enabled_check.setChecked(True)
        values, suffix = panel.process(tone(60, offset=400), RATE)
        self.assertEqual(suffix, " · passa-banda 20–450 Hz · notch 60 Hz")
        self.assertLess(settled_rms(values), 10)

    def test_notch_still_applies_when_the_band_is_impossible(self) -> None:
        panel = OrcSemgFilterPanel()
        panel.notch_check.setChecked(True)
        panel.enabled_check.setChecked(True)
        panel.low.setValue(300)
        panel.high.setValue(200)
        values, suffix = panel.process(tone(60), RATE)
        self.assertEqual(suffix, " · passa-banda inválido · notch 60 Hz")
        self.assertLess(settled_rms(values), 10)


class ScreenIntegrationTests(unittest.TestCase):
    """The sEMG page owns the controls."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = qt_app()

    def test_controls_are_shown_only_on_semg_and_configuration_pages(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        controller = OrcController()
        self.addCleanup(controller.shutdown)
        settings = QSettings(str(Path(directory.name) / "settings.ini"), QSettings.Format.IniFormat)
        with patch("tiresias_workstation.presentation.orc_screen.QSettings", return_value=settings):
            screen = OrcScreen(controller)
        self.addCleanup(screen.shutdown)
        self.addCleanup(screen.close)
        for page, shown in (("semg", True), ("configuration", True), ("mic", False), ("imu", False)):
            screen.show_page(page)
            self.assertEqual(not screen.semg_filter.isHidden(), shown, page)


if __name__ == "__main__":
    unittest.main()
