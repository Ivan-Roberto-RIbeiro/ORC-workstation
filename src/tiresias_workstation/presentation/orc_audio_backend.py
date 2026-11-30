"""Own Qt Multimedia devices only inside the disposable ORC audio process."""

import math
import struct
import time

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal

from tiresias_workstation.domain.orc import MIC_RATE_HZ

# Interpolation filter: source samples used on each side of an output frame. The
# delay equals this count (8 ms at 2000 Hz, 4 ms at 4000 Hz).
HALF_TAPS = 16
# Passband edge as a fraction of the source Nyquist frequency.
CUTOFF = 0.95
KAISER_BETA = 6.0


class PcmEncoder:
    """Convert signed PCM8 to a device format without drift between packets."""

    def __init__(self, rate: int, channels: int, sample_format: str = "Int16", *, source_rate: int = MIC_RATE_HZ) -> None:
        """Configure band-limited conversion, including 44.1 kHz outputs.

        Args:
            rate: Output frames per second, at least the source rate.
            channels: Output channel count; the mono source is duplicated.
            sample_format: Qt PCM type name: UInt8, Int16, Int32 or Float.
            source_rate: ORC microphone rate, 2000 or 4000 Hz.

        Raises:
            ValueError: If a format is outside the supported playback bounds.
        """
        if source_rate not in (2000, 4000) or not source_rate <= rate <= 192000 or not 1 <= channels <= 8:
            raise ValueError("Unsupported playback rate or channel count.")
        formats = {"UInt8": "B", "Int16": "h", "Int32": "i", "Float": "f"}
        if sample_format not in formats:
            raise ValueError("Unsupported playback sample format.")
        self.source_rate = source_rate
        self.rate, self.channels, self.sample_format = rate, channels, sample_format
        self.frame_bytes = struct.calcsize("<" + formats[sample_format]) * channels
        # Output frame m sits at source position m * source_rate / rate. Only
        # rate / gcd distinct fractions occur, so their filters are tabulated.
        self._step = math.gcd(rate, source_rate)
        fractions = np.arange(rate // self._step) / (rate // self._step)
        offsets = fractions[:, None] + np.arange(HALF_TAPS - 1, -HALF_TAPS - 1, -1)[None, :]
        window = np.i0(KAISER_BETA * np.sqrt(np.clip(1.0 - (offsets / HALF_TAPS) ** 2, 0.0, 1.0)))
        taps = np.sinc(CUTOFF * offsets) * window
        # Unity gain at 0 Hz, so a held level is reproduced exactly.
        self._taps = taps / taps.sum(axis=1, keepdims=True)
        self._history = np.zeros(2 * HALF_TAPS)
        self._received = self._produced = 0

    def encode(self, samples: tuple[int, ...], gain: float = 1.0) -> bytes:
        """Convert a chunk, interpolating continuously across calls.

        Args:
            samples: Signed PCM8 microphone values.
            gain: Local monitoring multiplier; clipped to the output PCM range.

        Returns:
            Interleaved device PCM bytes, delayed by ``HALF_TAPS`` source samples.
            This does not modify recorded data.
        """
        if not math.isfinite(gain) or not 0 < gain <= 16:
            raise ValueError("Listen gain must be greater than zero and at most 16.")
        if not len(samples):
            return b""
        signal = np.concatenate([self._history, np.asarray(samples, dtype=np.float64)])
        # Source index of signal[0], counted from the first sample ever received.
        first = self._received - len(self._history)
        self._received += len(samples)
        # Integer positions keep the result independent of how input is chunked.
        end = self._received * self.rate // self.source_rate
        position = np.arange(self._produced, end, dtype=np.int64) * self.source_rate
        self._produced = end
        base, remainder = np.divmod(position, self.rate)
        start = base - 2 * HALF_TAPS + 1 - first
        window = signal[start[:, None] + np.arange(2 * HALF_TAPS)[None, :]]
        values = (window * self._taps[remainder // self._step]).sum(axis=1)
        self._history = signal[-len(self._history):]
        values = np.clip(values * gain / 128.0, -1.0, 1.0)
        return self._pack_frames(values)

    def _pack_frames(self, values: np.ndarray) -> bytes:
        """Convert mono values in -1..1 to interleaved frames of the device format."""
        if self.sample_format == "Float":
            encoded = values.astype("<f4")
        elif self.sample_format == "Int16":
            encoded = np.clip(np.rint(values * 32768), -32768, 32767).astype("<i2")
        elif self.sample_format == "Int32":
            encoded = np.clip(np.rint(values * 2147483648), -2147483648, 2147483647).astype("<i4")
        else:
            encoded = np.clip(np.rint(values * 128) + 128, 0, 255).astype("u1")
        return np.repeat(encoded, self.channels).tobytes()


def playback_bytes(samples: tuple[int, ...], rate: int, channels: int) -> bytes:
    """Convert one standalone PCM8 block to little-endian PCM16.

    Args:
        samples: Signed microphone samples at 2000 Hz.
        rate: Output frames per second.
        channels: Number of output channels receiving the same mono signal.

    Returns:
        Converted PCM16 bytes. Continuous playback uses a persistent encoder.
    """
    return PcmEncoder(rate, channels).encode(samples)


class QtAudioBackend(QObject):
    """Own the child-process audio sink; never construct it in the GUI process.

    Signals:
        failed(str): Reports the device and failure, including asynchronous errors.
        opened(str): Describes the successfully opened device and PCM format.
        progress(str): Identifies the current potentially blocking native call.
    """

    failed = Signal(str)
    opened = Signal(str)
    progress = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        """Keep all device resources unopened until the user requests audio."""
        super().__init__(parent)
        self._sink = self._output = self._encoder = None
        self._pending = b""
        self._device_name = ""
        self._last_progress = 0.0
        self.gain = 1.0

    @staticmethod
    def outputs() -> list[tuple[str, str]]:
        """Read output identifiers/descriptions without opening a sound stream."""
        from PySide6.QtMultimedia import QMediaDevices

        return [(bytes(d.id()).hex(), d.description()) for d in QMediaDevices.audioOutputs()]

    def start(self, device_id: str | None = None, *, source_rate: int = MIC_RATE_HZ) -> bool:
        """Open the preferred native format, then try supported PCM fallbacks.

        Args:
            device_id: Hex Qt output identifier, or None for the current default.
            source_rate: ORC microphone rate, 2000 or 4000 Hz.

        Returns:
            Whether a writable sink opened successfully; failures emit details.
        """
        self.stop()
        self.progress.emit("loading Qt Multimedia")
        from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices, QtAudio

        self.progress.emit("querying audio outputs")
        device = QMediaDevices.defaultAudioOutput()
        if device_id:
            device = next((d for d in QMediaDevices.audioOutputs()
                           if bytes(d.id()).hex() == device_id), None)
        if device is None or device.isNull():
            self.failed.emit("Audio output unavailable. Refresh outputs and select your speakers.")
            return False
        self._device_name = device.description()
        preferred = device.preferredFormat()
        candidates = [preferred]
        # Windows may advertise Int16 yet only open reliably in the native
        # shared-mode mix format (commonly Float/stereo). Try that format first.
        for rate in dict.fromkeys((preferred.sampleRate(), 48000, 44100, 16000, 8000)):
            for channels in dict.fromkeys((preferred.channelCount(), 2, 1)):
                for kind in (QAudioFormat.SampleFormat.Float, QAudioFormat.SampleFormat.Int16):
                    fmt = QAudioFormat()
                    fmt.setSampleRate(rate)
                    fmt.setChannelCount(channels)
                    fmt.setSampleFormat(kind)
                    candidates.append(fmt)
        tried = set()
        last_error = "no supported PCM format"
        for fmt in candidates:
            key = fmt.sampleRate(), fmt.channelCount(), fmt.sampleFormat().name
            if key in tried:
                continue
            tried.add(key)
            try:
                encoder = PcmEncoder(*key, source_rate=source_rate)
                if not device.isFormatSupported(fmt):
                    continue
                self.progress.emit(f"opening {self._device_name}: {key[0]} Hz / {key[1]} ch / {key[2]}")
                self._sink = QAudioSink(device, fmt, self)
                self._sink.setBufferSize(encoder.rate * encoder.frame_bytes // 10)
                self._sink.setVolume(1.0)
                self._output = self._sink.start()
                # Some PySide versions expose distinct QAudio/QtAudio enums:
                # identical NoError/IdleState values compare unequal across them.
                # Normalize both getters using Qt's stable numeric enum values.
                error = QtAudio.Error(self._sink.error().value)
                state = QtAudio.State(self._sink.state().value)
                writable = self._output is not None and self._output.isWritable()
                if (writable and error == QtAudio.Error.NoError
                        and state in (QtAudio.State.IdleState, QtAudio.State.ActiveState)):
                    self._encoder = encoder
                    self._last_progress = time.monotonic()
                    self._sink.stateChanged.connect(self._state_changed)
                    self.opened.emit(f"{self._device_name} · {key[0]} Hz · {key[1]} ch · {key[2]}")
                    return True
                last_error = (error.name if error != QtAudio.Error.NoError else
                              f"output not ready (state={state.name}, writable={writable})")
            except (RuntimeError, ValueError, OSError) as error:
                last_error = str(error)
            self.stop()
        self.failed.emit(f"Could not open {self._device_name}: {last_error}. "
                         "Check Windows sound output or select another output.")
        return False

    def _state_changed(self, _state) -> None:
        """Defer error handling until Qt finishes its state-change callback."""
        QTimer.singleShot(0, self._check_state)

    def _check_state(self) -> bool:
        """Report stopped/error sinks even when no new BLE samples arrive."""
        if self._sink is None:
            return False
        from PySide6.QtMultimedia import QtAudio

        error = QtAudio.Error(self._sink.error().value)
        if error not in (QtAudio.Error.NoError, QtAudio.Error.UnderrunError):
            self._fail(f"{self._device_name}: {error.name}. Select Listen to retry.")
            return False
        state = QtAudio.State(self._sink.state().value)
        if state == QtAudio.State.StoppedState:
            self._fail(f"{self._device_name}: audio output stopped. Select Listen to retry.")
            return False
        if state == QtAudio.State.SuspendedState:
            self._sink.resume()
        return True

    def feed(self, samples: tuple[int, ...]) -> None:
        """Drain bounded audio on the child timer, including partial writes.

        Args:
            samples: New signed PCM8 data, or empty to retry pending bytes.
        """
        if not self._check_state() or self._output is None:
            return
        try:
            if samples:
                encoded = self._encoder.encode(samples, self.gain)
                cap = self._encoder.rate * self._encoder.frame_bytes // 5
                cap -= cap % self._encoder.frame_bytes
                if not self._pending:
                    self._last_progress = time.monotonic()
                self._pending = (self._pending + encoded)[-cap:]
            writable = min(len(self._pending), self._sink.bytesFree())
            writable -= writable % self._encoder.frame_bytes
            if writable:
                written = self._output.write(self._pending[:writable])
                if written < 0:
                    self._fail(f"{self._device_name}: audio write failed.")
                    return
                if written > 0:
                    self._pending = self._pending[written:]
                    self._last_progress = time.monotonic()
            if self._pending and time.monotonic() - self._last_progress > 1:
                self._fail(f"{self._device_name}: audio output is not accepting samples.")
        except (RuntimeError, ValueError, OSError) as error:
            self._fail(f"{self._device_name}: {error}")

    def _fail(self, message: str) -> None:
        """Release the sink before notifying UI listeners, avoiding reentry."""
        self.stop()
        self.failed.emit(message)

    def stop(self) -> None:
        """Discard pending sound immediately without changing BLE or recordings."""
        sink, self._sink = self._sink, None
        self._output = self._encoder = None
        self._pending = b""
        if sink is not None:
            sink.reset()
            sink.deleteLater()
