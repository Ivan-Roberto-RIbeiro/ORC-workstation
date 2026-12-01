"""Cover label sidecars, label selection, live-session metadata, .mat/.h I/O and numeric input.

Everything runs offscreen with synthetic data; no device, camera or user settings are touched.
"""

import json
from pathlib import Path
import re
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QLocale
from PySide6.QtWidgets import QApplication, QMessageBox

from tiresias_workstation.application.orc_ml_analyzer import (
    FEATURE_SPECS,
    OrcLabeledSegment,
    OrcMLReport,
    export_ml_c_header,
    load_mat_dataset,
    quarantine_segment_labels,
    read_segment_labels,
)
from tiresias_workstation.presentation.main_window import MainWindow
from tiresias_workstation.presentation.numeric_input import LenientDoubleSpinBox
from tiresias_workstation.presentation.orc_analysis_screen import OrcAnalysisScreen
from test_orc_analysis_screen import DashboardLayoutTests, OrcDashboardTestCase


def _sidecar(segments, classes=None) -> str:
    """Return the JSON text of a well-formed labels sidecar."""
    return json.dumps({
        "version": 1,
        "classes": classes or {"Repouso": "#22c55e"},
        "segments": [{"start_s": a, "end_s": b, "label": label} for a, b, label in segments],
    })


