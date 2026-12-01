"""Render the per-sensor/per-channel status of the ORC UART test mode.

``evaluate_diag`` is pure (no Qt) so the thresholds can be unit-tested; the
widget only paints its rows. Input is the DIAG v1 frame the test firmware pushes
every 250 ms, so this panel also works while the stream is stopped (mic, IMU and
link), and shows the sEMG wires once Play starts the SAADC.
"""

from dataclasses import dataclass
import math

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QVBoxLayout, QWidget

from tiresias_workstation.domain.orc import AUDIO_DK_VDD_V, OrcDiag

OK, WARN, ERROR, IDLE = "ok", "warn", "error", "idle"
COLORS = {OK: "#16834a", WARN: "#9c6900", ERROR: "#bd3030", IDLE: "#687580"}
STALE_S = 1.0
# |L-R| of 21 SAADC codes (~18 mV) already saturates PCM16 after the 100x gain.
SEMG_SATURATION_MV = 21 * 3600 / 4096
# 1600 PCM16 = one SAADC code of L-R difference after (code*16)*100.
DIFF_PER_CODE = 1600


@dataclass(frozen=True, slots=True)
class StatusRow:
    """One rendered line: severity, sensor/channel name, short state and details."""

    level: str
    name: str
    state: str
    detail: str


ROW_NAMES = (
    "Link UART · VCOM0 J-Link",
    "Microfone · CS47L63 IN2L (P14 TIP)",
    "IMU · BMI270 (I2C1 0x68)",
    "sEMG fio L · A0 / P0.04",
    "sEMG fio R · A3 / P0.07",
    "sEMG canal 1 · (L − R) × 100",
    "sEMG canal 2",
)


def _dbfs(value: int) -> str:
    """Format a PCM16 magnitude as dBFS."""
    return "−∞" if value <= 0 else f"{20 * math.log10(value / 32768):.1f}"


def _volts(code: int) -> float:
    """Convert a SAADC code to pin volts."""
    return OrcDiag.code_to_volts(code)


def _gate_text(flags: int) -> str:
    """Describe the gate flags copied from the features characteristic."""
    if flags & 0x02:
        return "calibrando"
    if flags & 0x20:
        return "erro de calibração"
    if flags & 0x01:
        return "ligado/" + ("aberto" if flags & 0x10 else "fechado")
    return "desligado"


def _wire_row(name: str, diag: OrcDiag, ch: int) -> StatusRow:
    """Classify one sEMG electrode wire from its SAADC min/max/last codes."""
    gate = _semg_gate(name, diag)
    if gate:
        return gate
    low, high, last = diag.wire_min[ch], diag.wire_max[ch], diag.wire_last[ch]
    detail = (f"atual {_volts(last):.3f} V · mín {_volts(low):.3f} V · máx {_volts(high):.3f} V · "
              f"p-p {(_volts(high) - _volts(low)) * 1000:.0f} mV · {diag.semg_samples} amostras")
    if _volts(high) >= AUDIO_DK_VDD_V:
        return StatusRow(ERROR, name, "≥ 1,8 V (VDD): use divisor resistivo", detail)
    if _volts(high) >= AUDIO_DK_VDD_V - 0.1:
        return StatusRow(WARN, name, "Perto do limite de 1,8 V", detail)
    if high <= 12:
        return StatusRow(WARN, name, "≈ 0 V: fio solto ou em curto com GND?", detail)
    if high - low <= 2:
        return StatusRow(WARN, name, "Sem variação: eletrodo desconectado?", detail)
    return StatusRow(OK, name, "Sinal presente", detail)


def _semg_gate(name: str, diag: OrcDiag) -> StatusRow | None:
    """Return the shared sEMG state when no wire values can be judged."""
    if diag.semg_simulated:
        return StatusRow(IDLE, name, "Simulado (CONFIG_ORC_SEMG_SIMULATION)", "Sem leitura física do SAADC.")
    if not diag.semg_ready:
        return StatusRow(ERROR, name, "SAADC/TIMER0 não inicializado", "Veja o log RTT do DK (semg_adc).")
    if diag.semg_adc_errors:
        return StatusRow(ERROR, name, f"{diag.semg_adc_errors} falha(s) de conversão", "Veja o log RTT do DK.")
    if diag.semg_samples == 0:
        if diag.streaming:
            return StatusRow(ERROR, name, "Sem amostras com stream ativo", "O timer do SAADC não iniciou.")
        return StatusRow(IDLE, name, "Parado: pressione Play para amostrar", "O SAADC só roda durante o stream.")
    return None


