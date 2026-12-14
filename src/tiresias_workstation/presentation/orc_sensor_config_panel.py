"""Edit the per-sensor configuration of the ORC UART test mode (one area per sensor).

Microphone (PDM digital gain, rate, bits), sEMG (LINE IN analog PGA, digital L - R
gain, rate, bits) and IMU (BMI270 polling rate and full-scale ranges). Drafts are
kept apart from the DK-confirmed values, like the filter/gate settings. Gains may
be applied while streaming; rates, bit widths and IMU ranges need the stream
stopped. A new DK confirmation (Apply/Read) replaces the drafts. A live estimate
shows how much of the 115200 baud link the choice needs before LZ4.
"""

import math

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from tiresias_workstation.domain.orc import (
    ACCEL_RANGES_G, GYRO_RANGES_DPS, IMU_RATES_HZ, MIC_RATES_HZ, UART_BAUD, OrcSensorConfig,
    line_full_scale_mv,
)

OK, WARN, ERROR = "#16834a", "#9c6900", "#bd3030"
WARN_LOAD = 0.85


class OrcSensorConfigPanel(QWidget):
    """Three group boxes (Microfone, sEMG, IMU) plus link budget and Apply/Read.

    Signals:
        apply_requested(object): OrcSensorConfig validated from the widgets.
        read_requested(): Ask the controller to read the DK configuration.
    """

    apply_requested = Signal(object)
    read_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        """Build idle widgets; nothing is sent until Apply."""
        super().__init__(parent)
        self._confirmed: OrcSensorConfig | None = None
        self._streaming = False
        self._focus_sensor: str | None = None
        self._uart = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.heading = QLabel("Sensores · configuração no DK (modo teste UART)")
        self.heading.setObjectName("pageSubtitle")
        layout.addWidget(self.heading)
        self.mode_notice = QLabel(
            "No MODO ECO (Bluetooth) e no MODO PRECISION (Gateway USB), a taxa de amostragem, "
            "o bit length e as faixas da IMU são fixos pelo perfil. Selecione MODO TEST UART no "
            "slider superior para editar estes parâmetros diretamente no DK."
        )
        self.mode_notice.setWordWrap(True)
        self.mode_notice.setObjectName("pageSubtitle")
        self.mode_notice.hide()
        layout.addWidget(self.mode_notice)
        boxes = QHBoxLayout()
        boxes.setSpacing(10)
        layout.addLayout(boxes)

        self.mic_group = mic = QGroupBox("Microfone · PDM externo (P1.09/P1.01)")
        form = QFormLayout(mic)
        self.mic_rate = self._combo(MIC_RATES_HZ, "{} Hz", "Taxa de amostragem do microfone")
        self.mic_bits = self._spin(8, 16, " bits", "Bits por amostra do microfone")
        self.mic_digital = self._spin(-20, 20, " dB", "Ganho digital do microfone PDM")
        form.addRow("Amostragem", self.mic_rate)
        form.addRow("Bit length", self.mic_bits)
        form.addRow("Ganho digital", self.mic_digital)
        mic_note = QLabel("2000 Hz: FIR ECO (100–940 Hz). 4000 Hz: cadeia Precision (até 1500 Hz). "
                          "VOL+/VOL− no DK também mudam este ganho."
                          " O microfone PDM não tem ganho analógico.")
        mic_note.setWordWrap(True)
        form.addRow(mic_note)
        boxes.addWidget(mic, 1)

        self.semg_group = semg = QGroupBox("sEMG · LINE IN (TIP − RING)")
        form = QFormLayout(semg)
        self.semg_rate = self._spin(250, 2500, " Hz", "Taxa de amostragem do sEMG por canal")
        self.semg_rate.setSingleStep(50)
        self.semg_bits = self._spin(8, 16, " bits", "Bits por amostra do sEMG")
        self.semg_gain = self._spin(1, 1000, " ×", "Ganho digital de (L − R)")
        self.semg_gain_db = QLabel()
        form.addRow("Amostragem", self.semg_rate)
        form.addRow("Bit length", self.semg_bits)
        self.line_pga = self._spin(0, 29, " dB", "Ganho analógico PGA do LINE IN (sEMG)")
        form.addRow("Ganho PGA (analógico)", self.line_pga)
        form.addRow("Ganho digital", self.semg_gain)
        form.addRow("", self.semg_gain_db)
        self.line_limit = QLabel()
        form.addRow("Limite por fio", self.line_limit)
        semg_note = QLabel("Jack J7: TIP e RING com o mesmo ganho, subtraídos no DK depois da conversão. "
                           "Taxa em passos de 50 Hz.")
        semg_note.setWordWrap(True)
        form.addRow(semg_note)
        boxes.addWidget(semg, 1)

        self.imu_group = imu = QGroupBox("IMU · BMI270 (I2C1 0x68)")
        form = QFormLayout(imu)
        self.imu_rate = self._combo(IMU_RATES_HZ, "{} Hz", "Taxa de leitura da IMU")
        self.accel_range = self._combo(ACCEL_RANGES_G, "±{} g", "Faixa do acelerômetro")
        self.gyro_range = self._combo(GYRO_RANGES_DPS, "±{} °/s", "Faixa do giroscópio")
        form.addRow("Amostragem", self.imu_rate)
        form.addRow("Bit length", QLabel("16 bits (fixo no BMI270)"))
        form.addRow("Faixa acelerômetro", self.accel_range)
        form.addRow("Faixa giroscópio", self.gyro_range)
        imu_note = QLabel("Faixa menor = mais resolução. Ângulos enviados em graus inteiros, "
                          "1 leitura por pacote de 20 ms.")
        imu_note.setWordWrap(True)
        form.addRow(imu_note)
        boxes.addWidget(imu, 1)

        self.budget_label = QLabel()
        self.budget_label.setWordWrap(True)
        self.budget_label.setAccessibleName("Carga estimada do link UART")
        layout.addWidget(self.budget_label)
        actions = QHBoxLayout()
        self.apply_button = QPushButton("Aplicar sensores no DK")
        self.read_button = QPushButton("Ler sensores do DK")
        actions.addWidget(self.apply_button)
        actions.addWidget(self.read_button)
        actions.addStretch()
        layout.addLayout(actions)
        self.status_label = QLabel("Conecte pelo modo UART para ler a configuração dos sensores.")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        self._structural = (self.mic_rate, self.mic_bits, self.semg_rate, self.semg_bits,
                            self.imu_rate, self.accel_range, self.gyro_range)
        self._gains = (self.line_pga, self.mic_digital, self.semg_gain)
        for widget in (*self._structural, *self._gains):
            signal = widget.currentIndexChanged if isinstance(widget, QComboBox) else widget.valueChanged
            signal.connect(self._update_budget)
        self.apply_button.clicked.connect(self._apply)
        self.read_button.clicked.connect(self.read_requested.emit)
        self.load(OrcSensorConfig())
        self._confirmed = None

    def set_focus_sensor(self, sensor: str | None) -> None:
        """Show either all three sensor groups (``None``) or one dedicated sensor group.

        Args:
            sensor: ``"imu"``, ``"semg"``, ``"mic"``, or ``None`` for all groups.
        """
        if sensor not in (None, "imu", "semg", "mic"):
            raise ValueError("Unknown sensor focus.")
        self._focus_sensor = sensor
        self.mic_group.setVisible(sensor in (None, "mic"))
        self.semg_group.setVisible(sensor in (None, "semg"))
        self.imu_group.setVisible(sensor in (None, "imu"))
        titles = {
            None: "Sensores · configuração no DK (modo teste UART)",
            "mic": "Microfone PDM · ganho digital, amostragem e resolução no DK",
            "semg": "sEMG no LINE IN · amostragem, bit length e ganhos analógico e digital no DK",
            "imu": "IMU · BMI270 amostragem e faixas de acelerômetro/giroscópio no DK",
        }
        self.heading.setText(titles[sensor])
        self._sync_visibility()

    def _sync_visibility(self) -> None:
        """Keep the panel visible on dedicated sensor pages even outside UART mode."""
        self.setVisible(self._uart or self._focus_sensor is not None)
        self.mode_notice.setVisible(not self._uart and self._focus_sensor is not None)

    @staticmethod
    def _combo(values: tuple[int, ...], fmt: str, name: str) -> QComboBox:
        """Create a combo whose item data are the integer values."""
        combo = QComboBox()
        combo.setAccessibleName(name)
        for value in values:
            combo.addItem(fmt.format(value), value)
        return combo

    @staticmethod
    def _spin(low: int, high: int, suffix: str, name: str) -> QSpinBox:
        """Create a bounded integer spin box."""
        spin = QSpinBox()
        spin.setRange(low, high)
        spin.setSuffix(suffix)
        spin.setAccessibleName(name)
        return spin

    def load(self, config: OrcSensorConfig) -> None:
        """Show a configuration in all widgets (used for DK confirmations)."""
        self.mic_rate.setCurrentIndex(self.mic_rate.findData(config.mic_rate_hz))
        self.mic_bits.setValue(config.mic_bits)
        self.line_pga.setValue(config.line_pga_db)
        self.mic_digital.setValue(config.mic_digital_db)
        self.semg_rate.setValue(config.semg_rate_hz)
        self.semg_bits.setValue(config.semg_bits)
        self.semg_gain.setValue(config.semg_gain)
        self.imu_rate.setCurrentIndex(self.imu_rate.findData(config.imu_rate_hz))
        self.accel_range.setCurrentIndex(self.accel_range.findData(config.accel_range_g))
        self.gyro_range.setCurrentIndex(self.gyro_range.findData(config.gyro_range_dps))
        self._confirmed = config
        self._update_budget()

    def draft(self) -> OrcSensorConfig:
        """Return the configuration currently shown in the widgets (not validated)."""
        rate = self.semg_rate.value()
        return OrcSensorConfig(self.mic_rate.currentData(), self.mic_bits.value(), self.line_pga.value(),
                               self.mic_digital.value(), rate - rate % 50, self.semg_bits.value(),
                               self.semg_gain.value(), self.imu_rate.currentData(),
                               self.accel_range.currentData(), self.gyro_range.currentData())

    def set_state(self, *, uart: bool, connected: bool, streaming: bool, busy: bool,
                  confirmed: OrcSensorConfig | None, error: str, operation: str) -> None:
        """Refresh enablement and confirmation text from the controller status."""
        self._uart = uart
        self._sync_visibility()
        self._streaming = streaming
        if confirmed is not None and confirmed != self._confirmed:
            # The DK changed (Apply/Read, or VOL+/VOL- on the microphone): show what it confirmed.
            self.load(confirmed)
        elif confirmed is None:
            self._confirmed = None
        editable = uart and connected and not busy and confirmed is not None
        for widget in self._structural:
            widget.setEnabled(editable and not streaming)
        for widget in self._gains:
            widget.setEnabled(editable)
        self.apply_button.setEnabled(editable)
        self.read_button.setEnabled(uart and connected and not busy)
        if not uart:
            text = "Modo ECO / Precision com perfil fixo. Mude o slider para MODO TEST UART para editar no DK."
        elif busy and operation in ("read_config", "apply_config"):
            text = "Lendo sensores do DK…" if operation == "read_config" else "Aplicando e confirmando sensores no DK…"
        elif not connected:
            text = "Conecte pelo modo UART para ler a configuração dos sensores."
        elif confirmed is None:
            text = "Configuração de sensores indisponível. " + error
        else:
            text = ("Confirmado no DK · " + self._describe(confirmed)
                    + (" · Durante o stream só os ganhos podem mudar." if streaming else ""))
            if self.draft() != confirmed:
                text += " · Alterações não aplicadas: clique em Aplicar sensores no DK."
            if error:
                text += " · Último erro: " + error
        self.status_label.setText(text)

    @staticmethod
    def _describe(config: OrcSensorConfig) -> str:
        """Summarize a configuration in one line."""
        return (f"Mic {config.mic_rate_hz} Hz/{config.mic_bits} bit, "
                f"digital {config.mic_digital_db:+d} dB · sEMG {config.semg_rate_hz} Hz/{config.semg_bits} bit, "
                f"PGA {config.line_pga_db} dB ×{config.semg_gain} · IMU {config.imu_rate_hz} Hz ±{config.accel_range_g} g "
                f"±{config.gyro_range_dps} °/s")

    def _update_budget(self, *_args) -> None:
        """Show the estimated link load (before LZ4) for the edited configuration."""
        config = self.draft()
        self.semg_gain_db.setText(f"= {20 * math.log10(config.semg_gain):+.1f} dB")
        self.line_limit.setText(f"±{line_full_scale_mv(config.line_pga_db):.1f} mV")
        load = config.link_load()
        kbit = config.link_bytes_per_s() * 8 / 1000
        color = OK if load <= WARN_LOAD else WARN if load <= 1.0 else ERROR
        verdict = ("cabe com folga" if load <= WARN_LOAD else
                   "no limite: depende do LZ4, pode haver descartes" if load <= 1.0 else
                   "não cabe no link: haverá pacotes descartados")
        self.budget_label.setText(f"Carga estimada do link sem LZ4: {kbit:.1f} kbit/s · {load:.0%} de "
                                  f"{UART_BAUD} baud (8N1) · {verdict}.")
        self.budget_label.setStyleSheet(f"color: {color};")

    def _apply(self) -> None:
        """Validate and emit; refuse structural edits while streaming before sending."""
        config = self.draft()
        try:
            config.validate()
        except ValueError as error:
            self.status_label.setText(str(error))
            return
        if self._streaming and self._confirmed is not None and config.structural() != self._confirmed.structural():
            self.status_label.setText("Pare o stream para mudar taxa, bits ou faixas da IMU.")
            return
        self.apply_requested.emit(config)
