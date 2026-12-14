"""Present the ORC Analysis dashboard: review and label, train, and export.

This module belongs to the presentation layer. The dashboard has four tabs:
``Revisar`` (microphone playback, label controls, the scrollable three-track
timeline with a collapsible video panel beside it and a row of metric cards), ``Eventos`` (the table of labeled
windows), ``Machine Learning`` (PCA scatter, classifier choice and leave-one-out
accuracy) and ``Exportar`` (``.csv``, ``.mat`` and the embedded C ``.h``). It
only drives the application layer in :mod:`orc_ml_analyzer`; the webcam is never
opened here.
"""

from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path

from PySide6.QtCore import QSettings, QSignalBlocker, Qt, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollBar,
    QSizePolicy,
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
    compute_rms_envelope,
    dataset_from_snapshot,
    export_ml_c_header,
    export_ml_csv,
    export_ml_mat,
    extract_dataset_features,
    labels_path_for,
    load_mat_dataset,
    quarantine_segment_labels,
    read_segment_labels,
    save_segment_labels,
    train_and_evaluate_ml,
)
from tiresias_workstation.application.orc_semg_filter import remove_mains
from tiresias_workstation.domain.orc import OrcSnapshot
from tiresias_workstation.presentation.numeric_input import LenientDoubleSpinBox
from tiresias_workstation.presentation.orc_analysis_widgets import (
    MIN_SEGMENT_S,
    ClassEditorDialog,
    PcaScatterWidget,
    TimelineWidget,
    next_palette_color,
)
from tiresias_workstation.presentation.orc_playback import OrcPlayback, playback_pcm8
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

VIDEO_BUTTON_TEXT = "🎬 Vídeo"
PLAY_BUTTON_TEXT = "▶ Play"
PAUSE_BUTTON_TEXT = "⏸ Pausar"
# Initial widths in pixels of the timeline and the video panel when it is opened.
REVIEW_SPLIT_SIZES = (700, 340)
# Minimum video panel width in pixels that keeps the scrub slider usable.
VIDEO_PANEL_MIN_WIDTH = 340


def _card(title: str) -> tuple[QFrame, QLabel]:
    """Build a small metric card and return it with its value label."""
    frame = QFrame()
    frame.setObjectName("deviceCard")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(10, 6, 10, 6)
    layout.setSpacing(1)
    heading = QLabel(title)
    heading.setObjectName("selectedPrescriptionTitle")
    value = QLabel("—")
    value.setWordWrap(True)
    layout.addWidget(heading)
    layout.addWidget(value)
    layout.addStretch()
    return frame, value