def evaluate_diag(diag: OrcDiag | None, age_s: float, connected: bool,
                  previous: OrcDiag | None = None, error: str = "") -> list[StatusRow]:
    """Classify every sensor and channel of the latest DIAG.

    Args:
        diag: Latest decoded DIAG, or ``None`` before the first frame.
        age_s: Seconds since that DIAG arrived on the PC.
        connected: Whether the UART session is confirmed.
        previous: The DIAG shown before, to detect new link errors.
        error: Last DIAG decode error, if any.

    Returns:
        One row per entry of ``ROW_NAMES``, in that order.
    """
    link, mic, imu, wire_l, wire_r, diff, ch2 = ROW_NAMES
    unused = StatusRow(IDLE, ch2, "Desativado", "Firmware de 1 canal diferencial (3 fios: L, R e GND).")
    if not connected:
        return [StatusRow(IDLE, link, "Desconectado", "Conecte o receptor ORC · UART modo teste em Devices.")] + [
            StatusRow(IDLE, name, "Sem dados", "") for name in ROW_NAMES[1:-1]] + [unused]
    if diag is None or age_s > STALE_S:
        state = "Aguardando DIAG do DK…" if diag is None else f"Sem DIAG há {age_s:.1f} s"
        detail = error or "Confira a COM (VCOM0), o cabo USB de debug e o firmware de teste."
        return [StatusRow(WARN if diag is None else ERROR, link, state, detail)] + [
            StatusRow(IDLE, name, "Sem dados recentes", "") for name in ROW_NAMES[1:-1]] + [unused]

    rows = []
    new_link_errors = previous is not None and (
        diag.rx_errors > previous.rx_errors or diag.tx_dropped > previous.tx_dropped)
    link_detail = (f"DK {'transmitindo' if diag.streaming else 'parado'} · {'Precision' if diag.precision else 'ECO'} · "
                   f"quadros TX {diag.tx_frames} (descartados {diag.tx_dropped}) · RX {diag.rx_frames} "
                   f"(erros {diag.rx_errors}) · uptime {diag.uptime_ms / 1000:.0f} s")
    if new_link_errors:
        rows.append(StatusRow(WARN, link, "Erros/descartes novos no link", link_detail))
    elif diag.slab_drops or diag.semg_drops:
        rows.append(StatusRow(WARN, link, f"Fila do DK descartou {diag.slab_drops} bloco(s)", link_detail))
    else:
        rows.append(StatusRow(OK, link, "Ativo", link_detail))

    mic_detail = (f"PGA {diag.pga_db} dB · pico {_dbfs(diag.mic_peak)} dBFS · RMS {_dbfs(diag.mic_rms)} dBFS · "
                  f"{diag.audio_blocks} blocos em {diag.window_ms} ms · gate {_gate_text(diag.gate_flags)}")
    if not diag.codec_ready:
        rows.append(StatusRow(ERROR, mic, "Codec/I2S com falha", mic_detail))
    elif diag.audio_blocks == 0:
        rows.append(StatusRow(ERROR, mic, "Sem blocos de áudio I2S", mic_detail))
    elif diag.audio_gaps:
        rows.append(StatusRow(WARN, mic, f"{diag.audio_gaps} falha(s) de captura", mic_detail))
    elif diag.mic_peak <= 1:
        rows.append(StatusRow(WARN, mic, "Silêncio absoluto: mic sem sinal/alimentação?", mic_detail))
    elif diag.mic_peak >= 32000:
        rows.append(StatusRow(WARN, mic, "Clipping: reduza o PGA (VOL−)", mic_detail))
    else:
        rows.append(StatusRow(OK, mic, "Sinal presente", mic_detail))

    imu_detail = (f"Pitch {diag.pitch:+d}° · Roll {diag.roll:+d}° · Yaw {diag.yaw:+d}° · "
                  + (f"idade {diag.imu_age_ms} ms" if diag.imu_age_ms != 0xFFFF else "sem leitura")
                  + f" · {diag.imu_valid_count} válidas / {diag.imu_invalid_count} inválidas na janela")
    if not diag.imu_present:
        rows.append(StatusRow(ERROR, imu, "Não inicializado: SDA P1.02, SCL P1.03, 1,8 V, 0x68",
                              "Veja o CHIP_ID no log RTT do DK."))
    elif not diag.imu_valid:
        rows.append(StatusRow(ERROR, imu, "Sem leitura válida recente", imu_detail))
    elif diag.imu_invalid_count:
        rows.append(StatusRow(WARN, imu, "Leituras inválidas na janela", imu_detail))
    else:
        rows.append(StatusRow(OK, imu, "Lendo a 50 Hz", imu_detail))

    rows.append(_wire_row(wire_l, diag, 0))
    rows.append(_wire_row(wire_r, diag, 1))

    gate = _semg_gate(diff, diag)
    diff_detail = (f"atual {diag.diff_last:+d} · pico |{diag.diff_peak}| PCM16 · saturações {diag.diff_saturated} · "
                   "ganho digital 100× (+40 dB)")
    if gate:
        rows.append(gate)
    elif diag.diff_saturated:
        rows.append(StatusRow(WARN, diff, f"Saturando: |L − R| > ~{SEMG_SATURATION_MV:.0f} mV", diff_detail))
    elif diag.diff_peak < DIFF_PER_CODE:
        rows.append(StatusRow(WARN, diff, "Diferença nula: L e R no mesmo potencial?", diff_detail))
    else:
        rows.append(StatusRow(OK, diff, "Sinal presente", diff_detail))
    rows.append(unused)
    return rows