class ReadSegmentLabelsTest(unittest.TestCase):
    """A sidecar is either absent, valid, or reported as invalid, never silently empty."""

    def setUp(self) -> None:
        """Provide a scratch directory."""
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.path = Path(self._directory.name) / "take.labels.json"

    def test_missing_file_is_none(self) -> None:
        """No sidecar means nothing was ever labeled."""
        self.assertIsNone(read_segment_labels(self.path))

    def test_valid_file_round_trips(self) -> None:
        """A good sidecar returns its segments and classes."""
        self.path.write_text(_sidecar([(1.0, 2.0, "Repouso")]), encoding="utf-8")
        segments, classes = read_segment_labels(self.path)
        self.assertEqual([(s.start_s, s.end_s, s.label) for s in segments], [(1.0, 2.0, "Repouso")])
        self.assertEqual(classes, {"Repouso": "#22c55e"})

    def test_valid_file_without_segments_is_not_none(self) -> None:
        """An empty list is a real answer: the user deleted every label."""
        self.path.write_text(_sidecar([]), encoding="utf-8")
        self.assertEqual(read_segment_labels(self.path)[0], [])

    def test_unreadable_or_malformed_content_raises(self) -> None:
        """Truncated JSON, wrong types and non-finite numbers are reported, not ignored."""
        good = _sidecar([(1.0, 2.0, "A"), (3.0, 4.0, "B")])
        cases = {
            "truncated": good[: len(good) // 2],
            "root list": "[]",
            "root null": "null",
            "classes list": json.dumps({"classes": [1, 2], "segments": []}),
            "segments null": json.dumps({"classes": {}, "segments": None}),
            "segments number": json.dumps({"classes": {}, "segments": 5}),
            "infinite end": '{"classes": {}, "segments": [{"start_s": 1, "end_s": 1e999, "label": "A"}]}',
            "string time": json.dumps({"classes": {}, "segments": [{"start_s": "x", "end_s": 2, "label": "A"}]}),
            "item not object": json.dumps({"classes": {}, "segments": [3]}),
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.path.write_text(text, encoding="utf-8")
                with self.assertRaises(ValueError):
                    read_segment_labels(self.path)

    def test_quarantine_moves_file_without_losing_content(self) -> None:
        """The unreadable sidecar is set aside so the next autosave cannot overwrite it."""
        self.path.write_text("not json", encoding="utf-8")
        moved = quarantine_segment_labels(self.path)
        self.assertFalse(self.path.exists())
        self.assertEqual(moved.read_text(encoding="utf-8"), "not json")
        self.path.write_text("again", encoding="utf-8")
        second = quarantine_segment_labels(self.path)
        self.assertNotEqual(moved, second)
        self.assertEqual(moved.read_text(encoding="utf-8"), "not json")


class _DashboardHelpers(OrcDashboardTestCase):
    """Reuse the layout tests' builders without inheriting and rerunning its tests."""

    screen = DashboardLayoutTests.screen
    dataset = staticmethod(DashboardLayoutTests.dataset)


class DashboardLabelTests(_DashboardHelpers):
    """Dashboard behavior around saved labels and label selection."""

    def apply(self, screen, segments=(), sidecar=None, name="take.mat"):
        """Bind a dataset, optionally preceded by a sidecar file on disk."""
        source = self.tmp / name
        if sidecar is not None:
            (self.tmp / "take.labels.json").write_text(sidecar, encoding="utf-8")
        dataset = self.dataset(name=name, segments=segments)
        with patch.object(QMessageBox, "warning") as warning:
            screen._apply_dataset(dataset, source)
        return dataset, warning

    def test_unreadable_sidecar_is_kept_and_reported(self) -> None:
        """A damaged sidecar is preserved, the user is told, and labels start empty."""
        screen = self.screen()
        good = _sidecar([(i, i + 0.5, "Repouso") for i in range(1, 9)])
        broken = good[: len(good) - 40]
        dataset, warning = self.apply(screen, sidecar=broken)
        warning.assert_called_once()
        self.assertEqual(dataset.segments, [])
        kept = [p for p in self.tmp.iterdir() if ".labels.json.invalid" in p.name]
        self.assertEqual([p.read_text(encoding="utf-8") for p in kept], [broken])
        # Labeling again writes a fresh sidecar and leaves the damaged one alone.
        screen.timeline._selection = (1.0, 2.0)
        screen._add_label()
        self.assertEqual(len(read_segment_labels(self.tmp / "take.labels.json")[0]), 1)
        self.assertEqual([p.read_text(encoding="utf-8") for p in kept], [broken])

    def test_malformed_sidecar_leaves_screen_consistent(self) -> None:
        """A sidecar with the wrong structure must not leave old and new data mixed."""
        screen = self.screen()
        old = self.dataset(name="old.mat")
        screen._apply_dataset(old, None)
        new, warning = self.apply(screen, sidecar=json.dumps({"classes": [1, 2], "segments": None}))
        warning.assert_called_once()
        self.assertIs(screen._dataset, new)
        self.assertIs(screen.timeline._dataset, new)
        self.assertEqual(screen._source_path, self.tmp / "take.mat")

    def test_sidecar_without_labels_overrides_labels_stored_in_mat(self) -> None:
        """Once the user removed every label, they stay removed after reopening."""
        screen = self.screen()
        dataset, warning = self.apply(
            screen, segments=[OrcLabeledSegment(1.0, 2.0, "Repouso")], sidecar=_sidecar([]))
        warning.assert_not_called()
        self.assertEqual(dataset.segments, [])

    def three_labels(self, screen):
        """Load a dataset with three labels and return it."""
        dataset = self.dataset(segments=[
            OrcLabeledSegment(1.0, 2.0, "Repouso"),
            OrcLabeledSegment(3.0, 4.0, "Repouso"),
            OrcLabeledSegment(5.0, 6.0, "Repouso")])
        screen._apply_dataset(dataset, None)
        return dataset

    def test_label_buttons_need_a_selected_label(self) -> None:
        """Remove and Relabel are disabled until a label is actually selected."""
        screen = self.screen()
        dataset = self.three_labels(screen)
        self.assertFalse(screen.delete_label_button.isEnabled())
        self.assertFalse(screen.relabel_button.isEnabled())
        screen.timeline.segment_selected.emit(1)
        self.assertTrue(screen.delete_label_button.isEnabled())
        screen.delete_label_button.click()
        self.assertEqual([s.start_s for s in dataset.segments], [1.0, 5.0])

    def test_repeated_remove_clicks_delete_only_the_selected_label(self) -> None:
        """Clicking Remove again must not eat the neighbor that slid into the same row."""
        screen = self.screen()
        dataset = self.three_labels(screen)
        screen.timeline.segment_selected.emit(0)
        for _ in range(3):
            screen.delete_label_button.click()
        self.assertEqual([s.start_s for s in dataset.segments], [3.0, 5.0])
        self.assertFalse(screen.delete_label_button.isEnabled())

    def test_new_range_selection_deselects_labels(self) -> None:
        """After dragging a fresh range, Remove and Relabel no longer act on an old label."""
        screen = self.screen()
        dataset = self.three_labels(screen)
        screen.timeline.segment_selected.emit(2)
        self.assertTrue(screen.delete_label_button.isEnabled())
        screen.timeline._active = -1
        screen.timeline.selection_changed.emit(7.0, 8.0)
        self.assertFalse(screen.delete_label_button.isEnabled())
        self.assertFalse(screen.relabel_button.isEnabled())
        screen._remove_label(screen._selected_label)
        screen._relabel_selected()
        self.assertEqual([(s.start_s, s.label) for s in dataset.segments],
                         [(1.0, "Repouso"), (3.0, "Repouso"), (5.0, "Repouso")])

    def test_relabel_changes_only_the_selected_label(self) -> None:
        """Relabel keeps the selection and edits exactly that label."""
        screen = self.screen()
        dataset = self.three_labels(screen)
        screen._classes["Fala"] = "#3b82f6"
        screen._refresh_classes_ui()
        screen.timeline.segment_selected.emit(1)
        screen.class_combo.setCurrentText("Fala")
        screen.relabel_button.click()
        self.assertEqual([s.label for s in dataset.segments], ["Repouso", "Fala", "Repouso"])
        self.assertEqual(screen._selected_label, 1)


class LiveSessionMetadataTests(_DashboardHelpers):
    """The live buffer keeps the bit depths and rates it was captured with."""

    @staticmethod
    def snapshot(packet=None):
        """Return a minimal object with the fields ``dataset_from_snapshot`` reads."""
        samples = tuple(range(-50, 50))
        return SimpleNamespace(mic=samples, semg=(samples, samples), imu=((), (), ()), packet=packet)

    def test_provider_options_reach_the_dataset(self) -> None:
        """Bit depths and the IMU rate from the provider replace the 8/12 bit defaults."""
        snap = self.snapshot()
        screen = OrcAnalysisScreen(snapshot_provider=lambda: (
            snap, 4000, 2500, "PRECISION", {"mic_bits": 16, "semg_bits": 16, "imu_rate_hz": 100}))
        self.addCleanup(screen.deleteLater)
        screen.load_from_live_session()
        dataset = screen._dataset
        self.assertEqual((dataset.mic_rate_hz, dataset.semg_rate_hz), (4000, 2500))
        self.assertEqual((dataset.mic_bits, dataset.semg_bits, dataset.imu_rate_hz), (16, 16, 100))

    def test_four_value_provider_still_works(self) -> None:
        """Existing providers returning four values keep the previous defaults."""
        snap = self.snapshot()
        screen = OrcAnalysisScreen(snapshot_provider=lambda: (snap, 2000, 1500, "ECO"))
        self.addCleanup(screen.deleteLater)
        screen.load_from_live_session()
        self.assertEqual((screen._dataset.mic_bits, screen._dataset.semg_bits), (8, 12))

    def test_main_window_reports_captured_packet_format(self) -> None:
        """The values come from the received packets, not from the current link state."""
        packet = SimpleNamespace(mic_rate_hz=4000, semg_rate_hz=2500, mic_bits=16, semg_bits=16)
        orc = SimpleNamespace(controller=SimpleNamespace(
            capture=SimpleNamespace(snapshot=lambda: self.snapshot(packet)),
            # Disconnected afterwards: the state no longer says anything about the recording.
            status=SimpleNamespace(uart=False, usb=False, sensor_config=None)))
        window = SimpleNamespace(orc_screen=orc)
        _snap, mic_rate, semg_rate, _profile, options = MainWindow._live_orc_snapshot(window)
        self.assertEqual((mic_rate, semg_rate), (4000, 2500))
        self.assertEqual((options["mic_bits"], options["semg_bits"]), (16, 16))


class MatInputTests(unittest.TestCase):
    """Hostile or damaged .mat metadata is refused before it can freeze the app."""

    def setUp(self) -> None:
        """Provide a scratch directory."""
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.directory = Path(self._directory.name)

    def write(self, **overrides) -> Path:
        """Save a small valid recording with some fields replaced."""
        from scipy.io import savemat

        payload = {
            "mic_pcm8": np.arange(-50, 50, dtype=np.int8), "mic_rate_hz": 2000, "mic_bits": 8,
            "semg_rate_hz": 1500, "semg_bits": 12, "imu_rate_hz": 50, "profile": "ECO",
        }
        payload.update(overrides)
        path = self.directory / "take.mat"
        savemat(path, payload)
        return path

    def test_valid_file_loads(self) -> None:
        """A normal recording is unaffected."""
        dataset = load_mat_dataset(self.write(mic_rate_hz=4000, mic_bits=16))
        self.assertEqual((dataset.mic_rate_hz, dataset.mic_bits), (4000, 16))

    def test_out_of_range_metadata_is_rejected(self) -> None:
        """Rates and bit depths outside any real device are reported as an error."""
        bad = [
            {"mic_rate_hz": 0}, {"mic_rate_hz": -5}, {"mic_rate_hz": 2 ** 30},
            {"semg_rate_hz": 0}, {"imu_rate_hz": -1}, {"imu_rate_hz": 2 ** 30},
            {"mic_bits": 0}, {"mic_bits": 99999}, {"semg_bits": -3}, {"semg_bits": 99999},
            {"mic_rate_hz": float("nan")}, {"mic_rate_hz": float("inf")},
        ]
        for override in bad:
            with self.subTest(override):
                with self.assertRaises(ValueError):
                    load_mat_dataset(self.write(**override))


class CHeaderExportTests(unittest.TestCase):
    """The generated header must stay valid C whatever the class names say."""

    def report(self, names, stds=None) -> OrcMLReport:
        """Build a report with the given class names and feature spreads."""
        n_feat, n_cls = len(FEATURE_SPECS), len(names)
        return OrcMLReport(
            classifier_name='Centróide "x" */ #error', accuracy_percent=90.0, class_names=tuple(names),
            confusion_matrix=np.zeros((n_cls, n_cls), dtype=int), pca_coords=np.zeros((1, 2)),
            pca_variance_ratio=(0.5, 0.5), sample_labels=(), predicted_labels=(),
            feature_means=np.zeros(n_feat),
            feature_stds=np.full(n_feat, 1.0) if stds is None else np.asarray(stds, dtype=float),
            class_centroids=np.zeros((n_cls, n_feat)))

    def export(self, report) -> str:
        """Write the header and return its text."""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.h"
            export_ml_c_header(path, report)
            return path.read_text(encoding="utf-8")

    def test_class_names_are_escaped(self) -> None:
        """Quotes, backslashes, comment terminators and newlines cannot break the file."""
        text = self.export(self.report(['a"b', "c\\d", "e*/f", "line\nbreak"]))
        block = text.split("orc_ml_class_names[ORC_ML_NUM_CLASSES] = {")[1].split("};")[0]
        entries = [line for line in block.splitlines() if line.strip()]
        self.assertEqual(len(entries), 4)
        for line in entries:
            self.assertRegex(line, r'^    "(?:[^"\\\n]|\\.)*",$')
        # Names sit in comments too (classifier, centroid headings) and must not close them early.
        # String literals may hold "*/" harmlessly, so the names block is left out of the count.
        outside = text.replace(block, "")
        self.assertEqual(outside.count("/*"), outside.count("*/"))
        self.assertFalse([line for line in text.splitlines() if line.startswith("#error")])

    def test_small_spread_is_not_rounded_to_zero(self) -> None:
        """A tiny standard deviation keeps its value so the firmware divides by what Python did."""
        text = self.export(self.report(["a", "b"], stds=np.full(len(FEATURE_SPECS), 1.16e-7)))
        line = next(row for row in text.splitlines() if "orc_ml_feature_std" in row)
        self.assertNotIn("0.000000f", line)
        self.assertIn("1.16e-07f", line)

    def test_every_number_is_a_valid_float_literal(self) -> None:
        """Whole numbers still carry a decimal point or exponent before the ``f`` suffix."""
        text = self.export(self.report(["a", "b"], stds=np.full(len(FEATURE_SPECS), 3.0)))
        numbers = re.findall(r"(?<![\w.])-?[0-9][0-9.e+-]*f\b", text)
        self.assertTrue(numbers)
        for literal in numbers:
            self.assertRegex(literal, r"^-?[0-9]+(\.[0-9]+)?(e[+-]?[0-9]+)?f$")
            self.assertTrue("." in literal or "e" in literal, literal)

    def test_non_finite_values_are_refused(self) -> None:
        """``nanf`` or ``inff`` are not C literals, so the export stops instead."""
        stds = np.full(len(FEATURE_SPECS), 1.0)
        stds[3] = float("nan")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.h"
            with self.assertRaises(ValueError):
                export_ml_c_header(path, self.report(["a", "b"], stds=stds))
            self.assertFalse(path.exists())


class NumericInputTests(OrcDashboardTestCase):
    """Decimal fields accept both separators whatever the system language is."""

    def setUp(self) -> None:
        """Pretend the machine runs in Brazilian Portuguese for these tests."""
        super().setUp()
        previous = QLocale()
        self.addCleanup(QLocale.setDefault, previous)
        QLocale.setDefault(QLocale("pt_BR"))

    def typed(self, text: str) -> float:
        """Type ``text`` into a fresh field and return the value Qt accepts."""
        spin = LenientDoubleSpinBox()
        self.addCleanup(spin.deleteLater)
        spin.setRange(0.0, 10.0)
        spin.setDecimals(2)
        spin.setValue(1.0)
        spin.lineEdit().setText(text)
        spin.interpretText()
        return spin.value()

    def test_dot_and_comma_mean_the_same_decimal(self) -> None:
        """"0.5" is half, not five, and "2,5" is still understood."""
        self.assertEqual(self.typed("0.5"), 0.5)
        self.assertEqual(self.typed("0,5"), 0.5)
        self.assertEqual(self.typed("2.5"), 2.5)
        self.assertEqual(self.typed("2,5"), 2.5)
        self.assertEqual(self.typed("1.000"), 1.0)

    def test_application_fields_use_the_lenient_box(self) -> None:
        """No screen builds a plain decimal field that would misread a typed dot."""
        analysis = OrcAnalysisScreen()
        self.addCleanup(analysis.deleteLater)
        self.assertIsInstance(analysis.gain_spin, LenientDoubleSpinBox)
        screens = Path(__file__).resolve().parents[1] / "src" / "tiresias_workstation" / "presentation"
        for name in ("orc_screen.py", "orc_analysis_screen.py", "fitting_library_screen.py"):
            with self.subTest(name):
                self.assertNotIn("QDoubleSpinBox()", (screens / name).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
