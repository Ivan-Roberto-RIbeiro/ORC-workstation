"""Coordinate the ORC protocol on a dedicated asyncio BLE thread.

The existing DeviceTransport is reused unchanged. Qt receives state signals,
while high-rate packets go into a bounded capture store instead of Qt's event
queue. Construction does not scan or connect to any Bluetooth device.
"""

import asyncio
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path
from threading import Event, RLock, Thread
import time

from PySide6.QtCore import QObject, Signal

from tiresias_workstation.adapters.bleak_adapter import BleakDeviceTransport
from tiresias_workstation.adapters.orc_protocol import (
    ORC_CONTROL_UUID, ORC_DIAG_KEY, ORC_FEATURES_UUID, ORC_SERVICE_UUID, ORC_TELEMETRY_UUID,
    ORC_SETTINGS_UUID, decode_orc_diag, decode_orc_features, decode_orc_packet,
    decode_orc_settings, encode_orc_settings,
)
from tiresias_workstation.application.orc_capture import OrcCapture
from tiresias_workstation.domain.devices import DeviceTransport
from tiresias_workstation.domain.orc import OrcDiag, OrcFeatures, OrcSettings


@dataclass(frozen=True, slots=True)
class OrcStatus:
    """Describe UI-safe connection state independent of backend handles.

    Attributes:
        address: Platform BLE identifier, not necessarily a MAC address.
        connected: Whether connection and notification subscription succeeded.
        streaming: Whether firmware accepted START with an ATT response.
        busy: Whether a scan/connect/control/save operation is in progress.
        operation: Current operation name, empty while idle.
        usb: Whether the selected receiver is the USB Precision gateway.
        features: Last confirmed button state; None means unknown, never disabled.
        features_updated: Monotonic time of that confirmation in seconds.
        features_error: Why optional state could not be read, without invalidating samples.
        settings: Confirmed filter/gate configuration; None until read from the DK.
        settings_error: Why settings cannot currently be confirmed.
        uart: Whether the selected receiver is the Audio DK UART test mode (ECO).
    """

    address: str | None
    connected: bool
    streaming: bool
    busy: bool
    operation: str
    usb: bool = False
    features: OrcFeatures | None = None
    features_updated: float = 0.0
    features_error: str = ""
    settings: OrcSettings | None = None
    settings_error: str = ""
    uart: bool = False


