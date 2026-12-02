"""Bridge the ORC transport API to a framed USB CDC gateway using QtSerialPort.

Only a dedicated QThread owns the serial port. The application's asyncio loop
owns command futures and telemetry callbacks; widgets never perform serial I/O.
Opening the page does not enumerate ports, open USB, or start a BLE scan.
"""

import asyncio
import logging
from collections.abc import Callable
import secrets
import struct
from threading import Lock
import zlib

from PySide6.QtCore import QIODevice, QObject, QThread, Qt, Signal, Slot
from PySide6.QtSerialPort import QSerialPort, QSerialPortInfo

from tiresias_workstation.adapters.orc_protocol import ORC_CONTROL_UUID, ORC_FEATURES_UUID, ORC_SETTINGS_UUID
from tiresias_workstation.domain.devices import DiscoveredDevice

MAGIC = b"OGW1"
HEADER = struct.Struct("<4sBHH")
MAX_PAYLOAD = 256
# Retain an unusually slow native close until its thread exits; never destroy
# a running QThread or freeze application shutdown waiting on a driver.
_LOG = logging.getLogger(__name__)
_RETIRING = set()


def encode_frame(kind: int, request: int, payload: bytes = b"", magic: bytes = MAGIC) -> bytes:
    """Encode a bounded gateway message with IEEE CRC32 over header and payload.

    ``magic`` defaults to the gateway's ``OGW1``; the UART test mode uses ``OUT1``.
    """
    if len(payload) > MAX_PAYLOAD:
        raise ValueError("Oversized gateway command.")
    body = HEADER.pack(magic, kind, request, len(payload)) + payload
    return body + struct.pack("<I", zlib.crc32(body))


class FrameDecoder:
    """Recover complete CRC-protected frames from arbitrary serial chunks."""

    def __init__(self, magic: bytes = MAGIC, max_payload: int = MAX_PAYLOAD) -> None:
        """Create an empty bounded receive buffer for one 4-byte frame magic.

        Args:
            magic: Frame magic (``OGW1`` gateway, ``OUT1`` UART test mode).
            max_payload: Largest accepted payload; the UART test mode sends up to 320 bytes.
        """
        if len(magic) != 4:
            raise ValueError("Frame magic must have 4 bytes.")
        self.magic = magic
        self.max_payload = max_payload
        self.buffer = bytearray()
        self.corrupt = 0

    def feed(self, data: bytes) -> list[tuple[int, int, bytes]]:
        """Accept a bounded serial chunk and resynchronize after corruption.

        Args:
            data: Up to 65536 bytes from the serial worker.

        Returns:
            Message type, request ID and payload for each complete valid frame.
        """
        if len(data) > 65536:
            raise ValueError("Gateway receive queue overflow.")
        self.buffer.extend(data)
        result = []
        while len(self.buffer) >= HEADER.size:
            start = self.buffer.find(self.magic)
            if start < 0:
                del self.buffer[:-3]
                break
            if start:
                del self.buffer[:start]
            if len(self.buffer) < HEADER.size:
                break
            _, kind, request, size = HEADER.unpack_from(self.buffer)
            if size > self.max_payload:
                self.corrupt += 1
                del self.buffer[0]
                continue
            total = HEADER.size + size + 4
            if len(self.buffer) < total:
                break
            crc = struct.unpack_from("<I", self.buffer, total - 4)[0]
            if zlib.crc32(self.buffer[:total - 4]) != crc:
                self.corrupt += 1
                del self.buffer[0]
                continue
            result.append((kind, request, bytes(self.buffer[HEADER.size:total - 4])))
            del self.buffer[:total]
        return result


