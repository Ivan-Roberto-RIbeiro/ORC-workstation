"""Run Qt Multimedia in a disposable child with bounded stdin/stdout messages."""

import json
import math
import os
import sys
from threading import Thread

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Qt, Signal, Slot

from tiresias_workstation.presentation.orc_audio_backend import QtAudioBackend

MAX_MESSAGE_BYTES = 8192


def write_event(message: dict) -> None:
    """Flush one small event to the parent; stdout is reserved for this protocol."""
    sys.stdout.write(json.dumps(message, separators=(",", ":")) + "\n")
    sys.stdout.flush()


class AudioWorker(QObject):
    """Own native audio on the child's Qt thread and acknowledge accepted PCM.

    Signals:
        incoming(object): Delivers validated JSON commands from the stdin reader
            to the Qt thread. Neither the reader nor the parent touches the sink.
    """

    incoming = Signal(object)

    def __init__(self, *, backend_factory=QtAudioBackend, send=write_event) -> None:
        """Create unopened audio resources with injectable offline-test seams.

        Args:
            backend_factory: Factory for a child-owned Qt audio backend.
            send: Event writer, replaced by a collector in protocol tests.
        """
        super().__init__()
        self._send = send
        self._backend = backend_factory(self)
        self._ready = False
        self._source_rate = 2000
        self._backend.opened.connect(self._opened)
        self._backend.failed.connect(self._failed)
        self._backend.progress.connect(lambda message: send({"event": "progress", "message": message}))
        self.incoming.connect(self.handle, Qt.ConnectionType.QueuedConnection)
        self._pump = QTimer(self)
        self._pump.setTimerType(Qt.TimerType.PreciseTimer)
        self._pump.setInterval(10)
        self._pump.timeout.connect(self._drain)
        self._heartbeat = QTimer(self)
        self._heartbeat.setInterval(100)
        self._heartbeat.timeout.connect(lambda: send({"event": "heartbeat"}))
        self._heartbeat.start()

    @Slot(str)
    def _opened(self, message: str) -> None:
        """Start draining only after the native device has actually opened."""
        self._ready = True
        self._pump.start()
        self._send({"event": "opened", "message": message})

    @Slot(str)
    def _failed(self, message: str) -> None:
        """Report failure; the parent discards this process instead of retry loops."""
        self._ready = False
        self._pump.stop()
        self._send({"event": "error", "message": message})

    @Slot()
    def _drain(self) -> None:
        """Retry partial native writes independently of new IPC data."""
        if self._ready:
            try:
                self._backend.feed(())
            except Exception as error:
                self._failed(str(error))

    @Slot(object)
    def handle(self, message: dict) -> None:
        """Validate and execute a bounded command on the child Qt thread."""
        try:
            if not isinstance(message, dict):
                raise ValueError("expected an audio command")
            command = message.get("cmd")
            if command == "outputs":
                self._send({"event": "progress", "message": "listing audio outputs"})
                self._send({"event": "outputs", "outputs": self._backend.outputs()[:128]})
            elif command == "start":
                device = message.get("device")
                if device is not None and (not isinstance(device, str) or len(device) > 2048):
                    raise ValueError("invalid output identifier")
                self._source_rate = message.get("source_rate", 2000)
                if self._source_rate not in (2000, 4000):
                    raise ValueError("invalid microphone rate")
                self._backend.start(device, source_rate=self._source_rate)
            elif command == "feed":
                samples, gain, sequence = message["samples"], message["gain"], message["id"]
                if (not self._ready or not isinstance(samples, list) or not 0 < len(samples) <= self._source_rate // 5
                        or any(type(x) is not int or not -128 <= x <= 127 for x in samples)
                        or type(sequence) is not int or sequence < 0
                        or not isinstance(gain, (int, float)) or not math.isfinite(gain)
                        or not 0 < gain <= 16):
                    raise ValueError("invalid audio samples or state")
                self._backend.gain = gain
                self._backend.feed(tuple(samples))
                if self._ready:
                    self._send({"event": "ack", "id": sequence})
            else:
                raise ValueError("unknown audio command")
        except Exception as error:
            self._failed(str(error))


def read_commands(worker: AudioWorker) -> None:
    """Read bounded messages on a daemon thread; parent exit ends only this child."""
    while True:
        line = sys.stdin.buffer.readline(MAX_MESSAGE_BYTES + 1)
        if not line:
            # Native device teardown can itself hang; no recordings or BLE state
            # live in this disposable process, so it must not outlive the parent.
            os._exit(0)
        try:
            if len(line) > MAX_MESSAGE_BYTES or not line.endswith(b"\n"):
                raise ValueError("oversized audio command")
            message = json.loads(line)
        except (ValueError, UnicodeError):
            message = {"cmd": "invalid"}
        worker.incoming.emit(message)


def main() -> int:
    """Run the hidden helper event loop; no windows or audio open automatically."""
    app = QCoreApplication(sys.argv[:1])
    worker = AudioWorker()
    reader = Thread(target=read_commands, args=(worker,), name="orc-audio-input", daemon=True)
    reader.start()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
