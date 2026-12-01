"""Draw bounded telemetry traces with Qt, following the workstation graph style."""

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget


class OrcWaveform(QWidget):
    """Display a min/max envelope so narrow signal peaks survive downsampling."""

    def __init__(self, title: str, rate: int, *, color: str, amplitude: float,
                 parent: QWidget | None = None) -> None:
        """Create a graph using PCM amplitude and seconds, not calibrated volts.

        Args:
            title: Human-readable channel and sampling specification.
            rate: Per-channel sample rate in Hz.
            color: Qt color string used for the trace.
            amplitude: Initial half-height of the amplitude axis in PCM units.
            parent: Qt lifetime owner.
        """
        super().__init__(parent)
        self.title, self.rate, self.color = title, rate, QColor(color)
        self.amplitude, self.offset, self.seconds = amplitude, 0.0, 5.0
        self._samples: tuple[float, ...] = ()
        self._series: tuple[tuple[str, QColor, tuple[float, ...]], ...] = ()
        self._available = False
        # Full period of a circular quantity (360 for degrees); None for linear signals.
        self.wrap: float | None = None
        self.setMinimumHeight(132)
        self.setAccessibleName(title)

    def set_samples(self, values: tuple[float, ...], *, available: bool) -> None:
        """Replace a bounded snapshot on the GUI thread and schedule painting."""
        self._samples, self._available = values, available
        self._series = ()
        self.update()

    def set_series(self, series: tuple[tuple[str, str, tuple[float, ...]], ...]) -> None:
        """Overlay named traces on one axis, retaining NaN gaps independently.

        Args:
            series: Tuples containing a legend label, Qt color, and samples
                on the same sample-rate/time scale. Called on the GUI thread.
        """
        self._series = tuple((label, QColor(color), values) for label, color, values in series)
        self._available = any(math.isfinite(v) for _, _, values in self._series for v in values)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        """Render a grid and per-pixel envelope, leaving missing samples blank."""
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#ffffff"))
        plot = QRectF(58, 28, max(1, self.width() - 78), max(1, self.height() - 56))
        painter.setPen(QColor("#354052"))
        painter.drawText(QRectF(12, 3, self.width() - 24, 22), self.title)
        font = painter.font()
        font.setPointSizeF(8)
        painter.setFont(font)
        step = 76
        legend_x = max(290, self.width() - max(164, len(self._series) * step + 14))
        for label, color, _ in self._series:
            painter.setPen(QPen(color, 2))
            painter.drawLine(QPointF(legend_x, 14), QPointF(legend_x + 15, 14))
            painter.drawText(QRectF(legend_x + 20, 3, 54, 22), label)
            legend_x += step
        for i in range(5):
            y = plot.top() + i * plot.height() / 4
            painter.setPen(QPen(QColor("#e1e7ed"), 1))
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(QColor("#526475"))
            value = self.offset + self.amplitude * (1 - i / 2)
            painter.drawText(QRectF(0, y - 9, 51, 18), Qt.AlignmentFlag.AlignRight, f"{value:g}")
        for i in range(6):
            x = plot.left() + i * plot.width() / 5
            painter.setPen(QPen(QColor("#e1e7ed"), 1))
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            painter.setPen(QColor("#526475"))
            painter.drawText(QRectF(x - 24, plot.bottom() + 3, 48, 18),
                             Qt.AlignmentFlag.AlignCenter, f"{-self.seconds + i*self.seconds/5:g}s")
        if not self._available:
            painter.drawText(plot, Qt.AlignmentFlag.AlignCenter, "No current data")
            return
        for _, color, samples in self._series or (("", self.color, self._samples),):
            self._draw_trace(painter, plot, samples, color)

    def _draw_trace(self, painter: QPainter, plot: QRectF,
                    samples: tuple[float, ...], color: QColor) -> None:
        """Draw one trace with the shared scale, breaking paths at missing data."""
        count = max(1, int(self.seconds * self.rate))
        values = samples[-count:]
        pad = count - len(values)
        columns = max(1, int(plot.width()))
        painter.setClipRect(plot)
        painter.setPen(QPen(color, 1))
        previous = None
        # A step larger than half a period is a wrap, which must not be joined.
        limit = self.wrap / 2 if self.wrap else math.inf
        last = math.nan
        if count <= columns:
            # At high zoom, connect actual samples instead of empty pixel bins.
            for index, value in enumerate(values):
                if not math.isfinite(value):
                    previous = None
                    continue
                point = QPointF(plot.left() + (pad + index) * plot.width() / max(1, count - 1),
                                plot.center().y() - (value - self.offset) * plot.height() / (2 * self.amplitude))
                if previous is not None and not abs(value - last) > limit:
                    painter.drawLine(previous, point)
                else:
                    painter.drawPoint(point)
                previous, last = point, value
            return
        for col in range(columns):
            start = max(0, int(col * count / columns) - pad)
            end = min(len(values), int((col + 1) * count / columns) - pad)
            chunk = values[start:end] if end > start else ()
            valid = [v for v in chunk if math.isfinite(v)]
            if not valid:
                previous = None
                continue
            x = plot.left() + col
            scale = plot.height() / (2 * self.amplitude)
            high = plot.center().y() - (max(valid) - self.offset) * scale
            low = plot.center().y() - (min(valid) - self.offset) * scale
            point = QPointF(x, plot.center().y() - (valid[-1] - self.offset) * scale)
            if max(valid) - min(valid) > limit:
                painter.drawPoint(point)
            else:
                painter.drawLine(QPointF(x, high), QPointF(x, low))
            # Do not bridge a detected gap inside a min/max bucket.
            if previous is not None and len(valid) == len(chunk) and not abs(valid[0] - last) > limit:
                painter.drawLine(previous, point)
            previous = point if len(valid) == len(chunk) else None
            last = valid[-1]
