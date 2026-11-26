"""Play a recording's microphone and publish the matching time cursor.

This module belongs to the presentation layer. It paces samples into the
:class:`~tiresias_workstation.presentation.orc_audio.OrcAudio` helper process, so
no native audio call ever runs on the Qt UI thread, and derives the cursor
position from a monotonic clock that starts when the output device opens.
"""

from __future__ import annotations

import math
import time

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal, Slot
from scipy.signal import resample_poly

from tiresias_workstation.presentation.orc_audio import OrcAudio

# Sample rates in Hz accepted by the audio helper.
PLAYBACK_RATES_HZ = (2000, 4000)
TICK_MS = 20
# Seconds of audio sent ahead of the cursor to absorb timer jitter.
LEAD_S = 0.1
# Seconds the helper is kept alive after the last sample so its buffer can drain.
TAIL_S = 0.15


def playback_pcm8(mic: np.ndarray, rate_hz: int, bits: int) -> tuple[np.ndarray, int]:
    """Convert a recorded microphone channel to the format the audio helper plays.

    Args:
        mic: Microphone samples in the integer units of the recording.
        rate_hz: Sample rate of ``mic`` in Hz.
        bits: Microphone resolution of the recording in bits.

    Returns:
        Signed PCM8 samples and their rate in Hz (2000 or 4000). Other input
        rates are resampled to 4000 Hz.
    """
    values = np.asarray(mic, dtype=np.float64) / float(2 ** max(0, bits - 8))
    rate = int(rate_hz)
    if rate not in PLAYBACK_RATES_HZ:
        target = PLAYBACK_RATES_HZ[-1]
        divisor = math.gcd(target, rate)
        values = resample_poly(values, target // divisor, rate // divisor)
        rate = target
    return np.clip(np.rint(values), -128, 127).astype(np.int8), rate


class OrcPlayback(QObject):
    """Drive one microphone playback and its time cursor.

    Signals:
        position_changed(float): Recording time in seconds, emitted when playback
            starts and on every timer tick (about every 20 ms) while it runs.
        playing_changed(bool): ``True`` when playback starts, ``False`` when it is
            stopped or reaches the end.
        message(str): Status text about opening the device or an audio failure.
    """

    position_changed = Signal(float)
    playing_changed = Signal(bool)
    message = Signal(str)

    def __init__(self, parent: QObject | None = None, *, audio: QObject | None = None,
                 clock=None) -> None:
        """Create an idle player; no audio device is opened until :meth:`play`.

        Args:
            parent: Qt lifetime owner.
            audio: Audio supervisor replacing :class:`OrcAudio` in tests.
            clock: Monotonic time source in seconds replacing ``time.monotonic``.
        """
        super().__init__(parent)
        self._audio = audio if audio is not None else OrcAudio(self)
        self._clock = clock if clock is not None else time.monotonic
        self._samples = np.zeros(0, dtype=np.int8)
        self._rate = PLAYBACK_RATES_HZ[0]
        self._origin_s = self._start_s = self._end_s = self.position_s = 0.0
        self._sent = 0
        self._started_at: float | None = None
        self._silent = False
        self.is_playing = False
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self.tick)
        self._audio.opened.connect(self._on_opened)
        self._audio.failed.connect(self._on_failed)

    def set_gain(self, gain: float) -> None:
        """Set the listening volume multiplier (1 to 16); the recording is unchanged."""
        self._audio.gain = float(gain)

    def play(self, samples: np.ndarray, rate_hz: int, start_s: float, end_s: float, *,
             origin_s: float = 0.0) -> None:
        """Play ``[start_s, end_s]`` of a recording.

        Args:
            samples: Signed PCM8 samples of the whole recording.
            rate_hz: Sample rate in Hz, 2000 or 4000.
            start_s: First recording time to play, in seconds.
            end_s: Recording time at which to stop, in seconds.
            origin_s: Recording time of ``samples[0]``, in seconds.
        """
        self.stop()
        self._samples, self._rate = samples, rate_hz
        self._origin_s, self._start_s, self._end_s = origin_s, start_s, end_s
        self._sent = max(0, int(round((start_s - origin_s) * rate_hz)))
        self._started_at, self._silent = None, False
        self.position_s = start_s
        self.is_playing = True
        self.playing_changed.emit(True)
        self.position_changed.emit(start_s)
        self.message.emit("Abrindo o áudio…")
        self._timer.start()
        self._audio.start(source_rate=rate_hz)

    @Slot()
    def stop(self) -> None:
        """Stop sound and cursor, keeping :attr:`position_s` where playback was."""
        if not self.is_playing:
            return
        self.is_playing = False
        self._timer.stop()
        self._audio.stop()
        self.playing_changed.emit(False)

    @Slot()
    def tick(self) -> None:
        """Send the samples that are due and advance the cursor."""
        if not self.is_playing or self._started_at is None:
            return
        target = self._start_s + (self._clock() - self._started_at)
        if not self._silent:
            self._feed_until(min(target + LEAD_S, self._end_s))
        self.position_s = min(target, self._end_s)
        self.position_changed.emit(self.position_s)
        if target >= self._end_s + (0.0 if self._silent else TAIL_S):
            self.stop()

    def _feed_until(self, time_s: float) -> None:
        """Send at most one 200 ms chunk, dropping older audio after a UI stall."""
        stop = min(len(self._samples), int(round((time_s - self._origin_s) * self._rate)))
        if stop <= self._sent:
            return
        first = max(self._sent, stop - self._rate // 5)
        self._sent = stop
        self._audio.feed(tuple(self._samples[first:stop].tolist()))

    @Slot(str)
    def _on_opened(self, device: str) -> None:
        """Start the clock only now, so opening the device skips no audio."""
        if self.is_playing and self._started_at is None:
            self._started_at = self._clock()
            self.message.emit(f"Tocando o microfone em {device}.")

    @Slot(str)
    def _on_failed(self, reason: str) -> None:
        """Continue with a silent cursor and report why there is no sound."""
        if not self.is_playing:
            return
        self._silent = True
        self._started_at = self._clock() - (self.position_s - self._start_s)
        self.message.emit(f"Sem som, apenas o cursor: {reason}")
