"""Bridge the ORC transport API to the Audio DK UART test mode (protocol OUT1 v2).

The test-mode firmware (C:\\orc-test-mode, CONFIG_ORC_UART_LINK=y) sends
self-describing wire v6 sensor packets (bit-packed blocks, LZ4 when smaller)
inside CRC32 frames on the DK's uart0, which reaches the PC as the J-Link VCOM0
COM port of the debug USB. It also pushes a DIAG frame every 250 ms with
per-sensor/per-channel status and accepts a per-sensor CONFIG.

Only the dedicated QThread of ``_SerialWorker`` touches the serial port; futures,
callbacks and the keepalive belong to the controller's asyncio loop. Opening the
page or listing ports never opens a port. CONNECT confirms the protocol (HELLO),
stops the stream and reads the sensor configuration before reporting success.
"""

import asyncio
from collections import deque
import logging
from collections.abc import Callable
import secrets
import struct
from threading import Lock
import time

from PySide6.QtCore import QThread, Qt
from PySide6.QtSerialPort import QSerialPortInfo

from tiresias_workstation.adapters.orc_protocol import (
    ORC_CONFIG_KEY, ORC_CONTROL_UUID, ORC_DIAG_KEY, ORC_FEATURES_UUID, ORC_SEMG_FILTER_KEY, ORC_SEMG_GATE_KEY, ORC_SETTINGS_UUID,
    ORC_TELEMETRY_UUID, decode_orc_diag,
)
from tiresias_workstation.adapters.orc_usb import _RETIRING, FrameDecoder, _SerialWorker, encode_frame
from tiresias_workstation.domain.devices import DiscoveredDevice

_LOG = logging.getLogger(__name__)

MAGIC = b"OUT1"
HELLO = b"ORC-UART\x02"
# Must match current-speed of uart0 in C:\orc-test-mode\app.overlay. The J-Link VCOM
# forwards at this line coding, unlike the gateway's native CDC.
BAUD = 115200
# FRAME_MAX_PAYLOAD of uart_link.c (DK -> PC); the gateway decoder keeps its 256-byte limit.
UART_MAX_PAYLOAD = 320
CMD_HELLO = 0x01
CMD_CONTROL_WRITE = 0x03
CMD_CONTROL_READ = 0x04
CMD_DISCONNECT = 0x05
CMD_FEATURES_READ = 0x06
CMD_SETTINGS_READ = 0x07
CMD_SETTINGS_WRITE = 0x08
CMD_DIAG_READ = 0x09
CMD_PING = 0x0A
CMD_CONFIG_READ = 0x0B
CMD_CONFIG_WRITE = 0x0C
CMD_SEMG_FILTER_READ = 0x0D
CMD_SEMG_FILTER_WRITE = 0x0E
CMD_SEMG_GATE_READ = 0x0F
CMD_SEMG_GATE_WRITE = 0x10
EVT_TELEMETRY = 0x90
EVT_DIAG = 0x92
# Firmware watchdog stops the stream after 3 s without host frames.
PING_INTERVAL_S = 1.0
# The DK pushes DIAG every 250 ms, so any valid frame proves the link. A lost or
# corrupted response (one dropped VCOM byte) only fails that request; the link is
# declared lost after this long without ANY valid frame from the DK.
LINK_TIMEOUT_S = 4.0
# START is idempotent in the firmware (sensor_hub_start returns 0 when running), so a
# START whose answer was lost is checked with CONTROL_READ and resent at most this often.
START_ATTEMPTS = 3
# Timeout in seconds of the CONTROL_READ that checks whether a lost START took effect.
START_CHECK_TIMEOUT_S = 2.0
# Seconds between link-quality lines in the diagnostics log while connected.
LINK_STATS_INTERVAL_S = 10.0
# Zephyr errno values returned as negative status by the DK.
_EBUSY, _EINVAL, _ENOTSUP = 16, 22, 134


class _ResponseTimeout(ConnectionError):
    """One request went unanswered while the UART link itself may still be alive."""


