"""Provide the custom painted widgets of the ORC Analysis dashboard.

This module belongs to the presentation layer. It contains the synchronized
three-track timeline (zoom, pan, labeling and segment editing), the PCA scatter
plot, and the editable class-palette dialog. None of these widgets performs I/O
or touches multimedia devices; they only render the data and emit signals.
"""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter, QPen, QPixmap, QPolygonF, QWheelEvent
from PySide6.QtWidgets import (
    QColorDialog,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QInputDialog,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from tiresias_workstation.application.orc_ml_analyzer import OrcAnalysisDataset, OrcMLReport

# Deterministic colors for classes created by the user; Python's ``hash`` is randomized per run.
CLASS_PALETTE: tuple[str, ...] = (
    "#16a34a", "#2563eb", "#dc2626", "#0d9488", "#9333ea", "#ca8a04", "#db2777", "#ea580c", "#0284c7", "#4f46e5",
)
FALLBACK_COLOR = "#64748b"

# Narrowest visible time span in seconds; keeps min/max downsampling meaningful and zoom reversible.
MIN_VIEW_SPAN_S = 0.2
# Smallest interval accepted as a label, in seconds.
MIN_SEGMENT_S = 0.03
EDGE_GRAB_PX = 6.0


def next_palette_color(used: set[str]) -> str:
    """Return the first palette color not already used by another class."""
    for color in CLASS_PALETTE:
        if color.lower() not in {u.lower() for u in used}:
            return color
    return CLASS_PALETTE[len(used) % len(CLASS_PALETTE)]


def class_qcolor(colors: dict[str, str], label: str, alpha: int = 255) -> QColor:
    """Return the QColor of ``label`` with ``alpha`` (0..255), using a neutral fallback."""
    color = QColor(colors.get(label, FALLBACK_COLOR))
    color.setAlpha(alpha)
    return color


class TimelineWidget(QWidget):
    """Draw microphone, sEMG and IMU on one time axis and edit labeled intervals.

    Interaction: left-drag selects a range, a click inside a label selects it,
    dragging an edge of the active label resizes it, the wheel zooms around the
    pointer, right/middle-drag pans, and Delete removes the active label.

    Signals:
        selection_changed(float, float): Selected ``(start_s, end_s)`` after a drag or label click.
        segment_selected(int): Index in ``dataset.segments`` of a label chosen by click.
        segment_resized(int, float, float): Index and new bounds after an edge drag is released.
        delete_requested(int): Index of the active label when Delete is pressed.
        time_picked(float): Time in seconds of a plain click, used to seek the video.
        view_changed(float, float): Visible ``(start_s, end_s)`` whenever it changes,
            possibly many times during a drag, wheel zoom or playback.
    """

    selection_changed = Signal(float, float)
    segment_selected = Signal(int)
    segment_resized = Signal(int, float, float)
    delete_requested = Signal(int)
    time_picked = Signal(float)
    view_changed = Signal(float, float)

    _LEFT, _RIGHT, _TOP, _BOTTOM = 66.0, 16.0, 28.0, 24.0

    def __init__(self, parent: QWidget | None = None) -> None:
        """Create an empty timeline; data arrives through :meth:`set_dataset`."""
        super().__init__(parent)
        self.setMinimumHeight(300)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setMouseTracking(True)
        self._dataset: OrcAnalysisDataset | None = None
        self._colors: dict[str, str] = {}
        self._view = (0.0, 1.0)
        self._selection: tuple[float, float] | None = None
        self._active = -1
        self._cursor_s: float | None = None
        self._mode = ""
        self._anchor_s = 0.0
        self._pan_origin: tuple[float, float, float] | None = None
        self._ranges = (16.0, 100.0, 25.0)
        # Everything but the cursor is rendered once and reused while unchanged.
        self._cache: QPixmap | None = None
        self._cache_key: tuple | None = None
        self._revision = 0
        self._semg_display: tuple | None = None

    def set_dataset(self, dataset: OrcAnalysisDataset | None) -> None:
        """Bind a dataset, reset zoom to the full recording and cache the vertical ranges."""
        self._revision += 1
        self._dataset = dataset
        self._semg_display = None
        self._selection = None
        self._active = -1
        self._cursor_s = None
        if dataset is None or len(dataset.t_s) == 0:
            self._view = (0.0, 1.0)
            self.view_changed.emit(*self._view)
            self.update()
            return
        t0 = float(dataset.t_s[0])
        self._view = (t0, t0 + max(dataset.duration_s, MIN_VIEW_SPAN_S))
        # A new recording changes the scrollable extent even if the range is equal.
        self.view_changed.emit(*self._view)
        imu = np.concatenate([dataset.pitch_deg, dataset.roll_deg, dataset.yaw_deg])
        self._ranges = (
            max(16.0, float(np.max(np.abs(dataset.mic))) * 1.1),
            self._semg_range(),
            max(25.0, float(np.max(np.abs(imu))) * 1.15),
        )
        self.update()

    def set_semg_display(self, series: tuple | None) -> None:
        """Draw other sEMG traces than the dataset's, keeping zoom, selection and data.

        Args:
            series: ``(ch1, ch2, ch1_envelope, ch2_envelope)`` aligned to the
                dataset timeline, or ``None`` to draw the dataset again. A new
                dataset also drops it.
        """
        self._semg_display = series
        self._revision += 1
        if self._dataset is not None and len(self._dataset.t_s):
            self._ranges = (self._ranges[0], self._semg_range(), self._ranges[2])
        self.update()

    def _semg_series(self) -> tuple:
        """Return the sEMG traces and envelopes currently drawn."""
        ds = self._dataset
        return self._semg_display or (ds.semg_ch1, ds.semg_ch2, ds.semg1_rms_env, ds.semg2_rms_env)

    def _semg_range(self) -> float:
        """Return the half height of the sEMG axis in PCM units."""
        return max(100.0, float(np.max(np.abs(self._semg_series()[0]))) * 1.1)

    def set_class_colors(self, colors: dict[str, str]) -> None:
        """Replace the class-to-color map and repaint the labels."""
        self._colors = dict(colors)
        self.update()

    def set_active_segment(self, index: int) -> None:
        """Highlight label ``index`` (or none for -1), select its range and bring it into view."""
        self._active = index
        ds = self._dataset
        if ds is not None and 0 <= index < len(ds.segments):
            seg = ds.segments[index]
            self._selection = (seg.start_s, seg.end_s)
            self._ensure_visible(seg.start_s, seg.end_s)
        self.update()

    def set_cursor(self, t_s: float | None) -> None:
        """Move the vertical playback cursor; the view follows it when it leaves the screen."""
        self._cursor_s = t_s
        if t_s is not None and self._mode == "":
            self._ensure_visible(t_s, t_s)
        self.update()

    def view(self) -> tuple[float, float]:
        """Return the visible ``(start_s, end_s)`` in seconds."""
        return self._view

    def bounds(self) -> tuple[float, float]:
        """Return the full recording extent ``(start_s, end_s)`` in seconds."""
        return self._bounds()

    def cursor_s(self) -> float | None:
        """Return the playback cursor time in seconds, or ``None``."""
        return self._cursor_s

    def set_view_start(self, start_s: float) -> None:
        """Scroll to ``start_s`` seconds without changing the zoom."""
        lo, hi = self._bounds()
        span = self._view[1] - self._view[0]
        new0 = max(lo, min(hi - span, start_s))
        self._set_view(new0, new0 + span)
        self.update()

    def zoom(self, factor: float, pivot_s: float) -> None:
        """Multiply the visible span by ``factor``, keeping ``pivot_s`` (seconds) in place."""
        if self._dataset is None:
            return
        lo, hi = self._bounds()
        v0, v1 = self._view
        span = max(MIN_VIEW_SPAN_S, min(hi - lo, (v1 - v0) * factor))
        ratio = (pivot_s - v0) / max(1e-9, v1 - v0)
        new0 = max(lo, min(hi - span, pivot_s - ratio * span))
        self._set_view(new0, new0 + span)
        self.update()

    def _set_view(self, start_s: float, end_s: float) -> None:
        """Store the visible range and notify listeners when it changed."""
        if (start_s, end_s) == self._view:
            return
        self._view = (start_s, end_s)
        self.view_changed.emit(start_s, end_s)

    def current_selection(self) -> tuple[float, float] | None:
        """Return the selected ``(start_s, end_s)`` or ``None``."""
        return self._selection

    def active_segment(self) -> int:
        """Return the index in ``dataset.segments`` of the active label, or ``-1`` for none."""
        return self._active

    def clear_selection(self) -> None:
        """Drop the current range selection without touching labels."""
        self._selection = None
        self._active = -1
        self.update()

    def reset_zoom(self) -> None:
        """Show the whole recording again."""
        self.set_dataset_view_full()
        self.update()

    def set_dataset_view_full(self) -> None:
        """Set the view to the full time extent of the bound dataset."""
        ds = self._dataset
        if ds is not None and len(ds.t_s):
            t0 = float(ds.t_s[0])
            self._set_view(t0, t0 + max(ds.duration_s, MIN_VIEW_SPAN_S))

    def _bounds(self) -> tuple[float, float]:
        """Return the full recording extent in seconds."""
        ds = self._dataset
        if ds is None or len(ds.t_s) == 0:
            return 0.0, 1.0
        t0 = float(ds.t_s[0])
        return t0, t0 + max(ds.duration_s, MIN_VIEW_SPAN_S)

    def _ensure_visible(self, start_s: float, end_s: float) -> None:
        """Shift (never zoom) the view so ``[start_s, end_s]`` is inside it when it fits."""
        v0, v1 = self._view
        span = v1 - v0
        lo, hi = self._bounds()
        if start_s >= v0 and end_s <= v1:
            return
        if end_s - start_s >= span:
            new0 = start_s
        elif start_s < v0:
            new0 = start_s - 0.1 * span
        else:
            new0 = end_s - 0.9 * span
        new0 = max(lo, min(hi - span, new0))
        self._set_view(new0, new0 + span)

    def _plot_rect(self) -> QRectF:
        """Return the shared plot area of the three stacked tracks."""
        return QRectF(self._LEFT, self._TOP, max(10.0, self.width() - self._LEFT - self._RIGHT),
                      max(10.0, self.height() - self._TOP - self._BOTTOM))

    def _x_to_t(self, x: float) -> float:
        """Convert a widget X coordinate to recording time in seconds, clamped to the recording."""
        plot = self._plot_rect()
        v0, v1 = self._view
        lo, hi = self._bounds()
        t = v0 + (x - plot.left()) / max(1.0, plot.width()) * (v1 - v0)
        return max(lo, min(hi, t))

    def _t_to_x(self, t_s: float) -> float:
        """Convert recording time in seconds to a widget X coordinate (may lie outside the plot)."""
        plot = self._plot_rect()
        v0, v1 = self._view
        return plot.left() + (t_s - v0) / max(1e-9, v1 - v0) * plot.width()

    def _edge_at(self, x: float) -> tuple[int, str] | None:
        """Return ``(segment index, 'start'|'end')`` if ``x`` is on an edge of the active label."""
        ds = self._dataset
        if ds is None or not (0 <= self._active < len(ds.segments)):
            return None
        seg = ds.segments[self._active]
        if abs(x - self._t_to_x(seg.start_s)) <= EDGE_GRAB_PX:
            return self._active, "start"
        if abs(x - self._t_to_x(seg.end_s)) <= EDGE_GRAB_PX:
            return self._active, "end"
        return None

    def _segment_at(self, t_s: float) -> int:
        """Return the index of the narrowest label containing ``t_s``, or -1."""
        ds = self._dataset
        if ds is None:
            return -1
        hits = [(seg.end_s - seg.start_s, i) for i, seg in enumerate(ds.segments) if seg.start_s <= t_s <= seg.end_s]
        return min(hits)[1] if hits else -1

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        """Zoom the time axis around the pointer."""
        if self._dataset is None:
            return
        steps = event.angleDelta().y() / 120.0
        if steps == 0:
            return
        self.zoom(0.8 ** steps, self._x_to_t(event.position().x()))
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        """Start a selection, an edge drag, or a pan depending on the button and position."""
        if self._dataset is None:
            return
        self.setFocus()
        x = event.position().x()
        if event.button() in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton):
            self._mode = "pan"
            self._pan_origin = (x, self._view[0], self._view[1])
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        edge = self._edge_at(x)
        if edge is not None:
            self._mode = f"edge_{edge[1]}"
            return
        self._mode = "select"
        self._anchor_s = self._x_to_t(x)
        self._selection = (self._anchor_s, self._anchor_s)
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        """Update the active drag, or hint the resize cursor over an editable edge."""
        ds = self._dataset
        if ds is None:
            return
        x = event.position().x()
        if self._mode == "pan" and self._pan_origin is not None:
            ox, v0, v1 = self._pan_origin
            lo, hi = self._bounds()
            shift = -(x - ox) / max(1.0, self._plot_rect().width()) * (v1 - v0)
            new0 = max(lo, min(hi - (v1 - v0), v0 + shift))
            self._set_view(new0, new0 + (v1 - v0))
            self.update()
        elif self._mode == "select":
            t = self._x_to_t(x)
            self._selection = (min(self._anchor_s, t), max(self._anchor_s, t))
            self.update()
        elif self._mode.startswith("edge_") and 0 <= self._active < len(ds.segments):
            seg = ds.segments[self._active]
            t = self._x_to_t(x)
            if self._mode == "edge_start":
                seg.start_s = round(min(t, seg.end_s - MIN_SEGMENT_S), 3)
            else:
                seg.end_s = round(max(t, seg.start_s + MIN_SEGMENT_S), 3)
            self._selection = (seg.start_s, seg.end_s)
            self.update()
        else:
            on_edge = self._edge_at(x) is not None
            self.setCursor(Qt.CursorShape.SizeHorCursor if on_edge else Qt.CursorShape.CrossCursor)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        """Finish the active drag and emit the matching signal."""
        ds = self._dataset
        mode, self._mode = self._mode, ""
        if ds is None or not mode:
            return
        self.setCursor(Qt.CursorShape.CrossCursor)
        if mode == "pan":
            self._pan_origin = None
            return
        if mode.startswith("edge_"):
            if 0 <= self._active < len(ds.segments):
                seg = ds.segments[self._active]
                self.segment_resized.emit(self._active, seg.start_s, seg.end_s)
            return
        t = self._x_to_t(event.position().x())
        start, end = min(self._anchor_s, t), max(self._anchor_s, t)
        if end - start < 0.04:
            # A click, not a drag: pick the label under the pointer or just move the video.
            idx = self._segment_at(t)
            self.time_picked.emit(t)
            if idx >= 0:
                self._active = idx
                seg = ds.segments[idx]
                self._selection = (seg.start_s, seg.end_s)
                self.segment_selected.emit(idx)
                self.selection_changed.emit(seg.start_s, seg.end_s)
            else:
                self._active = -1
                self._selection = None
            self.update()
            return
        self._active = -1
        self._selection = (round(start, 3), round(end, 3))
        self.selection_changed.emit(*self._selection)
        self.update()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        """Delete removes the active label; Escape clears the selection."""
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self._active >= 0:
            self.delete_requested.emit(self._active)
        elif event.key() == Qt.Key.Key_Escape:
            self.clear_selection()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, _event) -> None:  # noqa: N802
        """Blit the cached signals, rendering them again only if needed, then the cursor."""
        key = self._static_key()
        if self._cache is None or key != self._cache_key:
            ratio = self.devicePixelRatioF()
            self._cache = QPixmap(self.size() * ratio)
            self._cache.setDevicePixelRatio(ratio)
            cache_painter = QPainter(self._cache)
            cache_painter.setFont(self.font())
            self._paint_static(cache_painter)
            cache_painter.end()
            self._cache_key = key
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._cache)
        if self._dataset is not None and self._cursor_s is not None:
            plot = self._plot_rect()
            cx = self._t_to_x(self._cursor_s)
            if plot.left() <= cx <= plot.right():
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                painter.setPen(QPen(QColor("#dc2626"), 1.6))
                painter.drawLine(QPointF(cx, plot.top() - 4), QPointF(cx, plot.bottom()))

    def _static_key(self) -> tuple:
        """Describe everything drawn except the cursor.

        Labels are compared by value because the dashboard edits them in place.
        """
        ds = self._dataset
        segments = () if ds is None else tuple((s.start_s, s.end_s, s.label) for s in ds.segments)
        return (self.width(), self.height(), self.devicePixelRatioF(), self._revision, self._view,
                self._selection, self._active, tuple(self._colors.items()), segments)

    def _paint_static(self, painter: QPainter) -> None:
        """Draw tracks, signals, labels, selection and time axis."""
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), QColor("#ffffff"))
        plot = self._plot_rect()
        ds = self._dataset
        if ds is None or len(ds.t_s) == 0:
            painter.setPen(QColor("#71717a"))
            painter.drawText(plot, Qt.AlignmentFlag.AlignCenter,
                             "Sem dados. Abra um arquivo .mat ou puxe a sessão atual.")
            return

        gap = 8.0
        track_h = (plot.height() - 2 * gap) / 3.0
        rects = [QRectF(plot.left(), plot.top() + i * (track_h + gap), plot.width(), track_h) for i in range(3)]
        titles = (
            ("Microfone · onda e envelope RMS", "#b45309"),
            ("sEMG · canal 1 (verde) e envelopes RMS (canal 2 em roxo)", "#0f766e"),
            ("IMU · pitch (azul) roll (verde) yaw (roxo), em °", "#2563eb"),
        )
        for rect in rects:
            painter.fillRect(rect, QColor("#fcfcfd"))
            painter.setPen(QPen(QColor("#f1f5f9"), 1))
            for g in range(1, 4):
                gy = rect.top() + g * rect.height() / 4.0
                painter.drawLine(QPointF(rect.left(), gy), QPointF(rect.right(), gy))
            painter.setPen(QPen(QColor("#e2e8f0"), 1))
            painter.drawRect(rect)

        self._paint_segments(painter, plot, rects)

        mic_max, emg_max, imu_max = self._ranges
        self._series(painter, rects[0], ds.mic, ds, -mic_max, mic_max, QColor(217, 119, 6, 125), 1.0)
        self._series(painter, rects[0], ds.mic_rms_env, ds, -mic_max, mic_max, QColor("#b45309"), 1.8)
        self._labels(painter, rects[0], f"+{mic_max:.0f}", "0", f"-{mic_max:.0f}")
        semg1, semg2, env1, env2 = self._semg_series()
        self._series(painter, rects[1], semg1, ds, -emg_max, emg_max, QColor(13, 148, 136, 110), 1.0)
        if float(np.max(np.abs(semg2))) > 1.0:
            self._series(painter, rects[1], env2, ds, -emg_max, emg_max, QColor("#7c3aed"), 1.4)
        self._series(painter, rects[1], env1, ds, -emg_max, emg_max, QColor("#0f766e"), 2.0)
        self._labels(painter, rects[1], f"+{emg_max:.0f}", "0", f"-{emg_max:.0f}")
        self._series(painter, rects[2], ds.pitch_deg, ds, -imu_max, imu_max, QColor("#2563eb"), 1.7)
        self._series(painter, rects[2], ds.roll_deg, ds, -imu_max, imu_max, QColor("#16a34a"), 1.5)
        self._series(painter, rects[2], ds.yaw_deg, ds, -imu_max, imu_max, QColor("#9333ea"), 1.5)
        self._labels(painter, rects[2], f"+{imu_max:.0f}°", "0°", f"-{imu_max:.0f}°")

        font = painter.font()
        font.setPointSizeF(8.0)
        font.setBold(True)
        painter.setFont(font)
        for rect, (title, color) in zip(rects, titles):
            painter.setPen(QColor(color).darker(120))
            painter.drawText(QRectF(rect.left() + 8, rect.top() + 3, rect.width() - 12, 16),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title)

        if self._selection is not None:
            x0, x1 = self._t_to_x(self._selection[0]), self._t_to_x(self._selection[1])
            sel = QRectF(max(plot.left(), x0), plot.top(), max(2.0, min(plot.right(), x1) - max(plot.left(), x0)),
                         plot.height())
            painter.fillRect(sel, QColor(37, 99, 235, 28))
            painter.setPen(QPen(QColor("#1d4ed8"), 1.6, Qt.PenStyle.DashLine))
            painter.drawRect(sel)

        self._paint_axis(painter, plot)

    def _paint_segments(self, painter: QPainter, plot: QRectF, rects: list[QRectF]) -> None:
        """Shade each visible label across the tracks and draw its name pill above the plot."""
        ds = self._dataset
        assert ds is not None
        font = painter.font()
        font.setPointSizeF(7.4)
        font.setBold(True)
        for idx, seg in enumerate(ds.segments):
            x0 = max(plot.left(), self._t_to_x(seg.start_s))
            x1 = min(plot.right(), self._t_to_x(seg.end_s))
            if x1 <= x0:
                continue
            active = idx == self._active
            fill = class_qcolor(self._colors, seg.label, 48 if active else 26)
            border = class_qcolor(self._colors, seg.label, 230 if active else 140)
            for rect in rects:
                painter.fillRect(QRectF(x0, rect.top(), x1 - x0, rect.height()), fill)
                painter.setPen(QPen(border, 2.0 if active else 1.0))
                painter.drawLine(QPointF(x0, rect.top()), QPointF(x0, rect.bottom()))
                painter.drawLine(QPointF(x1, rect.top()), QPointF(x1, rect.bottom()))
            pill = QRectF(x0 + 1, plot.top() - 22, max(24.0, x1 - x0 - 2), 18)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(class_qcolor(self._colors, seg.label, 235 if active else 185))
            painter.drawRoundedRect(pill, 4, 4)
            painter.setFont(font)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(pill.adjusted(4, 0, -4, 0), Qt.AlignmentFlag.AlignCenter, f"#{idx + 1} {seg.label}")

    def _paint_axis(self, painter: QPainter, plot: QRectF) -> None:
        """Draw ten time ticks for the visible span."""
        v0, v1 = self._view
        font = painter.font()
        font.setPointSizeF(7.8)
        font.setBold(False)
        painter.setFont(font)
        painter.setPen(QColor("#52525b"))
        decimals = 2 if (v1 - v0) < 5.0 else 1
        for i in range(11):
            x = plot.left() + i * plot.width() / 10.0
            painter.drawText(QRectF(x - 26, plot.bottom() + 4, 52, 16), Qt.AlignmentFlag.AlignCenter,
                             f"{v0 + i * (v1 - v0) / 10.0:.{decimals}f}s")

    @staticmethod
    def _labels(painter: QPainter, rect: QRectF, top: str, mid: str, bottom: str) -> None:
        """Write the three Y-axis labels to the left of a track."""
        font = painter.font()
        font.setPointSizeF(7.5)
        font.setBold(False)
        painter.setFont(font)
        painter.setPen(QColor("#64748b"))
        align = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        painter.drawText(QRectF(2, rect.top() - 2, 58, 14), align, top)
        painter.drawText(QRectF(2, rect.center().y() - 7, 58, 14), align, mid)
        painter.drawText(QRectF(2, rect.bottom() - 12, 58, 14), align, bottom)

    def _series(self, painter: QPainter, rect: QRectF, values: np.ndarray, ds: OrcAnalysisDataset,
                y_min: float, y_max: float, color: QColor, width: float) -> None:
        """Draw the visible part of ``values`` using per-pixel min/max downsampling."""
        n_total = len(values)
        if n_total < 2:
            return
        v0, v1 = self._view
        t0 = float(ds.t_s[0])
        rate = float(max(1, ds.mic_rate_hz))
        i0 = max(0, min(n_total - 2, int((v0 - t0) * rate)))
        i1 = max(i0 + 2, min(n_total, int((v1 - t0) * rate) + 1))
        chunk = np.nan_to_num(np.asarray(values[i0:i1], dtype=np.float64))
        n = len(chunk)
        if n < 2:
            return
        span = max(1e-9, y_max - y_min)
        cols = max(1, int(rect.width()))

        def to_y(v: np.ndarray) -> np.ndarray:
            return rect.bottom() - np.clip((v - y_min) / span, 0.0, 1.0) * rect.height()

        painter.save()
        painter.setClipRect(rect)
        painter.setPen(QPen(color, width))
        if n <= cols * 2:
            xs = rect.left() + np.arange(n) / float(n - 1) * rect.width()
            polygon = QPolygonF([QPointF(float(x), float(y)) for x, y in zip(xs, to_y(chunk))])
            painter.drawPolyline(polygon)
        else:
            usable = (n // cols) * cols
            blocks = chunk[:usable].reshape(cols, -1)
            lo, hi = to_y(blocks.min(axis=1)), to_y(blocks.max(axis=1))
            for c in range(cols):
                x = rect.left() + c
                painter.drawLine(QPointF(x, float(hi[c])), QPointF(x, float(lo[c])))
        painter.restore()


class PcaScatterWidget(QWidget):
    """Plot the PC1 x PC2 projection of the labeled windows, colored by class.

    Windows that the leave-one-out classifier got wrong get a red ring, so a
    reader can see which classes overlap in feature space.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        """Create an empty plot that shows a hint until a report is bound."""
        super().__init__(parent)
        self.setMinimumSize(360, 300)
        self._report: OrcMLReport | None = None
        self._message = "Rotule janelas para ver os clusters."
        self._colors: dict[str, str] = {}
        self._selected = -1

    def set_report(self, report: OrcMLReport | None, message: str = "") -> None:
        """Bind a trained report, or show ``message`` when training is not possible."""
        self._report = report
        if message:
            self._message = message
        self.update()

    def set_class_colors(self, colors: dict[str, str]) -> None:
        """Replace the class-to-color map."""
        self._colors = dict(colors)
        self.update()

    def set_selected(self, index: int) -> None:
        """Emphasize the sample with row ``index`` (-1 for none)."""
        self._selected = index
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        """Draw axes, samples and the class legend."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), QColor("#ffffff"))
        plot = QRectF(46.0, 14.0, max(10.0, self.width() - 62.0), max(10.0, self.height() - 74.0))
        painter.setPen(QPen(QColor("#e2e8f0"), 1))
        painter.drawRect(plot)
        report = self._report
        if report is None or len(report.pca_coords) == 0:
            painter.setPen(QColor("#71717a"))
            painter.drawText(plot, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._message)
            return

        coords = report.pca_coords
        lo = coords.min(axis=0)
        hi = coords.max(axis=0)
        pad = np.maximum((hi - lo) * 0.1, 0.5)
        lo, hi = lo - pad, hi + pad

        def to_point(row: np.ndarray) -> QPointF:
            x = plot.left() + (float(row[0]) - lo[0]) / float(hi[0] - lo[0]) * plot.width()
            y = plot.bottom() - (float(row[1]) - lo[1]) / float(hi[1] - lo[1]) * plot.height()
            return QPointF(x, y)

        if lo[0] < 0 < hi[0]:
            x0 = to_point(np.array([0.0, lo[1]]))
            painter.setPen(QPen(QColor("#e2e8f0"), 1, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(x0.x(), plot.top()), QPointF(x0.x(), plot.bottom()))
        if lo[1] < 0 < hi[1]:
            y0 = to_point(np.array([lo[0], 0.0]))
            painter.setPen(QPen(QColor("#e2e8f0"), 1, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(plot.left(), y0.y()), QPointF(plot.right(), y0.y()))

        for i, row in enumerate(coords):
            label = report.sample_labels[i]
            center = to_point(row)
            radius = 8.0 if i == self._selected else 5.5
            painter.setBrush(class_qcolor(self._colors, label, 215))
            painter.setPen(QPen(QColor("#18181b") if i == self._selected else QColor("#ffffff"), 1.4))
            painter.drawEllipse(center, radius, radius)
            if report.predicted_labels[i] != label:
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor("#dc2626"), 1.8))
                painter.drawEllipse(center, radius + 3.0, radius + 3.0)

        painter.setPen(QColor("#52525b"))
        painter.drawText(QRectF(plot.left(), plot.bottom() + 4, plot.width(), 16), Qt.AlignmentFlag.AlignCenter,
                         f"PC1 ({report.pca_variance_ratio[0]:.1f}% da variância)")
        painter.save()
        painter.translate(14, plot.center().y())
        painter.rotate(-90)
        painter.drawText(QRectF(-plot.height() / 2, -8, plot.height(), 16), Qt.AlignmentFlag.AlignCenter,
                         f"PC2 ({report.pca_variance_ratio[1]:.1f}%)")
        painter.restore()

        x = plot.left()
        y = self.height() - 30.0
        for name in report.class_names:
            painter.setBrush(class_qcolor(self._colors, name))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(x + 5, y + 8), 5, 5)
            painter.setPen(QColor("#3f3f46"))
            width = painter.fontMetrics().horizontalAdvance(name) + 8
            painter.drawText(QRectF(x + 14, y, width, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                             name)
            x += width + 26
            if x > plot.right() - 60:
                x = plot.left()
                y += 16


class ClassEditorDialog(QDialog):
    """Let the user add, rename, recolor and remove label classes.

    A class that still has labeled segments cannot be removed, so no label ever
    points at a class that disappeared. Renames are reported so the caller can
    update existing segments.
    """

    def __init__(self, classes: dict[str, str], usage: dict[str, int], parent: QWidget | None = None) -> None:
        """Build the dialog.

        Args:
            classes: Current ordered mapping of class name to ``#rrggbb`` color.
            usage: Number of labeled segments per class name.
            parent: Qt lifetime owner.
        """
        super().__init__(parent)
        self.setWindowTitle("Editar classes de eventos")
        self.setMinimumWidth(360)
        self._usage = dict(usage)
        self._entries: list[dict[str, str | None]] = [
            {"orig": name, "name": name, "color": color} for name, color in classes.items()
        ]
        layout = QVBoxLayout(self)
        self._list = QListWidget()
        layout.addWidget(self._list, 1)
        row = QHBoxLayout()
        for text, handler in (("Adicionar", self._add), ("Renomear", self._rename),
                              ("Cor…", self._recolor), ("Remover", self._remove)):
            button = QPushButton(text)
            button.clicked.connect(handler)
            row.addWidget(button)
        layout.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._refresh()

    def result_classes(self) -> dict[str, str]:
        """Return the edited ordered class-to-color mapping."""
        return {str(e["name"]): str(e["color"]) for e in self._entries}

    def renames(self) -> dict[str, str]:
        """Return ``{old_name: new_name}`` for every class that was renamed."""
        return {str(e["orig"]): str(e["name"]) for e in self._entries
                if e["orig"] is not None and e["orig"] != e["name"]}

    def _refresh(self) -> None:
        """Rebuild the list widget from the working entries."""
        self._list.clear()
        for entry in self._entries:
            used = self._usage.get(str(entry["orig"]), 0) if entry["orig"] is not None else 0
            item = QListWidgetItem(f"{entry['name']}  ·  {used} rótulo(s)")
            item.setForeground(QColor(str(entry["color"])).darker(115))
            self._list.addItem(item)

    def _selected_entry(self) -> dict[str, str | None] | None:
        """Return the entry selected in the list, or ``None``."""
        row = self._list.currentRow()
        return self._entries[row] if 0 <= row < len(self._entries) else None

    def _ask_name(self, title: str, initial: str = "") -> str | None:
        """Prompt for a unique non-empty class name; return ``None`` if cancelled or invalid."""
        text, ok = QInputDialog.getText(self, title, "Nome da classe:", text=initial)
        name = text.strip()
        if not ok or not name:
            return None
        if any(e["name"] == name and e["name"] != initial for e in self._entries):
            QMessageBox.information(self, title, f"Já existe uma classe chamada '{name}'.")
            return None
        return name

    def _add(self) -> None:
        """Append a new class with the next free palette color."""
        name = self._ask_name("Nova classe")
        if name is None:
            return
        used = {str(e["color"]) for e in self._entries}
        self._entries.append({"orig": None, "name": name, "color": next_palette_color(used)})
        self._refresh()

    def _rename(self) -> None:
        """Rename the selected class."""
        entry = self._selected_entry()
        if entry is None:
            return
        name = self._ask_name("Renomear classe", str(entry["name"]))
        if name is not None:
            entry["name"] = name
            self._refresh()

    def _recolor(self) -> None:
        """Pick a new color for the selected class."""
        entry = self._selected_entry()
        if entry is None:
            return
        color = QColorDialog.getColor(QColor(str(entry["color"])), self, "Cor da classe")
        if color.isValid():
            entry["color"] = color.name()
            self._refresh()

    def _remove(self) -> None:
        """Remove the selected class unless segments still use it."""
        entry = self._selected_entry()
        if entry is None:
            return
        in_use = self._usage.get(str(entry["orig"]), 0) if entry["orig"] is not None else 0
        if in_use:
            QMessageBox.information(self, "Remover classe",
                                    f"'{entry['name']}' tem {in_use} rótulo(s). Remova ou reclassifique-os antes.")
            return
        if len(self._entries) <= 1:
            QMessageBox.information(self, "Remover classe", "Mantenha pelo menos uma classe.")
            return
        self._entries.remove(entry)
        self._refresh()
