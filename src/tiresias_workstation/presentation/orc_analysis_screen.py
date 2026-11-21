"""Present the ORC Analysis dashboard: review and label, train, and export.

This module belongs to the presentation layer. The dashboard has three tabs:
``Revisar e Rotular`` (synchronized video on the left, the three-track timeline,
metric cards and the event table on the right), ``Machine Learning`` (PCA
scatter, classifier choice and leave-one-out accuracy) and ``Exportar``
(``.csv``, ``.mat`` and the embedded C ``.h``). It only drives the application
layer in :mod:`orc_ml_analyzer`; the webcam is never opened here.
"""

from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, Slot
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from tiresias_workstation.application.orc_ml_analyzer import (
    CLASS_COLORS,
    FEATURE_INDEX,
    FEATURE_SPECS,
    MIN_SAMPLES_PER_CLASS,
    OrcAnalysisDataset,
    OrcFeatureRow,
    OrcLabeledSegment,
    OrcMLReport,
    check_ml_readiness,
    dataset_from_snapshot,
    export_ml_c_header,
    export_ml_csv,
    export_ml_mat,
    extract_dataset_features,
    labels_path_for,
    load_mat_dataset,
    load_segment_labels,
    save_segment_labels,
    train_and_evaluate_ml,
)
from tiresias_workstation.domain.orc import OrcSnapshot
from tiresias_workstation.presentation.orc_analysis_widgets import (
    MIN_SEGMENT_S,
    ClassEditorDialog,
    PcaScatterWidget,
    TimelineWidget,
    next_palette_color,
)
from tiresias_workstation.presentation.orc_webcam import OrcWebcamPlayer

CLASSIFIERS: tuple[tuple[str, str], ...] = (
    ("Centróide (exportável para C)", "centroid"),
    ("k-NN ponderado (k=3)", "knn"),
    ("Naive Bayes gaussiano", "gnb"),
)

# (card title, [(caption, feature key, format)]) shown for the selected window.
METRIC_CARDS: tuple[tuple[str, tuple[tuple[str, str, str], ...]], ...] = (
    ("sEMG 1", (("RMS", "semg1_rms", "{:.0f}"), ("MDF", "semg1_mdf_hz", "{:.0f} Hz"))),
    ("sEMG 2", (("RMS", "semg2_rms", "{:.0f}"),)),
    ("Microfone", (("RMS", "mic_rms", "{:.1f}"), ("Centróide", "mic_centroid_hz", "{:.0f} Hz"))),
    ("IMU", (("Pitch", "imu_pitch_mean", "{:+.0f}°"), ("Roll", "imu_roll_mean", "{:+.0f}°"),
             ("Yaw", "imu_yaw_mean", "{:+.0f}°"), ("Vel. ang.", "imu_ang_vel_rms", "{:.0f} °/s"))),
)

TABLE_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("sEMG1 RMS", "semg1_rms", "{:.1f}"),
    ("sEMG1 MDF (Hz)", "semg1_mdf_hz", "{:.0f}"),
    ("sEMG1 WL", "semg1_wl", "{:.0f}"),
    ("Mic RMS", "mic_rms", "{:.1f}"),
    ("Mic Centróide (Hz)", "mic_centroid_hz", "{:.0f}"),
    ("ΔPitch (°)", "imu_pitch_ptp", "{:.1f}"),
    ("IMU Vel (°/s)", "imu_ang_vel_rms", "{:.1f}"),
)

SETTINGS_CLASSES_KEY = "orcAnalysis/classes"


def _card(title: str) -> tuple[QFrame, QLabel]:
    """Build a small metric card and return it with its value label."""
    frame = QFrame()
    frame.setObjectName("deviceCard")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(10, 8, 10, 8)
    layout.setSpacing(2)
    heading = QLabel(title)
    heading.setObjectName("selectedPrescriptionTitle")
    value = QLabel("—")
    value.setWordWrap(True)
    layout.addWidget(heading)
    layout.addWidget(value)
    return frame, value


