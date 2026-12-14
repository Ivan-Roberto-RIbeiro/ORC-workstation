"""Offer the sEMG band-pass, 60 Hz notch and RMS gate, on the DK and on the plot.

``OrcSemgDkFilterPanel`` edits the filters the test-mode firmware applies before
its gain, and ``OrcSemgDkGatePanel`` the RMS gate applied after it.
``OrcSemgFilterPanel`` only changes what is drawn: recordings keep the
samples received from the DK, and nothing is sent to the device.
"""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from tiresias_workstation.application.orc_semg_filter import (
    SCIPY_LOADER, effective_band, filter_samples, rms_gate,
)
from tiresias_workstation.domain.orc import OrcSemgDkFilter, OrcSemgDkGate

DEFAULT_LOW_HZ, DEFAULT_HIGH_HZ = 20, 450
# In the counts drawn on the plot; suggested for a PCM12 recording at rest.
DEFAULT_PLOT_GATE = 220


class OrcSemgFilterPanel(QFrame):
    """Switches and settings of the sEMG display filters and RMS gate.

    The settings last while the application is open.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        """Build the controls with filters and gate disabled."""
        super().__init__(parent)
        self.setObjectName("deviceCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        heading = QLabel("sEMG · filtros do gráfico")
        heading.setObjectName("selectedPrescriptionTitle")
        layout.addWidget(heading)
        row = QHBoxLayout()
        self.enabled_check = QCheckBox("Ativar passa-banda")
        self.notch_check = QCheckBox("Notch 60 Hz")
        self.low = self._spin(1, 1200, DEFAULT_LOW_HZ, "Corte inferior do passa-banda sEMG")
        self.high = self._spin(2, 1249, DEFAULT_HIGH_HZ, "Corte superior do passa-banda sEMG")
        row.addWidget(self.enabled_check)
        row.addWidget(QLabel("Corte inferior"))
        row.addWidget(self.low)
        row.addWidget(QLabel("Corte superior"))
        row.addWidget(self.high)
        row.addWidget(self.notch_check)
        row.addStretch()
        layout.addLayout(row)
        gate_row = QHBoxLayout()
        self.gate_check = QCheckBox("Gate por RMS")
        self.gate_threshold = QSpinBox()
        self.gate_threshold.setRange(1, 32767)
        self.gate_threshold.setValue(DEFAULT_PLOT_GATE)
        self.gate_threshold.setAccessibleName("Limiar RMS do gate no gráfico sEMG")
        gate_row.addWidget(self.gate_check)
        gate_row.addWidget(QLabel("Limiar RMS (contagens do gráfico)"))
        gate_row.addWidget(self.gate_threshold)
        gate_row.addStretch()
        layout.addLayout(gate_row)
        gate_note = QLabel("O gate zera o traço enquanto o RMS de 100 ms não passa do limiar e segura aberto por "
                           "mais 100 ms. Ele esconde o repouso, mas também contrações fracas e o início de cada "
                           "contração; não limpa o ruído durante a contração.")
        gate_note.setWordWrap(True)
        gate_note.setObjectName("pageSubtitle")
        layout.addWidget(gate_note)
        note = QLabel("Passa-banda Butterworth de 4ª ordem e notch de 60 Hz (largura de 2 Hz, sem harmônicos), "
                      "só no gráfico, com o stream ligado ou parado. A gravação .mat guarda o sinal bruto. O corte superior é limitado abaixo da metade da taxa de "
                      "amostragem. O filtro não recupera um sinal já saturado no DK: nesse caso, reduza o ganho.")
        note.setWordWrap(True)
        note.setObjectName("pageSubtitle")
        layout.addWidget(note)

    @staticmethod
    def _spin(low: int, high: int, value: int, name: str) -> QSpinBox:
        """Create a bounded frequency spin box in Hz."""
        spin = QSpinBox()
        spin.setRange(low, high)
        spin.setValue(value)
        spin.setSuffix(" Hz")
        spin.setAccessibleName(name)
        return spin

    def process(self, samples: tuple[float, ...], rate_hz: int) -> tuple[tuple[float, ...], str]:
        """Return the samples to draw and the text to append to the plot title.

        Called on the GUI thread at every plot refresh.

        Args:
            samples: Raw plot window of one channel in PCM units; NaN marks gaps.
            rate_hz: Sample rate of the channel in Hz.

        Returns:
            ``(values, suffix)``. The input tuple is returned unchanged when
            everything is disabled, or when a requested filter cannot run (SciPy
            loading or unavailable, or only an impossible band). The gate follows
            the filters.
        """
        values, suffix, usable = self._filtered(samples, rate_hz)
        if usable and self.gate_check.isChecked():
            threshold = self.gate_threshold.value()
            values, suffix = rms_gate(values, rate_hz, threshold), f"{suffix} · gate RMS {threshold}"
        return values, suffix

    def _filtered(self, samples: tuple[float, ...], rate_hz: int) -> tuple[tuple[float, ...], str, bool]:
        """Apply band-pass and notch; the flag is False while a requested filter cannot run."""
        use_band, notch = self.enabled_check.isChecked(), self.notch_check.isChecked()
        if not use_band and not notch:
            return samples, "", True
        band = effective_band(rate_hz, self.low.value(), self.high.value()) if use_band else None
        if use_band and band is None and not notch:
            return samples, " · filtro inválido (mostrando bruto)", False
        # The first import of SciPy would otherwise freeze the window for seconds.
        state = SCIPY_LOADER.request()
        if state != "ready":
            reason = "carregando o filtro" if state == "loading" else "filtro indisponível"
            return samples, f" · {reason} (mostrando bruto)", False
        suffix = ""
        if use_band:
            suffix = f" · passa-banda {band[0]}–{band[1]} Hz" if band else " · passa-banda inválido"
        if notch:
            suffix += " · notch 60 Hz"
        return filter_samples(samples, rate_hz, band=band, notch=notch), suffix, True


class OrcSemgDkFilterPanel(QFrame):
    """Edit the filters applied by the DK and show what it confirmed.

    Signals:
        apply_requested(object): An ``OrcSemgDkFilter`` the user asked to send.
        read_requested(): The user asked to read the DK's filters again.
    """

    apply_requested = Signal(object)
    read_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        """Build the controls, disabled until the DK confirms its filters."""
        super().__init__(parent)
        self.setObjectName("deviceCard")
        self._confirmed: OrcSemgDkFilter | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        heading = QLabel("sEMG · filtros no DK (modo teste UART)")
        heading.setObjectName("selectedPrescriptionTitle")
        layout.addWidget(heading)
        row = QHBoxLayout()
        self.bandpass_check = QCheckBox("Passa-banda no DK")
        self.notch_check = QCheckBox("Notch 60–540 Hz no DK")
        self.low = OrcSemgFilterPanel._spin(1, 1248, DEFAULT_LOW_HZ, "Corte inferior do passa-banda no DK")
        self.high = OrcSemgFilterPanel._spin(2, 1249, DEFAULT_HIGH_HZ, "Corte superior do passa-banda no DK")
        for widget in (self.bandpass_check, QLabel("Corte inferior"), self.low, QLabel("Corte superior"),
                       self.high, self.notch_check):
            row.addWidget(widget)
        row.addStretch()
        layout.addLayout(row)
        note = QLabel("Aplicados no DK a (TIP − RING) antes do ganho digital; mudam o sinal enviado e gravado. Podem ser "
                      "alterados com o stream ligado. Não recuperam um fio que satura na entrada do LINE IN.")
        note.setWordWrap(True)
        note.setObjectName("pageSubtitle")
        layout.addWidget(note)
        actions = QHBoxLayout()
        self.apply_button = QPushButton("Aplicar filtros no DK")
        self.read_button = QPushButton("Ler filtros do DK")
        actions.addWidget(self.apply_button)
        actions.addWidget(self.read_button)
        actions.addStretch()
        layout.addLayout(actions)
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        self.apply_button.clicked.connect(self._apply)
        self.read_button.clicked.connect(self.read_requested.emit)
        self.set_state(uart=False, connected=False, busy=False, confirmed=None, error="")

    def draft(self) -> OrcSemgDkFilter:
        """Return the filters currently shown in the widgets (not validated)."""
        return OrcSemgDkFilter(self.bandpass_check.isChecked(), self.notch_check.isChecked(),
                               self.low.value(), self.high.value())

    def set_state(self, *, uart: bool, connected: bool, busy: bool,
                  confirmed: OrcSemgDkFilter | None, error: str) -> None:
        """Refresh enablement and confirmation text; called on the GUI thread.

        The widgets are only overwritten when the DK reports a new value, so
        edits that were not applied yet stay on screen.
        """
        if confirmed is not None and confirmed != self._confirmed:
            self.bandpass_check.setChecked(confirmed.bandpass)
            self.notch_check.setChecked(confirmed.notch)
            self.low.setValue(confirmed.low_hz)
            self.high.setValue(confirmed.high_hz)
        self._confirmed = confirmed
        editable = uart and connected and not busy and confirmed is not None
        for widget in (self.bandpass_check, self.notch_check, self.low, self.high, self.apply_button):
            widget.setEnabled(editable)
        self.read_button.setEnabled(uart and connected and not busy)
        if not uart or not connected:
            text = "Conecte pelo modo UART para ajustar os filtros no DK."
        elif confirmed is None:
            text = f"Filtros do DK indisponíveis (grave o firmware de teste atual). {error}"
        else:
            band = f"passa-banda {confirmed.low_hz}–{confirmed.high_hz} Hz" if confirmed.bandpass else "sem passa-banda"
            text = f"Confirmado no DK · {band} · notches {'ligados' if confirmed.notch else 'desligados'}"
            if self.draft() != confirmed:
                text += " · Alterações não aplicadas: clique em Aplicar filtros no DK."
            if error:
                text += f" · Último erro: {error}"
        self.status_label.setText(text)

    def _apply(self) -> None:
        """Validate the draft and emit it, reporting invalid cut-offs inline."""
        config = self.draft()
        try:
            config.validate()
        except ValueError as error:
            self.status_label.setText(str(error))
            return
        self.apply_requested.emit(config)


class OrcSemgDkGatePanel(QFrame):
    """Edit the RMS gate applied by the DK and show what it confirmed.

    Signals:
        apply_requested(object): An ``OrcSemgDkGate`` the user asked to send.
        read_requested(): The user asked to read the DK's gate again.
    """

    apply_requested = Signal(object)
    read_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        """Build the controls, disabled until the DK confirms its gate."""
        super().__init__(parent)
        self.setObjectName("deviceCard")
        self._confirmed: OrcSemgDkGate | None = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        heading = QLabel("sEMG · gate por RMS no DK (modo teste UART)")
        heading.setObjectName("selectedPrescriptionTitle")
        layout.addWidget(heading)
        row = QHBoxLayout()
        self.enabled_check = QCheckBox("Gate no DK")
        self.threshold = QSpinBox()
        self.threshold.setRange(1, 32767)
        self.threshold.setValue(OrcSemgDkGate().threshold)
        self.threshold.setAccessibleName("Limiar RMS do gate no DK, em PCM16")
        self.equivalence = QLabel()
        for widget in (self.enabled_check, QLabel("Limiar RMS (PCM16)"), self.threshold, self.equivalence):
            row.addWidget(widget)
        row.addStretch()
        layout.addLayout(row)
        note = QLabel("Aplicado depois do ganho: fechado, o DK envia zeros, e a gravação perde esse trecho. "
                      "O limiar depende do ganho digital; ajuste-o de novo se o ganho mudar. "
                      "Desligado ao iniciar a DK. Com sEMG no line in, o mesmo limiar vale para o canal do microfone.")
        note.setWordWrap(True)
        note.setObjectName("pageSubtitle")
        layout.addWidget(note)
        actions = QHBoxLayout()
        self.apply_button = QPushButton("Aplicar gate no DK")
        self.read_button = QPushButton("Ler gate do DK")
        actions.addWidget(self.apply_button)
        actions.addWidget(self.read_button)
        actions.addStretch()
        layout.addLayout(actions)
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        self.threshold.valueChanged.connect(self._show_equivalence)
        self.apply_button.clicked.connect(lambda: self.apply_requested.emit(self.draft()))
        self.read_button.clicked.connect(self.read_requested.emit)
        self._show_equivalence(self.threshold.value())
        self.set_state(uart=False, connected=False, busy=False, confirmed=None, error="")

    def draft(self) -> OrcSemgDkGate:
        """Return the gate currently shown in the widgets."""
        return OrcSemgDkGate(self.enabled_check.isChecked(), self.threshold.value())

    def set_state(self, *, uart: bool, connected: bool, busy: bool,
                  confirmed: OrcSemgDkGate | None, error: str) -> None:
        """Refresh enablement and confirmation text; called on the GUI thread.

        The widgets are only overwritten when the DK reports a new value, so
        edits that were not applied yet stay on screen.
        """
        if confirmed is not None and confirmed != self._confirmed:
            self.enabled_check.setChecked(confirmed.enabled)
            self.threshold.setValue(confirmed.threshold)
        self._confirmed = confirmed
        editable = uart and connected and not busy and confirmed is not None
        for widget in (self.enabled_check, self.threshold, self.apply_button):
            widget.setEnabled(editable)
        self.read_button.setEnabled(uart and connected and not busy)
        if not uart or not connected:
            text = "Conecte pelo modo UART para ajustar o gate no DK."
        elif confirmed is None:
            text = f"Gate do DK indisponível (grave o firmware de teste atual). {error}"
        else:
            state = f"gate ligado, limiar {confirmed.threshold}" if confirmed.enabled else "gate desligado"
            text = f"Confirmado no DK · {state}"
            if self.draft() != confirmed:
                text += " · Alterações não aplicadas: clique em Aplicar gate no DK."
            if error:
                text += f" · Último erro: {error}"
        self.status_label.setText(text)

    def _show_equivalence(self, threshold: int) -> None:
        """Express the PCM16 threshold in the counts of a PCM12 plot."""
        self.equivalence.setText(f"≈ {round(threshold / 16)} em PCM12")
