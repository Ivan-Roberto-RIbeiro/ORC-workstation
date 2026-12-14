"""Diagnose the ORC UART test-mode link on every serial port, outside the GUI.

Run manually by the developer (never by automated tests)::

    .venv\\Scripts\\python.exe scripts\\orc_uart_probe.py            # all ports, 115200 baud
    .venv\\Scripts\\python.exe scripts\\orc_uart_probe.py COM7 1000000 # one port, other baud

For each port it (1) listens passively at the given baud (default 115200, as app.overlay), because the test firmware pushes a DIAG
frame every 250 ms even without a host, then (2) sends HELLO and waits for the
``ORC-UART\\x02`` answer (protocol v2; ``\\x01`` = older test firmware). Only QtSerialPort from the workstation's PySide6 is used.
The script never sends START, so no stream is started on the DK.
"""

import struct
import sys
import time
import zlib

from PySide6.QtCore import QCoreApplication, QIODevice
from PySide6.QtSerialPort import QSerialPort, QSerialPortInfo

MAGIC = b"OUT1"
HEADER = struct.Struct("<4sBHH")
LISTEN_S = 1.5
HELLO_WAIT_S = 1.0
KINDS = {0x81: "HELLO", 0x90: "TELEMETRY", 0x92: "DIAG"}


def frame(kind: int, request: int, payload: bytes = b"") -> bytes:
    """Encode one OUT1 frame with IEEE CRC32 over header and payload."""
    body = HEADER.pack(MAGIC, kind, request, len(payload)) + payload
    return body + struct.pack("<I", zlib.crc32(body))


def parse(buffer: bytes) -> tuple[list[tuple[int, int, bytes]], int]:
    """Return valid frames and the number of OUT1 headers with a bad CRC/length."""
    frames, bad, start = [], 0, 0
    while (start := buffer.find(MAGIC, start)) >= 0 and start + HEADER.size <= len(buffer):
        _, kind, request, size = HEADER.unpack_from(buffer, start)
        end = start + HEADER.size + size + 4
        if size > 320 or end > len(buffer):
            bad += size > 320
            start += 1
            continue
        crc = struct.unpack_from("<I", buffer, end - 4)[0]
        if zlib.crc32(buffer[start:end - 4]) == crc:
            frames.append((kind, request, buffer[start + HEADER.size:end - 4]))
            start = end
        else:
            bad += 1
            start += 1
    return frames, bad


def read_for(port: QSerialPort, seconds: float) -> bytes:
    """Collect everything that arrives during ``seconds``."""
    data = bytearray()
    deadline = time.monotonic() + seconds
    while (left := deadline - time.monotonic()) > 0:
        if port.waitForReadyRead(max(1, int(left * 1000))):
            data += bytes(port.readAll())
    return bytes(data)


def describe_diag(payload: bytes) -> str:
    """Summarize DIAG v1/v2 flags (and v2 host -> DK link counters) without the workstation package."""
    if (len(payload), payload[:1]) not in ((72, b"\x01"), (96, b"\x02")):
        return f"DIAG inesperado ({len(payload)} B)"
    flags = payload[1]
    names = ("stream", "precision", "codec", "saadc", "saadc_rodando", "imu", "imu_valida", "semg_sim")
    on = [name for bit, name in enumerate(names) if flags & (1 << bit)]
    uptime = struct.unpack_from("<I", payload, 2)[0]
    text = f"uptime {uptime / 1000:.1f} s · flags: {', '.join(on) or 'nenhuma'}"
    if payload[0] == 2:
        overrun, line, crc, fmt, ring, rx_bytes = struct.unpack_from("<6I", payload, 72)
        text += (f" · rx DK: bytes={rx_bytes} overrun={overrun} linha={line} crc={crc} "
                 f"formato={fmt} anel={ring}")
    return text


def probe(info: QSerialPortInfo, baud: int) -> None:
    """Open one port, listen, send HELLO and print a verdict."""
    name = info.systemLocation()
    print(f"\n=== {name} · {info.description()} · {info.manufacturer()} · SN {info.serialNumber()}")
    port = QSerialPort(info)
    port.setBaudRate(baud)
    port.setDataBits(QSerialPort.DataBits.Data8)
    port.setParity(QSerialPort.Parity.NoParity)
    port.setStopBits(QSerialPort.StopBits.OneStop)
    port.setFlowControl(QSerialPort.FlowControl.NoFlowControl)
    if not port.open(QIODevice.OpenModeFlag.ReadWrite):
        print(f"  NÃO ABRIU: {port.errorString()}  (porta em uso por outro programa? feche terminais seriais)")
        return
    port.setDataTerminalReady(True)
    port.clear()
    passive = read_for(port, LISTEN_S)
    frames, bad = parse(passive)
    kinds = {}
    for kind, _, _ in frames:
        kinds[KINDS.get(kind, hex(kind))] = kinds.get(KINDS.get(kind, hex(kind)), 0) + 1
    print(f"  Escuta {LISTEN_S:.1f} s: {len(passive)} bytes · quadros OUT1 válidos {kinds or 0} · CRC ruim {bad}")
    if passive and not frames:
        sample = passive[:48]
        print(f"  Primeiros bytes: {sample.hex(' ')}")
        print(f"  Como texto:      {sample.decode('ascii', errors='replace')!r}")
    for kind, _, payload in frames:
        if kind == 0x92:
            print(f"  DIAG: {describe_diag(payload)}")
            break
    port.write(frame(0x01, 0x1234))
    port.waitForBytesWritten(500)
    reply_frames, _ = parse(read_for(port, HELLO_WAIT_S))
    hello = [p for k, r, p in reply_frames if k == 0x81 and r == 0x1234]
    port.close()

    if hello:
        status = struct.unpack_from("<h", hello[0])[0]
        print(f"  HELLO: status {status}, resposta {hello[0][2:]!r}")
        print("  >>> ESTA É A PORTA DO MODO TESTE UART. Use-a na workstation.")
    elif frames:
        print("  >>> A DK transmite nesta porta, mas não respondeu ao HELLO: o RX da DK (PC→DK) não chega.")
    elif passive:
        print("  >>> Chegam bytes, mas não quadros OUT1: baud diferente ou outro firmware/console nesta porta.")
    else:
        print("  >>> Silêncio: porta errada, firmware de teste não está rodando, ou a VCOM não repassa dados.")


def main() -> None:
    """Probe the requested port or every serial port at the requested baud."""
    app = QCoreApplication.instance() or QCoreApplication(sys.argv)
    target = sys.argv[1] if len(sys.argv) > 1 else None
    baud = int(sys.argv[2]) if len(sys.argv) > 2 else 115_200
    ports = [p for p in QSerialPortInfo.availablePorts()
             if target is None or p.portName().upper() == target.upper() or p.systemLocation() == target]
    print(f"ORC UART probe · {baud} baud 8N1 · {len(ports)} porta(s)")
    if not ports:
        print("Nenhuma porta encontrada.")
    for info in ports:
        probe(info, baud)
    del app


if __name__ == "__main__":
    main()