class _SerialWorker(QObject):
    """Own one serial endpoint exclusively on its Qt event-loop thread.

    Signals:
        command(object): Queued open/write/close requests from asyncio.
        event(str, object): Open confirmation, bytes, error or close completion.
    """

    command = Signal(object)
    event = Signal(str, object)

    def __init__(self) -> None:
        """Create command wiring without opening a native handle."""
        super().__init__()
        self.port = None
        self.command.connect(self.handle, Qt.ConnectionType.QueuedConnection)

    @Slot(object)
    def handle(self, message: dict) -> None:
        """Execute nonblocking Qt serial operations on the owning thread."""
        try:
            action = message["action"]
            if action == "open":
                self.port = QSerialPort(self)
                self.port.setPortName(message["port"])
                # Gateway CDC ignores line coding (1000000); the UART test mode's
                # J-Link VCOM needs the DK's real baud, passed by OrcUartTransport.
                self.port.setBaudRate(message.get("baud", 1000000))
                self.port.setDataBits(QSerialPort.DataBits.Data8)
                self.port.setParity(QSerialPort.Parity.NoParity)
                self.port.setStopBits(QSerialPort.StopBits.OneStop)
                self.port.setFlowControl(QSerialPort.FlowControl.NoFlowControl)
                self.port.setReadBufferSize(65536)
                if not self.port.open(QIODevice.OpenModeFlag.ReadWrite):
                    raise OSError(self.port.errorString())
                self.port.errorOccurred.connect(self._error)
                self.port.readyRead.connect(self._read)
                self.port.clear()
                if not self.port.setDataTerminalReady(True):
                    raise OSError("Could not assert USB DTR: " + self.port.errorString())
                self.event.emit("opened", None)
            elif action == "write":
                data = message["data"]
                if self.port is None or not self.port.isOpen():
                    raise ConnectionError("USB port is closed.")
                if self.port.bytesToWrite() > 4096 or self.port.write(data) != len(data):
                    raise OSError("USB command queue is not accepting data.")
            elif action == "close":
                if self.port is not None:
                    self.port.blockSignals(True)
                    self.port.setDataTerminalReady(False)
                    self.port.close()
                self.event.emit("closed", None)
                QThread.currentThread().quit()
        except Exception as error:
            self.event.emit("error", str(error))

    @Slot()
    def _read(self) -> None:
        """Drain Qt's bounded buffer without line-oriented assumptions."""
        self.event.emit("data", bytes(self.port.readAll()))

    @Slot(object)
    def _error(self, error) -> None:
        """Forward native errors so asyncio can fail pending requests promptly."""
        if error != QSerialPort.SerialPortError.NoError:
            self.event.emit("error", self.port.errorString())