def _status_error(command: int, status: int) -> Exception:
    """Translate a negative Zephyr errno into an actionable, non-fatal exception."""
    if status == -_ENOTSUP:
        return NotImplementedError("Recurso não suportado por este firmware de teste UART.")
    if status == -_EBUSY:
        if command == CMD_SETTINGS_WRITE:
            return ValueError("Pare o stream e aguarde a calibração antes de aplicar.")
        if command == CMD_CONFIG_WRITE:
            return ValueError("Pare o stream para mudar taxa, bits ou faixas da IMU "
                              "(ganhos podem mudar em tempo real) e aguarde a calibração do gate.")
        return ValueError("DK ocupado: aguarde os 500 ms de calibração do gate (botão 4).")
    if status == -_EINVAL:
        return ValueError("Valor recusado pelo DK (EINVAL).")
    return ValueError(f"DK recusou o comando 0x{command:02x}: erro {status}.")


class OrcUartTransport:
    """Implement the ORC transport contract over the Audio DK test-mode UART.

    Attributes:
        last_diag: Latest raw DIAG payload (72 bytes v1, 96 bytes v2), empty until received.
        missed_responses: Requests whose answer was lost while the link stayed up.
        tx_bytes: Bytes of request frames handed to the serial worker since connect,
            compared with the DK's DIAG v2 ``rx_bytes`` to locate host -> DK losses.
    """

    def __init__(self) -> None:
        """Keep serial resources unopened until an explicit connection request."""
        self._ports = set()
        self._thread = self._worker = None
        self._callback = self._diag_callback = self._on_lost = None
        self._ready = False
        self._pending = {}
        self._sequence = secrets.randbelow(65535)
        self._decoder = FrameDecoder(MAGIC, UART_MAX_PAYLOAD)
        self._batch_lock = Lock()
        self._batch = bytearray()
        self._batch_scheduled = False
        self._closing = False
        self._close_lock = asyncio.Lock()
        self._io_epoch = 0
        self._ping_task = None
        self._address = ""
        self._last_frame = 0.0
        self.missed_responses = 0
        self.tx_bytes = 0
        self.last_diag = b""
        self._rx_lock = Lock()
        self._rx_traffic: deque[tuple[float, int]] = deque(maxlen=4096)
        self._frames_ok = 0
        self._stats_logged: float | None = None

    def link_rx_bytes_per_s(self) -> float:
        """Return bytes received from the DK in the last second (all frames, CRC included).

        Thread-safe: called by the UI poll while the serial thread appends.
        """
        now = time.monotonic()
        with self._rx_lock:
            while self._rx_traffic and now - self._rx_traffic[0][0] > 1.0:
                self._rx_traffic.popleft()
            return float(sum(size for _, size in self._rx_traffic))

    async def scan(self, on_device: Callable, *, timeout: float) -> list[DiscoveredDevice]:
        """List serial ports as unverified candidates; J-Link VCOMs are labelled.

        Listing never opens a port. Only CONNECT (HELLO) confirms the test firmware.
        """
        ports = await asyncio.to_thread(QSerialPortInfo.availablePorts)
        entries = []
        for port in ports:
            name = port.description() or port.portName()
            # Decide once, before decorating the label, so sorting cannot depend on the suffix text.
            is_jlink = "jlink" in (name + port.manufacturer()).lower().replace("-", "")
            if is_jlink:
                name += " · J-Link VCOM (provável Audio DK)"
            entries.append((not is_jlink, port.portName(), DiscoveredDevice(port.systemLocation(), name, 0)))
        entries.sort(key=lambda item: (item[0], item[1]))
        result = [item[2] for item in entries]
        self._ports = {d.address for d in result}
        for device in result:
            on_device(device)
        return result

    async def connect(self, address: str, on_disconnected: Callable, *, timeout: float) -> None:
        """Open the chosen COM port, confirm HELLO and leave the DK stopped in ECO.

        Args:
            address: Serial system location from the latest enumeration.
            on_disconnected: Called on asyncio if the port or keepalive fails.
            timeout: Overall connection deadline in seconds.
        """
        if address not in self._ports:
            raise ValueError("Liste as portas e escolha a COM do Audio DK primeiro.")
        await self._close()
        self._loop = asyncio.get_running_loop()
        self._io_epoch += 1
        epoch = self._io_epoch
        self._on_lost, self._address = on_disconnected, address
        self._decoder = FrameDecoder(MAGIC, UART_MAX_PAYLOAD)
        self._closing = False
        self.last_diag = b""
        self.missed_responses = 0
        self.tx_bytes = 0
        self._frames_ok = 0
        self._stats_logged = None
        self._last_frame = time.monotonic()
        self._opened = self._loop.create_future()
        self._thread = QThread()
        self._worker = _SerialWorker()
        self._worker.moveToThread(self._thread)
        self._worker.event.connect(lambda kind, value: self._bridge_event(epoch, kind, value),
                                   Qt.ConnectionType.DirectConnection)
        self._thread.finished.connect(self._worker.deleteLater)
        self._thread.start()
        self._worker.command.emit({"action": "open", "port": address, "baud": BAUD})
        try:
            async with asyncio.timeout(timeout):
                await asyncio.wait_for(self._opened, 5)
                hello = await self._exchange(CMD_HELLO, timeout=3)
                if hello != HELLO:
                    raise ValueError("Esta COM não respondeu como firmware ORC de teste UART v2 "
                                     "(grave o C:\\orc-test-mode atual).")
                await self._exchange(CMD_CONTROL_WRITE, b"\x02")
                self._validate_v6(await self._exchange(CMD_CONTROL_READ))
                await self._exchange(CMD_CONFIG_READ)
                self._ready = True
                self._last_frame = time.monotonic()
                self._ping_task = asyncio.create_task(self._keepalive(epoch))
        except (TimeoutError, _ResponseTimeout) as error:
            await self._close()
            raise ConnectionError(f"O DK não respondeu nesta COM ({address}, {BAUD} baud). Confira a VCOM0 do "
                                  "J-Link e o firmware C:\\orc-test-mode gravado, ou rode "
                                  "scripts/orc_uart_probe.py.") from error
        except BaseException:
            await self._close()
            raise

    @staticmethod
    def _validate_v6(data: bytes) -> None:
        """Require the self-describing wire v6 (20 ms packets) of the current test firmware."""
        if len(data) != 20 or data[0] != 1 or data[3] != 0 or data[4] != 6 or data[5] != 20:
            raise ValueError("O DK não confirmou a telemetria v6 pela UART (firmware de teste antigo?).")

    async def _keepalive(self, epoch: int) -> None:
        """Ping once per second and declare the link lost only when the DK goes silent.

        A missed PING answer is tolerated: DIAG frames (4 Hz) already prove the DK
        is alive, and the next PING still feeds the firmware watchdog.
        """
        while epoch == self._io_epoch and self._ready:
            await asyncio.sleep(PING_INTERVAL_S)
            if epoch != self._io_epoch or not self._ready:
                return
            with self._batch_lock:
                pending = self._batch_scheduled
            self._maybe_log_stats(time.monotonic())
            silent = time.monotonic() - self._last_frame
            if not pending and silent > LINK_TIMEOUT_S:
                self._event("error", f"O DK parou de enviar quadros pela UART há {silent:.1f} s "
                            f"({self._address}). Confira o cabo USB de debug e o firmware.", epoch)
                return
            try:
                await self._exchange(CMD_PING, timeout=2)
            except asyncio.CancelledError:
                raise
            except Exception:
                # Lost/corrupted PONG or closed port: the silence check above decides.
                continue

    def _bridge_event(self, epoch: int, kind: str, value) -> None:
        """Transfer serial events from Qt with one bounded pending data batch."""
        if self._loop.is_closed() or epoch != self._io_epoch:
            return
        if kind == "data":
            with self._rx_lock:
                self._rx_traffic.append((time.monotonic(), len(value)))
            with self._batch_lock:
                if epoch != self._io_epoch:
                    return
                if len(self._batch) + len(value) > 65536:
                    self._batch.clear()
                    self._loop.call_soon_threadsafe(self._event, "error", "Fila de recepção UART estourou.", epoch)
                    return
                self._batch.extend(value)
                if not self._batch_scheduled:
                    self._batch_scheduled = True
                    self._loop.call_soon_threadsafe(self._drain, epoch)
        else:
            self._loop.call_soon_threadsafe(self._event, kind, value, epoch)

    def _drain(self, epoch: int) -> None:
        """Decode frames and deliver telemetry, DIAG and responses on the asyncio owner."""
        if epoch != self._io_epoch:
            return
        with self._batch_lock:
            data = bytes(self._batch)
            self._batch.clear()
            self._batch_scheduled = False
        try:
            corrupt_before = self._decoder.corrupt
            frames = self._decoder.feed(data)
            if frames:
                self._last_frame = time.monotonic()
                self._frames_ok += len(frames)
            if self._decoder.corrupt != corrupt_before and self._callback and self._ready:
                # Counted as Invalid by the capture, like the USB gateway path.
                self._callback(b"")
            for kind, request, payload in frames:
                # Events carry request 0. The kind alone is ambiguous: the response to
                # SEMG_GATE_WRITE (0x10 | 0x80) equals EVT_TELEMETRY.
                if kind == EVT_TELEMETRY and request == 0:
                    if self._callback is not None and self._ready:
                        self._callback(payload)
                elif kind == EVT_DIAG and request == 0:
                    self.last_diag = payload
                    if self._diag_callback is not None and self._ready:
                        self._diag_callback(payload)
                elif request in self._pending:
                    expected, future = self._pending[request]
                    if kind != expected or future.done():
                        continue
                    if len(payload) < 2:
                        future.set_exception(ValueError("Resposta UART inválida."))
                        continue
                    status = struct.unpack_from("<h", payload)[0]
                    if status:
                        future.set_exception(_status_error(expected & 0x7F, status))
                    else:
                        future.set_result(payload[2:])
        except Exception as error:
            self._event("error", str(error))

    def _event(self, kind: str, value, epoch: int | None = None) -> None:
        """Resolve lifecycle futures and invalidate the transport on port failure."""
        if epoch is not None and epoch != self._io_epoch:
            return
        if kind == "opened" and not self._opened.done():
            self._opened.set_result(None)
        elif kind == "error":
            # The reason otherwise only reaches pending requests and is lost.
            _LOG.warning("UART link error on %s: %s", self._address, value)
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
                self._closing = True
                self._worker.command.emit({"action": "close"})

    async def _exchange(self, kind: int, payload: bytes = b"", *, timeout: float = 3) -> bytes:
        """Await a correlated response; a timeout fails only this request.

        Link loss is decided by ``_keepalive`` (no valid frame for LINK_TIMEOUT_S),
        so a single dropped VCOM byte no longer disconnects the session.
        """
        if self._worker is None:
            raise ConnectionError("Porta UART fechada.")
        self._sequence = self._sequence % 65535 + 1
        request = self._sequence
        future = self._loop.create_future()
        self._pending[request] = (kind | 0x80, future)
        frame = encode_frame(kind, request, payload, MAGIC)
        self.tx_bytes += len(frame)
        self._worker.command.emit({"action": "write", "data": frame})
        try:
            return await asyncio.wait_for(future, timeout)
        except TimeoutError as error:
            self.missed_responses += 1
            raise _ResponseTimeout(f"Resposta UART ao comando 0x{kind:02x} expirou ({self._address}, {BAUD} "
                                   "baud); o link segue ativo, tente de novo.") from error
        finally:
            self._pending.pop(request, None)

    async def write_characteristic(self, characteristic_uuid: str, value: bytes, *, response: bool) -> None:
        """Map control/settings GATT writes to UART requests acknowledged by the DK."""
        if not self._ready:
            raise ConnectionError("Conecte a UART do DK antes de enviar comandos.")
        if characteristic_uuid == ORC_SETTINGS_UUID:
            if len(value) != 8:
                raise ValueError("Configuração UART exige 8 bytes.")
            await self._exchange(CMD_SETTINGS_WRITE, value, timeout=5)
            return
        if characteristic_uuid == ORC_CONFIG_KEY:
            if len(value) != 16:
                raise ValueError("Configuração de sensores exige 16 bytes.")
            await self._exchange(CMD_CONFIG_WRITE, value, timeout=5)
            return
        if characteristic_uuid == ORC_SEMG_FILTER_KEY:
            if len(value) != 6:
                raise ValueError("Filtro sEMG exige 6 bytes.")
            await self._exchange(CMD_SEMG_FILTER_WRITE, value, timeout=5)
            return
        if characteristic_uuid == ORC_SEMG_GATE_KEY:
            if len(value) != 4:
                raise ValueError("Gate sEMG exige 4 bytes.")
            await self._exchange(CMD_SEMG_GATE_WRITE, value, timeout=5)
            return
        if characteristic_uuid != ORC_CONTROL_UUID or not (
                value in (b"\x01", b"\x02") or len(value) == 2 and value[0] == 3):
            raise ValueError("Comando UART não suportado.")
        if value == b"\x01":
            await self._start_with_recovery()
            return
        await self._exchange(CMD_CONTROL_WRITE, value)

    async def _start_with_recovery(self) -> None:
        """Send START and recover when only its answer was lost on the VCOM.

        A dropped byte can lose the DK's answer after the DK already started.
        Reporting that as a failure left the DK streaming while the controller
        ignored every packet, which looked like a frozen screen. After a timeout
        the DK's state is read: if it streams, START succeeded; otherwise START is
        sent again (idempotent in the firmware), at most ``START_ATTEMPTS`` times.
        STOP is not retried: on an idle DK it opens a new session.

        Raises:
            _ResponseTimeout: If no attempt was answered and the DK never reported streaming.
        """
        last_error: _ResponseTimeout | None = None
        for attempt in range(1, START_ATTEMPTS + 1):
            try:
                await self._exchange(CMD_CONTROL_WRITE, b"\x01")
            except _ResponseTimeout as error:
                last_error = error
                _LOG.warning("START answer lost on %s (attempt %d/%d); asking the DK for its state",
                             self._address, attempt, START_ATTEMPTS)
            else:
                if attempt > 1:
                    _LOG.warning("START confirmed on attempt %d/%d", attempt, START_ATTEMPTS)
                return
            try:
                state = await self._exchange(CMD_CONTROL_READ, timeout=START_CHECK_TIMEOUT_S)
            except _ResponseTimeout:
                _LOG.warning("DK state query also unanswered on %s", self._address)
                continue
            if len(state) >= 4 and state[3] == 1:
                _LOG.warning("DK already streaming although the START answer was lost; continuing")
                return
        raise last_error

    def link_stats_line(self) -> str:
        """Describe link quality from both ends for the diagnostics log.

        The PC's ``pc_tx_bytes`` (since connect) and the DK's ``dk_rx_bytes`` (since
        reset) have different origins, so compare how much each grows between two
        lines: if the DK receives fewer bytes than the PC wrote and ``dk_rx_overrun``
        stays still, the bytes were lost before the nRF (J-Link interface MCU or USB);
        a growing ``dk_rx_overrun`` means the DK's RX interrupt ran too late.

        Returns:
            PC-side counters (valid and corrupt frames, unanswered requests, receive
            rate in bytes per second, request bytes written) and, when a DIAG was
            received, the DK's own counters (frames sent and dropped, host frames
            received and rejected, plus the v2 split of the rejections) and the
            state of its sEMG capture in the latest DIAG window: wire ranges are
            raw SAADC codes (0..4095), the L - R peak is PCM16 after the gain.
        """
        line = (f"UART link {self._address}: frames_ok={self._frames_ok} corrupt={self._decoder.corrupt} "
                f"responses_missed={self.missed_responses} rx={self.link_rx_bytes_per_s():.0f} B/s "
                f"pc_tx_bytes={self.tx_bytes}")
        if self.last_diag:
            try:
                diag = decode_orc_diag(self.last_diag)
            except ValueError as error:
                return f"{line} | DIAG unreadable: {error}"
            line += (f" | dk_tx_frames={diag.tx_frames} dk_tx_dropped={diag.tx_dropped} "
                     f"dk_rx_frames={diag.rx_frames} dk_rx_errors={diag.rx_errors}")
            if diag.rx_bytes is not None:
                line += (f" dk_rx_bytes={diag.rx_bytes} dk_rx_overrun={diag.rx_overrun} "
                         f"dk_rx_line={diag.rx_line_other} dk_rx_crc={diag.rx_crc_errors} "
                         f"dk_rx_format={diag.rx_format_errors} dk_rx_ring={diag.rx_ring_overflow}")
            line += (f" | dk_streaming={diag.streaming:d} semg_ready={diag.semg_ready:d} "
                     f"semg_running={diag.semg_running:d} semg_samples={diag.semg_samples} "
                     f"semg_adc_errors={diag.semg_adc_errors} semg_drops={diag.semg_drops} "
                     f"semg_wire_l={diag.wire_min[0]}..{diag.wire_max[0]} "
                     f"semg_wire_r={diag.wire_min[1]}..{diag.wire_max[1]} "
                     f"semg_diff_peak={diag.diff_peak} semg_diff_saturated={diag.diff_saturated}")
        return line

    def _maybe_log_stats(self, now: float) -> None:
        """Write :meth:`link_stats_line` once per ``LINK_STATS_INTERVAL_S`` seconds.

        Args:
            now: Current ``time.monotonic()`` value in seconds.
        """
        if self._stats_logged is None or now - self._stats_logged >= LINK_STATS_INTERVAL_S:
            self._stats_logged = now
            _LOG.info("%s", self.link_stats_line())

    async def read_characteristic(self, characteristic_uuid: str) -> bytes:
        """Read control, button state, settings or the latest DIAG through the DK."""
        command = {ORC_CONTROL_UUID: CMD_CONTROL_READ, ORC_FEATURES_UUID: CMD_FEATURES_READ,
                   ORC_SETTINGS_UUID: CMD_SETTINGS_READ, ORC_DIAG_KEY: CMD_DIAG_READ,
                   ORC_CONFIG_KEY: CMD_CONFIG_READ,
                   ORC_SEMG_FILTER_KEY: CMD_SEMG_FILTER_READ,
                   ORC_SEMG_GATE_KEY: CMD_SEMG_GATE_READ}.get(characteristic_uuid)
        if command is None:
            raise ValueError("Leitura UART não suportada.")
        return await self._exchange(command)

    async def start_notifications(self, characteristic_uuid: str, callback: Callable) -> None:
        """Install the telemetry or DIAG callback; the DK pushes both unsolicited."""
        if characteristic_uuid == ORC_DIAG_KEY:
            self._diag_callback = callback
        elif characteristic_uuid == ORC_TELEMETRY_UUID:
            self._callback = callback
        else:
            raise ValueError("Notificação UART não suportada.")

    async def stop_notifications(self, characteristic_uuid: str) -> None:
        """Stop local delivery; STOP/disconnect controls the DK stream."""
        if characteristic_uuid == ORC_DIAG_KEY:
            self._diag_callback = None
        else:
            self._callback = None

    async def disconnect(self) -> None:
        """Ask the DK to stop (configuration is kept), then release the port even on failure."""
        self._callback = self._diag_callback = self._on_lost = None
        try:
            if self._ready:
                await self._exchange(CMD_DISCONNECT, timeout=2)
        except Exception:
            pass
        finally:
            await self._close()

    async def _close(self) -> None:
        """Join the nonblocking serial owner outside Qt's GUI/asyncio threads."""
        async with self._close_lock:
            self._ready = False
            task, self._ping_task = self._ping_task, None
            if task is not None and task is not asyncio.current_task():
                task.cancel()
            worker, thread = self._worker, self._thread
            if worker is None:
                return
            if thread.isRunning():
                if not self._closing:
                    self._closing = True
                    worker.command.emit({"action": "close"})
                if not await asyncio.to_thread(thread.wait, 2000):
                    _RETIRING.add((thread, worker))
                    thread.finished.connect(lambda: _RETIRING.discard((thread, worker)),
                                            Qt.ConnectionType.DirectConnection)
                    raise ConnectionError("O driver serial ainda está fechando. Aguarde para reconectar.")
            self._worker = self._thread = None
            self._io_epoch += 1
            self._callback = self._diag_callback = self._on_lost = None
            with self._batch_lock:
                self._batch.clear()
                self._batch_scheduled = False
