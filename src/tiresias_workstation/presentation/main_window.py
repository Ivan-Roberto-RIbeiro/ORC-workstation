"""Define the top-level ORC Workstation window."""

from pathlib import Path

from PySide6.QtCore import QSignalBlocker, QStandardPaths, Qt, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from tiresias_workstation.application.ble_controller import BleController
from tiresias_workstation.application.device_connections import DeviceConnections
from tiresias_workstation.application.fitting_library import FittingLibrary
from tiresias_workstation.presentation.fitting_library_screen import FittingLibraryScreen, PAGE_LABELS
from tiresias_workstation.domain.library import LIBRARY_KINDS
from tiresias_workstation.application.default_prescriptions import (
    create_default_prescription_services,
)
from tiresias_workstation.application.prescription_workbench import (
    PrescriptionWorkbench,
)
from tiresias_workstation.domain.prescriptions import PrescriptionCatalog
from tiresias_workstation.domain.tiresias import DeviceSession
from tiresias_workstation.presentation.device_discovery_screen import (
    DeviceDiscoveryScreen,
)
from tiresias_workstation.presentation.device_control_screen import DeviceControlScreen

SLIDER_MODES = (
    ("orc_ble", "MODO ECO"),
    ("orc_usb", "MODO PRECISION"),
    ("orc_uart", "MODO TEST UART"),
)