class OrcUsbTransport:
    """Implement the ORC transport contract through the Precision USB gateway.

    Enumeration lists serial ports without probing them. CONNECT identifies the
    gateway, asks it to scan/connect to the ORC service, and validates Precision
    before reporting success. All methods belong to one asyncio worker loop.
    """

    def __init__(self) -> None:
        """Keep serial resources unopened until an explicit connection request."""
        self._ports = set()
        self._thread = self._worker = None
        self._callback = self._on_lost = None
        self._ready = False
        self._gateway_version = 0
        self._pending = {}
        self._sequence = secrets.randbelow(65535)
        self._decoder = FrameDecoder()
        self._batch_lock = Lock()
        self._batch = bytearray()
        self._batch_scheduled = False
        self._closing = False
        self._close_lock = asyncio.Lock()
        self._io_epoch = 0

    async def scan(self, on_device: Callable, *, timeout: float) -> list[DiscoveredDevice]:
        """List all serial ports as unverified candidates, including J-Link.

        Serial enumeration does not discover GATT services or prove protocol
        compatibility. Only the explicit CONNECT handshake confirms a gateway.
        """
        ports = await asyncio.to_thread(QSerialPortInfo.availablePorts)
        result = []
        for port in ports:
            result.append(DiscoveredDevice(port.systemLocation(), port.description() or port.portName(), 0))
        self._ports = {d.address for d in result}
        for device in result:
            on_device(device)
        return result

    async def connect(self, address: str, on_disconnected: Callable, *, timeout: float) -> None:
        """Open the chosen CDC port and confirm gateway/Precision readiness.

        Args:
            address: Serial system location from the latest enumeration.
            on_disconnected: Called on asyncio if USB or gateway BLE is lost.
            timeout: Overall connection deadline in seconds, including scanning.
        """
        if address not in self._ports:
            raise ValueError("List USB ports and choose the gateway first.")
        await self._close()
        self._loop = asyncio.get_running_loop()
        self._io_epoch += 1
        epoch = self._io_epoch
        self._on_lost, self._address = on_disconnected, address
        self._decoder = FrameDecoder()
        self._closing = False
        self._opened = self._loop.create_future()
        self._thread = QThread()
        self._worker = _SerialWorker()
        self._worker.moveToThread(self._thread)
        self._worker.event.connect(lambda kind, value: self._bridge_event(epoch, kind, value),
                                   Qt.ConnectionType.DirectConnection)
        self._thread.finished.connect(self._worker.deleteLater)
        self._thread.start()
        self._worker.command.emit({"action": "open", "port": address})
        try:
            async with asyncio.timeout(timeout):
                await asyncio.wait_for(self._opened, 5)
                hello = await self._exchange(1, timeout=5)
                if hello not in (b"ORC-GW\x01", b"ORC-GW\x02", b"ORC-GW\x03"):
                    raise ValueError("This COM port is not an ORC gateway v1/v2/v3.")
                self._gateway_version = hello[-1]
                status = await self._exchange(2, timeout=85)
                self._validate_precision(status)
                self._ready = True
        except BaseException:
            await self._close()
            raise

    @staticmethod
    def _validate_precision(data: bytes) -> None:
        """Require the exact v5 layout before allowing capture or playback."""
        if (len(data) != 20 or data[0] != 1 or not data[1] & 2
                or data[2:6] != bytes((1, 0, 5, 10))
                or struct.unpack_from("<HH", data, 6) != (4000, 2500)
                or data[10:14] != bytes((8, 16, 40, 25))
                or struct.unpack_from("<HH", data, 14) != (50, 172)):
            raise ValueError("Gateway did not confirm Precision. Rebuild the Audio DK with SB_CONFIG_ORC_MULTIMODE=y.")

    def _bridge_event(self, epoch: int, kind: str, value) -> None:
        """Transfer serial events from Qt with one bounded pending data batch."""
        if self._loop.is_closed() or epoch != self._io_epoch:
            return
        if kind == "data":
            with self._batch_lock:
                if epoch != self._io_epoch:
                    return
                if len(self._batch) + len(value) > 65536:
                    self._batch.clear()
                    self._loop.call_soon_threadsafe(self._event, "error", "USB receive queue overflow.", epoch)
                    return
                self._batch.extend(value)
                if not self._batch_scheduled:
                    self._batch_scheduled = True
                    self._loop.call_soon_threadsafe(self._drain, epoch)
        else:
            self._loop.call_soon_threadsafe(self._event, kind, value, epoch)

    def _drain(self, epoch: int) -> None:
        """Decode serial bytes and deliver notifications on the asyncio owner."""
        if epoch != self._io_epoch:
            return
        with self._batch_lock:
            data = bytes(self._batch)
            self._batch.clear()
            self._batch_scheduled = False
        try:
            corrupt_before = self._decoder.corrupt
            frames = self._decoder.feed(data)
            if self._decoder.corrupt != corrupt_before and self._callback and self._ready:
                # Invalid count is separate from gaps inferred from ORC sequence.
                self._callback(b"")
            for kind, request, payload in frames:
                if kind == 0x90:
                    if self._callback is not None and self._ready:
                        self._callback(payload)
                elif kind == 0x91:
                    self._event("error", "Gateway BLE disconnected: " + payload.decode("ascii", errors="replace"))
                elif request in self._pending:
                    expected, future = self._pending[request]
                    if kind != expected or future.done():
                        continue
                    if len(payload) < 2:
                        future.set_exception(ValueError("Invalid gateway response."))
                        continue
                    status = struct.unpack_from("<h", payload)[0]
                    if expected in (0x86, 0x87, 0x88) and status == -134:  # Zephyr ENOTSUP
                        future.set_exception(NotImplementedError("Atualize o firmware do Audio DK para este recurso."))
                        continue
                    if expected in (0x87, 0x88) and -511 <= status <= -256:
                        message = ("Pare o stream e aguarde a calibração antes de aplicar."
                                   if status == -259 else
                                   f"Configuração recusada pelo DK (ATT 0x{-status - 256:02x}).")
                        future.set_exception(ValueError(message))
                        continue
                    if status:
                        message = f"Gateway error {status}. Check gateway RTT, Audio DK power and multimode firmware."
                        future.set_exception(ConnectionError(message))
                        self._event("error", message)
                    else:
                        future.set_result(payload[2:])
        except Exception as error:
            self._event("error", str(error))

    def _event(self, kind: str, value, epoch: int | None = None) -> None:
        """Resolve lifecycle futures and invalidate transport on USB/BLE failure."""
        if epoch is not None and epoch != self._io_epoch:
            return
        if kind == "opened" and not self._opened.done():
            self._opened.set_result(None)
        elif kind == "error":
            # The reason otherwise only reaches pending requests and is lost.
            _LOG.warning("USB gateway link error on %s: %s", self._address, value)
            error = ConnectionError(str(value))
            if not self._opened.done():
                self._opened.set_exception(error)
            for _, future in self._pending.values():
                if not future.done():
                    future.set_exception(error)
            self._ready = False
            callback, self._on_lost = self._on_lost, None
            if callback:
                callback(self._address)
            if self._worker is not None and not self._closing:
                # DTR falling makes the gateway disconnect its BLE link too.
                self._closing = True
                self._worker.command.emit({"action": "close"})

    async def _exchange(self, kind: int, payload: bytes = b"", *, timeout: float = 8) -> bytes:
        """Await a correlated command response without blocking either event loop."""
        if self._worker is None:
            raise ConnectionError("USB gateway is closed.")
        self._sequence = self._sequence % 65535 + 1
        request = self._sequence
        future = self._loop.create_future()
        self._pending[request] = (kind | 0x80, future)
        self._worker.command.emit({"action": "write", "data": encode_frame(kind, request, payload)})
        try:
            return await asyncio.wait_for(future, timeout)
        except TimeoutError as error:
            self._event("error", "Gateway response timed out. Check the nRF USB connector and firmware.")
            raise ConnectionError("Gateway response timed out.") from error
        finally:
            self._pending.pop(request, None)

    async def write_characteristic(self, characteristic_uuid: str, value: bytes, *, response: bool) -> None:
        """Forward control or settings writes with the peripheral ATT acknowledgment."""
        if characteristic_uuid == ORC_SETTINGS_UUID:
            if not self._ready:
                raise ConnectionError("Conecte o gateway antes de configurar.")
            if self._gateway_version < 3:
                raise NotImplementedError("Atualize o gateway para v3 para ajustar filtro/gate.")
            if len(value) != 8 or not response:
                raise ValueError("Configuração USB exige 8 bytes e confirmação.")
            await self._exchange(8, value, timeout=15)
            return
        if characteristic_uuid != ORC_CONTROL_UUID or not self._ready or value not in (b"\x01", b"\x02"):
            raise ValueError("USB gateway is not ready or the command is unsupported.")
        await self._exchange(3, value)

    async def read_characteristic(self, characteristic_uuid: str) -> bytes:
        """Read control, button state or settings without decompressing samples."""
        if characteristic_uuid == ORC_SETTINGS_UUID:
            if self._gateway_version < 3:
                raise NotImplementedError("Atualize o gateway para v3 para ajustar filtro/gate.")
            return await self._exchange(7)
        if characteristic_uuid == ORC_FEATURES_UUID:
            if self._gateway_version < 2:
                raise NotImplementedError("Atualize o gateway para v2 para exibir gate/zero IMU.")
            return await self._exchange(6)
        if characteristic_uuid != ORC_CONTROL_UUID:
            raise ValueError("Unsupported ORC USB characteristic.")
        return await self._exchange(4)

    async def start_notifications(self, characteristic_uuid: str, callback: Callable) -> None:
        """Install the callback after gateway CCC subscription has succeeded."""
        self._callback = callback

    async def stop_notifications(self, characteristic_uuid: str) -> None:
        """Stop local delivery; disconnect releases the remote CCC subscription."""
        self._callback = None

    async def disconnect(self) -> None:
        """Request a BLE disconnect, then release serial resources even on failure."""
        self._callback = self._on_lost = None
        try:
            if self._ready:
                await self._exchange(5, timeout=3)
        finally:
            await self._close()

    async def _close(self) -> None:
        """Join the nonblocking serial owner outside Qt's GUI/asyncio threads."""
        async with self._close_lock:
            self._ready = False
            worker, thread = self._worker, self._thread
            if worker is None:
                return
            if thread.isRunning():
                if not self._closing:
                    self._closing = True
                    worker.command.emit({"action": "close"})
                if not await asyncio.to_thread(thread.wait, 2000):
                    # The worker's queued close calls quit when the driver returns.
                    _RETIRING.add((thread, worker))
                    thread.finished.connect(lambda: _RETIRING.discard((thread, worker)),
                                            Qt.ConnectionType.DirectConnection)
                    raise ConnectionError("USB driver is still closing. Wait before reconnecting.")
            self._worker = self._thread = None
            self._io_epoch += 1
            self._callback = self._on_lost = None
            with self._batch_lock:
                self._batch.clear()
                self._batch_scheduled = False
