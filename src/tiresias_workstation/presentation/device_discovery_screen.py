"""Present Bluetooth and serial discovery and connection controls for ORC.

The widget is intentionally a presentation layer: it renders
:class:`DiscoveredDevice` snapshots and forwards user intent to
:class:`DeviceConnections` (or the standalone DSP controller), but never calls
Bleak or constructs backend objects.
"""

from PySide6.QtCore import QSignalBlocker, Qt, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tiresias_workstation.application.ble_controller import BleController
from tiresias_workstation.application.device_connections import DeviceConnections
from tiresias_workstation.domain.devices import DiscoveredDevice


class DeviceDiscoveryScreen(QWidget):
    """Present nearby BLE advertisements or serial ports and connection controls.

    Attributes:
        _controller: Application coordinator that executes Bluetooth/serial work.
        _devices: Latest advertisement snapshot indexed by device address.
        _connected_address: Confirmed connection address, or ``None``.
        _busy: Whether a scan or connection-state transition is active.
    """

    def __init__(self, controller: BleController | DeviceConnections) -> None:
        """Initialize the screen and subscribe to controller signals.

        Args:
            controller: Long-lived connection coordinator owned by the main
                window. The screen does not shut it down.
        """
        super().__init__()
        self._controller = controller
        self._devices: dict[str, DiscoveredDevice] = {}
        self._connected_address: str | None = None
        self._busy = False

        self._build_ui()
        self._connect_signals()
        self._update_controls()

    def _build_ui(self) -> None:
        """Construct and style the screen's static widget hierarchy."""
        self.setObjectName("deviceDiscoveryScreen")

        page_layout = QVBoxLayout(self)
        page_layout.setContentsMargins(36, 32, 36, 30)
        page_layout.setSpacing(16)

        heading_copy = QVBoxLayout()
        heading_copy.setSpacing(3)

        title = QLabel("Devices")
        title.setObjectName("pageTitle")
        heading_copy.addWidget(title)

        subtitle = QLabel(
            "Conecte o ORC pelo modo selecionado no slider superior: MODO ECO (Bluetooth), "
            "MODO PRECISION (Gateway USB) ou MODO TEST UART (VCOM0 J-Link)."
        )
        subtitle.setObjectName("pageSubtitle")
        subtitle.setWordWrap(True)
        heading_copy.addWidget(subtitle)
        page_layout.addLayout(heading_copy)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(10)

        self.receiver = QComboBox()
        self.receiver.setAccessibleName("Tipo de aparelho e conexão")
        for key, label in DeviceConnections.MODES:
            self.receiver.addItem(label, key)
        if isinstance(self._controller, DeviceConnections):
            self.receiver.setCurrentIndex(max(0, self.receiver.findData(self._controller.mode)))
        self.receiver.hide()
        toolbar.addWidget(self.receiver)
        self.receiver.currentIndexChanged.connect(self._receiver_changed)

        self._scan_button = QPushButton("Scan for devices")
        self._scan_button.setObjectName("scanButton")
        self._scan_button.setCursor(Qt.CursorShape.PointingHandCursor)
        toolbar.addWidget(self._scan_button)

        self._auto_uart_button = QPushButton("Auto-conectar DK (UART)")
        self._auto_uart_button.setObjectName("autoUartButton")
        self._auto_uart_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._auto_uart_button.setToolTip(
            "Testa automaticamente as portas COM (priorizando J-Link VCOM) e conecta na primeira que responder HELLO v2."
        )
        self._auto_uart_button.hide()
        toolbar.addWidget(self._auto_uart_button)

        self._auto_uart_check = QCheckBox("Auto-conectar ao entrar em MODO TEST UART")
        self._auto_uart_check.setChecked(True)
        self._auto_uart_check.setToolTip(
            "Quando marcado, ao mover o slider para MODO TEST UART a workstation identifica a porta VCOM0 e conecta sozinha."
        )
        self._auto_uart_check.hide()
        toolbar.addWidget(self._auto_uart_check)

        self._scan_progress = QProgressBar()
        self._scan_progress.setObjectName("scanProgress")
        self._scan_progress.setRange(0, 0)
        self._scan_progress.setFixedWidth(96)
        self._scan_progress.setTextVisible(False)
        self._scan_progress.hide()
        toolbar.addWidget(self._scan_progress)

        self._result_summary = QLabel("Ready to scan")
        self._result_summary.setObjectName("resultSummary")
        toolbar.addWidget(self._result_summary)
        toolbar.addStretch()
        page_layout.addLayout(toolbar)

        device_card = QFrame()
        device_card.setObjectName("deviceCard")
        card_layout = QVBoxLayout(device_card)
        card_layout.setContentsMargins(1, 1, 1, 1)
        card_layout.setSpacing(0)

        self._device_table = QTableWidget(0, 5)
        self._device_table.setObjectName("deviceTable")
        self._device_table.setHorizontalHeaderLabels(
            ["Device", "Identifier", "Signal", "Compatibility", "Advertised services"]
        )
        self._device_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self._device_table.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        self._device_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._device_table.setAlternatingRowColors(True)
        self._device_table.setShowGrid(False)
        self._device_table.verticalHeader().hide()
        self._device_table.verticalHeader().setDefaultSectionSize(48)
        header = self._device_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        card_layout.addWidget(self._device_table)
        page_layout.addWidget(device_card, 1)

        action_card = QFrame()
        action_card.setObjectName("actionCard")
        action_layout = QHBoxLayout(action_card)
        action_layout.setContentsMargins(16, 12, 12, 12)
        action_layout.setSpacing(10)

        selection_copy = QVBoxLayout()
        selection_copy.setSpacing(2)
        selection_label = QLabel("Selected device")
        selection_label.setObjectName("selectionLabel")
        selection_copy.addWidget(selection_label)

        self._selection_detail = QLabel("Select a row to connect")
        self._selection_detail.setObjectName("selectionDetail")
        self._selection_detail.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._selection_detail.setWordWrap(True)
        selection_copy.addWidget(self._selection_detail)
        action_layout.addLayout(selection_copy, 1)

        self._disconnect_button = QPushButton("Disconnect")
        self._disconnect_button.setObjectName("disconnectButton")
        self._disconnect_button.setCursor(Qt.CursorShape.PointingHandCursor)
        action_layout.addWidget(self._disconnect_button)

        self._connect_button = QPushButton("Connect")
        self._connect_button.setObjectName("connectButton")
        self._connect_button.setCursor(Qt.CursorShape.PointingHandCursor)
        action_layout.addWidget(self._connect_button)
        page_layout.addWidget(action_card)

        self._message = QLabel(
            "Scanning uses the operating system's Bluetooth adapter and may request "
            "Bluetooth permission."
        )
        self._message.setObjectName("messageLabel")
        self._message.setWordWrap(True)
        self._message.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum
        )
        page_layout.addWidget(self._message)

    def _connect_signals(self) -> None:
        """Connect user actions and controller events to presentation slots."""
        self._scan_button.clicked.connect(self._start_scan)
        self._auto_uart_button.clicked.connect(self._start_auto_uart)
        self._connect_button.clicked.connect(self._connect_selected)
        self._disconnect_button.clicked.connect(self._disconnect)
        self._device_table.itemSelectionChanged.connect(self._selection_changed)
        self._device_table.itemDoubleClicked.connect(self._connect_selected)

        if isinstance(self._controller, DeviceConnections):
            self._controller.mode_changed.connect(self._mode_changed)
        self._controller.scan_started.connect(self._scan_started)
        self._controller.device_discovered.connect(self._device_discovered)
        self._controller.scan_finished.connect(self._scan_finished)
        self._controller.scan_failed.connect(self._scan_failed)
        self._controller.connection_started.connect(self._connection_started)
        self._controller.connection_succeeded.connect(self._connection_succeeded)
        self._controller.connection_failed.connect(self._connection_failed)
        self._controller.disconnection_started.connect(self._disconnection_started)
        self._controller.disconnected.connect(self._disconnected)

    @Slot(int)
    def _receiver_changed(self, _index: int) -> None:
        """Request a receiver change only while the shared workflow is idle."""
        if isinstance(self._controller, DeviceConnections):
            if not self._controller.set_mode(self.receiver.currentData()):
                with QSignalBlocker(self.receiver):
                    self.receiver.setCurrentIndex(self.receiver.findData(self._controller.mode))
                self._show_message("Não foi possível trocar o receptor. Aguarde a operação e desconecte o aparelho.", True)

    @Slot(str)
    def _mode_changed(self, mode: str) -> None:
        """Clear stale choices and explain the selected connection path."""
        with QSignalBlocker(self.receiver):
            index = self.receiver.findData(mode)
            if index >= 0:
                self.receiver.setCurrentIndex(index)
        self._devices.clear()
        self._device_table.setRowCount(0)
        self._selection_detail.setText("Selecione um aparelho para conectar")
        self._result_summary.setText("Pronto para buscar")
        self._device_table.setHorizontalHeaderItem(
            2, QTableWidgetItem("Interface" if mode in DeviceConnections.SERIAL_MODES else "Signal"))
        self._show_message(
            "Liste as portas e selecione uma para conectar. A conexão verifica o protocolo do gateway."
            if mode == "orc_usb" else
            "Clique em 'Auto-conectar DK (UART)' ou liste as portas e escolha a VCOM0 do J-Link."
            if mode == "orc_uart" else "Busque e selecione um aparelho compatível com o receptor escolhido.")
        self._update_controls()
        if mode == "orc_uart" and self._auto_uart_check.isChecked() and not self._busy and self._connected_address is None:
            self._start_auto_uart()

    def _supports(self, device: DiscoveredDevice) -> bool:
        """Use protocol compatibility supplied by the application coordinator."""
        if isinstance(self._controller, DeviceConnections):
            return self._controller.supports(device)
        return device.is_tiresias

    def _serial_mode(self) -> bool:
        """Return whether the selected receiver lists COM ports (USB gateway or UART test mode)."""
        return self.receiver.currentData() in DeviceConnections.SERIAL_MODES

    def _compatibility_label(self, device: DiscoveredDevice) -> str:
        """Distinguish serial candidates from an explicitly validated gateway/DK."""
        if self._serial_mode():
            confirmed = "Gateway confirmado" if self.receiver.currentData() == "orc_usb" else "DK UART confirmado"
            return confirmed if self._connected_address == device.address else "A confirmar"
        return "Supported" if self._supports(device) else "Unsupported receiver"

    @Slot()
    def _start_auto_uart(self) -> None:
        """Automatically detect the Audio DK VCOM0 port and connect."""
        if not isinstance(self._controller, DeviceConnections):
            return
        self._devices.clear()
        self._device_table.setRowCount(0)
        self._result_summary.setText("Identificando porta do DK…")
        if not self._controller.auto_connect_uart():
            self._show_message("Aguarde a operação atual terminar antes de auto-conectar.", True)

    @Slot()
    def _start_scan(self) -> None:
        """Forward a scan request and report immediate scheduling rejection."""
        if not self._controller.scan():
            self._show_message(
                "Another Bluetooth operation is still in progress.", True
            )

    @Slot()
    def _connect_selected(self) -> None:
        """Request a connection to the currently selected table row."""
        address = self._selected_address()
        if address is None:
            return
        device = self._devices.get(address)
        if device is None or not self._supports(device):
            self._show_message(
                "O aparelho selecionado não é compatível com este tipo de conexão.",
                True,
            )
            return
        if not self._controller.connect(address):
            self._show_message(
                "Another Bluetooth operation is still in progress.", True
            )

    @Slot()
    def _disconnect(self) -> None:
        """Request closure of the active connection."""
        if not self._controller.disconnect():
            self._show_message("There is no active connection to close.", True)

    @Slot()
    def _scan_started(self) -> None:
        """Reset stale results and render the active scanning state."""
        self._busy = True
        self._devices.clear()
        self._device_table.setRowCount(0)
        self._scan_progress.show()
        usb = self._serial_mode()
        self._scan_button.setText("Listando…" if usb else "Scanning…")
        self._result_summary.setText("Procurando portas USB…" if usb else "Listening for advertisements…")
        self._show_message("Use o conector nRF USB do gateway." if self.receiver.currentData() == "orc_usb" else
                           "Use o USB de debug (J-Link) do Audio DK." if usb else
                           "Keep the target device powered on and advertising.")
        self._update_controls()

    @Slot(object)
    def _device_discovered(self, device: object) -> None:
        """Insert or update one live advertisement row.

        Args:
            device: Signal payload expected to be a :class:`DiscoveredDevice`.
                Unexpected payload types are ignored defensively.
        """
        if not isinstance(device, DiscoveredDevice):
            return
        self._devices[device.address] = device
        row = self._row_for_address(device.address)
        if row is None:
            row = self._device_table.rowCount()
            self._device_table.insertRow(row)
        self._populate_row(row, device)

        count = len(self._devices)
        self._result_summary.setText(
            f"{count} device{'s' if count != 1 else ''} found…"
        )

    @Slot(object)
    def _scan_finished(self, devices: object) -> None:
        """Render final discovery count and restore available controls.

        Args:
            devices: Final device list supplied by the controller.
        """
        self._busy = False
        self._scan_progress.hide()
        self._scan_button.setText("Scan again")

        count = len(devices) if isinstance(devices, list) else len(self._devices)
        self._result_summary.setText(
            f"{count} device{'s' if count != 1 else ''} found"
        )
        if count == 0:
            self._show_message("Nenhuma porta serial encontrada. Verifique a conexão USB e clique em Listar portas USB novamente."
                               if self._serial_mode() else
                               "No advertising BLE devices were found. Move closer and scan again.")
        else:
            self._show_message("Select a device to attempt a connection.")
        self._update_controls()

    @Slot(str)
    def _scan_failed(self, message: str) -> None:
        """Render a scan error while leaving discovery retryable.

        Args:
            message: User-displayable error from the platform backend.
        """
        self._busy = False
        self._scan_progress.hide()
        self._scan_button.setText("Try scan again")
        self._result_summary.setText("Scan failed")
        self._show_message(f"Could not scan: {message}", True)
        self._update_controls()

    @Slot(str)
    def _connection_started(self, address: str) -> None:
        """Render an in-progress connection attempt.

        Args:
            address: Platform identifier of the target device.
        """
        self._busy = True
        device = self._devices.get(address)
        name = self._display_name(device) if device is not None else address
        self._show_message(f"Attempting to connect to {name}…")
        self._update_controls()

    @Slot(str)
    def _connection_succeeded(self, address: str) -> None:
        """Render a confirmed connection and expose disconnection controls.

        Args:
            address: Platform identifier of the connected device.
        """
        self._busy = False
        self._connected_address = address
        device = self._devices.get(address)
        name = self._display_name(device) if device is not None else address
        self._show_message(f"Connected to {name}.")
        row = self._row_for_address(address)
        if row is not None and device is not None:
            self._populate_row(row, device)
            self._device_table.selectRow(row)
        self._selection_changed()
        self._update_controls()

    @Slot(str, str)
    def _connection_failed(self, address: str, message: str) -> None:
        """Render a failed connect or disconnect operation.

        Args:
            address: Device involved in the failed operation.
            message: User-displayable error from the transport.
        """
        self._busy = False
        self._show_message(f"Connection operation failed: {message}", True)
        self._update_controls()

    @Slot(str)
    def _disconnection_started(self, address: str) -> None:
        """Render an in-progress explicit disconnection.

        Args:
            address: Platform identifier of the connected device.
        """
        self._busy = True
        self._show_message(f"Closing the connection to {address}…")
        self._update_controls()

    @Slot(str)
    def _disconnected(self, address: str) -> None:
        """Render an expected disconnect or unexpected link loss.

        Args:
            address: Platform identifier whose connection closed.
        """
        was_expected = self._busy
        self._busy = False
        self._connected_address = None
        device = self._devices.get(address)
        row = self._row_for_address(address)
        if row is not None and device is not None:
            self._populate_row(row, device)
        self._selection_changed()
        self._show_message(
            (
                "Disconnected."
                if was_expected
                else f"The connection to {address} was lost."
            ),
            not was_expected,
        )
        self._update_controls()

    @Slot()
    def _selection_changed(self) -> None:
        """Update the selected-device summary and connection availability."""
        address = self._selected_address()
        device = self._devices.get(address) if address is not None else None
        if device is None:
            self._selection_detail.setText("Select a row to connect")
        else:
            self._selection_detail.setText(
                f"{self._display_name(device)}  ·  {device.address}  ·  "
                f"{self._compatibility_label(device)}"
            )
        self._update_controls()

    def _populate_row(self, row: int, device: DiscoveredDevice) -> None:
        """Write one normalized device snapshot into a table row.

        Args:
            row: Zero-based destination row.
            device: Latest advertisement snapshot to display.
        """
        name_item = QTableWidgetItem(self._display_name(device))
        name_item.setData(Qt.ItemDataRole.UserRole, device.address)
        if device.name is None:
            name_item.setForeground(QColor("#8e8e93"))

        address_item = QTableWidgetItem(device.address)
        signal_item = QTableWidgetItem("USB CDC" if self.receiver.currentData() == "orc_usb" else
                                       "UART (VCOM)" if self._serial_mode() else self._format_signal(device.rssi))
        identity_item = QTableWidgetItem(self._compatibility_label(device))
        if (self._connected_address == device.address if self._serial_mode()
                else self._supports(device)):
            identity_item.setForeground(QColor("#16803a"))

        services = [] if self._serial_mode() else [self._short_uuid(uuid) for uuid in device.service_uuids]
        if services:
            visible_services = ", ".join(services[:2])
            if len(services) > 2:
                visible_services += f"  +{len(services) - 2}"
        else:
            visible_services = "—"
        services_item = QTableWidgetItem(visible_services)
        services_item.setToolTip("A listagem USB não anuncia serviços BLE; a identidade é confirmada ao conectar."
                                if self._serial_mode() else "\n".join(device.service_uuids))

        for column, item in enumerate(
            (name_item, address_item, signal_item, identity_item, services_item)
        ):
            self._device_table.setItem(row, column, item)

    def _row_for_address(self, address: str) -> int | None:
        """Find the row holding an address.

        Args:
            address: Platform device identifier to locate.

        Returns:
            Zero-based row index, or ``None`` when absent.
        """
        for row in range(self._device_table.rowCount()):
            item = self._device_table.item(row, 0)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == address:
                return row
        return None

    def _selected_address(self) -> str | None:
        """Return the selected device address, if a valid row is selected."""
        row = self._device_table.currentRow()
        if row < 0:
            return None
        item = self._device_table.item(row, 0)
        if item is None:
            return None
        address = item.data(Qt.ItemDataRole.UserRole)
        return address if isinstance(address, str) else None

    def _update_controls(self) -> None:
        """Derive button and table availability from current screen state."""
        has_selection = self._selected_address() is not None
        selected = self._devices.get(self._selected_address() or "")
        supported_selection = selected is not None and self._supports(selected)
        is_connected = self._connected_address is not None
        is_uart = self.receiver.currentData() == "orc_uart"
        self.receiver.setEnabled(not self._busy and not is_connected)
        if not self._busy:
            self._scan_button.setText("Listar portas USB" if self._serial_mode() else "Scan for devices")
        self._scan_button.setEnabled(not self._busy and not is_connected)
        self._auto_uart_button.setVisible(is_uart and not is_connected)
        self._auto_uart_button.setEnabled(is_uart and not self._busy and not is_connected)
        self._auto_uart_check.setVisible(is_uart)
        self._auto_uart_check.setEnabled(not self._busy)
        self._device_table.setEnabled(not self._busy and not is_connected)
        self._connect_button.setVisible(not is_connected)
        self._connect_button.setEnabled(
            has_selection and supported_selection and not self._busy
        )
        self._disconnect_button.setVisible(is_connected)
        self._disconnect_button.setEnabled(is_connected and not self._busy)

    def _show_message(self, text: str, is_error: bool = False) -> None:
        """Show contextual guidance or an error below the controls.

        Args:
            text: Message to display.
            is_error: Whether to apply the error presentation style.
        """
        self._message.setText(text)
        self._message.setProperty("error", is_error)
        self._message.style().unpolish(self._message)
        self._message.style().polish(self._message)

    @staticmethod
    def _display_name(device: DiscoveredDevice) -> str:
        """Return an advertisement name with a stable unnamed fallback."""
        return device.name or "Unnamed device"

    @staticmethod
    def _format_signal(rssi: int) -> str:
        """Format RSSI in dBm with a coarse human-readable quality label."""
        if rssi >= -60:
            quality = "Strong"
        elif rssi >= -75:
            quality = "Good"
        elif rssi >= -90:
            quality = "Weak"
        else:
            quality = "Very weak"
        return f"{rssi} dBm  ·  {quality}"

    @staticmethod
    def _short_uuid(uuid: str) -> str:
        """Collapse a Bluetooth SIG base UUID to its assigned 16-bit value."""
        suffix = "-0000-1000-8000-00805f9b34fb"
        if uuid.startswith("0000") and uuid.endswith(suffix):
            return uuid[4:8].upper()
        return uuid