class OrcController(QObject):
    """Own ORC transport lifecycle, packet ingestion and one recording.

    Signals:
        state_changed(object): Emits an OrcStatus after lifecycle transitions;
            it can originate on the BLE thread and must use queued Qt delivery.
        devices_found(object): Emits a list of ORC DiscoveredDevice snapshots.
        error(str): Emits actionable backend/decoder/recording failure text.
        saved(str): Emits the full path after a WAV is successfully written.

    Attributes:
        capture: Thread-safe application store, polled by the UI at 20 Hz.
    """

    state_changed = Signal(object)
    devices_found = Signal(object)
    error = Signal(str)
    saved = Signal(str)

    def __init__(self, *, transport_factory: Callable[[], DeviceTransport] = BleakDeviceTransport,
                 scan_timeout: float = 5.0, connection_timeout: float = 15.0) -> None:
        """Start the worker without accessing the Bluetooth adapter.

        Args:
            transport_factory: Factory called on the worker; injectable for tests.
            scan_timeout: Scan duration in seconds.
            connection_timeout: Connection deadline in seconds.

        Raises:
            RuntimeError: If the worker cannot initialize.
        """
        super().__init__()
        self.capture = OrcCapture()
        self._factory = transport_factory
        self._usb = False
        self._uart = False
        self._diag: OrcDiag | None = None
        self._diag_updated = 0.0
        self._diag_error = ""
        self._scan_timeout = scan_timeout
        self._connection_timeout = connection_timeout
        self._lock = RLock()
        self._ready = Event()
        self._closed = False
        self._connected = self._streaming = self._busy = self._receiving = False
        self._address: str | None = None
        self._operation = ""
        self._epoch = 0
        self._features = None
        self._features_updated = 0.0
        self._features_error = ""
        self._features_task = None
        self._device_settings = None
        self._last_band = None
        self._settings_error = ""
        self._io_lock = asyncio.Lock()
        self._last_error = -100.0
        self._future: Future | None = None
        self._startup_error: Exception | None = None
        self._thread = Thread(target=self._run, name="tiresias-orc-ble", daemon=True)
        self._thread.start()
        if not self._ready.wait(2) or self._startup_error:
            self._closed = True
            raise RuntimeError("Could not start the ORC Bluetooth worker.") from self._startup_error

    @property
    def status(self) -> OrcStatus:
        """Return a consistent snapshot of worker connection state."""
        with self._lock:
            return OrcStatus(self._address, self._connected, self._streaming, self._busy, self._operation, self._usb,
                             self._features, self._features_updated, self._features_error,
                             self._device_settings, self._settings_error, self._uart)

    def set_usb(self, enabled: bool) -> bool:
        """Choose USB Precision or direct BLE ECO only while disconnected/idle."""
        return self.set_receiver("usb" if enabled else "ble")

    def set_receiver(self, receiver: str) -> bool:
        """Choose ``ble`` (ECO), ``usb`` gateway (Precision) or ``uart`` test mode (ECO).

        Only accepted while disconnected and idle; never opens a port or scans.
        """
        if receiver not in ("ble", "usb", "uart"):
            raise ValueError("Unknown ORC receiver.")
        with self._lock:
            if self._closed or self._busy or self._connected:
                return False
            self._usb = receiver == "usb"
            self._uart = receiver == "uart"
        self._publish()
        return True

    def diag(self) -> tuple[OrcDiag | None, float, str]:
        """Return the latest UART DIAG, its monotonic receive time and any decode error.

        Polled by the UI timer; DIAG frames never enqueue Qt signals.
        """
        with self._lock:
            return self._diag, self._diag_updated, self._diag_error

    def scan(self) -> bool:
        """Request a user-initiated scan; return False while connected/busy."""
        return self._submit("scan")

    def connect(self, address: str) -> bool:
        """Connect to an identifier from the last scan; return scheduling status."""
        return self._submit("connect", address)

    def start(self) -> bool:
        """Request START with response; firmware validates MTU and subscription."""
        return self._submit("start")

    def stop(self) -> bool:
        """Request STOP without discarding graph or recording data."""
        return self._submit("stop")

    def disconnect(self) -> bool:
        """Request ordered STOP, unsubscribe and disconnection."""
        return self._submit("disconnect")

    def read_settings(self) -> bool:
        """Request an explicit settings read on the transport owner loop."""
        return self._submit("read_settings")

    def apply_settings(self, low_hz: int, high_hz: int, gate_percent: int) -> bool:
        """Apply a validated request while stopped, then require matching readback.

        Args:
            low_hz: Supported lower cutoff; zero disables the high-pass portion.
            high_hz: Supported upper cutoff in Hz for the current transport profile.
            gate_percent: Integer percentage of the calibrated peak, 1 through 100.
        """
        settings = OrcSettings(1 if self._usb else 0, low_hz, high_hz, gate_percent)
        settings.validate()
        return self._submit("apply_settings", settings)

    def save_recording(self, path: Path) -> bool:
        """Save a stopped take off the GUI thread; emit saved/error on completion."""
        return self._submit("save", path)

    def _publish(self) -> None:
        """Emit state from either thread, suppressing callbacks after shutdown."""
        if not self._closed:
            self.state_changed.emit(self.status)

    def _submit(self, operation: str, value=None) -> bool:
        """Serialize user operations before submitting them to the BLE loop."""
        with self._lock:
            if self._closed or self._busy:
                return False
            if operation in ("scan", "connect") and self._connected:
                return False
            if operation in ("start", "stop", "disconnect", "apply_settings", "read_settings") and not self._connected:
                return False
            if operation == "apply_settings" and (self._streaming or self._device_settings is None):
                return False
            if operation == "start" and self._streaming:
                return False
            self._busy = True
            self._operation = operation
            self._publish()
            self._future = asyncio.run_coroutine_threadsafe(self._perform(operation, value), self._loop)
            return True

    async def _perform(self, operation: str, value) -> None:
        """Serialize user ATT/USB commands against low-frequency status reads."""
        async with self._io_lock:
            await self._perform_locked(operation, value)

    async def _perform_locked(self, operation: str, value) -> None:
        """Execute one operation on the owner loop and always release its slot."""
        try:
            if operation in ("scan", "connect"):
                from tiresias_workstation.adapters.orc_uart import OrcUartTransport
                from tiresias_workstation.adapters.orc_usb import OrcUsbTransport
                wanted = OrcUsbTransport if self._usb else OrcUartTransport if self._uart else None
                current = (isinstance(self._transport, wanted) if wanted else
                           not isinstance(self._transport, (OrcUsbTransport, OrcUartTransport)))
                if not current:
                    await self._transport.disconnect()
                    self._transport = wanted() if wanted else self._factory()
            if operation == "scan":
                devices = await self._transport.scan(lambda device: None, timeout=self._scan_timeout)
                self.devices_found.emit([d for d in devices if self._usb or self._uart
                                         or ORC_SERVICE_UUID in d.service_uuids
                                         or d.name == "Tiresias_DK"])
            elif operation == "connect":
                await self._connect(value)
            elif operation == "start":
                with self._lock:
                    self._receiving = True
                try:
                    await self._transport.write_characteristic(ORC_CONTROL_UUID, b"\x01", response=True)
                except BaseException:
                    with self._lock:
                        self._receiving = False
                    raise
                with self._lock:
                    if not self._connected:
                        raise ConnectionError("ORC disconnected during START.")
                    self._streaming = True
            elif operation == "stop":
                await self._transport.write_characteristic(ORC_CONTROL_UUID, b"\x02", response=True)
                with self._lock:
                    self._receiving = self._streaming = False
                self.capture.stop_recording()
            elif operation == "disconnect":
                await self._disconnect()
            elif operation == "read_settings":
                await self._load_settings()
            elif operation == "apply_settings":
                try:
                    await self._transport.write_characteristic(
                        ORC_SETTINGS_UUID, encode_orc_settings(value), response=True)
                    actual = await self._load_settings()
                    if actual is None or (actual.profile, actual.low_hz, actual.high_hz, actual.gate_percent) != (
                            value.profile, value.low_hz, value.high_hz, value.gate_percent):
                        raise ValueError("O DK não confirmou os valores solicitados. Use Ler do DK.")
                except Exception as error:
                    with self._lock:
                        self._device_settings = None
                        self._settings_error = str(error)
                    raise
                with self._lock:
                    self._features = None
                    self._features_updated = 0
            elif operation == "save":
                await asyncio.to_thread(self.capture.save_recording, Path(value))
                if not self._closed:
                    self.saved.emit(str(value))
        except Exception as error:
            if not self._closed:
                self.error.emit(str(error))
        finally:
            with self._lock:
                self._busy = False
                self._operation = ""
            self._publish()

    async def _connect(self, address: str) -> None:
        """Bind callbacks to a connection generation and roll back partial setup."""
        with self._lock:
            self._epoch += 1
            epoch = self._epoch
            self._address = address
        self.capture.reset_stream(version=5 if self._usb else 4)
        try:
            await self._transport.connect(address, lambda lost: self._lost(epoch),
                                          timeout=90.0 if self._usb else self._connection_timeout)
            if epoch != self._epoch:
                raise ConnectionError("ORC disconnected during connection.")
            await self._transport.start_notifications(ORC_TELEMETRY_UUID,
                                                      lambda data: self._notification(epoch, data))
            if self._uart:
                await self._transport.start_notifications(ORC_DIAG_KEY,
                                                          lambda data: self._diag_notification(epoch, data))
            with self._lock:
                if epoch != self._epoch:
                    raise ConnectionError("ORC disconnected while subscribing.")
                self._connected = True
                self._features = None
                self._features_updated = 0.0
                self._features_error = ""
            await self._load_settings()
            if epoch != self._epoch or not self._connected:
                raise ConnectionError("ORC desconectou durante leitura da configuração.")
            self._features_task = asyncio.create_task(self._poll_features(epoch))
        except BaseException:
            try:
                await self._transport.disconnect()
            finally:
                self._lost(epoch)
            raise

    async def _load_settings(self) -> OrcSettings | None:
        """Read optional configuration under the caller's I/O lock; keep old firmware usable."""
        epoch = self._epoch
        try:
            data = await asyncio.wait_for(self._transport.read_characteristic(ORC_SETTINGS_UUID), 10)
            settings = decode_orc_settings(data)
            if settings.profile != (1 if self._usb else 0):
                raise ValueError("Perfil da configuração difere do receptor selecionado.")
        except Exception as error:
            with self._lock:
                if epoch == self._epoch:
                    self._device_settings = None
                    self._settings_error = str(error)
            return None
        with self._lock:
            if epoch != self._epoch or not self._connected:
                return None
            band = (settings.profile, settings.low_hz, settings.high_hz)
            if self._last_band is not None and self._last_band != band and not self._streaming:
                # Also cover a successful write whose first readback was lost.
                self.capture.reset_stream(version=5 if self._usb else 4)
            self._last_band = band
            self._device_settings = settings
            self._settings_error = ""
        return settings

    async def _poll_features(self, epoch: int) -> None:
        """Read 8 bytes at 4 Hz while paused and 1 Hz while streaming.

        Reads share the command lock and never pause notification ingestion.
        Older firmware stays usable with unknown indicators; three failures end
        polling until reconnect, so unsupported characteristics cannot flood BLE.
        """
        failures = 0
        while not self._closed and epoch == self._epoch and self._connected:
            async with self._io_lock:
                if self._closed or epoch != self._epoch or not self._connected:
                    return
                try:
                    # The USB adapter already has its own finite timeout. A
                    # longer deadline avoids abandoning a pending gateway read.
                    data = await asyncio.wait_for(self._transport.read_characteristic(ORC_FEATURES_UUID), 10)
                    features = decode_orc_features(data)
                except Exception as error:
                    with self._lock:
                        if epoch != self._epoch:
                            return
                        self._features = None
                        self._features_updated = 0.0
                        self._features_error = str(error)
                    failures += 1
                else:
                    with self._lock:
                        if epoch != self._epoch:
                            return
                        self._features = features
                        self._features_updated = time.monotonic()
                        self._features_error = ""
                    failures = 0
                self._publish()
            if failures >= 3:
                return
            await asyncio.sleep(2 if failures else (1 if self._streaming else 0.25))

    def _lost(self, epoch: int) -> None:
        """Invalidate a current connection immediately, including pending START."""
        with self._lock:
            if epoch != self._epoch:
                return
            self._epoch += 1
            self._address = None
            self._connected = self._streaming = self._receiving = False
            self._device_settings = None
            self._last_band = None
            self._settings_error = ""
            self._features = None
            self._features_updated = 0.0
            self._features_error = ""
            self._diag = None
            self._diag_updated = 0.0
            self._diag_error = ""
        self.capture.stop_recording()
        self.capture.set_listening(False)
        self._publish()

    def _diag_notification(self, epoch: int, data: bytes) -> None:
        """Store the 4 Hz UART DIAG under the state lock for the UI poll."""
        if self._closed or epoch != self._epoch:
            return
        try:
            diag = decode_orc_diag(data)
        except ValueError as error:
            with self._lock:
                self._diag_error = str(error)
            return
        with self._lock:
            if epoch == self._epoch:
                self._diag = diag
                self._diag_updated = time.monotonic()
                self._diag_error = ""

    def _notification(self, epoch: int, data: bytes) -> None:
        """Decode up to 100 notifications/s without enqueuing Qt frame signals."""
        if self._closed or not self._receiving or epoch != self._epoch:
            return
        try:
            packet = decode_orc_packet(data)
            if packet.version != (5 if self._usb else 4):
                raise ValueError("Unexpected profile: USB requires Precision; direct BLE uses ECO.")
            self.capture.ingest(packet, payload_bytes=len(data))
        except Exception as error:
            self.capture.reject()
            if not isinstance(error, ValueError):
                self.capture.stop_recording()
            now = time.monotonic()
            if now - self._last_error >= 1:
                self._last_error = now
                self.error.emit(f"ORC packet: {error}")

    async def _disconnect(self) -> None:
        """Try all cleanup steps even when STOP or unsubscribe fails."""
        epoch = self._epoch
        if self._features_task is not None:
            self._features_task.cancel()
            self._features_task = None
        try:
            if self._connected:
                try:
                    await self._transport.write_characteristic(ORC_CONTROL_UUID, b"\x02", response=True)
                except Exception:
                    pass
                try:
                    await self._transport.stop_notifications(ORC_TELEMETRY_UUID)
                except Exception:
                    pass
            await self._transport.disconnect()
        finally:
            self._lost(epoch)

    def _run(self) -> None:
        """Own the asyncio loop/transport and drain cancelled backend resources."""
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._transport = self._factory()
        except Exception as error:
            self._startup_error = error
            self._ready.set()
            self._loop.close()
            self.capture.close()
            return
        self._ready.set()
        try:
            if not self._closed:
                self._loop.run_forever()
        finally:
            pending = asyncio.all_tasks(self._loop)
            for task in pending:
                task.cancel()
            self._loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            self._loop.run_until_complete(self._loop.shutdown_default_executor())
            self._loop.close()
            self.capture.close()

    async def _disconnect_serialized(self) -> None:
        """Let any in-flight status read finish before shutdown disconnects."""
        async with self._io_lock:
            await self._disconnect()

    def shutdown(self) -> None:
        """Cancel operations and release BLE before the main window is destroyed.

        Matches the workstation's bounded shutdown convention. No new scan or
        connection is started. The worker retains capture ownership if a native
        backend outlives the join timeout.
        """
        with self._lock:
            if self._closed:
                return
            self._closed = True
            future = self._future
        if future is not None:
            future.cancel()
        if self._loop.is_running():
            cleanup = asyncio.run_coroutine_threadsafe(self._disconnect_serialized(), self._loop)
            try:
                cleanup.result(timeout=3)
            except Exception:
                pass
            self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=3)
