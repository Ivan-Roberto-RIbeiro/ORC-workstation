"""Present persistent ORC configuration and graph pages in the workstation.

Qt owns widgets, plots and playback. OrcController owns asynchronous BLE work;
OrcCapture owns samples/recordings. No Tkinter, Matplotlib or sounddevice is
imported, and no scan/connection/audio device is started merely by opening it.
"""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path
import time

from PySide6.QtCore import QSettings, QSignalBlocker, QStandardPaths, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QMessageBox, QPushButton, QScrollArea, QSpinBox, QStackedWidget, QVBoxLayout, QWidget,
)

from tiresias_workstation.application.orc_controller import OrcController, OrcStatus
from tiresias_workstation.domain.orc import (
    IMU_RATE_HZ, MIC_RATE_HZ, SEMG_RATE_HZ, ORC_LOWER_CUTS_HZ, ORC_UPPER_CUTS_HZ, UART_BAUD, UART_BYTES_PER_S,
)
from tiresias_workstation.presentation.numeric_input import LenientDoubleSpinBox
from tiresias_workstation.presentation.orc_audio import OrcAudio
from tiresias_workstation.presentation.orc_semg_filter_panel import (
    OrcSemgDkFilterPanel, OrcSemgDkGatePanel, OrcSemgFilterPanel,
)
from tiresias_workstation.presentation.orc_sensor_config_panel import OrcSensorConfigPanel
from tiresias_workstation.presentation.orc_status_panel import DEFAULT_SEMG_GAIN, OrcStatusPanel
from tiresias_workstation.presentation.orc_waveform import OrcWaveform
from tiresias_workstation.presentation.orc_webcam import OrcWebcamRecorder

ORC_PAGES = ("configuration", "status", "imu", "semg", "mic", "record", "graphs")
PAGE_TITLES = {
    "configuration": "ORC · Configuração",
    "status": "CONFIG · Status",
    "imu": "CONFIG · IMU",
    "semg": "CONFIG · sEMG",
    "mic": "CONFIG · MIC",
    "record": "CONFIG · Record",
    "graphs": "RECORD · Gráficos",
}


