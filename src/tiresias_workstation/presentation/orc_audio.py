"""Keep native audio operations outside the GUI using an asynchronous Qt process."""

import json
import math
import os
from pathlib import Path
import sys
import time

from PySide6.QtCore import QCoreApplication, QObject, QProcess, QProcessEnvironment, QTimer, Signal

# Preserve conversion APIs; importing this module opens no Multimedia devices.
from tiresias_workstation.presentation.orc_audio_backend import PcmEncoder, playback_bytes

MAX_MESSAGE_BYTES = 8192


class OrcAudio(QObject):
    """Supervise a disposable audio child without waiting on native drivers.

    Signals:
        failed(str): Reports startup, process, device or watchdog failures.
        opened(str): Confirms that the child actually opened an output.
        outputs_ready(object): Returns output identifier/description pairs.
    """

    failed = Signal(str)
    opened = Signal(str)
    outputs_ready = Signal(object)

    def __init__(self, parent: QObject | None = None, *,
                 worker_command: tuple[str, ...] | None = None,
                 startup_timeout: float = 5.0, heartbeat_timeout: float = 2.0) -> None:
        """Create an idle supervisor without enumerating or opening a device.

        Args:
            parent: GUI lifetime owner.
            worker_command: Optional fixed helper executable/arguments for tests.
            startup_timeout: Maximum seconds to list/open a device.
            heartbeat_timeout: Maximum seconds without child progress/acknowledgment.
        """
        super().__init__(parent)
        self._command = worker_command
        self._startup_timeout, self._heartbeat_timeout = startup_timeout, heartbeat_timeout
        self._process = None
        self._retired = set()
        self._mode = ""
        self._ready = False
        self._pending: tuple[int, ...] = ()
        self._inflight = None
        self._sequence = 0
        self._input = self._stderr = b""
        self._stage = ""
        self._started_at = self._last_heartbeat = self._sent_at = 0.0
        self.gain = 1.0
        self._source_rate = 2000
        self._watchdog = QTimer(self)
        self._watchdog.setInterval(100)
        self._watchdog.timeout.connect(self._check_deadline)

    def start(self, device_id: str | None = None, *, source_rate: int = 2000) -> bool:
        """Schedule opening; the opened signal confirms success later.

        Args:
            device_id: Hex Qt output identifier or None for system default.
            source_rate: Microphone samples per second (2000/4000).

        Returns:
            True when the request is scheduled, not when the device is ready.
        """
        if source_rate not in (2000, 4000):
            raise ValueError("Unsupported microphone rate.")
        self._source_rate = source_rate
        return self._launch({"cmd": "start", "device": device_id, "source_rate": source_rate}, "opening audio")

    def outputs(self) -> bool:
        """Schedule enumeration and return results through outputs_ready."""
        return self._launch({"cmd": "outputs"}, "listing audio outputs")

    def _launch(self, request: dict, mode: str) -> bool:
        """Start a fixed local helper asynchronously, without a shell or waits."""
        self.stop()
        self._mode, self._stage = mode, mode
        self._started_at = self._last_heartbeat = time.monotonic()
        self._input = self._stderr = b""
        command = self._command
        if command is None:
            command = ((sys.executable, "--orc-audio-worker") if getattr(sys, "frozen", False)
                       else (sys.executable, "-u", "-m",
                             "tiresias_workstation.presentation.orc_audio_worker"))
        # Application ownership retains a killed child until its exit event,
        # even when the page is destroyed first. QProcess destruction can wait.
        process = QProcess(QCoreApplication.instance())
        self._process = process
        environment = QProcessEnvironment.systemEnvironment()
        if not getattr(sys, "frozen", False):
            source = str(Path(__file__).resolve().parents[2])
            environment.insert("PYTHONPATH", source + os.pathsep + environment.value("PYTHONPATH"))
        environment.insert("PYTHONUNBUFFERED", "1")
        process.setProcessEnvironment(environment)
        process.setProgram(command[0])
        process.setArguments(list(command[1:]))
        process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        process.started.connect(lambda: self._started(process, request))
        process.readyReadStandardOutput.connect(lambda: self._read(process))
        process.readyReadStandardError.connect(lambda: self._read_errors(process))
        process.errorOccurred.connect(lambda error: self._process_error(process, error))
        process.stateChanged.connect(lambda state: self._process_state(process, state))
        process.finished.connect(lambda code, _status: self._finished(process, code))
        self._watchdog.start()
        process.start()
        return True

    def _started(self, process: QProcess, request: dict) -> None:
        """Cancel a late launch or send its initial bounded command."""
        if process is self._process:
            self._send(request)
        else:
            process.kill()

    def _send(self, message: dict) -> bool:
        """Queue a small write in Qt; never wait for the helper to read it."""
        process = self._process
        if process is None:
            return False
        encoded = (json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8")
        if len(encoded) > MAX_MESSAGE_BYTES or process.bytesToWrite() > MAX_MESSAGE_BYTES:
            self._fail("Audio helper input exceeded its bounded queue.")
            return False
        if process.write(encoded) != len(encoded):
            self._fail("Could not send samples to the audio helper.")
            return False
        return True

    def feed(self, samples: tuple[int, ...]) -> None:
        """Keep at most 200 ms and one unacknowledged chunk outside the child.

        Args:
            samples: Signed PCM8 samples, or empty to retry pending data.
        """
        if self._ready:
            self._pending = (self._pending + samples)[-(self._source_rate // 5):]
            self._send_pending()

    def _send_pending(self) -> None:
        """Bound the GUI/IPC queue even when a native audio call never returns."""
        if not self._ready or self._inflight is not None or not self._pending:
            return
        if not math.isfinite(self.gain) or not 0 < self.gain <= 16:
            self._fail("Listen gain must be greater than zero and at most 16.")
            return
        samples, self._pending = self._pending, ()
        self._sequence += 1
        self._inflight, self._sent_at = self._sequence, time.monotonic()
        self._send({"cmd": "feed", "id": self._sequence, "samples": samples, "gain": self.gain})

    def _read(self, process: QProcess) -> None:
        """Handle only the active child's bounded newline-delimited messages."""
        data = bytes(process.readAllStandardOutput())
        if process is not self._process:
            return
        self._input += data
        if len(self._input) > MAX_MESSAGE_BYTES * 8:
            self._fail("Audio helper returned oversized data.")
            return
        while b"\n" in self._input and process is self._process:
            line, self._input = self._input.split(b"\n", 1)
            try:
                if len(line) > MAX_MESSAGE_BYTES:
                    raise ValueError("oversized message")
                message = json.loads(line)
                if not isinstance(message, dict):
                    raise ValueError("expected an event")
                self._message(message)
            except (ValueError, TypeError, KeyError):
                self._fail("Invalid response from the audio helper.")
                return
        if len(self._input) > MAX_MESSAGE_BYTES:
            self._fail("Audio helper returned an oversized message.")

    def _message(self, message: dict) -> None:
        """Apply events without reviving a cancelled audio session."""
        event = message.get("event")
        if event == "progress":
            self._stage = str(message["message"])[:240]
        elif event == "opened":
            self._ready = True
            self._mode = "playing audio"
            self._last_heartbeat = time.monotonic()
            self.opened.emit(str(message["message"]))
        elif event == "heartbeat":
            self._last_heartbeat = time.monotonic()
        elif event == "ack":
            if message.get("id") == self._inflight:
                self._inflight = None
                self._send_pending()
        elif event == "outputs":
            outputs = message["outputs"]
            if (not isinstance(outputs, list) or len(outputs) > 128
                    or any(not isinstance(pair, list) or len(pair) != 2
                           or not all(isinstance(v, str) for v in pair) for pair in outputs)):
                raise ValueError("invalid device list")
            self.stop()
            self.outputs_ready.emit(outputs)
        elif event == "error":
            self._fail(str(message["message"]))
        else:
            raise ValueError("unknown event")

    def _read_errors(self, process: QProcess) -> None:
        """Drain stderr so diagnostic output cannot block the child's pipe."""
        data = bytes(process.readAllStandardError())
        if process is self._process:
            self._stderr = (self._stderr + data)[-2048:]

    def _check_deadline(self) -> None:
        """Terminate only the audio child when its driver stops responding."""
        if self._process is None:
            return
        now = time.monotonic()
        if not self._ready and now - self._started_at > self._startup_timeout:
            self._fail(f"Audio timed out while {self._stage}. Try another output; BLE is still running.")
        elif self._ready and (now - self._last_heartbeat > self._heartbeat_timeout
                              or self._inflight is not None
                              and now - self._sent_at > self._heartbeat_timeout):
            self._fail("Audio output stopped responding. Listen was cancelled; BLE is still running.")

    def _process_error(self, process: QProcess, _error) -> None:
        """Ignore intentionally killed children; report active launch failures."""
        if process is self._process:
            self._fail("Audio helper: " + process.errorString())
        elif process.state() == QProcess.ProcessState.NotRunning:
            self._retired.discard(process)
            process.deleteLater()

    def _process_state(self, process: QProcess, state) -> None:
        """Release cancelled launches even when Qt emits no finished signal.

        FailedToStart can arrive while state is still Starting. Its subsequent
        NotRunning transition is the safe point to delete that QProcess.
        """
        if state == QProcess.ProcessState.NotRunning and process in self._retired:
            self._retired.discard(process)
            process.deleteLater()

    def _finished(self, process: QProcess, code: int) -> None:
        """Release children and report unexpected exits from the active one."""
        if process is self._process:
            detail = self._stderr.decode("utf-8", errors="replace").strip()[-400:]
            self._fail(f"Audio helper exited ({code}). {detail}".strip())
        self._retired.discard(process)
        process.deleteLater()

    def _fail(self, message: str) -> None:
        """Detach the failed child before notifying UI listeners."""
        self.stop()
        self.failed.emit(message)

    def stop(self) -> None:
        """Cancel immediately without calling native audio reset on the GUI."""
        self._watchdog.stop()
        process, self._process = self._process, None
        self._ready = False
        self._pending, self._inflight = (), None
        self._input = b""
        if process is not None:
            if process.state() == QProcess.ProcessState.NotRunning:
                process.deleteLater()
            else:
                self._retired.add(process)
                process.kill()
