"""Route the shared Devices workflow to the DSP or ORC coordinator.

This Qt-thread facade owns navigation state only. Native transport handles stay
on their original workers; discovery and connection always use the same worker.
"""

from collections.abc import Callable

from PySide6.QtCore import QObject, Signal, Slot

from tiresias_workstation.application.ble_controller import BleController
from tiresias_workstation.application.orc_controller import OrcController, OrcStatus
from tiresias_workstation.adapters.orc_protocol import ORC_SERVICE_UUID
from tiresias_workstation.domain.devices import DiscoveredDevice


class DeviceConnections(QObject):
    """Expose one discovery/connection workflow for mutually exclusive receivers.

    Signals:
        mode_changed(str): Selected receiver key after an idle mode change.
        device_discovered(object): One domain discovery snapshot.
        scan_started(): Discovery was scheduled.
        scan_finished(object): Final list of discovered devices.
        scan_failed(str): Discovery failed with a displayable reason.
        connection_started(str): Connection to this identifier was scheduled.
        connection_succeeded(str): Protocol initialization completed.
        connection_failed(str, str): Identifier and connection failure reason.
        disconnection_started(str): Explicit disconnect was scheduled.
        disconnected(str): Confirmed session closed or was lost.
    """

    MODES = (("orc_ble", "ORC · Bluetooth (MODO ECO)"),
             ("orc_usb", "ORC · USB gateway (MODO PRECISION)"),
             ("orc_uart", "ORC · UART modo teste (MODO TEST UART)"),
             ("tiresias", "Tiresias · Bluetooth"))
    ORC_SLIDER_MODES = ("orc_ble", "orc_usb", "orc_uart")
    # Receivers that enumerate serial ports instead of BLE advertisements.
    SERIAL_MODES = ("orc_usb", "orc_uart")
    _RECEIVERS = {"orc_ble": "ble", "orc_usb": "usb", "orc_uart": "uart"}
    mode_changed = Signal(str)
    device_discovered = Signal(object)
    scan_started = Signal()
    scan_finished = Signal(object)
    scan_failed = Signal(str)
    connection_started = Signal(str)
    connection_succeeded = Signal(str)
    connection_failed = Signal(str, str)
    disconnection_started = Signal(str)
    disconnected = Signal(str)

    def __init__(self, standard: BleController, orc_factory: Callable[[], OrcController],
                 parent: QObject | None = None) -> None:
        """Bind the existing DSP worker and lazily obtain the shell's ORC worker.

        Args:
            standard: Existing DSP coordinator; its lifetime belongs to the shell.
            orc_factory: GUI-thread factory returning the persistent ORC coordinator.
            parent: Qt lifetime owner.
        """
        super().__init__(parent)
        self.mode = "orc_ble"
        self._standard = standard
        self._factory = orc_factory
        self._orc = None
        self._pending = ""
        self._address = ""
        self._connected = False
        self._results = []
        self._error = ""
        self._orc_operation = ""
        standard.device_discovered.connect(self.device_discovered)
        standard.scan_started.connect(self.scan_started)
        standard.scan_finished.connect(self._standard_scanned)
        standard.scan_failed.connect(self._standard_scan_failed)
        standard.connection_started.connect(self.connection_started)
        standard.connection_succeeded.connect(self._connected_to_device)
        standard.connection_failed.connect(self._standard_connection_failed)
        standard.disconnection_started.connect(self.disconnection_started)
        standard.disconnected.connect(self._disconnected_from_device)

    @property
    def connected(self) -> bool:
        """Return whether the shared workflow owns a confirmed device session."""
        return self._connected

    def _available(self) -> bool:
        """Guard mode changes/scans against both sessions and outstanding saves."""
        return not (self._pending or self._connected or
                    self._orc and (self._orc.status.busy or self._orc.status.connected))

    def _ensure_orc(self) -> bool:
        """Bind the persistent ORC worker lazily and synchronize its receiver."""
        if self._orc is None:
            self._orc = self._factory()
            self._orc.state_changed.connect(self._orc_state)
            self._orc.devices_found.connect(self._orc_found)
            self._orc.error.connect(self._orc_error)
            self._orc.set_receiver(self._RECEIVERS.get(self.mode, "ble"))
        return True

    def set_mode(self, mode: str) -> bool:
        """Select an idle receiver without scanning or connecting to hardware.

        Args:
            mode: Receiver key listed in ``MODES``.

        Returns:
            Whether the selection was accepted.
        """
        if mode == self.mode:
            return True
        if mode not in dict(self.MODES) or not self._available():
            return False
        if mode != "tiresias":
            try:
                self._ensure_orc()
                if not self._orc.set_receiver(self._RECEIVERS[mode]):
                    return False
            except (ImportError, RuntimeError) as error:
                self.scan_failed.emit(f"Could not open ORC: {error}")
                return False
        self.mode = mode
        self._results = []
        self.mode_changed.emit(mode)
        return True

    def supports(self, device: DiscoveredDevice) -> bool:
        """Return whether the selected protocol accepts this discovery snapshot.

        Args:
            device: Advertisement or enumerated USB port from the active worker.
        """
        if self.mode == "tiresias":
            return device.is_tiresias
        if self.mode in self.SERIAL_MODES:
            # Eligibility to attempt a handshake is not confirmed compatibility.
            return device in self._results
        return ORC_SERVICE_UUID in device.service_uuids or device.name == "Tiresias_DK"

    def scan(self) -> bool:
        """Schedule discovery on the selected owner, retaining its native handles."""
        if not self._available():
            return False
        if self.mode != "tiresias":
            try:
                self._ensure_orc()
            except (ImportError, RuntimeError) as error:
                self.scan_failed.emit(f"Could not open ORC: {error}")
                return False
        self._pending, self._error, self._results = "scan", "", []
        accepted = self._standard.scan() if self.mode == "tiresias" else self._orc.scan()
        if not accepted:
            self._pending = ""
        elif self.mode != "tiresias":
            self.scan_started.emit()
        return accepted

    def connect(self, address: str) -> bool:
        """Connect to a displayed result without transferring native handles.

        Args:
            address: Platform BLE identifier or serial path from the last scan.

        Returns:
            Whether the request was scheduled; final outcome arrives via signals.
        """
        if not self._available():
            return False
        if not any(d.address == address and self.supports(d) for d in self._results):
            return False
        if self.mode != "tiresias":
            try:
                self._ensure_orc()
            except (ImportError, RuntimeError) as error:
                self.connection_failed.emit(address, f"Could not open ORC: {error}")
                return False
        self._pending, self._address, self._error = "connect", address, ""
        accepted = (self._standard.connect(address) if self.mode == "tiresias"
                    else self._orc.connect(address))
        if not accepted:
            self._pending, self._address = "", ""
        elif self.mode != "tiresias":
            self.connection_started.emit(address)
        return accepted

    def auto_connect_uart(self) -> bool:
        """Scan all COM ports and connect to the first Audio DK answering HELLO v2."""
        if self.mode != "orc_uart" or not self._available():
            return False
        try:
            self._ensure_orc()
        except (ImportError, RuntimeError) as error:
            self.connection_failed.emit("auto", f"Could not open ORC: {error}")
            return False
        self._pending, self._address, self._error, self._results = "auto_connect_uart", "Auto UART", "", []
        accepted = self._orc.auto_connect_uart()
        if not accepted:
            self._pending, self._address = "", ""
        else:
            self.connection_started.emit("Auto UART (VCOM0 J-Link)")
        return accepted

    def disconnect(self) -> bool:
        """Request the selected coordinator's ordered session cleanup."""
        if self._pending or not self._connected:
            return False
        self._pending, self._error = "disconnect", ""
        accepted = self._standard.disconnect() if self.mode == "tiresias" else self._orc.disconnect()
        if not accepted:
            self._pending = ""
        elif self.mode != "tiresias":
            self.disconnection_started.emit(self._address)
        return accepted

    @Slot(object)
    def _standard_scanned(self, devices: list) -> None:
        """Release the standard scan and retain supported choices on Qt's thread."""
        self._results, self._pending = devices, ""
        self.scan_finished.emit(devices)

    @Slot(str)
    def _standard_scan_failed(self, message: str) -> None:
        """Release discovery after a standard-backend error."""
        self._pending = ""
        self.scan_failed.emit(message)

    @Slot(str)
    def _connected_to_device(self, address: str) -> None:
        """Confirm a protocol session before enabling navigation controls."""
        self._pending, self._address, self._connected = "", address, True
        self.connection_succeeded.emit(address)

    @Slot(str, str)
    def _standard_connection_failed(self, address: str, message: str) -> None:
        """Release a failed connect/disconnect while preserving a live session."""
        self._pending = ""
        if not self._connected:
            self._address = ""
        self.connection_failed.emit(address, message)

    @Slot(str)
    def _disconnected_from_device(self, address: str) -> None:
        """Release connection ownership before publishing a disconnect."""
        self._pending, self._address, self._connected = "", "", False
        self.disconnected.emit(address)

    @Slot(object)
    def _orc_found(self, devices: list) -> None:
        """Retain worker results; publish completion only after it becomes idle."""
        if self._pending in ("scan", "auto_connect_uart"):
            self._results = devices
            for device in devices:
                self.device_discovered.emit(device)

    @Slot(str)
    def _orc_error(self, message: str) -> None:
        """Retain a lifecycle error until the worker publishes its final state."""
        if self._pending:
            self._error = message

    @Slot(object)
    def _orc_state(self, status: OrcStatus) -> None:
        """Translate queued ORC snapshots without emitting packet-rate signals."""
        previous_operation = self._orc_operation
        self._orc_operation = status.operation
        if self.mode == "tiresias" or status.busy:
            return
        operation = self._pending
        if operation in ("scan", "connect", "auto_connect_uart", "disconnect") and previous_operation != operation:
            return
        if operation == "scan":
            self._pending = ""
            if self._error:
                self.scan_failed.emit(self._error)
            else:
                self.scan_finished.emit(self._results)
        elif operation in ("connect", "auto_connect_uart"):
            if status.connected:
                self._connected_to_device(status.address or self._address)
            else:
                self._standard_connection_failed(self._address, self._error or "ORC connection failed.")
        elif self._connected and not status.connected:
            self._disconnected_from_device(self._address)
        elif operation == "disconnect":
            self._standard_connection_failed(self._address, self._error or "Could not disconnect ORC.")