class OrcStatusPanel(QFrame):
    """Show the active sensors/channels in two columns; repaint only changes.

    Idle rows (no data, stopped, simulated or disabled) are hidden. Warnings and
    errors stay visible, and so does the link row, so the panel is never empty.

    Attributes:
        grid: Two-column layout holding the currently visible cells.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        """Build one detached cell per row without touching any backend."""
        super().__init__(parent)
        self.setObjectName("orcStatusPanel")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        title = QLabel("Status dos sensores e canais · modo teste UART")
        title.setObjectName("pageSubtitle")
        layout.addWidget(title)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(24)
        self.grid.setVerticalSpacing(8)
        self.grid.setColumnStretch(0, 1)
        self.grid.setColumnStretch(1, 1)
        self._cells = []
        for name in ROW_NAMES:
            # Parented from the start so showing a cell never opens a window.
            cell = QWidget(self)
            cell.setAccessibleName(name)
            cell.hide()
            body = QGridLayout(cell)
            body.setContentsMargins(0, 0, 0, 0)
            body.setHorizontalSpacing(8)
            body.setVerticalSpacing(2)
            body.setColumnStretch(2, 1)
            dot, label, state, detail = QLabel("●"), QLabel(name), QLabel("—"), QLabel("")
            state.setWordWrap(True)
            detail.setWordWrap(True)
            detail.setObjectName("pageSubtitle")
            dot.setAccessibleName(f"Severidade: {name}")
            body.addWidget(dot, 0, 0)
            body.addWidget(label, 0, 1)
            body.addWidget(state, 0, 2)
            body.addWidget(detail, 1, 1, 1, 2)
            self._cells.append((cell, dot, state, detail))
        layout.addLayout(self.grid)
        self._visible = ()
        self._previous = None
        self._shown = None

    def show_diag(self, diag: OrcDiag | None, age_s: float, connected: bool, error: str = "") -> None:
        """Evaluate and paint the latest DIAG; cheap when nothing changed.

        Called by the ORC screen's 20 Hz UI timer on the Qt thread.

        Args:
            diag: Latest decoded DIAG, or ``None`` before the first frame.
            age_s: Seconds since the DIAG was received by the PC.
            connected: Whether the UART session is confirmed.
            error: Last DIAG decode error, shown while no fresh DIAG exists.
        """
        if not connected:
            self._previous = self._shown = None
        elif diag is not None and diag is not self._shown:
            self._previous, self._shown = self._shown, diag
        rows = evaluate_diag(diag, age_s, connected, self._previous, error)
        # The first row is the link: it explains why the others are missing.
        self._arrange(tuple(i for i, row in enumerate(rows) if i == 0 or row.level != IDLE))
        for (cell, dot, state, detail), row in zip(self._cells, rows):
            # Healthy rows keep their numbers in the tooltip to save height.
            inline = "" if row.level == OK else row.detail
            if cell.toolTip() != row.detail:
                cell.setToolTip(row.detail)
            style = f"color: {COLORS[row.level]};"
            if dot.styleSheet() != style:
                dot.setStyleSheet(style)
                state.setStyleSheet(style)
            if state.text() != row.state:
                state.setText(row.state)
            if detail.text() != inline:
                detail.setText(inline)
            detail.setVisible(bool(inline))

    def _arrange(self, visible: tuple[int, ...]) -> None:
        """Place the visible cells top-down in two columns when the set changes.

        Args:
            visible: Indexes into ``ROW_NAMES`` to display, in display order.
        """
        if visible == self._visible:
            return
        for index in self._visible:
            cell = self._cells[index][0]
            self.grid.removeWidget(cell)
            cell.hide()
        per_column = (len(visible) + 1) // 2
        for position, index in enumerate(visible):
            cell = self._cells[index][0]
            self.grid.addWidget(cell, position % per_column, position // per_column, Qt.AlignmentFlag.AlignTop)
            cell.show()
        self._visible = visible