class OrcAnalysisScreen(QWidget):
    """Coordinate review, manual labeling, machine learning and export of one recording.

    Data comes from a saved ``.mat`` (its ``.mp4`` and ``.labels.json`` neighbors
    load automatically) or from the live capture buffer. Labels are written next
    to the ``.mat`` after every change, so closing the app never loses them.
    """

    def __init__(
        self,
        snapshot_provider: Callable[[], tuple[OrcSnapshot, int, int, str]] | None = None,
        video_provider: Callable[[], Path | None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        """Construct the dashboard without touching files, cameras or multimedia.

        Args:
            snapshot_provider: Optional callable returning
                ``(snapshot, mic_rate_hz, semg_rate_hz, profile_name)`` for the live session.
            video_provider: Optional callable returning the latest recorded ``.mp4``.
            parent: Qt lifetime owner.
        """
        super().__init__(parent)
        self._snapshot_provider = snapshot_provider
        self._video_provider = video_provider
        self._settings = QSettings("Tiresias", "ORC")
        self._classes: dict[str, str] = self._load_classes()
        self._dataset: OrcAnalysisDataset | None = None
        self._source_path: Path | None = None
        self._rows: list[OrcFeatureRow] = []
        self._report: OrcMLReport | None = None
        self._ml_message = "Abra uma gravação e rotule janelas."
        self._syncing = False
        self._build_ui()
        self._refresh_classes_ui()
        self._recompute()

    # ------------------------------------------------------------------ UI

    def _build_ui(self) -> None:
        """Assemble the header, the source toolbar and the three tabs."""
        self.setObjectName("orcAnalysisScreen")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 18, 28, 16)
        outer.setSpacing(10)

        title = QLabel("ANÁLISE · Dashboard")
        title.setObjectName("pageTitle")
        subtitle = QLabel("Revise a gravação com o vídeo, rotule eventos, treine o classificador e exporte.")
        subtitle.setObjectName("pageSubtitle")
        outer.addWidget(title)
        outer.addWidget(subtitle)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.open_mat_button = QPushButton("📂 Abrir .MAT…")
        self.open_mat_button.setObjectName("scanButton")
        self.pull_live_button = QPushButton("⚡ Puxar sessão atual")
        bar.addWidget(self.open_mat_button)
        bar.addWidget(self.pull_live_button)
        self.dataset_info_label = QLabel("Nenhuma gravação carregada.")
        self.dataset_info_label.setObjectName("pageSubtitle")
        bar.addWidget(self.dataset_info_label, 1)
        outer.addLayout(bar)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("libraryInspection")
        self.tabs.addTab(self._build_review_tab(), "Revisar e Rotular")
        self.tabs.addTab(self._build_ml_tab(), "Machine Learning")
        self.tabs.addTab(self._build_export_tab(), "Exportar")
        outer.addWidget(self.tabs, 1)

        self.notice = QLabel("Pronto.")
        self.notice.setObjectName("pageSubtitle")
        self.notice.setWordWrap(True)
        outer.addWidget(self.notice)

        self.open_mat_button.clicked.connect(self._open_mat_dialog)
        self.pull_live_button.clicked.connect(self.load_from_live_session)

    def _build_review_tab(self) -> QWidget:
        """Build video + cards + label controls (left) and timeline + table (right)."""
        split = QSplitter(Qt.Orientation.Horizontal)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 8, 0)
        left_layout.setSpacing(8)
        self.video_player = OrcWebcamPlayer()
        left_layout.addWidget(self.video_player, 1)

        grid = QGridLayout()
        grid.setSpacing(8)
        self._metric_values: list[QLabel] = []
        for idx, (card_title, _fields) in enumerate(METRIC_CARDS):
            frame, value = _card(card_title)
            self._metric_values.append(value)
            grid.addWidget(frame, idx // 2, idx % 2)
        left_layout.addLayout(grid)
        self.metrics_caption = QLabel("Janela: gravação completa")
        self.metrics_caption.setObjectName("pageSubtitle")
        left_layout.addWidget(self.metrics_caption)

        left_layout.addWidget(self._build_label_controls())
        split.addWidget(left)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(8, 0, 0, 0)
        right_layout.setSpacing(8)

        tl_bar = QHBoxLayout()
        self.selection_label = QLabel("Arraste na linha do tempo para selecionar um trecho.")
        self.selection_label.setObjectName("pageSubtitle")
        tl_bar.addWidget(self.selection_label, 1)
        hint = QLabel("Roda: zoom · botão direito: mover · arraste a borda do rótulo ativo: ajustar · Del: remover")
        hint.setObjectName("pageSubtitle")
        tl_bar.addWidget(hint)
        self.reset_zoom_button = QPushButton("Ver tudo")
        tl_bar.addWidget(self.reset_zoom_button)
        right_layout.addLayout(tl_bar)

        self.timeline = TimelineWidget()
        right_layout.addWidget(self.timeline, 3)

        self.feature_table = QTableWidget(0, 4 + len(TABLE_COLUMNS) + 1)
        self.feature_table.setMinimumHeight(170)
        self.feature_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.feature_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.feature_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.feature_table.setHorizontalHeaderLabels(
            ["#", "Classe", "Início (s)", "Fim (s)", *[c[0] for c in TABLE_COLUMNS], "Predição (LOO)"])
        header = self.feature_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        right_layout.addWidget(self.feature_table, 2)
        split.addWidget(right)

        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 5)
        split.setSizes([380, 900])

        self.timeline.selection_changed.connect(self._on_selection)
        self.timeline.segment_selected.connect(self._on_segment_selected)
        self.timeline.segment_resized.connect(self._on_segment_resized)
        self.timeline.delete_requested.connect(self._remove_label)
        self.timeline.time_picked.connect(self._on_time_picked)
        self.reset_zoom_button.clicked.connect(self.timeline.reset_zoom)
        self.video_player.position_changed.connect(self.timeline.set_cursor)
        self.feature_table.currentCellChanged.connect(self._on_table_row_changed)
        return split

    def _build_label_controls(self) -> QFrame:
        """Build the class picker and the label action buttons."""
        frame = QFrame()
        frame.setObjectName("deviceCard")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)
        heading = QLabel("Rotular trecho selecionado")
        heading.setObjectName("selectedPrescriptionTitle")
        layout.addWidget(heading)

        row = QHBoxLayout()
        self.class_combo = QComboBox()
        self.edit_classes_button = QPushButton("Editar classes…")
        row.addWidget(self.class_combo, 1)
        row.addWidget(self.edit_classes_button)
        layout.addLayout(row)

        self.add_label_button = QPushButton("➕ Rotular seleção")
        self.relabel_button = QPushButton("Trocar classe do selecionado")
        self.delete_label_button = QPushButton("🗑 Remover selecionado")
        layout.addWidget(self.add_label_button)
        layout.addWidget(self.relabel_button)
        layout.addWidget(self.delete_label_button)

        self.edit_classes_button.clicked.connect(self._edit_classes)
        self.add_label_button.clicked.connect(self._add_label)
        self.relabel_button.clicked.connect(self._relabel_selected)
        self.delete_label_button.clicked.connect(lambda: self._remove_label(self.feature_table.currentRow()))
        return frame

    def _build_ml_tab(self) -> QWidget:
        """Build classifier choice, PCA scatter and the accuracy summary."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)
        row = QHBoxLayout()
        row.addWidget(QLabel("Classificador:"))
        self.classifier_combo = QComboBox()
        for text, key in CLASSIFIERS:
            self.classifier_combo.addItem(text, key)
        row.addWidget(self.classifier_combo)
        row.addStretch()
        layout.addLayout(row)

        body = QHBoxLayout()
        self.pca_widget = PcaScatterWidget()
        body.addWidget(self.pca_widget, 3)
        self.ml_summary_label = QLabel("—")
        self.ml_summary_label.setWordWrap(True)
        self.ml_summary_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.ml_summary_label.setObjectName("dictionaryDescLabel")
        self.ml_summary_label.setMinimumWidth(280)
        body.addWidget(self.ml_summary_label, 2)
        layout.addLayout(body, 1)
        self.classifier_combo.currentIndexChanged.connect(lambda _i: self._recompute())
        return page

    def _build_export_tab(self) -> QWidget:
        """Build the three export buttons and their explanations."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(10)
        entries = (
            ("export_csv_button", "💾 Exportar .csv (Python)…", self._export_csv,
             "Uma linha por janela rotulada, com as 25 features. Pronto para pandas e scikit-learn."),
            ("export_mat_button", "💾 Exportar .mat (MATLAB)…", self._export_mat,
             "Sinais, rótulos, matriz de features e, se houver modelo, PCA e centróides."),
            ("export_c_button", "⚙️ Exportar .h (C para nRF5340)…", self._export_c,
             f"Função orc_ml_predict_class por centróide mais próximo. Exige modelo treinado "
             f"({MIN_SAMPLES_PER_CLASS}+ amostras por classe) e sempre usa centróide, qualquer que seja o "
             "classificador escolhido na aba Machine Learning."),
        )
        for attr, text, handler, description in entries:
            button = QPushButton(text)
            setattr(self, attr, button)
            button.clicked.connect(handler)
            label = QLabel(description)
            label.setWordWrap(True)
            label.setObjectName("pageSubtitle")
            layout.addWidget(button)
            layout.addWidget(label)
        self.export_status_label = QLabel("")
        self.export_status_label.setWordWrap(True)
        layout.addWidget(self.export_status_label)
        layout.addStretch()
        return page

    # ------------------------------------------------------------- classes

    def _load_classes(self) -> dict[str, str]:
        """Read the persisted class palette, falling back to the built-in defaults."""
        raw = self._settings.value(SETTINGS_CLASSES_KEY, "")
        try:
            data = json.loads(str(raw)) if raw else {}
        except ValueError:
            data = {}
        classes = {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
        return classes or dict(CLASS_COLORS)

    def _save_classes(self) -> None:
        """Persist the class palette in the application settings."""
        self._settings.setValue(SETTINGS_CLASSES_KEY, json.dumps(self._classes, ensure_ascii=False))

    def _ensure_segment_classes(self) -> None:
        """Add a class for every label found in the data so no label is ever uncolored."""
        if self._dataset is None:
            return
        for seg in self._dataset.segments:
            if seg.label not in self._classes:
                self._classes[seg.label] = next_palette_color(set(self._classes.values()))

    def _refresh_classes_ui(self) -> None:
        """Rebuild the class picker and push the colors to the painted widgets."""
        current = self.class_combo.currentText()
        self.class_combo.blockSignals(True)
        self.class_combo.clear()
        self.class_combo.addItems(list(self._classes))
        if current in self._classes:
            self.class_combo.setCurrentText(current)
        self.class_combo.blockSignals(False)
        self.timeline.set_class_colors(self._classes)
        self.pca_widget.set_class_colors(self._classes)

    @Slot()
    def _edit_classes(self) -> None:
        """Open the class editor and apply renames to the existing labels."""
        usage: dict[str, int] = {}
        if self._dataset is not None:
            for seg in self._dataset.segments:
                usage[seg.label] = usage.get(seg.label, 0) + 1
        dialog = ClassEditorDialog(self._classes, usage, self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        renames = dialog.renames()
        if self._dataset is not None:
            for seg in self._dataset.segments:
                seg.label = renames.get(seg.label, seg.label)
        self._classes = dialog.result_classes()
        self._save_classes()
        self._refresh_classes_ui()
        self._autosave()
        self._recompute()

    # ---------------------------------------------------------------- data

    def _apply_dataset(self, dataset: OrcAnalysisDataset, source: Path | None) -> None:
        """Bind a dataset, merge its saved labels and refresh every widget."""
        self._dataset = dataset
        self._source_path = source
        if source is not None:
            segments, classes = load_segment_labels(labels_path_for(source))
            if segments:
                dataset.segments = segments
            for name, color in classes.items():
                self._classes.setdefault(name, color)
        self._ensure_segment_classes()
        self._save_classes()
        self._refresh_classes_ui()
        self.timeline.set_dataset(dataset)
        self.dataset_info_label.setText(
            f"{dataset.name} · {dataset.profile} · {dataset.duration_s:.2f} s · "
            f"Mic {dataset.mic_rate_hz} Hz ({dataset.mic_bits} bit) · "
            f"sEMG {dataset.semg_rate_hz} Hz ({dataset.semg_bits} bit) · IMU {dataset.imu_rate_hz} Hz"
        )
        self._recompute()
        self._show_metrics(None)

    def _recompute(self) -> None:
        """Re-extract features, retrain the classifier and refresh table, PCA and exports."""
        ds = self._dataset
        self._rows = extract_dataset_features(ds) if ds is not None else []
        classifier = str(self.classifier_combo.currentData() or "centroid")
        try:
            check_ml_readiness(self._rows)
            self._report = train_and_evaluate_ml(self._rows, classifier=classifier)
            self._ml_message = ""
        except ValueError as error:
            self._report = None
            self._ml_message = str(error)
        self._populate_table()
        self.pca_widget.set_report(self._report, self._ml_message or "Rotule janelas para ver os clusters.")
        self.ml_summary_label.setText(self._ml_summary_text())
        has_rows = bool(self._rows)
        self.export_csv_button.setEnabled(has_rows)
        self.export_mat_button.setEnabled(ds is not None)
        self.export_c_button.setEnabled(self._report is not None)
        self.export_status_label.setText(
            "" if self._report is not None else (self._ml_message or "Rotule janelas para habilitar a exportação.")
        )
        has_data = ds is not None
        self.add_label_button.setEnabled(has_data)
        self.relabel_button.setEnabled(has_rows)
        self.delete_label_button.setEnabled(has_rows)
        self.timeline.update()

    def _ml_summary_text(self) -> str:
        """Describe accuracy per class, or what is still missing to train."""
        counts: dict[str, int] = {}
        for row in self._rows:
            counts[row.label] = counts.get(row.label, 0) + 1
        lines = []
        report = self._report
        if report is None:
            lines.append(self._ml_message)
            lines.append("")
            lines.append(f"Amostras por classe (mínimo {MIN_SAMPLES_PER_CLASS}):")
            lines.extend(f"• {name}: {n}/{MIN_SAMPLES_PER_CLASS}" for name, n in counts.items())
            return "\n".join(lines)
        lines.append(f"{report.classifier_name}")
        lines.append(f"Acurácia leave-one-out: {report.accuracy_percent:.1f}% ({len(self._rows)} janelas)")
        lines.append("")
        lines.append("Acerto por classe:")
        for name, acc in zip(report.class_names, report.per_class_accuracy):
            lines.append(f"• {name}: {acc:.1f}% ({counts.get(name, 0)} janelas)")
        lines.append("")
        lines.append("Círculo vermelho no gráfico = janela errada na validação.")
        return "\n".join(lines)

    def _populate_table(self) -> None:
        """Fill the event table from the current feature rows without emitting selection signals."""
        previous = self.feature_table.currentRow()
        self._syncing = True
        try:
            self.feature_table.setUpdatesEnabled(False)
            self.feature_table.setRowCount(len(self._rows))
            report = self._report
            for r_idx, row in enumerate(self._rows):
                predicted = report.predicted_labels[r_idx] if report and r_idx < len(report.predicted_labels) else "—"
                mark = "✓ " if report and predicted == row.label else ("✗ " if report else "")
                cells = [
                    str(row.index), row.label, f"{row.start_s:.2f}", f"{row.end_s:.2f}",
                    *[fmt.format(row.values[FEATURE_INDEX[key]]) for _name, key, fmt in TABLE_COLUMNS],
                    f"{mark}{predicted}",
                ]
                for c_idx, text in enumerate(cells):
                    self.feature_table.setItem(r_idx, c_idx, QTableWidgetItem(text))
            if 0 <= previous < len(self._rows):
                self.feature_table.selectRow(previous)
            else:
                self.feature_table.clearSelection()
        finally:
            self.feature_table.setUpdatesEnabled(True)
            self._syncing = False

    def _show_metrics(self, values: tuple[float, ...] | None, caption: str = "") -> None:
        """Fill the four cards from a feature vector, or from the whole recording when ``None``."""
        ds = self._dataset
        if values is None:
            if ds is None or len(ds.t_s) == 0:
                for label in self._metric_values:
                    label.setText("—")
                self.metrics_caption.setText("Janela: —")
                return
            whole = OrcLabeledSegment(float(ds.t_s[0]), float(ds.t_s[0]) + ds.duration_s, "")
            values = extract_dataset_features(ds, [whole])[0].values
            caption = "gravação completa"
        for label, (_title, fields) in zip(self._metric_values, METRIC_CARDS):
            label.setText("\n".join(f"{cap}: {fmt.format(values[FEATURE_INDEX[key]])}" for cap, key, fmt in fields))
        self.metrics_caption.setText(f"Janela: {caption}")

    # ------------------------------------------------------------- signals

    @Slot(float, float)
    def _on_selection(self, start_s: float, end_s: float) -> None:
        """Update status, cards and video when the timeline selection changes."""
        self.selection_label.setText(
            f"Seleção: {start_s:.2f} s a {end_s:.2f} s ({(end_s - start_s) * 1000.0:.0f} ms)")
        ds = self._dataset
        if ds is not None and len(ds.t_s):
            window = extract_dataset_features(ds, [OrcLabeledSegment(start_s, end_s, "")])
            if window:
                self._show_metrics(window[0].values, f"{start_s:.2f}–{end_s:.2f} s")
        self.video_player.seek_to_range(start_s, end_s)

    @Slot(float)
    def _on_time_picked(self, t_s: float) -> None:
        """Move the video and the cursor to a clicked instant."""
        self.video_player.seek_to_time(t_s)
        self.timeline.set_cursor(t_s)

    @Slot(int)
    def _on_segment_selected(self, index: int) -> None:
        """Mirror a timeline label click in the table."""
        if 0 <= index < self.feature_table.rowCount():
            self._syncing = True
            self.feature_table.selectRow(index)
            self._syncing = False

    @Slot(int, int, int, int)
    def _on_table_row_changed(self, row: int, _col: int, _prev_row: int, _prev_col: int) -> None:
        """Highlight the chosen label on the timeline, PCA plot, cards and video."""
        if self._syncing or not (0 <= row < len(self._rows)):
            return
        data = self._rows[row]
        self.timeline.set_active_segment(row)
        self.pca_widget.set_selected(row)
        self._show_metrics(data.values, f"#{data.index} {data.label} [{data.start_s:.2f}–{data.end_s:.2f} s]")
        self.selection_label.setText(
            f"Seleção: {data.start_s:.2f} s a {data.end_s:.2f} s ({data.duration_ms:.0f} ms) · {data.label}")
        self.video_player.seek_to_range(data.start_s, data.end_s)

    @Slot(int, float, float)
    def _on_segment_resized(self, index: int, _start_s: float, _end_s: float) -> None:
        """Recompute after a label edge was dragged, keeping that label selected."""
        self._autosave()
        self._recompute()
        if 0 <= index < self.feature_table.rowCount():
            self.feature_table.selectRow(index)

    # -------------------------------------------------------------- labels

    @Slot()
    def _add_label(self) -> None:
        """Label the selected timeline range with the chosen class."""
        ds = self._dataset
        selection = self.timeline.current_selection()
        if ds is None or selection is None or (selection[1] - selection[0]) < MIN_SEGMENT_S:
            QMessageBox.information(
                self, "Selecionar trecho",
                "Arraste na linha do tempo para escolher o início e o fim do evento antes de rotular.")
            return
        label = self.class_combo.currentText().strip()
        if not label:
            QMessageBox.information(self, "Classe", "Crie uma classe em 'Editar classes…' antes de rotular.")
            return
        segment = OrcLabeledSegment(round(selection[0], 3), round(selection[1], 3), label, source="manual")
        ds.segments.append(segment)
        ds.segments.sort(key=lambda s: (s.start_s, s.end_s))
        index = next(i for i, s in enumerate(ds.segments) if s is segment)
        self._autosave()
        self._recompute()
        self.feature_table.selectRow(index)
        self.notice.setText(f"Trecho {segment.start_s:.2f}–{segment.end_s:.2f} s rotulado como '{label}'.")

    @Slot()
    def _relabel_selected(self) -> None:
        """Change the class of the label selected in the table."""
        ds = self._dataset
        row = self.feature_table.currentRow()
        label = self.class_combo.currentText().strip()
        if ds is None or not (0 <= row < len(ds.segments)) or not label:
            return
        ds.segments[row].label = label
        self._autosave()
        self._recompute()
        self.feature_table.selectRow(row)

    @Slot(int)
    def _remove_label(self, index: int) -> None:
        """Delete label ``index`` from the dataset."""
        ds = self._dataset
        if ds is None or not (0 <= index < len(ds.segments)):
            return
        removed = ds.segments.pop(index)
        self.timeline.clear_selection()
        self._autosave()
        self._recompute()
        self.notice.setText(f"Rótulo '{removed.label}' ({removed.start_s:.2f}–{removed.end_s:.2f} s) removido.")

    def _autosave(self) -> None:
        """Write labels and classes next to the recording; report failures instead of hiding them."""
        if self._dataset is None or self._source_path is None:
            return
        try:
            save_segment_labels(labels_path_for(self._source_path), self._dataset.segments, self._classes)
        except OSError as error:
            QMessageBox.warning(self, "Rótulos não salvos", f"Não foi possível gravar os rótulos: {error}")

    # ------------------------------------------------------------- loading

    @Slot()
    def load_from_live_session(self) -> None:
        """Import the live 5-second capture buffer (its labels are not saved to disk)."""
        if self._snapshot_provider is None:
            QMessageBox.information(self, "Sessão atual", "Provedor de sessão ao vivo não disponível.")
            return
        try:
            snap, mic_rate, semg_rate, profile = self._snapshot_provider()
            dataset = dataset_from_snapshot(snap, mic_rate_hz=mic_rate, semg_rate_hz=semg_rate, profile=profile)
        except Exception as error:
            QMessageBox.warning(self, "Sessão atual vazia", str(error))
            return
        self._apply_dataset(dataset, None)
        note = ""
        self.video_player.clear_video()
        if self._video_provider is not None:
            video = self._video_provider()
            if video is not None and self.video_player.load_video(video):
                note = f" Vídeo '{video.name}' carregado."
        self.notice.setText(
            f"Buffer da sessão importado ({dataset.duration_s:.2f} s).{note} Os rótulos desta sessão só são "
            "salvos em disco se você salvar a gravação em .mat e abri-la aqui.")

    def load_mat_file(self, path: Path) -> None:
        """Load ``path`` plus its same-name ``.mp4`` and ``.labels.json`` when present.

        Raises:
            ValueError: If the file has no recognizable ORC channels.
            OSError: If the file cannot be read.
        """
        dataset = load_mat_dataset(path)
        self._apply_dataset(dataset, path)
        companion = path.with_suffix(".mp4")
        if companion.exists() and self.video_player.load_video(companion):
            video_note = f" Vídeo '{companion.name}' sincronizado."
        else:
            self.video_player.clear_video()
            video_note = " Sem .mp4 de mesmo nome (use 'Vincular .MP4…')."
        self.notice.setText(
            f"'{path.name}' carregado ({dataset.duration_s:.2f} s, {len(dataset.segments)} rótulos).{video_note}")

    @Slot()
    def _open_mat_dialog(self) -> None:
        """Ask for a ``.mat`` recording and load it."""
        start_dir = str(self._settings.value("wavDirectory", str(Path.home())))
        chosen, _ = QFileDialog.getOpenFileName(
            self, "Abrir gravação sincronizada ORC (.mat)", start_dir, "Arquivos MATLAB (*.mat)")
        if not chosen:
            return
        path = Path(chosen)
        try:
            self.load_mat_file(path)
        except Exception as error:
            QMessageBox.warning(self, "Erro ao abrir .mat", str(error))
            return
        self._settings.setValue("wavDirectory", str(path.parent))

    # -------------------------------------------------------------- export

    def _export_path(self, title: str, tag: str, pattern: str, suffix: str) -> Path | None:
        """Ask for a destination, force ``suffix`` and never allow overwriting the source recording."""
        base = Path(str(self._settings.value("wavDirectory", str(Path.home()))))
        stem = f"{self._source_path.stem}_{tag}" if self._source_path is not None else f"orc_{tag}"
        chosen, _ = QFileDialog.getSaveFileName(self, title, str(base / f"{stem}{suffix}"), pattern)
        if not chosen:
            return None
        path = Path(chosen)
        if path.suffix.lower() != suffix:
            path = path.with_name(path.name + suffix)
        if self._source_path is not None and path.resolve() == self._source_path.resolve():
            QMessageBox.warning(self, title, "Escolha outro nome: este é o arquivo da gravação aberta.")
            return None
        return path

    @Slot()
    def _export_csv(self) -> None:
        """Write the feature table to CSV."""
        path = self._export_path("Exportar features (.csv)", "features", "CSV (*.csv)", ".csv")
        if path is None:
            return
        try:
            export_ml_csv(path, self._rows)
        except OSError as error:
            QMessageBox.warning(self, "Exportar .csv", str(error))
            return
        self.notice.setText(f"CSV exportado: {path} ({len(self._rows)} janelas × {len(FEATURE_SPECS)} features).")

    @Slot()
    def _export_mat(self) -> None:
        """Write signals, labels and the feature matrix to a MATLAB file."""
        if self._dataset is None:
            return
        path = self._export_path("Exportar dataset (.mat)", "ml", "MATLAB (*.mat)", ".mat")
        if path is None:
            return
        try:
            export_ml_mat(path, self._dataset, self._rows, self._report)
        except OSError as error:
            QMessageBox.warning(self, "Exportar .mat", str(error))
            return
        self.notice.setText(f"MATLAB exportado: {path}.")

    @Slot()
    def _export_c(self) -> None:
        """Write the embedded C classifier header."""
        if self._report is None:
            QMessageBox.information(self, "Exportar .h", self._ml_message)
            return
        path = self._export_path("Exportar classificador (.h)", "model", "Header C (*.h)", ".h")
        if path is None:
            return
        try:
            export_ml_c_header(path, self._report)
        except OSError as error:
            QMessageBox.warning(self, "Exportar .h", str(error))
            return
        self.notice.setText(f"Header C exportado: {path} (orc_ml_predict_class).")