class OrcAnalysisScreen(QWidget):
    """Coordinate review, manual labeling, machine learning and export of one recording.

    Data comes from a saved ``.mat`` (its ``.mp4`` and ``.labels.json`` neighbors
    load automatically) or from the live capture buffer. Labels are written next
    to the ``.mat`` after every change, so closing the app never loses them.
    """

    def __init__(
        self,
        snapshot_provider: Callable[[], tuple] | None = None,
        video_provider: Callable[[], Path | None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        """Construct the dashboard without touching files, cameras or multimedia.

        Args:
            snapshot_provider: Optional callable returning
                ``(snapshot, mic_rate_hz, semg_rate_hz, profile_name)`` for the live session,
                optionally followed by a fifth item: a dict that may hold ``mic_bits``,
                ``semg_bits`` and ``imu_rate_hz`` as captured. Without it the dataset
                assumes 8-bit microphone, 12-bit sEMG and the default IMU rate.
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
        # Index in dataset.segments of the label Remove and Relabel act on; -1 means none.
        self._selected_label = -1
        self.playback = OrcPlayback(self)
        self._build_ui()
        self.playback.position_changed.connect(self.timeline.set_cursor)
        self.playback.playing_changed.connect(self._on_playing_changed)
        self.playback.message.connect(self.notice.setText)
        self._refresh_classes_ui()
        self._recompute()

    # ------------------------------------------------------------------ UI

    def _build_ui(self) -> None:
        """Assemble the title row with the source actions, the four tabs and the notice."""
        self.setObjectName("orcAnalysisScreen")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 12, 20, 10)
        outer.setSpacing(6)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        title = QLabel("ANÁLISE · Dashboard")
        title.setObjectName("pageTitle")
        self.open_mat_button = QPushButton("📂 Abrir .MAT…")
        self.open_mat_button.setObjectName("scanButton")
        self.pull_live_button = QPushButton("⚡ Puxar sessão atual")
        self.dataset_info_label = QLabel("Nenhuma gravação carregada.")
        self.dataset_info_label.setObjectName("pageSubtitle")
        self.dataset_info_label.setWordWrap(True)
        # A long file name must never widen the window.
        self.dataset_info_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bar.addWidget(title)
        bar.addWidget(self.open_mat_button)
        bar.addWidget(self.pull_live_button)
        bar.addWidget(self.dataset_info_label, 1)
        outer.addLayout(bar)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("libraryInspection")
        self.tabs.addTab(self._build_review_tab(), "Revisar")
        self.tabs.addTab(self._build_events_tab(), "Eventos")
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
        """Build the selection and label bars, timeline with video panel, and metric cards."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        selection_bar = QHBoxLayout()
        selection_bar.setSpacing(8)
        self.selection_label = QLabel("Arraste na linha do tempo para selecionar um trecho.")
        self.selection_label.setObjectName("pageSubtitle")
        self.selection_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.metrics_caption = QLabel("Janela: gravação completa")
        self.metrics_caption.setObjectName("pageSubtitle")
        self.play_button = QPushButton(PLAY_BUTTON_TEXT)
        self.play_button.setObjectName("scanButton")
        self.play_button.setToolTip(
            "Ouvir o microfone: toca o trecho selecionado ou a gravação a partir do cursor")
        self.gain_spin = LenientDoubleSpinBox()
        self.gain_spin.setRange(1.0, 16.0)
        self.gain_spin.setDecimals(0)
        self.gain_spin.setPrefix("Vol. ")
        self.gain_spin.setSuffix("×")
        self.gain_spin.setToolTip("Volume da reprodução; não altera a gravação")
        self.reset_zoom_button = QPushButton("Ver tudo")
        self.mains_check = QCheckBox("Notch 60 Hz")
        self.mains_check.setToolTip(
            "Só no gráfico: remove deslocamento, 60 Hz e harmônicos do sEMG. "
            "Cartões, eventos, ML e exportação continuam com o sinal gravado.")
        self.video_toggle_button = QPushButton(VIDEO_BUTTON_TEXT)
        self.video_toggle_button.setCheckable(True)
        self.video_toggle_button.setToolTip("Abrir ou fechar o painel de vídeo (● indica vídeo carregado)")
        selection_bar.addWidget(self.play_button)
        selection_bar.addWidget(self.gain_spin)
        selection_bar.addWidget(self.selection_label, 1)
        selection_bar.addWidget(self.metrics_caption)
        selection_bar.addWidget(self.reset_zoom_button)
        selection_bar.addWidget(self.video_toggle_button)
        selection_bar.addWidget(self.mains_check)
        layout.addLayout(selection_bar)
        layout.addLayout(self._build_label_controls())

        self.timeline = TimelineWidget()
        self.timeline.setToolTip(
            "Roda: zoom · botão direito: mover · arraste a borda do rótulo ativo: ajustar · Del: remover")
        self.timeline_scrollbar = QScrollBar(Qt.Orientation.Horizontal)
        self.timeline_scrollbar.setToolTip("Arraste para percorrer a gravação (disponível com zoom)")
        self.timeline_scrollbar.setEnabled(False)
        timeline_column = QWidget()
        column = QVBoxLayout(timeline_column)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)
        column.addWidget(self.timeline, 1)
        column.addWidget(self.timeline_scrollbar)
        self.video_player = OrcWebcamPlayer()
        self.video_player.setMinimumWidth(VIDEO_PANEL_MIN_WIDTH)
        self.review_split = QSplitter(Qt.Orientation.Horizontal)
        self.review_split.setChildrenCollapsible(False)
        self.review_split.addWidget(timeline_column)
        self.review_split.addWidget(self.video_player)
        self.review_split.setStretchFactor(0, 5)
        self.review_split.setStretchFactor(1, 2)
        self.review_split.setSizes(list(REVIEW_SPLIT_SIZES))
        self.video_player.hide()
        layout.addWidget(self.review_split, 1)

        cards = QHBoxLayout()
        cards.setSpacing(8)
        self._metric_values: list[QLabel] = []
        for card_title, fields in METRIC_CARDS:
            frame, value = _card(card_title)
            self._metric_values.append(value)
            # Wider cards for the sensors that report more values.
            cards.addWidget(frame, 2 if len(fields) > 2 else 1)
        layout.addLayout(cards)

        self.timeline.selection_changed.connect(self._on_selection)
        self.timeline.segment_selected.connect(self._on_segment_selected)
        self.timeline.segment_resized.connect(self._on_segment_resized)
        self.timeline.delete_requested.connect(self._remove_label)
        self.timeline.time_picked.connect(self._on_time_picked)
        self.timeline.view_changed.connect(self._on_view_changed)
        self.timeline_scrollbar.valueChanged.connect(self._on_scrollbar_moved)
        self.play_button.clicked.connect(self._toggle_playback)
        self.gain_spin.valueChanged.connect(self.playback.set_gain)
        self.reset_zoom_button.clicked.connect(self.timeline.reset_zoom)
        self.video_toggle_button.toggled.connect(self._toggle_video_panel)
        self.mains_check.toggled.connect(self._update_mains_display)
        self.video_player.position_changed.connect(self._on_video_position)
        self.video_player.video_changed.connect(self._on_video_changed)
        return page

    def _build_events_tab(self) -> QWidget:
        """Build the table of labeled windows and their main features."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        self.feature_table = QTableWidget(0, 4 + len(TABLE_COLUMNS) + 1)
        self.feature_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.feature_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.feature_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.feature_table.setHorizontalHeaderLabels(
            ["#", "Classe", "Início (s)", "Fim (s)", *[c[0] for c in TABLE_COLUMNS], "Predição (LOO)"])
        self.feature_table.setToolTip("Duplo clique: ver o trecho na aba Revisar")
        header = self.feature_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        layout.addWidget(self.feature_table)
        self.feature_table.currentCellChanged.connect(self._on_table_row_changed)
        self.feature_table.cellDoubleClicked.connect(self._show_event_in_review)
        return page

    def _build_label_controls(self) -> QHBoxLayout:
        """Build the one-line class picker and label action buttons."""
        row = QHBoxLayout()
        row.setSpacing(8)
        self.class_combo = QComboBox()
        self.edit_classes_button = QPushButton("Editar classes…")
        self.add_label_button = QPushButton("➕ Rotular")
        self.add_label_button.setToolTip("Rotular o trecho selecionado com a classe escolhida")
        self.relabel_button = QPushButton("Trocar classe")
        self.relabel_button.setToolTip("Trocar a classe do rótulo selecionado")
        self.delete_label_button = QPushButton("🗑 Remover")
        self.delete_label_button.setToolTip("Remover o rótulo selecionado")
        row.addWidget(self.class_combo, 1)
        for button in (self.edit_classes_button, self.add_label_button,
                       self.relabel_button, self.delete_label_button):
            row.addWidget(button)

        self.edit_classes_button.clicked.connect(self._edit_classes)
        self.add_label_button.clicked.connect(self._add_label)
        self.relabel_button.clicked.connect(self._relabel_selected)
        self.delete_label_button.clicked.connect(lambda: self._remove_label(self._selected_label))
        self.relabel_button.setEnabled(False)
        self.delete_label_button.setEnabled(False)
        return row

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
        """Bind a dataset, merge its saved labels and refresh every widget.

        The sidecar is read and checked before any screen state changes, so a bad
        file can never leave the old and the new recording mixed. A sidecar that
        exists replaces the labels stored in the ``.mat``, even if it holds none:
        that is how labels the user deleted stay deleted. An unreadable sidecar
        is moved aside, not overwritten, and the user is told.
        """
        labels = None
        problem = ""
        if source is not None:
            sidecar = labels_path_for(source)
            try:
                labels = read_segment_labels(sidecar)
            except ValueError as error:
                try:
                    kept = quarantine_segment_labels(sidecar)
                    problem = (f"O arquivo de rótulos de '{source.name}' não pôde ser usado: {error}.\n\n"
                               f"Ele foi guardado como '{kept.name}' e nada foi apagado.")
                except OSError as move_error:
                    problem = (f"O arquivo de rótulos de '{source.name}' não pôde ser usado: {error}.\n\n"
                               f"Também não foi possível guardá-lo ({move_error}); novos rótulos podem "
                               "substituí-lo. Faça uma cópia dele agora.")
        self.playback.stop()
        self._dataset = dataset
        self._source_path = source
        if labels is not None:
            segments, classes = labels
            dataset.segments = segments
            for name, color in classes.items():
                self._classes.setdefault(name, color)
        self._set_selected_label(-1)
        self._ensure_segment_classes()
        self._save_classes()
        self._refresh_classes_ui()
        self.timeline.set_dataset(dataset)
        self._update_mains_display()
        summary = (
            f"{dataset.name} · {dataset.profile} · {dataset.duration_s:.2f} s · "
            f"Mic {dataset.mic_rate_hz} Hz ({dataset.mic_bits} bit) · "
            f"sEMG {dataset.semg_rate_hz} Hz ({dataset.semg_bits} bit) · IMU {dataset.imu_rate_hz} Hz"
        )
        self.dataset_info_label.setText(summary)
        self.dataset_info_label.setToolTip(summary)
        self._recompute()
        self._show_metrics(None)
        if problem:
            QMessageBox.warning(self, "Rótulos não carregados", problem)

    @Slot()
    def _update_mains_display(self) -> None:
        """Show the sEMG traces with or without mains removal; the dataset is not changed."""
        ds = self._dataset
        if not self.mains_check.isChecked() or ds is None or len(ds.t_s) == 0:
            self.timeline.set_semg_display(None)
            return
        limit = ds.semg_rate_hz / 2
        ch1, ch2 = (remove_mains(ch, ds.mic_rate_hz, limit) for ch in (ds.semg_ch1, ds.semg_ch2))
        self.timeline.set_semg_display(
            (ch1, ch2, compute_rms_envelope(ch1, ds.mic_rate_hz), compute_rms_envelope(ch2, ds.mic_rate_hz)))

    def _set_selected_label(self, index: int) -> None:
        """Remember which label Remove and Relabel act on, and enable them only for a real one.

        Args:
            index: Position in ``dataset.segments``, or ``-1`` for no selection.
        """
        count = len(self._dataset.segments) if self._dataset is not None else 0
        self._selected_label = index if 0 <= index < count else -1
        enabled = self._selected_label >= 0
        self.relabel_button.setEnabled(enabled)
        self.delete_label_button.setEnabled(enabled)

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
        self.play_button.setEnabled(has_data)
        # Relabel and Remove follow the selected label (see _set_selected_label), not just "any rows".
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
        previous = self._selected_label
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
                # clearSelection alone keeps the old current row, which later acted as a selection.
                self.feature_table.clearSelection()
                self.feature_table.setCurrentCell(-1, -1)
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
            label.setText(" · ".join(f"{cap}: {fmt.format(values[FEATURE_INDEX[key]])}" for cap, key, fmt in fields))
        self.metrics_caption.setText(f"Janela: {caption}")

    # ------------------------------------------------------------ playback

    @Slot()
    def _toggle_playback(self) -> None:
        """Pause, or play the selected range (else the recording) from the cursor."""
        if self.playback.is_playing:
            self.playback.stop()
            return
        ds = self._dataset
        if ds is None or len(ds.t_s) == 0:
            return
        first, last = self.timeline.bounds()
        selection = self.timeline.current_selection()
        if selection is not None and selection[1] - selection[0] >= MIN_SEGMENT_S:
            first, last = selection
        cursor = self.timeline.cursor_s()
        # A cursor outside the range, or already at its end, restarts the range.
        start = cursor if cursor is not None and first <= cursor < last - 0.01 else first
        samples, rate = playback_pcm8(ds.mic, ds.mic_rate_hz, ds.mic_bits)
        self.playback.play(samples, rate, start, last, origin_s=float(ds.t_s[0]))
        if self.video_toggle_button.isChecked() and self.video_player.has_video():
            self.video_player.play_from(start)

    @Slot(bool)
    def _on_playing_changed(self, playing: bool) -> None:
        """Update the play button and halt the video together with the sound."""
        self.play_button.setText(PAUSE_BUTTON_TEXT if playing else PLAY_BUTTON_TEXT)
        if not playing:
            self.video_player.pause()

    @Slot(float)
    def _on_video_position(self, t_s: float) -> None:
        """Let the video move the cursor only while the microphone is not driving it."""
        if not self.playback.is_playing:
            self.timeline.set_cursor(t_s)

    @Slot(float, float)
    def _on_view_changed(self, start_s: float, end_s: float) -> None:
        """Mirror the visible range in the scrollbar, whose unit is one millisecond."""
        first, last = self.timeline.bounds()
        span = end_s - start_s
        hidden_ms = max(0, int(round((last - first - span) * 1000.0)))
        page_ms = max(1, int(round(span * 1000.0)))
        bar = self.timeline_scrollbar
        with QSignalBlocker(bar):
            bar.setRange(0, hidden_ms)
            bar.setPageStep(page_ms)
            bar.setSingleStep(max(1, page_ms // 10))
            bar.setValue(int(round((start_s - first) * 1000.0)))
        bar.setEnabled(hidden_ms > 0)

    @Slot(int)
    def _on_scrollbar_moved(self, value_ms: int) -> None:
        """Scroll the timeline to the position chosen on the scrollbar."""
        self.timeline.set_view_start(self.timeline.bounds()[0] + value_ms / 1000.0)

    def hideEvent(self, event) -> None:  # noqa: N802
        """Stop the sound when the page is left or the window closes, not on minimize."""
        if not event.spontaneous():
            self.playback.stop()
        super().hideEvent(event)

    # ------------------------------------------------------------- signals

    @Slot(bool)
    def _toggle_video_panel(self, opened: bool) -> None:
        """Show or hide the video panel; a hidden panel must not keep playing."""
        if not opened:
            self.video_player.pause()
        self.video_player.setVisible(opened)
        if opened and self.playback.is_playing:
            self.video_player.play_from(self.playback.position_s)

    @Slot(bool)
    def _on_video_changed(self, loaded: bool) -> None:
        """Mark the video button while a video is loaded."""
        self.video_toggle_button.setText(f"{VIDEO_BUTTON_TEXT} ●" if loaded else VIDEO_BUTTON_TEXT)

    @Slot(int, int)
    def _show_event_in_review(self, row: int, column: int) -> None:
        """Open the review tab on the double-clicked event."""
        self.tabs.setCurrentIndex(0)
        # The row may already be current, in which case no change signal was emitted.
        self._on_table_row_changed(row, column, -1, -1)

    @Slot(float, float)
    def _on_selection(self, start_s: float, end_s: float) -> None:
        """Update status, cards and video when the timeline selection changes.

        Dragging a fresh range selects no label, so Remove and Relabel stop acting
        on whichever label was selected before.
        """
        self._set_selected_label(self.timeline.active_segment())
        if self._selected_label < 0 and self.feature_table.currentRow() >= 0:
            self._syncing = True
            self.feature_table.clearSelection()
            self.feature_table.setCurrentCell(-1, -1)
            self._syncing = False
        self.playback.stop()
        self.timeline.set_cursor(start_s)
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
        self.playback.stop()
        self.video_player.seek_to_time(t_s)
        self.timeline.set_cursor(t_s)

    @Slot(int)
    def _on_segment_selected(self, index: int) -> None:
        """Mirror a timeline label click in the table."""
        self._set_selected_label(index)
        if 0 <= index < self.feature_table.rowCount():
            self._syncing = True
            self.feature_table.selectRow(index)
            self._syncing = False

    @Slot(int, int, int, int)
    def _on_table_row_changed(self, row: int, _col: int, _prev_row: int, _prev_col: int) -> None:
        """Highlight the chosen label on the timeline, PCA plot, cards and video."""
        if self._syncing or not (0 <= row < len(self._rows)):
            return
        self._set_selected_label(row)
        data = self._rows[row]
        self.playback.stop()
        self.timeline.set_active_segment(row)
        self.timeline.set_cursor(data.start_s)
        self.pca_widget.set_selected(row)
        self._show_metrics(data.values, f"#{data.index} {data.label} [{data.start_s:.2f}–{data.end_s:.2f} s]")
        self.selection_label.setText(
            f"Seleção: {data.start_s:.2f} s a {data.end_s:.2f} s ({data.duration_ms:.0f} ms) · {data.label}")
        self.video_player.seek_to_range(data.start_s, data.end_s)

    @Slot(int, float, float)
    def _on_segment_resized(self, index: int, _start_s: float, _end_s: float) -> None:
        """Recompute after a label edge was dragged, keeping that label selected."""
        self._set_selected_label(index)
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
        self._set_selected_label(index)
        self._autosave()
        self._recompute()
        self.feature_table.selectRow(index)
        self.notice.setText(f"Trecho {segment.start_s:.2f}–{segment.end_s:.2f} s rotulado como '{label}'.")

    @Slot()
    def _relabel_selected(self) -> None:
        """Change the class of the selected label."""
        ds = self._dataset
        row = self._selected_label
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
        # The next label slides into this row; it must not inherit the selection.
        self._set_selected_label(-1)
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
            snap, mic_rate, semg_rate, profile, *extra = self._snapshot_provider()
            captured = dict(extra[0]) if extra else {}
            options = {key: int(captured[key]) for key in ("mic_bits", "semg_bits", "imu_rate_hz") if key in captured}
            dataset = dataset_from_snapshot(
                snap, mic_rate_hz=mic_rate, semg_rate_hz=semg_rate, profile=profile, **options)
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
            video_note = " Sem .mp4 de mesmo nome (abra '🎬 Vídeo' e use 'Vincular .MP4…')."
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
