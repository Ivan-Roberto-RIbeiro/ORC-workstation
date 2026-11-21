"""Model stalled Qt process I/O without touching audio hardware or OS pipes."""

import json

from PySide6.QtCore import QObject, QProcess, QTimer, Signal


class FakeProcess(QObject):
    """Drive the supervisor through Qt signals, including FailedToStart ordering."""

    ProcessState = QProcess.ProcessState
    ProcessChannelMode = QProcess.ProcessChannelMode
    ProcessError = QProcess.ProcessError
    started = Signal()
    readyReadStandardOutput = Signal()
    readyReadStandardError = Signal()
    errorOccurred = Signal(object)
    stateChanged = Signal(object)
    finished = Signal(int, object)

    def __init__(self, parent=None):
        """Create an idle fake whose timers belong to the same Qt event loop."""
        super().__init__(parent)
        self._state = self.ProcessState.NotRunning
        self._program, self._arguments, self._output = "", [], b""
        self._launch = QTimer(self)
        self._launch.setSingleShot(True)
        self._launch.timeout.connect(self._begin)
        self._heartbeat = QTimer(self)
        self._heartbeat.setInterval(50)
        self._heartbeat.timeout.connect(lambda: self._emit({"event": "heartbeat"}))

    def setProgram(self, value):
        """Keep the fixed executable for command assertions."""
        self._program = value

    def program(self):
        """Return the selected executable."""
        return self._program

    def setArguments(self, value):
        """Keep arguments and the requested failure scenario."""
        self._arguments = value

    def arguments(self):
        """Return the selected arguments."""
        return self._arguments

    def setProcessEnvironment(self, value):
        """Accept environment configuration without changing the test process."""

    def setProcessChannelMode(self, value):
        """Accept separate output channels; test output is always framed."""

    def state(self):
        """Report the modeled process lifecycle."""
        return self._state

    def start(self):
        """Schedule startup on a later Qt turn."""
        self._state = self.ProcessState.Starting
        self.stateChanged.emit(self._state)
        self._launch.start(0)

    def _begin(self):
        """Reproduce Qt's launch signals, including errors before NotRunning."""
        if "missing-audio-helper" in self._program:
            self.errorOccurred.emit(self.ProcessError.FailedToStart)
            self._state = self.ProcessState.NotRunning
            self.stateChanged.emit(self._state)
            return
        self._state = self.ProcessState.Running
        self.stateChanged.emit(self._state)
        self.started.emit()

    def _emit(self, value):
        """Deliver a framed worker event to the real supervisor decoder."""
        self._output += json.dumps(value).encode() + b"\n"
        self.readyReadStandardOutput.emit()

    def write(self, data):
        """Model acknowledgment, stalled opening/writes, crash and bad framing."""
        message = json.loads(data)
        mode = self._arguments[-1] if self._arguments else "success"
        if mode == "crash":
            self._state = self.ProcessState.NotRunning
            self.stateChanged.emit(self._state)
            self.finished.emit(7, None)
        elif mode == "invalid":
            self._output += b"not-json\n"
            self.readyReadStandardOutput.emit()
        elif message["cmd"] in ("start", "outputs"):
            self._emit({"event": "progress", "message": "fake native open"})
            if mode != "hang-open":
                if message["cmd"] == "outputs":
                    self._emit({"event": "outputs", "outputs": [["61", "Fake speakers"]]})
                else:
                    self._heartbeat.start()
                    self._emit({"event": "opened", "message": "Fake speakers"})
        elif message["cmd"] == "feed":
            if mode == "hang-feed":
                self._heartbeat.stop()
            elif mode != "no-ack":
                self._emit({"event": "ack", "id": message["id"]})
        return len(data)

    def bytesToWrite(self):
        """Report drained IPC so tests isolate the supervisor's acknowledgment cap."""
        return 0

    def readAllStandardOutput(self):
        """Consume the framed output buffer."""
        result, self._output = self._output, b""
        return result

    def readAllStandardError(self):
        """Return no native diagnostics in the deterministic simulation."""
        return b""

    def errorString(self):
        """Describe a modeled launch failure."""
        return "fake helper could not start"

    def kill(self):
        """Cancel only the modeled helper and emit its exit asynchronously."""
        self._launch.stop()
        self._heartbeat.stop()
        # A failed start has no finished signal, matching real Qt.
        if "missing-audio-helper" in self._program:
            return
        self._state = self.ProcessState.NotRunning
        self.stateChanged.emit(self._state)
        self.finished.emit(-1, None)