class MainWindow(QMainWindow):
    """Own application-level services and the active ORC workstation screen."""

    def __init__(
        self,
        controller: BleController | None = None,
        prescription_catalog: PrescriptionCatalog | None = None,
        prescription_workbench: PrescriptionWorkbench | None = None,
        fitting_library: FittingLibrary | None = None,
    ) -> None:
        """Initialize the ORC workstation window.

        Args:
            controller: Optional controller for dependency injection. A real
                :class:`BleController` is created when omitted.
            prescription_catalog: Legacy catalog argument retained for constructor
                compatibility.
            prescription_workbench: Optional custom fitting coordinator for
                tests or alternate rule and storage configurations.
            fitting_library: Optional independent object library for tests or alternate storage.
        """
        super().__init__()

        self._controller = controller or BleController()
        self._connected_address: str | None = None
        self._connected_device_details = ""
        self._session_connected = False
        self.orc_screen = None
        self.orc_analysis_screen = None
        storage_directory = Path(
            QStandardPaths.writableLocation(
                QStandardPaths.StandardLocation.AppDataLocation
            )
        ) / "generated-prescriptions"
        default_workbench = default_catalog = None
        if prescription_workbench is None or prescription_catalog is None or (
            fitting_library is None and prescription_workbench.library is None
        ):
            default_workbench, default_catalog = create_default_prescription_services(
                storage_directory
            )
        self._prescription_catalog = prescription_catalog or default_catalog
        self._prescription_workbench = prescription_workbench or default_workbench
        library = fitting_library or self._prescription_workbench.library
        if library is None:
            library = default_workbench.library

        self.setWindowTitle("ORC Workstation")
        self.setMinimumSize(960, 680)
        available = self.screen().availableGeometry()
        self.resize(min(1440, available.width() - 32),
                    min(900, available.height() - 48))
        self.setDocumentMode(True)
        self.setUnifiedTitleAndToolBarOnMac(True)

        self._connections = DeviceConnections(self._controller, lambda: self._ensure_orc().controller, self)
        self.device_discovery_screen = DeviceDiscoveryScreen(self._connections)
        self.device_control_screen = DeviceControlScreen(self._controller)
        self.object_screens = {
            kind: FittingLibraryScreen(library, self._controller, kind=kind)
            for kind in LIBRARY_KINDS
        }
        for screen in self.object_screens.values():
            screen.changed.connect(self._refresh_objects)
            screen.object_created.connect(self._show_created_object)
        self.setCentralWidget(self._build_application_shell())
        self._connections.mode_changed.connect(self._mode_changed_external)
        self._connections.connection_started.connect(self._connection_started)
        self._connections.connection_succeeded.connect(self._connection_succeeded)
        self._connections.connection_failed.connect(self._connection_failed)
        self._connections.disconnection_started.connect(self._disconnection_started)
        self._controller.session_loaded.connect(self._session_available)
        self._connections.disconnected.connect(self._session_lost)

    def _build_application_shell(self) -> QWidget:
        """Build the persistent navigation shell around the active page.

        Returns:
            Root widget containing persistent navigation, mode slider header,
            and active screen.
        """
        shell = QWidget()
        shell.setObjectName("applicationShell")
        shell_layout = QHBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setMinimumWidth(184)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(16, 22, 14, 16)
        sidebar_layout.setSpacing(4)

        brand = QLabel("ORC Workstation")
        brand.setObjectName("sidebarBrand")
        sidebar_layout.addWidget(brand)

        # CONNECTION section
        conn_label = QLabel("CONNECTION")
        conn_label.setObjectName("sidebarSectionLabel")
        sidebar_layout.addWidget(conn_label)

        self._devices_button = self._navigation_row("Devices", selected=True)
        self._devices_button.setObjectName("devicesNavigationButton")
        sidebar_layout.addWidget(self._devices_button)

        # CONFIG section
        config_label = QLabel("CONFIG")
        config_label.setObjectName("sidebarSectionLabel")
        sidebar_layout.addWidget(config_label)

        self._orc_status_button = self._navigation_row("Status")
        self._orc_status_button.setObjectName("orcStatusNavigationButton")
        self._orc_status_button.clicked.connect(lambda: self._open_orc_page("status", self._orc_status_button))

        self._orc_imu_button = self._navigation_row("IMU")
        self._orc_imu_button.setObjectName("orcImuNavigationButton")
        self._orc_imu_button.clicked.connect(lambda: self._open_orc_page("imu", self._orc_imu_button))

        self._orc_semg_button = self._navigation_row("sEMG")
        self._orc_semg_button.setObjectName("orcSemgNavigationButton")
        self._orc_semg_button.clicked.connect(lambda: self._open_orc_page("semg", self._orc_semg_button))

        self._orc_mic_button = self._navigation_row("MIC")
        self._orc_mic_button.setObjectName("orcMicNavigationButton")
        self._orc_mic_button.clicked.connect(lambda: self._open_orc_page("mic", self._orc_mic_button))

        self._orc_record_button = self._navigation_row("Record")
        self._orc_record_button.setObjectName("orcRecordNavigationButton")
        self._orc_record_button.clicked.connect(lambda: self._open_orc_page("record", self._orc_record_button))

        for btn in (
            self._orc_status_button,
            self._orc_imu_button,
            self._orc_semg_button,
            self._orc_mic_button,
            self._orc_record_button,
        ):
            sidebar_layout.addWidget(btn)

        # RECORD section
        record_label = QLabel("RECORD")
        record_label.setObjectName("sidebarSectionLabel")
        sidebar_layout.addWidget(record_label)

        self._orc_graphs_button = self._navigation_row("Graficos")
        self._orc_graphs_button.setObjectName("orcGraphsNavigationButton")
        self._orc_graphs_button.clicked.connect(self._show_orc_graphs)
        sidebar_layout.addWidget(self._orc_graphs_button)

        # ANÁLISE section
        analysis_label = QLabel("ANÁLISE")
        analysis_label.setObjectName("sidebarSectionLabel")
        sidebar_layout.addWidget(analysis_label)

        self._orc_analysis_button = self._navigation_row("Dashboard ML")
        self._orc_analysis_button.setObjectName("orcAnalysisNavigationButton")
        self._orc_analysis_button.clicked.connect(self._show_orc_analysis)
        sidebar_layout.addWidget(self._orc_analysis_button)

        # Hidden destinations stay parented by the sidebar so they remain
        # reachable by object name.
        self._orc_button = self._navigation_row("Configuração")
        self._orc_button.setObjectName("orcNavigationButton")
        self._orc_button.clicked.connect(self._show_orc)
        self._orc_button.hide()

        self._board_button = self._navigation_row("Board information", enabled=False)
        self._board_button.setObjectName("boardNavigationButton")
        self._board_button.hide()

        self._parameters_button = self._navigation_row("DSP parameters", enabled=False)
        self._parameters_button.setObjectName("parametersNavigationButton")
        self._parameters_button.hide()

        self._object_buttons = {}
        for kind in LIBRARY_KINDS:
            button = self._navigation_row(PAGE_LABELS[kind])
            button.setObjectName(f"{kind}NavigationButton")
            button.setProperty("boardLoadable", kind in ("compiled", "outputs"))
            button.clicked.connect(lambda _checked=False, selected=kind: self._show_object(selected))
            button.hide()
            self._object_buttons[kind] = button

        for button in (
            self._orc_button,
            self._board_button,
            self._parameters_button,
            *self._object_buttons.values(),
        ):
            sidebar_layout.addWidget(button)

        sidebar_layout.addStretch()

        boundary = QLabel("ORC Engineering Tool\nnRF5340 Audio DK")
        boundary.setObjectName("productBoundary")
        sidebar_layout.addWidget(boundary)

        sidebar_scroll = QScrollArea()
        sidebar_scroll.setWidgetResizable(True)
        sidebar_scroll.setFrameShape(QFrame.Shape.NoFrame)
        sidebar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sidebar_scroll.setFixedWidth(208)
        sidebar_scroll.setWidget(sidebar)
        shell_layout.addWidget(sidebar_scroll)

        content = QWidget()
        content.setObjectName("mainContent")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        self._connection_header = self._build_connection_header()
        content_layout.addWidget(self._connection_header)

        self._content_stack = QStackedWidget()
        self._content_stack.addWidget(self.device_discovery_screen)
        self._content_stack.addWidget(self.device_control_screen)
        for screen in self.object_screens.values():
            self._content_stack.addWidget(screen)
        content_layout.addWidget(self._content_stack, 1)
        shell_layout.addWidget(content, 1)

        self._devices_button.clicked.connect(self._show_devices)
        self._board_button.clicked.connect(self._show_board)
        self._parameters_button.clicked.connect(self._show_parameters)
        return shell

    def _build_connection_header(self) -> QFrame:
        """Build the persistent header with the 3-position ORC mode slider and connection status."""
        header = QFrame()
        header.setObjectName("connectionHeader")
        header.setMinimumHeight(88)
        layout = QHBoxLayout(header)
        layout.setContentsMargins(28, 12, 28, 12)
        layout.setSpacing(24)

        # Left/Center: 3-position Mode Slider (MODO ECO | MODO PRECISION | MODO TEST UART)
        slider_box = QWidget()
        slider_box.setMinimumWidth(460)
        slider_box.setMaximumWidth(560)
        slider_layout = QVBoxLayout(slider_box)
        slider_layout.setContentsMargins(0, 0, 0, 0)
        slider_layout.setSpacing(6)

        labels_row = QHBoxLayout()
        labels_row.setContentsMargins(0, 0, 0, 0)
        self._mode_labels: list[QPushButton] = []
        for idx, (_key, text) in enumerate(SLIDER_MODES):
            lbl_btn = QPushButton(text)
            lbl_btn.setObjectName("modeSliderLabel")
            lbl_btn.setFlat(True)
            lbl_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            lbl_btn.setProperty("activeMode", idx == 0)
            if idx == 0:
                lbl_btn.setStyleSheet("text-align: left; font-weight: 700; color: #202022; border: none; background: transparent; padding: 0;")
            elif idx == 1:
                lbl_btn.setStyleSheet("text-align: center; font-weight: 500; color: #68686e; border: none; background: transparent; padding: 0;")
            else:
                lbl_btn.setStyleSheet("text-align: right; font-weight: 500; color: #68686e; border: none; background: transparent; padding: 0;")
            lbl_btn.clicked.connect(lambda _checked=False, pos=idx: self._mode_slider.setValue(pos))
            labels_row.addWidget(lbl_btn, 1)
            self._mode_labels.append(lbl_btn)
        slider_layout.addLayout(labels_row)

        self._mode_slider = QSlider(Qt.Orientation.Horizontal)
        self._mode_slider.setObjectName("modeSlider")
        self._mode_slider.setRange(0, 2)
        self._mode_slider.setSingleStep(1)
        self._mode_slider.setPageStep(1)
        self._mode_slider.setTickPosition(QSlider.TickPosition.NoTicks)
        self._mode_slider.setValue(0)
        self._mode_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mode_slider.setAccessibleName("Seleção de modo ORC")
        self._mode_slider.valueChanged.connect(self._on_mode_slider_changed)
        slider_layout.addWidget(self._mode_slider)
        layout.addWidget(slider_box, 0)

        layout.addStretch(1)

        # Right: Connection details and badge
        copy = QVBoxLayout()
        copy.setSpacing(2)
        label = QLabel("DEVICE CONNECTION")
        label.setObjectName("connectionHeaderLabel")
        label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        copy.addWidget(label)
        self._connection_details = QLabel("No device connected · Use Devices to connect")
        self._connection_details.setObjectName("connectionHeaderDetails")
        self._connection_details.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._connection_details.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        copy.addWidget(self._connection_details)
        layout.addLayout(copy)

        self._connection_badge = QLabel("Not connected")
        self._connection_badge.setObjectName("connectionHeaderBadge")
        self._connection_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._connection_badge.setProperty("connectionState", "idle")
        layout.addWidget(self._connection_badge)
        return header

    def _style_mode_labels(self, active_index: int) -> None:
        """Highlight the active mode label above the slider."""
        alignments = ("left", "center", "right")
        for idx, btn in enumerate(self._mode_labels):
            active = idx == active_index
            weight = "700" if active else "500"
            color = "#202022" if active else "#76767c"
            btn.setProperty("activeMode", active)
            btn.setStyleSheet(
                f"text-align: {alignments[idx]}; font-weight: {weight}; color: {color}; "
                "border: none; background: transparent; padding: 0; min-height: 20px;"
            )

    @Slot(int)
    def _on_mode_slider_changed(self, index: int) -> None:
        """Switch the ORC receiver mode when the user drags or clicks the mode slider."""
        if index < 0 or index >= len(SLIDER_MODES):
            return
        mode_key, _label = SLIDER_MODES[index]
        if not self._connections.set_mode(mode_key):
            current_idx = next((i for i, (k, _) in enumerate(SLIDER_MODES) if k == self._connections.mode), 0)
            with QSignalBlocker(self._mode_slider):
                self._mode_slider.setValue(current_idx)
            self._style_mode_labels(current_idx)
            return
        self._style_mode_labels(index)
        if self.orc_screen is not None:
            self.orc_screen._refresh()

    @Slot(str)
    def _mode_changed_external(self, mode: str) -> None:
        """Synchronize the slider position if the mode changes programmatically."""
        for idx, (key, _label) in enumerate(SLIDER_MODES):
            if key == mode:
                with QSignalBlocker(self._mode_slider):
                    self._mode_slider.setValue(idx)
                self._style_mode_labels(idx)
                break

    def _set_connection_header(
        self, status: str, details: str, state: str
    ) -> None:
        """Update persistent connection copy and its semantic visual state.

        Args:
            status: Short connection lifecycle label.
            details: Device identity or actionable status context.
            state: Stylesheet state name such as ``connected`` or ``working``.
        """
        self._connection_badge.setText(status)
        self._connection_badge.setProperty("connectionState", state)
        self._connection_badge.style().unpolish(self._connection_badge)
        self._connection_badge.style().polish(self._connection_badge)
        self._connection_details.setText(details)

    @staticmethod
    def _navigation_row(
        text: str,
        *,
        selected: bool = False,
        enabled: bool = True,
    ) -> QPushButton:
        """Create a navigation row for an implemented page.

        Args:
            text: Visible page label.
            selected: Whether the row represents the current page.
            enabled: Whether the destination is currently available.

        Returns:
            Configured sidebar row.
        """
        button = QPushButton(text)
        button.setObjectName("navigationButton")
        button.setProperty("selected", selected)
        button.setEnabled(enabled)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        return button

    def _ensure_orc(self):
        """Create the persistent ORC view/worker without accessing hardware."""
        if self.orc_screen is None:
            from tiresias_workstation.presentation.orc_screen import OrcScreen

            self.orc_screen = OrcScreen(external_connection=True)
            self.orc_screen.close_ready.connect(self.close)
            self.orc_screen.analysis_requested.connect(self._open_analysis_from_orc)
            self._content_stack.addWidget(self.orc_screen)
        return self.orc_screen

    def _live_orc_snapshot(self):
        """Return the live ORC snapshot, rates, profile and capture format for the Dashboard.

        The bit depths and rates of the packets actually received win over the
        current link state, so a recording stays described correctly after the
        link drops or the sensor configuration changes.

        Returns:
            ``(snapshot, mic_rate_hz, semg_rate_hz, profile, options)`` where
            ``options`` may hold ``mic_bits``, ``semg_bits`` and ``imu_rate_hz``.
        """
        if self.orc_screen is None:
            raise ValueError("Nenhuma sessão de captura ativa. Conecte o DK e inicie o Play em Gráficos ou abra um arquivo .MAT.")
        screen = self.orc_screen
        snap = screen.controller.capture.snapshot()
        state = screen.controller.status
        options: dict[str, int] = {}
        if state.uart:
            cfg = state.sensor_config
            mic_rate = cfg.mic_rate_hz if cfg else 2000
            semg_rate = cfg.semg_rate_hz if cfg else 2000
            profile = "UART_V6"
            if cfg:
                options.update(mic_bits=cfg.mic_bits, semg_bits=cfg.semg_bits, imu_rate_hz=cfg.imu_rate_hz)
        elif state.usb:
            mic_rate, semg_rate, profile = 4000, 2500, "PRECISION"
        else:
            mic_rate, semg_rate, profile = 2000, 1500, "ECO"
        packet = snap.packet
        if packet is not None:
            mic_rate, semg_rate = packet.mic_rate_hz, packet.semg_rate_hz
            options.update(mic_bits=packet.mic_bits, semg_bits=packet.semg_bits)
        return snap, mic_rate, semg_rate, profile, options

    def _ensure_analysis(self):
        """Create the persistent ORC Analysis & ML dashboard screen."""
        if self.orc_analysis_screen is None:
            from tiresias_workstation.presentation.orc_analysis_screen import OrcAnalysisScreen

            self.orc_analysis_screen = OrcAnalysisScreen(
                snapshot_provider=self._live_orc_snapshot,
                video_provider=lambda: (
                    self.orc_screen.webcam_recorder.latest_video_path()
                    if self.orc_screen is not None
                    else None
                ),
                parent=self,
            )
            self._content_stack.addWidget(self.orc_analysis_screen)
        return self.orc_analysis_screen

    @Slot()
    def _show_orc_analysis(self) -> None:
        """Open the ORC Analysis & Machine Learning dashboard."""
        screen = self._ensure_analysis()
        self._content_stack.setCurrentWidget(screen)
        self._select_navigation(self._orc_analysis_button)

    @Slot()
    def _open_analysis_from_orc(self) -> None:
        """Switch from RECORD -> Graficos to Dashboard ML and pull live data if present."""
        screen = self._ensure_analysis()
        if self.orc_screen is not None and self.orc_screen.controller.capture.snapshot().received > 0:
            screen.load_from_live_session()
        self._content_stack.setCurrentWidget(screen)
        self._select_navigation(self._orc_analysis_button)

    def _open_orc_page(self, page: str, nav_button: QPushButton | None = None) -> None:
        """Switch ORC pages while retaining acquisition, audio and recordings."""
        try:
            screen = self._ensure_orc()
        except (ImportError, RuntimeError) as error:
            QMessageBox.warning(self, "ORC", f"Could not open ORC: {error}")
            return
        screen.show_page(page)
        self._content_stack.setCurrentWidget(screen)
        if nav_button is None:
            nav_button = self._orc_graphs_button if page == "graphs" else self._orc_status_button
        self._select_navigation(nav_button)

    @Slot()
    def _show_orc(self) -> None:
        """Open ORC information and configuration controls."""
        self._open_orc_page("configuration", self._orc_status_button)

    @Slot()
    def _show_orc_graphs(self) -> None:
        """Open ORC graphs and acquisition controls."""
        self._open_orc_page("graphs", self._orc_graphs_button)

    @Slot()
    def _show_devices(self) -> None:
        """Navigate to BLE/serial discovery and connection controls."""
        self._content_stack.setCurrentWidget(self.device_discovery_screen)
        self._select_navigation(self._devices_button)

    @Slot()
    def _show_board(self) -> None:
        """Navigate to standard and custom board information."""
        self._content_stack.setCurrentWidget(self.device_control_screen)
        self.device_control_screen.show_board_information()
        self._select_navigation(self._board_button)

    @Slot()
    def _show_parameters(self) -> None:
        """Navigate to ID-based persistent DSP parameter control."""
        self._content_stack.setCurrentWidget(self.device_control_screen)
        self.device_control_screen.show_parameters()
        self._select_navigation(self._parameters_button)

    def _show_object(self, kind: str) -> None:
        """Open one data object page, available both online and offline."""
        screen = self.object_screens[kind]
        screen.refresh()
        self._content_stack.setCurrentWidget(screen)
        self._select_navigation(self._object_buttons[kind])

    def _show_created_object(self, entry) -> None:
        """Open the saved result of a source page's next-step action."""
        self._show_object(entry.kind)
        page = self.object_screens[entry.kind]
        page.search.clear()
        page.refresh(select_id=entry.item_id)

    @Slot()
    def _refresh_objects(self) -> None:
        """Keep source references and object lists synchronized after CRUD."""
        for screen in self.object_screens.values():
            screen.refresh()

    @Slot(str)
    def _connection_started(self, address: str) -> None:
        """Show an in-progress connection in the persistent header."""
        self._connected_address = address
        self._mode_slider.setEnabled(False)
        self._set_connection_header("Connecting…", address, "working")

    @Slot(str)
    def _connection_succeeded(self, address: str) -> None:
        """Show a validated connection while identity details arrive."""
        self._connected_address = address
        self._mode_slider.setEnabled(False)
        if self._connections.mode != "tiresias":
            self._session_connected = False
            self._connected_device_details = f"{dict(DeviceConnections.MODES)[self._connections.mode]} · {address}"
            self._set_connection_header("Connected", self._connected_device_details, "connected")
            self._board_button.setEnabled(False)
            self._parameters_button.setEnabled(False)
            self._open_orc_page("status", self._orc_status_button)
            return
        self._session_connected = True
        self._connected_device_details = address
        self._set_connection_header("Connected", address, "connected")

    @Slot(str, str)
    def _connection_failed(self, address: str, message: str) -> None:
        """Show a connection failure without enabling session pages."""
        if self._session_connected or self._connections.connected:
            self._set_connection_header(
                "Connected",
                self._connected_device_details or address,
                "connected",
            )
            return
        self._connected_address = None
        self._mode_slider.setEnabled(True)
        self._set_connection_header(
            "Connection failed", f"{address} · {message}", "error"
        )

    @Slot(str)
    def _disconnection_started(self, address: str) -> None:
        """Show an explicit disconnection while it is in progress."""
        self._set_connection_header("Disconnecting…", address, "working")

    @Slot(object)
    def _session_available(self, payload: object) -> None:
        """Enable connected-device pages and publish available identity."""
        if isinstance(payload, DeviceSession):
            self._session_connected = True
            info = payload.information
            details = [info.model_number or "Tiresias device"]
            if info.serial_number:
                details.append(f"Serial {info.serial_number}")
            if info.firmware_revision:
                details.append(f"Firmware {info.firmware_revision}")
            if self._connected_address:
                details.append(self._connected_address)
            self._connected_device_details = " · ".join(details)
            self._set_connection_header(
                "Connected", self._connected_device_details, "connected"
            )
        self._board_button.setEnabled(True)
        self._parameters_button.setEnabled(True)
        if (self._content_stack.currentWidget() not in self.object_screens.values()
                and self._content_stack.currentWidget() is not self.orc_screen
                and self._content_stack.currentWidget() is not self.orc_analysis_screen):
            self._show_board()

    @Slot(str)
    def _session_lost(self, _address: str) -> None:
        """Return to Devices and disable session-scoped navigation."""
        self._connected_address = None
        self._connected_device_details = ""
        self._session_connected = False
        self._mode_slider.setEnabled(True)
        self._set_connection_header(
            "Not connected", "No device connected · Use Devices to connect", "idle"
        )
        self._board_button.setEnabled(False)
        self._parameters_button.setEnabled(False)
        if (self._content_stack.currentWidget() not in self.object_screens.values()
                and self._content_stack.currentWidget() is not self.orc_screen
                and self._content_stack.currentWidget() is not self.orc_analysis_screen):
            self._show_devices()

    def _select_navigation(self, selected: QPushButton) -> None:
        """Update the active sidebar style for one implemented page."""
        # Graficos and the Dashboard need the header's height for their plots.
        self._connection_header.setVisible(
            selected not in (self._orc_graphs_button, self._orc_analysis_button)
        )
        for button in (
            self._devices_button,
            self._board_button,
            self._parameters_button,
            self._orc_button,
            self._orc_status_button,
            self._orc_imu_button,
            self._orc_semg_button,
            self._orc_mic_button,
            self._orc_record_button,
            self._orc_graphs_button,
            self._orc_analysis_button,
            *self._object_buttons.values(),
        ):
            button.setProperty("selected", button is selected)
            button.style().unpolish(button)
            button.style().polish(button)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        """Release Bluetooth resources before Qt destroys the window.

        Args:
            event: Qt close event passed to the base window implementation.
        """
        if self.orc_screen is not None:
            if not self.orc_screen.prepare_close():
                event.ignore()
                return
            self.orc_screen.shutdown()
        self._controller.shutdown()
        super().closeEvent(event)