class OrcScreen(QWidget):
    """Share capture, audio and recording state across ORC config and graph pages.

    Signals:
        activity_changed(bool): True while ORC owns/requests a connection or
            scan; retained for standalone embeddings. The workstation shell
            coordinates connections through its shared Devices workflow.
        close_ready(): Emitted after an asynchronous Save requested on close.

    Attributes:
        controller: Page-owned ORC coordinator, including injected test instances.
    """

    activity_changed = Signal(bool)
    close_ready = Signal()
    analysis_requested = Signal()

    def __init__(self, controller: OrcController | None = None, *,
                 can_connect: Callable[[], bool] = lambda: True,
                 external_connection: bool = False, parent: QWidget | None = None) -> None:
        """Create an idle screen using the workstation's existing Qt style.

        Args:
            controller: Optional fake-transport controller for offline tests.
            can_connect: GUI-thread guard against a competing workstation session.
            external_connection: Whether Devices owns scan/connect controls.
            parent: Qt lifetime owner.
        """
        super().__init__(parent)
        self.controller = controller or OrcController()
        self._can_connect = can_connect
        self._external_connection = external_connection
        self._status = self.controller.status
        self._current_page = "configuration"
        self._close_after_save = False
        self._listening = False
        self._audio_pending = False
        self._shutdown = False
        self._display_version = None
        self._display_bits = None
        self._confirmed_settings = None
        self._settings_profile = None
        self._start_received_baseline = 0
        self._start_requested_at = 0.0
        self._audio = OrcAudio(self)
        self._settings = QSettings("Tiresias", "ORC")
        self._build_ui()
        self.controller.state_changed.connect(self._state_changed)
        self.controller.devices_found.connect(self._devices_found)
        self.controller.error.connect(self._error)
        self.controller.saved.connect(self._saved)
        self.controller.reset_done.connect(self._reset_done)
        self._audio.failed.connect(self._audio_failed)
        self._audio.opened.connect(self._audio_opened)
        self._audio.outputs_ready.connect(self._outputs_ready)
        self._audio_timer = QTimer(self)
        self._audio_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._audio_timer.setInterval(10)
        self._audio_timer.timeout.connect(self._pump_audio)
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._refresh)
        self._timer.start()
        self._refresh()

    def _build_ui(self) -> None:
        """Construct native controls and graphs without backend operations."""
        self.setObjectName("orcScreen")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 20, 28, 18)
        layout.setSpacing(10)
        self.page_title = title = QLabel("ORC · Configuração")
        title.setObjectName("pageTitle")
        layout.addWidget(title)
        self.subtitle = subtitle = QLabel("ECO · Mic 2 kHz / 8-bit · sEMG 1.5 kHz / 12-bit (L-R) · BMI270 50 Hz · v4 LZ4/raw")
        subtitle.setObjectName("pageSubtitle")
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)
        root_layout = layout
        self.pages = QStackedWidget()
        root_layout.addWidget(self.pages, 1)
        configuration = QWidget()
        self.configuration_layout = QVBoxLayout(configuration)
        self.configuration_layout.setContentsMargins(0, 0, 8, 0)
        self.configuration_layout.setSpacing(14)
        self.configuration_scroll = QScrollArea()
        self.configuration_scroll.setWidgetResizable(True)
        self.configuration_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.configuration_scroll.setWidget(configuration)
        self.pages.addWidget(self.configuration_scroll)
        self.graphs_page = QWidget()
        self.graphs_layout = QVBoxLayout(self.graphs_page)
        self.graphs_layout.setContentsMargins(0, 0, 0, 0)
        self.graphs_layout.setSpacing(10)
        self.pages.addWidget(self.graphs_page)

        # Connection / Overview block (Status subpage + legacy configuration view)
        self.status_section = QWidget()
        status_layout = QVBoxLayout(self.status_section)
        status_layout.setContentsMargins(0, 0, 0, 0)
        status_layout.setSpacing(10)
        connection_help = QLabel("Conecte o aparelho em CONNECTION → Devices. Use RECORD → Gráficos para iniciar a transmissão.")
        connection_help.setWordWrap(True)
        connection_help.setVisible(self._external_connection)
        status_layout.addWidget(connection_help)
        self.usb_gateway = QCheckBox("Receber via USB — Gateway nRF5340 (Precision)")
        self.usb_gateway.setToolTip("Use the nRF USB connector on the gateway. Direct Bluetooth stays in ECO.")
        self.usb_gateway.toggled.connect(self._transport_changed)
        status_layout.addWidget(self.usb_gateway)
        self.uart_test = QCheckBox("Receber via UART — modo teste (VCOM0 J-Link do Audio DK, sensores configuráveis)")
        self.uart_test.setToolTip("Requer o firmware C:\\orc-test-mode (CONFIG_ORC_UART_LINK=y) e o USB de debug.")
        self.uart_test.toggled.connect(self._uart_changed)
        status_layout.addWidget(self.uart_test)
        row = QHBoxLayout()
        self.scan_button = QPushButton("Scan for ORC")
        self.devices = QComboBox()
        self.devices.setMinimumWidth(260)
        self.devices.setAccessibleName("Discovered ORC devices")
        self.connect_button = QPushButton("Connect")
        self.disconnect_button = QPushButton("Disconnect")
        for widget in (self.scan_button, self.devices, self.connect_button, self.disconnect_button):
            row.addWidget(widget, 1 if widget is self.devices else 0)
        status_layout.addLayout(row)
        self.connection_label = QLabel("Not connected · Scan and select an ORC device.")
        self.connection_label.setWordWrap(True)
        status_layout.addWidget(self.connection_label)
        self.sensor_label = QLabel("Waiting for ECO sensor data")
        self.sensor_label.setWordWrap(True)
        status_layout.addWidget(self.sensor_label)
        self.config_status_panel = OrcStatusPanel()
        status_layout.addWidget(self.config_status_panel)
        self.configuration_layout.addWidget(self.status_section)

        # Toolbar on Graphs page
        toolbar = QHBoxLayout()
        self.start_button = QPushButton("▶ Play")
        self.stop_button = QPushButton("■ Stop")
        self.record_button = QPushButton("Gravar WAV")
        self.save_button = QPushButton("Salvar (.mat / WAV)…")
        self.listen_button = QPushButton("Listen")
        self.listen_button.setCheckable(True)
        self.webcam_button = QPushButton("📷 Webcam")
        self.webcam_button.setCheckable(True)
        self.webcam_button.setToolTip("Abrir preview da Webcam e gravar vídeo .MP4 sincronizado com Gravar WAV/.mat.")
        self.analyze_button = QPushButton("📊 Dashboard ML")
        self.analyze_button.setToolTip("Abrir o Dashboard de Análise, Rotulagem e Machine Learning com os dados atuais.")
        self.analyze_button.clicked.connect(self.analysis_requested.emit)
        self.reset_button = QPushButton("↻ Reset DK")
        self.reset_button.setToolTip("Reinicia o nRF5340 Audio DK pelo J-Link (cabo USB de debug). "
                                     "Interrompe a transmissão e desconecta.")
        self.zero_imu_button = QPushButton("⌖ Zerar IMU")
        self.zero_imu_button.setToolTip(
            "Usa a posição atual como referência: Pitch, Roll e Yaw passam a 0° na tela e nas gravações. "
            "Requer leitura recente da IMU e gravação parada. Vale até reconectar o DK; não usa o botão 5.")
        for widget in (
            self.start_button,
            self.stop_button,
            self.record_button,
            self.save_button,
            self.listen_button,
            self.webcam_button,
            self.analyze_button,
        ):
            toolbar.addWidget(widget)
        toolbar.addStretch()
        self.graphs_layout.addLayout(toolbar)

        # Features row (Gate + Zero IMU indicators)
        self.features_section = QWidget()
        features_layout = QVBoxLayout(self.features_section)
        features_layout.setContentsMargins(0, 0, 0, 0)
        features_layout.setSpacing(8)
        features_row = QHBoxLayout()
        self.gate_indicator = QLabel("● Gate: sem confirmação")
        self.zero_indicator = QLabel("● Zero IMU: sem confirmação")
        self.gate_indicator.setAccessibleName("Estado do gate no DK")
        self.zero_indicator.setAccessibleName("Estado do zero da IMU no DK")
        self.gate_indicator.setWordWrap(True)
        self.zero_indicator.setWordWrap(True)
        features_row.addWidget(self.gate_indicator, 1)
        features_row.addWidget(self.zero_indicator, 1)
        features_layout.addLayout(features_row)
        self.buttons_help = QLabel(
            "Botão 4 no DK: antes do Play, calibra o gate por 500 ms; novo toque cancela/desliga.\n"
            "Botão 5: define a orientação atual (Pitch/Roll/Yaw) como zero da IMU. Os indicadores mostram a confirmação do DK."
        )
        self.buttons_help.setWordWrap(True)
        features_layout.addWidget(self.buttons_help)
        self.configuration_layout.addWidget(self.features_section)
        self.hardware_dictionary_section = self._build_hardware_dictionary()
        self.configuration_layout.addWidget(self.hardware_dictionary_section)

        # Microphone Filter & Gate section (MIC subpage)
        self.mic_filter_section = QFrame()
        self.mic_filter_section.setObjectName("deviceCard")
        mic_filter_layout = QVBoxLayout(self.mic_filter_section)
        mic_filter_layout.setContentsMargins(14, 12, 14, 12)
        mic_filter_layout.setSpacing(10)
        settings_heading = QLabel("Filtro do microfone e gate (DK)")
        settings_heading.setObjectName("selectedPrescriptionTitle")
        mic_filter_layout.addWidget(settings_heading)
        filter_row = QHBoxLayout()
        self.band_low = QComboBox()
        self.band_low.setAccessibleName("Corte inferior do microfone em Hz")
        for frequency in ORC_LOWER_CUTS_HZ:
            self.band_low.addItem("Desligado (0 Hz)" if not frequency else f"{frequency} Hz", frequency)
        self.band_high = QComboBox()
        self.band_high.setAccessibleName("Corte superior do microfone em Hz")
        self.gate_percent = QSpinBox()
        self.gate_percent.setRange(1, 100)
        self.gate_percent.setValue(85)
        self.gate_percent.setSuffix(" %")
        self.gate_percent.setAccessibleName("Porcentagem do pico usada pelo gate")
        for label, widget in (("Corte inferior", self.band_low), ("Corte superior", self.band_high),
                              ("Gate (% do pico)", self.gate_percent)):
            filter_row.addWidget(QLabel(label))
            filter_row.addWidget(widget)
        filter_row.addStretch()
        mic_filter_layout.addLayout(filter_row)
        settings_actions = QHBoxLayout()
        self.apply_settings_button = QPushButton("Aplicar no DK")
        self.read_settings_button = QPushButton("Ler do DK")
        settings_actions.addWidget(self.apply_settings_button)
        settings_actions.addWidget(self.read_settings_button)
        settings_actions.addStretch()
        mic_filter_layout.addLayout(settings_actions)
        self.device_settings_label = QLabel("Conecte para ler a configuração do DK.")
        self.device_settings_label.setWordWrap(True)
        mic_filter_layout.addWidget(self.device_settings_label)
        settings_help = QLabel(
            "Aplique com o stream parado. Mudança de banda exige recalibrar pelo botão 4. "
            "Os ajustes valem para o áudio enviado, Listen e WAV e são apagados ao reiniciar o DK. "
            "As rejeições de 60/120/180 Hz permanecem ativas.")
        settings_help.setWordWrap(True)
        settings_help.setObjectName("pageSubtitle")
        mic_filter_layout.addWidget(settings_help)
        self.apply_settings_button.clicked.connect(self._apply_device_settings)
        self.read_settings_button.clicked.connect(self.controller.read_settings)
        self.configuration_layout.addWidget(self.mic_filter_section)

        # Sensor config panel (IMU, sEMG, MIC subpages)
        self.sensor_panel = OrcSensorConfigPanel()
        self.sensor_panel.hide()
        self.sensor_panel.apply_requested.connect(self._apply_sensor_config)
        self.sensor_panel.read_requested.connect(self.controller.read_sensor_config)
        self.configuration_layout.addWidget(self.sensor_panel)

        # Filters applied by the DK (sEMG subpage)
        self.semg_dk_filter = OrcSemgDkFilterPanel()
        self.semg_dk_filter.apply_requested.connect(self.controller.apply_semg_filter)
        self.semg_dk_filter.read_requested.connect(self.controller.read_semg_filter)
        self.configuration_layout.addWidget(self.semg_dk_filter)
        self.semg_dk_gate = OrcSemgDkGatePanel()
        self.semg_dk_gate.apply_requested.connect(self.controller.apply_semg_gate)
        self.semg_dk_gate.read_requested.connect(self.controller.read_semg_gate)
        self.configuration_layout.addWidget(self.semg_dk_gate)

        # Display-only band-pass (sEMG subpage)
        self.semg_filter = OrcSemgFilterPanel()
        self.configuration_layout.addWidget(self.semg_filter)

        # Record & Live Listen section (Record subpage)
        self.record_section = QFrame()
        self.record_section.setObjectName("deviceCard")
        record_layout = QVBoxLayout(self.record_section)
        record_layout.setContentsMargins(14, 12, 14, 12)
        record_layout.setSpacing(10)
        audio_heading = QLabel("Escuta ao vivo e Gravação (.mat / WAV)")
        audio_heading.setObjectName("selectedPrescriptionTitle")
        record_layout.addWidget(audio_heading)
        audio_row = QHBoxLayout()
        self.audio_outputs = QComboBox()
        self.audio_outputs.addItem("System default speakers", None)
        self.audio_outputs.setAccessibleName("Listen output device")
        self.audio_outputs.setMinimumWidth(160)
        self.audio_outputs.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.audio_refresh = QPushButton("Refresh outputs")
        self.listen_gain = LenientDoubleSpinBox()
        self.listen_gain.setRange(0.25, 16)
        self.listen_gain.setSingleStep(.25)
        self.listen_gain.setValue(1)
        self.listen_gain.setSuffix(" ×")
        self.listen_gain.setAccessibleName("Listen gain")
        self.listen_gain.setToolTip("Monitoring only. Does not change WAV, plots or BLE samples.")
        audio_row.addWidget(QLabel("Audio output"))
        audio_row.addWidget(self.audio_outputs, 1)
        audio_row.addWidget(self.audio_refresh)
        audio_row.addWidget(QLabel("Listen gain"))
        audio_row.addWidget(self.listen_gain)
        record_layout.addLayout(audio_row)
        self.record_summary_label = QLabel("Gravação sincronizada (.mat com t_s, mic, sEMG e IMU interpolada) ou áudio mono (.wav).")
        self.record_summary_label.setWordWrap(True)
        self.record_summary_label.setObjectName("pageSubtitle")
        record_layout.addWidget(self.record_summary_label)

        graph_heading = QLabel("Escalas de visualização dos gráficos")
        graph_heading.setObjectName("pageSubtitle")
        record_layout.addWidget(graph_heading)
        controls = QHBoxLayout()
        self.time_scale = LenientDoubleSpinBox()
        self.time_scale.setRange(.01, 5)
        self.time_scale.setSingleStep(.1)
        self.time_scale.setValue(5)
        self.time_scale.setSuffix(" s")
        self.mic_scale = QSpinBox()
        self.mic_scale.setRange(1, 128)
        self.mic_scale.setValue(32)
        self.mic_offset = QSpinBox()
        self.mic_offset.setRange(-128, 127)
        self.emg_scale = QSpinBox()
        self.emg_scale.setRange(1, 2048)
        self.emg_scale.setValue(2048)
        for label, widget in (("Window", self.time_scale), ("Mic ±", self.mic_scale),
                              ("Mic offset", self.mic_offset), ("sEMG ±", self.emg_scale)):
            controls.addWidget(QLabel(label))
            controls.addWidget(widget)
        controls.addStretch()
        record_layout.addLayout(controls)
        self.configuration_layout.addWidget(self.record_section)
        self.configuration_layout.addStretch()

        # Graphs page contents
        self.audio_status = QLabel("Audio off · Select Listen while streaming.")
        self.audio_status.setWordWrap(True)
        self.audio_status.setObjectName("pageSubtitle")
        self.link_label = QLabel("Link: —")
        self.link_label.setWordWrap(True)
        self.link_label.setAccessibleName("Bit rate da comunicação")
        self.link_label.setToolTip("UART: bytes recebidos do DK no último segundo (todos os quadros, com CRC), "
                                   "ocupação da linha 8N1 e taxa dos pacotes antes/depois do LZ4.")
        info_row = QHBoxLayout()
        info_row.setSpacing(18)
        self.imu_label = QLabel("BMI270 · waiting for real sensor data")
        self.pitch_label = QLabel("Pitch: —")
        self.roll_label = QLabel("Roll: —")
        self.yaw_label = QLabel("Yaw: —")
        self.pitch_label.setMinimumWidth(96)
        self.roll_label.setMinimumWidth(96)
        self.yaw_label.setMinimumWidth(96)
        self.pitch_label.setAccessibleName("BMI270 pitch in signed integer degrees")
        self.roll_label.setAccessibleName("BMI270 roll in signed integer degrees")
        self.yaw_label.setAccessibleName("BMI270 relative yaw in signed integer degrees")
        # The three messages wrap inside their own column, so long UART or error
        # text never widens the window.
        self.imu_label.setWordWrap(True)
        info_row.addWidget(self.audio_status, 2)
        info_row.addWidget(self.link_label, 3)
        info_row.addWidget(self.imu_label, 2)
        info_row.addWidget(self.pitch_label)
        info_row.addWidget(self.roll_label)
        info_row.addWidget(self.yaw_label)
        self.graphs_layout.addLayout(info_row)
        # UART test mode only: per-sensor/per-channel status from the DK DIAG frame.
        self.status_panel = OrcStatusPanel()
        self.status_panel.hide()
        self.graphs_layout.addWidget(self.status_panel)

        self.webcam_recorder = OrcWebcamRecorder()
        self.webcam_recorder.hide()
        self.graphs_layout.addWidget(self.webcam_recorder)
        self.webcam_button.toggled.connect(self.webcam_recorder.setVisible)

        self.plots = [OrcWaveform("Microphone · PCM8 · band-pass 200–940 Hz", MIC_RATE_HZ,
                                  color="#da7922", amplitude=32),
                      OrcWaveform("sEMG 1 (L - R) · PCM12", SEMG_RATE_HZ, color="#147f91", amplitude=2048),
                      OrcWaveform("sEMG 2 · PCM12", SEMG_RATE_HZ, color="#775da6", amplitude=2048)]
        self.imu_plot = OrcWaveform("BMI270 · Pitch / Roll / Yaw (°)", IMU_RATE_HZ,
                                    color="#2463c1", amplitude=180)
        self.imu_plot.wrap = 360
        graphs = QWidget()
        graph_layout = QVBoxLayout(graphs)
        graph_layout.setContentsMargins(0, 0, 0, 0)
        graph_layout.setSpacing(6)
        for plot in (*self.plots, self.imu_plot):
            graph_layout.addWidget(plot, 1)
        self.plots[2].hide()
        # Display selection only: hidden plots keep receiving and recording data.
        selection_row = QHBoxLayout()
        selection_row.setSpacing(18)
        selection_row.addWidget(QLabel("Mostrar:"))
        self.graph_checks = []
        for text, plot in (("Microfone", self.plots[0]), ("sEMG", self.plots[1]), ("IMU", self.imu_plot)):
            check = QCheckBox(text)
            check.setChecked(True)
            check.toggled.connect(plot.setVisible)
            selection_row.addWidget(check)
            self.graph_checks.append(check)
        selection_row.addStretch()
        # Kept out of the full toolbar, which would clip its labels at the minimum width.
        selection_row.addWidget(self.zero_imu_button)
        selection_row.addWidget(self.reset_button)
        self.graphs_layout.addLayout(selection_row)
        self.graph_scroll = QScrollArea()
        self.graph_scroll.setWidgetResizable(True)
        self.graph_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.graph_scroll.setMinimumHeight(150)
        self.graph_scroll.setWidget(graphs)
        self.graphs_layout.addWidget(self.graph_scroll, 1)
        self.notice = QLabel("Ready. Scan for an ORC device to begin.")
        self.notice.setWordWrap(True)
        self.notice.setObjectName("pageSubtitle")
        root_layout.addWidget(self.notice)
        self.scan_button.clicked.connect(self._scan)
        self.connect_button.clicked.connect(self._connect)
        self.disconnect_button.clicked.connect(self.controller.disconnect)
        self.start_button.clicked.connect(self._start_stream)
        self.stop_button.clicked.connect(self._stop_stream)
        self.reset_button.clicked.connect(self._reset_dk)
        self.zero_imu_button.clicked.connect(self._zero_imu)
        self.record_button.clicked.connect(self._record)
        self.save_button.clicked.connect(self._save)
        self.listen_button.toggled.connect(self._listen)
        self.audio_refresh.clicked.connect(self._refresh_outputs)
        self.listen_gain.valueChanged.connect(self._listen_gain_changed)
        if self._external_connection:
            for widget in (self.usb_gateway, self.uart_test, self.scan_button, self.devices,
                           self.connect_button, self.disconnect_button):
                widget.hide()
            self.notice.setText("Conecte em CONNECTION → Devices; configurações e gráficos compartilham a mesma sessão ORC.")

    def _build_hardware_dictionary(self) -> QFrame:
        """Build a 2-column hardware dictionary card (buttons & sensor pins)."""
        card = QFrame()
        card.setObjectName("deviceCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 12, 14, 12)
        card_layout.setSpacing(10)

        heading = QLabel("Dicionário de Hardware · nRF5340 Audio DK (PCA10121 · VDD = 1,8 V)")
        heading.setObjectName("selectedPrescriptionTitle")
        card_layout.addWidget(heading)

        columns_row = QHBoxLayout()
        columns_row.setSpacing(14)

        button_entries = (
            ("Botão 1 · VOL-\nSW1 (sw0) · P0.02",
             "Diminui o ganho digital do microfone PDM em 1 dB por toque (−20 a +20 dB, debounce 40 ms)."),
            ("Botão 2 · VOL+\nSW2 (sw1) · P0.03",
             "Aumenta o ganho digital do microfone PDM em 1 dB por toque (−20 a +20 dB, debounce 40 ms)."),
            ("Botão 4 · Gate\nSW4 (sw3) · P0.06",
             "Com stream parado: mede o pico de silêncio por 500 ms e ativa o gate (padrão 85% do pico). Outro toque cancela ou desliga."),
            ("Botão 5 · Zero IMU\nSW5 (sw4) · P0.05",
             "Define a orientação 3D atual (Pitch / Roll / Yaw) como referência 0° da IMU (funciona parado ou durante o Play)."),
        )
        sensor_entries = (
            ("sEMG · Fio L (+)\nJ7 TIP · P14 pino 5",
             "LINE IN esquerdo, IN2L do CS47L63 (acoplamento AC), PGA +25 dB: até cerca de ±40 mV por fio."),
            ("sEMG · Fio R (−)\nJ7 RING · P14 pino 4",
             "LINE IN direito, IN2R com o mesmo PGA. O sinal transmitido é (TIP − RING) × ganho digital."),
            ("sEMG · Referência\nJ7 SLEEVE · P14 pino 6",
             "Terra comum da Audio DK para os eletrodos e o divisor/amplificador de instrumentação."),
            ("IMU · BMI270 (0x68)\nSDA P1.02 · SCL P1.03",
             "Barramento I2C1 (100 kHz, polling 50 Hz sem pino INT1). Alimentar VDD/VDDIO/CSB em 1,8 V e SDO em GND."),
            ("Microfone PDM\nCLK P1.09 · DATA P1.01",
             "P4 pinos 2 (CLK) e 3 (DATA). VDD em 1,8 V (P1 pino 1), L/R e GND em GND. Não usar o P15: ele divide o IN2 com o LINE IN."),
            ("UART Teste (VCOM0)\nTX P1.05 · RX P1.04",
             "UART0 interna (115200 baud) ligada ao USB J-Link de debug da placa (sem fios externos)."),
        )

        for col_title, entries in (
            ("O que cada botão faz (Botões do DK)", button_entries),
            ("Qual o pino de cada sensor (Pinagem)", sensor_entries),
        ):
            col_frame = QFrame()
            col_frame.setObjectName("dictionaryColumnCard")
            col_layout = QVBoxLayout(col_frame)
            col_layout.setContentsMargins(12, 10, 12, 10)
            col_layout.setSpacing(8)

            col_header = QLabel(col_title)
            col_header.setObjectName("dictionarySectionTitle")
            col_layout.addWidget(col_header)

            grid = QGridLayout()
            grid.setHorizontalSpacing(10)
            grid.setVerticalSpacing(8)
            grid.setColumnStretch(1, 1)

            for row_idx, (key_text, desc_text) in enumerate(entries):
                key_label = QLabel(key_text)
                key_label.setObjectName("dictionaryKeyBadge")
                key_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                key_label.setMinimumWidth(148)

                desc_label = QLabel(desc_text)
                desc_label.setObjectName("dictionaryDescLabel")
                desc_label.setWordWrap(True)

                grid.addWidget(key_label, row_idx, 0, Qt.AlignmentFlag.AlignTop)
                grid.addWidget(desc_label, row_idx, 1, Qt.AlignmentFlag.AlignVCenter)

            col_layout.addLayout(grid)
            col_layout.addStretch()
            columns_row.addWidget(col_frame, 1)

        card_layout.addLayout(columns_row)
        return card

    def show_page(self, page: str) -> None:
        """Select an ORC page without resetting capture, audio or recordings.

        Args:
            page: One of ``configuration``, ``status``, ``imu``, ``semg``,
                ``mic``, ``record`` or ``graphs``.

        Raises:
            ValueError: If the requested page is unknown.
        """
        if page not in ORC_PAGES:
            raise ValueError("Unknown ORC page.")
        self._current_page = page
        self.page_title.setText(PAGE_TITLES[page])
        # The graphs page gives the heading's height to the plots.
        self.page_title.setVisible(page != "graphs")
        self.subtitle.setVisible(page != "graphs")
        if page == "graphs":
            self.pages.setCurrentWidget(self.graphs_page)
        else:
            self.pages.setCurrentWidget(self.configuration_scroll)
            all_cfg = page == "configuration"
            self.status_section.setVisible(all_cfg or page == "status")
            self.features_section.setVisible(all_cfg or page in ("status", "imu", "mic"))
            self.buttons_help.setVisible(page in ("imu", "mic"))
            self.hardware_dictionary_section.setVisible(all_cfg or page == "status")
            self.mic_filter_section.setVisible(all_cfg or page == "mic")
            self.record_section.setVisible(all_cfg or page == "record")
            self.semg_filter.setVisible(all_cfg or page == "semg")
            self.semg_dk_filter.setVisible(all_cfg or page == "semg")
            self.semg_dk_gate.setVisible(all_cfg or page == "semg")
            if page in ("imu", "semg", "mic"):
                self.sensor_panel.set_focus_sensor(page)
            elif all_cfg:
                self.sensor_panel.set_focus_sensor(None)
            else:
                self.sensor_panel.hide()
        self._refresh()

    @Slot(bool)
    def _transport_changed(self, usb: bool) -> None:
        """Switch an idle receiver and discard device choices from the old transport."""
        if not self.controller.set_usb(usb):
            with QSignalBlocker(self.usb_gateway):
                self.usb_gateway.setChecked(self._status.usb)
            return
        with QSignalBlocker(self.uart_test):
            self.uart_test.setChecked(False)
        self.devices.clear()
        self.scan_button.setText("List USB ports" if usb else "Scan for ORC")
        self.notice.setText("Connect the gateway nRF USB port, list ports and select its COM port."
                            if usb else "Scan for ORC to use the notebook Bluetooth in ECO.")
        self._refresh()

    @Slot(bool)
    def _uart_changed(self, enabled: bool) -> None:
        """Switch an idle receiver to/from the UART test mode (mutually exclusive with USB)."""
        if not self.controller.set_receiver("uart" if enabled else "ble"):
            with QSignalBlocker(self.uart_test):
                self.uart_test.setChecked(self._status.uart)
            return
        with QSignalBlocker(self.usb_gateway):
            self.usb_gateway.setChecked(False)
        self.devices.clear()
        self.scan_button.setText("List COM ports" if enabled else "Scan for ORC")
        self.notice.setText("Conecte o USB de debug do Audio DK, liste as portas e escolha a VCOM0 do J-Link."
                            if enabled else "Scan for ORC to use the notebook Bluetooth in ECO.")
        self._refresh()

    @Slot()
    def _scan(self) -> None:
        """Scan only after user intent and after checking the shared shell guard."""
        if not self._can_connect():
            self._error("Finish the workstation scan/disconnect its board before using ORC.")
            return
        self.devices.clear()
        self.notice.setText("Listing USB ports…" if self._status.usb or self._status.uart else "Scanning for ORC firmware…")
        self.controller.scan()

    @Slot()
    def _connect(self) -> None:
        """Connect only to a current scan entry without starting acquisition."""
        if not self._can_connect():
            self._error("Disconnect the workstation board before connecting ORC.")
            return
        address = self.devices.currentData()
        if address:
            self.notice.setText("Connecting to ORC…")
            self.controller.connect(address)

    @Slot(object)
    def _devices_found(self, devices: list) -> None:
        """Replace device choices from a worker-owned scan snapshot."""
        self.devices.clear()
        for device in devices:
            serial = self._status.usb or self._status.uart
            self.devices.addItem(f"{device.name or 'ORC'} · {device.address}" + ("" if serial else f" · {device.rssi} dBm"), device.address)
        self.notice.setText(f"Found {len(devices)} receiver option(s)." if devices else
                            "No ORC device found. Check power and firmware, then scan again.")
        self._refresh()

    @Slot()
    def _start_stream(self) -> None:
        """Acknowledge a click and surface a rejected scheduling request."""
        self.notice.setText("Sending START to the DK…")
        if not self.controller.start():
            self._error("START was not scheduled. Check the connection and pending operation.")

    @Slot()
    def _stop_stream(self) -> None:
        """Request STOP without hiding previously received sensor samples."""
        self.notice.setText("Sending STOP to the DK…")
        if not self.controller.stop():
            self._error("STOP was not scheduled. Check the connection and pending operation.")

    @Slot()
    def _reset_dk(self) -> None:
        """Request a J-Link reset and say what is happening while the tool runs."""
        self.notice.setText("Reiniciando o DK pelo J-Link…")
        if not self.controller.reset_board():
            self._error("O reset não foi agendado. Aguarde a operação em andamento.")

    @Slot()
    def _zero_imu(self) -> None:
        """Take the current orientation as the application's 0 degrees reference."""
        try:
            self.controller.capture.zero_imu()
        except ValueError as error:
            self._error(str(error))
            return
        self.notice.setText("IMU zerada: a posição atual é a referência (Pitch, Roll e Yaw = 0°).")
        self._refresh()

    @Slot(str)
    def _reset_done(self, serial: str) -> None:
        """Confirm the reset; the session stays closed until the user reconnects."""
        self.notice.setText(f"DK reiniciado (S/N {serial}). Reconecte em CONNECTION → Devices.")

    @Slot(object)
    def _state_changed(self, status: OrcStatus) -> None:
        """Apply queued lifecycle changes and release competing shell controls."""
        if self._shutdown:
            return
        previous = self._status
        self._status = status
        if not status.busy and previous.operation in ("read_settings", "apply_settings") and status.settings:
            self._confirmed_settings = None
        if status.operation == "start" and previous.operation != "start":
            # A successful ATT write alone is not proof of new notifications.
            self._start_received_baseline = self.controller.capture.snapshot().received
            self._start_requested_at = time.monotonic()
        if not status.busy and previous.operation == "connect" and status.connected:
            self.notice.setText("Conectado. Abra RECORD → Gráficos e pressione Play para receber os sinais.")
        elif not status.busy and previous.operation == "start" and status.streaming:
            self.notice.setText("START accepted by the DK. Reception status is shown above.")
        elif not status.busy and previous.operation == "stop" and not status.streaming:
            self.notice.setText("Stream paused. Last received traces remain visible.")
        elif previous.connected and not status.connected:
            if status.operation == "reset":
                # The capture already stopped the take; end the synchronized video too.
                self.webcam_recorder.stop_take()
            else:
                self.notice.setText("DK disconnected. Last received traces remain visible.")
        active = status.connected or status.busy and status.operation != "save"
        self.activity_changed.emit(active)
        if not status.streaming and (self._listening or self._audio_pending):
            self.listen_button.setChecked(False)
        self._refresh()

    @Slot(str)
    def _error(self, message: str) -> None:
        """Show an error while retaining unsaved data and clearing close intent."""
        self._close_after_save = False
        self.notice.setText(f"Error: {message}")

    @Slot(str)
    def _saved(self, path: str) -> None:
        """Remember a successful destination and finish a deferred close."""
        self._settings.setValue("wavDirectory", str(Path(path).parent))
        video_path = self.webcam_recorder.save_take_alongside(Path(path))
        if video_path is not None:
            self.notice.setText(f"Saved: {path} + Vídeo sincronizado: {video_path.name}")
        else:
            self.notice.setText(f"Saved: {path}")
        if self._close_after_save:
            self._close_after_save = False
            # Controller publishes idle in its finally block before this event.
            QTimer.singleShot(0, self.close_ready.emit)

    @Slot()
    def _record(self) -> None:
        """Start/stop a take with Save/Discard/Cancel protection for earlier data."""
        snapshot = self.controller.capture.snapshot()
        if snapshot.recording:
            self.controller.capture.stop_recording(reason="user pressed Stop recording")
            self.webcam_recorder.stop_take()
            self._save()
        else:
            if snapshot.unsaved:
                answer = self._unsaved_choice()
                if answer == QMessageBox.StandardButton.Save:
                    self._save()
                    return
                if answer != QMessageBox.StandardButton.Discard:
                    return
                self.controller.capture.discard_recording()
                self.webcam_recorder.discard_take()
            try:
                self.controller.capture.begin_recording()
                video_started = self.webcam_recorder.start_take()
                snapshot = self.controller.capture.snapshot()
                # UART v6 takes are written as PCM16 whatever the wire width; BLE/USB stay PCM8.
                width = 16 if snapshot.packet and snapshot.packet.layout else 8
                video_note = " + Vídeo Webcam (.mp4)" if video_started else ""
                self.notice.setText(f"Recording microphone · mono PCM{width} WAV at "
                                    f"{snapshot.recording_rate_hz} Hz{video_note}")
            except ValueError as error:
                self._error(str(error))
        self._refresh()

    def _unsaved_choice(self):
        """Ask how to preserve a take before an explicit destructive transition."""
        return QMessageBox.question(self, "Unsaved ORC recording",
                                    "Save the microphone recording before continuing?",
                                    QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
                                    | QMessageBox.StandardButton.Cancel,
                                    QMessageBox.StandardButton.Cancel)

    @Slot()
    def _save(self) -> bool:
        """Choose a destination and schedule MAT/WAV I/O without blocking the UI."""
        snapshot = self.controller.capture.snapshot()
        if snapshot.recording or not snapshot.recording_bytes or self._status.busy:
            return False
        directory = self._settings.value("wavDirectory", QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DocumentsLocation))
        name = f"sessao_orc_{snapshot.recording_rate_hz}Hz_" + datetime.now().strftime("%Y%m%d_%H%M%S_%f") + ".mat"
        path, _ = QFileDialog.getSaveFileName(
            self, "Salvar sessão ORC sincronizada (.mat) ou áudio (.wav)", str(Path(directory) / name),
            "MATLAB sincronizado (*.mat);;WAV audio (*.wav)")
        if not path:
            self.notice.setText("Recording kept. Use Save to choose another destination.")
            return False
        return self.controller.save_recording(Path(path))

    @Slot(bool)
    def _listen(self, enabled: bool) -> None:
        """Open/close Qt playback on user intent without touching the BLE link."""
        if not enabled:
            self._stop_listening()
            self.audio_status.setText("Audio off · Select Listen while streaming.")
            return
        if not self._status.streaming:
            self._audio_failed("Start the stream before selecting Listen.")
            return
        self.audio_status.setText("Opening audio output…")
        self._audio_pending = True
        self.listen_button.setText("Cancel audio")
        self.audio_outputs.setEnabled(False)
        self.audio_refresh.setEnabled(False)
        self._audio.gain = self.listen_gain.value()
        try:
            packet = self.controller.capture.snapshot().packet
            rate = packet.mic_rate_hz if packet else 4000 if self._status.usb else 2000
            if not self._audio.start(self.audio_outputs.currentData(), source_rate=rate):
                self._stop_listening()
                return
        except Exception as error:
            # Backend import/open exceptions must leave the toggle and queue
            # consistent and be visible in the page, not only in a console.
            self._audio_failed(f"Could not start audio: {error}")
            return

    def _stop_listening(self) -> None:
        """Synchronize toggle, timer and buffering without recursive signals."""
        self._listening = False
        self._audio_pending = False
        self._audio_timer.stop()
        self.controller.capture.set_listening(False)
        self._audio.stop()
        with QSignalBlocker(self.listen_button):
            self.listen_button.setChecked(False)
        self.listen_button.setText("Listen")
        self.audio_outputs.setEnabled(True)
        self.audio_refresh.setEnabled(True)

    @Slot()
    def _refresh_outputs(self) -> None:
        """Enumerate outputs only on request; opening the page starts no audio."""
        self.audio_refresh.setEnabled(False)
        self.audio_status.setText("Listing audio outputs…")
        try:
            self._audio.outputs()
        except Exception as error:
            self._audio_failed(f"Could not list audio outputs: {error}")

    @Slot(object)
    def _outputs_ready(self, outputs: list) -> None:
        """Apply a device list after asynchronous, cancellable enumeration."""
        if self._shutdown:
            return
        selected = self.audio_outputs.currentData()
        self.audio_outputs.clear()
        self.audio_outputs.addItem("System default speakers", None)
        for identifier, description in outputs:
            self.audio_outputs.addItem(description, identifier)
        index = self.audio_outputs.findData(selected)
        self.audio_outputs.setCurrentIndex(max(0, index))
        self.audio_refresh.setEnabled(True)
        self.audio_status.setText(f"{len(outputs)} output(s) available · Select speakers, then Listen.")

    @Slot(float)
    def _listen_gain_changed(self, value: float) -> None:
        """Apply gain to subsequent monitoring data without changing recordings."""
        self._audio.gain = value

    @Slot(str)
    def _audio_opened(self, description: str) -> None:
        """Show the actual endpoint and negotiated format after a successful open."""
        if self._shutdown or not self._audio_pending or not self._status.streaming:
            self._stop_listening()
            return
        self._audio_pending = False
        self._listening = True
        self.controller.capture.set_listening(True)
        self.listen_button.setText("Mute")
        self._audio_timer.start()
        self.audio_status.setText("Listening · " + description)

    @Slot()
    def _pump_audio(self) -> None:
        """Feed/drain audio at 10 ms intervals independently of plot refresh."""
        if self._listening and not self._shutdown:
            self._audio.feed(self.controller.capture.take_playback())

    @Slot(str)
    def _audio_failed(self, message: str) -> None:
        """Report an audio-device error without stopping reception or recording."""
        self._stop_listening()
        self.audio_status.setText("Audio error: " + message)
        self._error(message)

    @Slot()
    def _apply_device_settings(self) -> None:
        """Send the selected draft; confirmation is rendered only after device readback."""
        try:
            accepted = self.controller.apply_settings(
                self.band_low.currentData(), self.band_high.currentData(), self.gate_percent.value())
            if not accepted:
                self.device_settings_label.setText("Pare o stream e leia a configuração antes de aplicar.")
        except ValueError as error:
            self.device_settings_label.setText(str(error))

    def _refresh_device_settings(self) -> None:
        """Keep editable drafts separate from confirmed settings and preserve draft edits."""
        state = self._status
        uart_4k = state.uart and state.sensor_config is not None and state.sensor_config.mic_rate_hz == 4000
        profile = 1 if state.usb or uart_4k else 0
        if self._settings_profile != profile:
            self._settings_profile = profile
            self.band_high.clear()
            for frequency in ORC_UPPER_CUTS_HZ[profile]:
                self.band_high.addItem(f"{frequency} Hz", frequency)
            self.band_high.setCurrentIndex(self.band_high.findData(1500 if profile else 940))
            self.band_low.setCurrentIndex(self.band_low.findData(0 if profile else 200))
            self._confirmed_settings = None
        settings = state.settings
        if settings is not None and settings != self._confirmed_settings:
            self.band_low.setCurrentIndex(self.band_low.findData(settings.low_hz))
            self.band_high.setCurrentIndex(self.band_high.findData(settings.high_hz))
            self.gate_percent.setValue(settings.gate_percent)
            self._confirmed_settings = settings
        elif not state.connected:
            self._confirmed_settings = None
        calibrating = bool(state.features and state.features.gate_calibrating
                           and time.monotonic() - state.features_updated < 3)
        can_edit = state.connected and not state.busy and not state.streaming and settings is not None
        for widget in (self.band_low, self.band_high, self.gate_percent, self.apply_settings_button):
            widget.setEnabled(can_edit and not calibrating)
        self.read_settings_button.setEnabled(state.connected and not state.busy)
        if not state.connected:
            text = "Conecte para ler a configuração do DK."
        elif state.busy and state.operation in ("read_settings", "apply_settings"):
            text = "Lendo confirmação do DK…" if state.operation == "read_settings" else "Aplicando e confirmando no DK…"
        elif settings is None:
            text = "Configuração indisponível. Atualize o Audio DK e, via USB, o gateway v3. " + state.settings_error
        else:
            band = (f"{settings.low_hz}–{settings.high_hz} Hz" if settings.low_hz else
                    f"passa-baixa {settings.high_hz} Hz")
            text = f"Confirmado no DK: {band} · gate {settings.gate_percent}% do pico de 500 ms."
            if state.streaming:
                text += " Pare o stream para alterar."
            elif calibrating:
                text += " Aguarde a calibração."
            elif (self.band_low.currentData(), self.band_high.currentData(), self.gate_percent.value()) != (
                    settings.low_hz, settings.high_hz, settings.gate_percent):
                text += " Há alterações ainda não aplicadas."
        self.device_settings_label.setText(text)

    @Slot()
    def _refresh_features(self) -> None:
        """Render confirmed state with labels as well as LED colors; expire stale reads."""
        status = self._status
        features = status.features
        fresh = status.connected and features is not None and time.monotonic() - status.features_updated < 3
        grey, green, amber, red = "#687580", "#16834a", "#9c6900", "#bd3030"
        gate_color = zero_color = grey
        gate_text = "Gate: sem confirmação"
        zero_text = "Zero IMU: sem confirmação"
        gate_tip = "Botão 4: antes do Start, mede o pico por 500 ms. Novo toque desliga/cancela."
        zero_tip = ("Botão 5: define a orientação atual (Pitch/Roll/Yaw) como zero; novo toque redefine. "
                    "Yaw é relativo por giroscópio (sem magnetômetro) e reiniciar apaga a referência.")
        if fresh:
            if features.gate_calibrating:
                gate_text, gate_color = f"Gate: calibrando {features.calibration_ms}/500 ms", amber
            elif features.gate_error:
                gate_text, gate_color = "Gate: calibração falhou; repita B4", red
            elif features.gate_enabled:
                gate_text, gate_color = f"Gate: ligado · limiar {features.threshold} PCM16", green
                gate_tip += " Gate " + ("aberto." if features.gate_open else "fechado/em fechamento.")
            else:
                gate_text = "Gate: desligado"
            if features.imu_zeroed:
                zero_text = "Zero IMU: definido" if features.imu_valid else "Zero IMU: definido · sensor sem leitura"
                zero_color = green if features.imu_valid else amber
            else:
                zero_text = "Zero IMU: não definido" if features.imu_valid else "Zero IMU: sensor indisponível"
                zero_color = grey if features.imu_valid else amber
        elif status.connected:
            gate_text = "Gate: estado indisponível"
            zero_text = "Zero IMU: estado indisponível"
            detail = status.features_error or "Aguardando confirmação recente do DK."
            gate_tip += " " + detail
            zero_tip += " " + detail
        for label, text, color, tip in ((self.gate_indicator, gate_text, gate_color, gate_tip),
                                         (self.zero_indicator, zero_text, zero_color, zero_tip)):
            # Avoid repolishing widgets on every 20 Hz graph refresh.
            if label.text() != "● " + text:
                label.setText("● " + text)
            style = f"color: {color};"
            if label.styleSheet() != style:
                label.setStyleSheet(style)
            if label.toolTip() != tip:
                label.setToolTip(tip)
        if fresh and features.gate_calibrating:
            self.start_button.setEnabled(False)

    @Slot()
    def _refresh(self) -> None:
        """Poll bounded buffers at 20 Hz rather than rendering every notification."""
        if self._shutdown:
            return
        state = self._status
        snapshot = self.controller.capture.snapshot()
        if not snapshot.recording:
            # The sensor take can end without a click (Stop, Disconnect, lost link,
            # layout change); the synchronized video must end with it or it would
            # run longer than the data it is meant to match. No-op when idle.
            self.webcam_recorder.stop_take()
        idle = not state.busy
        self.usb_gateway.setEnabled(idle and not state.connected)
        self.uart_test.setEnabled(idle and not state.connected)
        self.status_panel.setVisible(state.uart)
        self.config_status_panel.setVisible(state.uart or self._current_page == "status")
        diag, updated, diag_error = self.controller.diag() if state.uart else (None, 0.0, "")
        age = time.monotonic() - updated if diag else 0.0
        gain = state.sensor_config.semg_gain if state.sensor_config else DEFAULT_SEMG_GAIN
        if state.uart:
            self.status_panel.show_diag(diag, age, state.connected, diag_error, gain)
        if state.uart or self._current_page == "status":
            self.config_status_panel.show_diag(diag, age, state.connected and state.uart, diag_error, gain)
        self.sensor_panel.set_state(uart=state.uart, connected=state.connected, streaming=state.streaming,
                                    busy=state.busy, confirmed=state.sensor_config,
                                    error=state.sensor_config_error, operation=state.operation)
        self.semg_dk_filter.set_state(uart=state.uart, connected=state.connected, busy=state.busy,
                                      confirmed=state.semg_filter, error=state.semg_filter_error)
        self.semg_dk_gate.set_state(uart=state.uart, connected=state.connected, busy=state.busy,
                                    confirmed=state.semg_gate, error=state.semg_gate_error)
        if self._current_page in ("status", "record"):
            self.sensor_panel.hide()
        packet = snapshot.packet
        version = packet.version if packet else (6 if state.uart else 5 if state.usb else 4)
        precision = version == 5
        config = state.sensor_config if state.uart else None
        if packet is not None:
            mic_rate, emg_rate, bits, mic_bits = (packet.mic_rate_hz, packet.semg_rate_hz,
                                                  packet.semg_bits, packet.mic_bits)
        elif config is not None:
            mic_rate, emg_rate, bits, mic_bits = (config.mic_rate_hz, config.semg_rate_hz,
                                                  config.semg_bits, config.mic_bits)
        else:
            mic_rate, emg_rate, bits, mic_bits = (4000, 2500, 16, 8) if precision else (2000, 1500, 12, 8)
        if self._display_version != version or self._display_bits != (mic_bits, bits):
            self._display_version = version
            self._display_bits = (mic_bits, bits)
            self.emg_scale.setRange(1, 1 << (bits - 1))
            self.emg_scale.setValue(1 << (bits - 1))
            self.mic_scale.setRange(1, 1 << (mic_bits - 1))
            self.mic_scale.setValue(1 << (mic_bits - 3))
            self.mic_offset.setRange(-(1 << (mic_bits - 1)), (1 << (mic_bits - 1)) - 1)
        if state.uart:
            imu_rate = config.imu_rate_hz if config else 50
            self.subtitle.setText(f"UART modo teste · Mic {mic_rate} Hz / {mic_bits}-bit · "
                                  f"sEMG {emg_rate} Hz / {bits}-bit (L-R) · BMI270 {imu_rate} Hz · v6 LZ4/raw")
        else:
            mode = "Precision" if state.usb else "ECO"
            self.subtitle.setText(f"{mode} · Mic {4000 if state.usb else 2000} Hz / 8-bit · "
                                  f"sEMG {2500 if state.usb else 1500} Hz / {16 if state.usb else 12}-bit (L-R) · "
                                  "BMI270 50 Hz · LZ4/raw")
        self.scan_button.setEnabled(idle and not state.connected)
        self.devices.setEnabled(idle and not state.connected)
        self.connect_button.setEnabled(idle and not state.connected and self.devices.count() > 0)
        self.disconnect_button.setEnabled(idle and state.connected)
        self.start_button.setEnabled(idle and state.connected and not state.streaming)
        self._refresh_features()
        self._refresh_device_settings()
        self.stop_button.setEnabled(idle and state.streaming)
        # The probe reset works without a session, which is when a DK may need it most.
        self.reset_button.setEnabled(idle)
        self.record_button.setEnabled(idle and (state.streaming or snapshot.recording))
        self.record_button.setText("Parar gravação" if snapshot.recording else "Gravar WAV")
        self.save_button.setEnabled(idle and not snapshot.recording and snapshot.recording_bytes > 0)
        self.listen_button.setEnabled(state.streaming)
        now = time.monotonic()
        new_data = snapshot.received > self._start_received_baseline
        fresh = state.streaming and new_data and now - snapshot.last_received <= 1
        if state.busy:
            action = {"read_settings": "lendo configuração", "apply_settings": "aplicando configuração",
                      "read_config": "lendo sensores", "apply_config": "aplicando sensores",
                      "read_filter": "lendo filtros sEMG", "apply_filter": "aplicando filtros sEMG",
                      "reset": "reiniciando o DK"}.get(
                          state.operation, state.operation)
            connection = f"ORC: {action}…"
        elif state.streaming and fresh:
            connection = f"Streaming / receiving packets · {state.address}"
        elif state.streaming:
            since = snapshot.last_received if new_data else self._start_requested_at
            elapsed = max(0.0, now - since)
            connection = (f"START accepted / waiting for valid packets · {elapsed:.1f} s · {state.address}"
                          if not new_data else f"Stream stalled / no recent packets · {elapsed:.1f} s · {state.address}")
            if elapsed >= 2:
                connection += " · Check DK RTT."
        elif state.connected:
            connection = f"Connected / paused · {state.address}"
        else:
            connection = "Não conectado · Selecione e conecte o ORC em Devices." if self._external_connection else "Not connected · Scan and select an ORC device."
        self.connection_label.setText(connection)
        self.link_label.setText(self._link_text(state, snapshot))
        packet = snapshot.packet
        if packet and packet.pitch is not None:
            yaw_part = f" · Yaw {packet.yaw:+d}°" if packet.yaw is not None else ""
            imu = f"Pitch {packet.pitch:+d}° · Roll {packet.roll:+d}°{yaw_part} · Age {packet.imu_age_ms} ms"
        else:
            imu = "BMI270 unavailable"
        imu_live = bool(fresh and packet and packet.pitch is not None
                        and packet.imu_age_ms + (now - snapshot.last_received) * 1000 <= 100)
        self.pitch_label.setText(f"Pitch: {packet.pitch:+d}°" if imu_live else "Pitch: —")
        self.roll_label.setText(f"Roll: {packet.roll:+d}°" if imu_live else "Roll: —")
        self.yaw_label.setText(f"Yaw: {packet.yaw:+d}°" if (imu_live and packet.yaw is not None) else "Yaw: —")
        self.zero_imu_button.setEnabled(imu_live and not snapshot.recording)
        zero_note = " · zero no app" if snapshot.imu_reference else ""
        self.imu_label.setText(
            (("BMI270 real · 50 Hz · 6-axis fusion (relative yaw, no mag)"
              if packet and packet.yaw is not None else "BMI270 real · 50 Hz · tilt from gravity") + zero_note)
            if imu_live else "BMI270 · no current reading; check RTT / I2C")
        emg = bool(packet and packet.semg is not None)
        if packet is None:
            sensors = "No valid sensor packet received yet."
        else:
            mic = f"Mic [{min(packet.mic)}, {max(packet.mic)}]"
            if emg:
                ranges = [f"CH{ch+1} [{min(packet.semg[ch::2])}, {max(packet.semg[ch::2])}]" for ch in range(2)]
                semg = "sEMG active · " + " · ".join(ranges)
                if not any(packet.semg):
                    semg += " · All sEMG samples in this packet are zero"
            else:
                semg = "sEMG absent from received packet · Check DK simulation/firmware"
            sensors = f"{'Live' if fresh else 'Last packet (not live)'} · {imu} · {mic} · {semg}"
        self.sensor_label.setText(sensors)
        if self.graph_scroll.isVisible():
            suffix = "" if fresh else " · Last received (not live)"
            for plot in self.plots:
                plot.seconds = self.time_scale.value()
            self.plots[0].rate = mic_rate
            confirmed = state.settings
            band = (f"{confirmed.low_hz}–{confirmed.high_hz} Hz" if confirmed and confirmed.low_hz else
                    f"passa-baixa {confirmed.high_hz} Hz" if confirmed else "filtro sem confirmação")
            self.plots[0].title = f"Microphone · PCM{mic_bits} · " + band + (suffix if snapshot.mic else "")
            self.plots[0].amplitude, self.plots[0].offset = self.mic_scale.value(), self.mic_offset.value()
            self.plots[0].set_samples(snapshot.mic, available=bool(snapshot.mic))
            for ch in range(2):
                self.plots[ch+1].rate = emg_rate
                # The hidden second channel is not worth filtering at every refresh.
                values, band_text = (self.semg_filter.process(snapshot.semg[ch], emg_rate)
                                     if not self.plots[ch+1].isHidden() else (snapshot.semg[ch], ""))
                name = f"sEMG 1 (L - R) · PCM{bits}" if ch == 0 else f"sEMG {ch+1} · PCM{bits}"
                self.plots[ch+1].title = name + band_text + (suffix if emg else "")
                self.plots[ch+1].amplitude = self.emg_scale.value()
                self.plots[ch+1].set_samples(values, available=emg)
            self.imu_plot.rate = 1000 // packet.block_ms if packet else (100 if precision else 50)
            self.imu_plot.seconds = self.time_scale.value()
            self.imu_plot.title = "BMI270 · Pitch / Roll / Yaw (°)" + ("" if imu_live else " · Last received")
            self.imu_plot.set_series((("Pitch", "#2463c1", snapshot.imu[0]),
                                      ("Roll", "#c53957", snapshot.imu[1]),
                                      ("Yaw", "#16834a", snapshot.imu[2])))

    def _link_text(self, state: OrcStatus, snapshot) -> str:
        """Describe the communication bit rate: UART line usage, packets before/after LZ4."""
        wire = snapshot.bitrate_bps if state.streaming else 0.0
        raw = snapshot.raw_bitrate_bps if state.streaming else 0.0
        ratio = f" · LZ4 {raw / wire:.2f}×" if wire > 0 and raw > 0 else ""
        packets = f"Pacotes {wire / 1000:.1f} kbit/s (sem LZ4 {raw / 1000:.1f} kbit/s){ratio}"
        rx = self.controller.link_rx_bytes_per_s() if state.connected else None
        if rx is None:
            return "Comunicação · " + packets
        line = rx * 10 / (UART_BYTES_PER_S * 10)
        return (f"Link UART {UART_BAUD} baud · recebendo {rx * 8 / 1000:.1f} kbit/s "
                f"({line:.0%} da linha 8N1) · " + packets)

    def _apply_sensor_config(self, config) -> None:
        """Send a validated per-sensor configuration; report refusals inline."""
        try:
            if not self.controller.apply_sensor_config(config):
                self.sensor_panel.status_label.setText("Aguarde a operação atual e tente de novo.")
        except ValueError as error:
            self.sensor_panel.status_label.setText(str(error))

    def prepare_close(self) -> bool:
        """Return whether shutdown may proceed, deferring while a take is saved."""
        if self.controller.status.operation == "save":
            self._close_after_save = True
            return False
        self.controller.capture.stop_recording(reason="window closing")
        self.webcam_recorder.stop_take()
        if not self.controller.capture.snapshot().unsaved:
            return True
        answer = self._unsaved_choice()
        if answer == QMessageBox.StandardButton.Discard:
            self.controller.capture.discard_recording()
            self.webcam_recorder.discard_take()
            return True
        if answer == QMessageBox.StandardButton.Save:
            self._close_after_save = self._save()
        return False

    def shutdown(self) -> None:
        """Release page resources after the shell resolves unsaved recording data."""
        if self._shutdown:
            return
        self._shutdown = True
        self._timer.stop()
        self._stop_listening()
        self.webcam_recorder.shutdown()
        self.controller.shutdown()
