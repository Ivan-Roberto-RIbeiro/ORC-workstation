"""Filter sEMG samples for display, independent of Qt and of the transport.

The filter works on copies of the live plot window. Captured data, recordings
and what the DK samples or transmits are never changed.
"""

from collections.abc import Callable
import logging
import math
import threading

_LOG = logging.getLogger(__name__)

FILTER_ORDER = 4
# The upper edge must stay strictly below Nyquist for the filter design.
NYQUIST_MARGIN_HZ = 1
NOTCH_HZ = 60
# Quality factor 30 gives a 2 Hz wide rejection at -3 dB.
NOTCH_Q = 30
# The notch rings for about half a second after a cold start, so each run is primed
# with its first tenth of a second (six mains periods) repeated for one second.
PRIME_REPEATS = 10
# Offline mains removal: high-pass for the offset left by clipped hum, and the
# width in Hz of the notch at every harmonic.
MAINS_HIGHPASS_HZ = 20
MAINS_NOTCH_WIDTH_HZ = 2
# RMS gate, same values as semg_filter.h in the test-mode firmware.
GATE_WINDOW_MS = 100
GATE_HOLD_MS = 100


class LibraryLoader:
    """Run one slow library import on a background thread, at most once.

    ``request`` and ``wait`` are meant to be called from a single thread.
    """

    def __init__(self, load: Callable[[], None]) -> None:
        """Keep the import to run; nothing starts until the first request.

        Args:
            load: Performs the import. It runs on the background thread.
        """
        self._load = load
        self._thread: threading.Thread | None = None
        self._loaded = threading.Event()

    def request(self) -> str:
        """Start the import if needed and report its state without blocking.

        Returns:
            ``"ready"``, ``"loading"`` or ``"failed"``. A failed import is not retried.
        """
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="orc-semg-filter-load", daemon=True)
            self._thread.start()
        if self._loaded.is_set():
            return "ready"
        return "loading" if self._thread.is_alive() else "failed"

    def wait(self, timeout: float) -> None:
        """Block for up to ``timeout`` seconds until a started import ends."""
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self) -> None:
        """Import on the background thread and record success."""
        try:
            self._load()
        except Exception:
            _LOG.exception("could not load the sEMG filter library")
            return
        self._loaded.set()


def _import_scipy_signal() -> None:
    """Import the filter design routines, which takes a few seconds the first time."""
    import scipy.signal  # noqa: F401


SCIPY_LOADER = LibraryLoader(_import_scipy_signal)


def effective_band(rate_hz: int, low_hz: int, high_hz: int) -> tuple[int, int] | None:
    """Limit a requested band to what the sample rate can represent.

    Args:
        rate_hz: Sample rate of the channel in Hz.
        low_hz: Requested lower cut-off in Hz.
        high_hz: Requested upper cut-off in Hz.

    Returns:
        ``(low, high)`` in Hz, with ``high`` lowered to just below Nyquist when
        needed, or ``None`` when no band remains.
    """
    high = min(high_hz, math.ceil(rate_hz / 2) - NYQUIST_MARGIN_HZ)
    return (low_hz, high) if 0 < low_hz < high else None


def bandpass_samples(samples: tuple[float, ...], rate_hz: int, low_hz: int,
                     high_hz: int) -> tuple[float, ...]:
    """Apply only the band-pass of :func:`filter_samples`.

    Raises:
        ValueError: If the band does not satisfy ``0 < low < high < rate / 2``.
    """
    return filter_samples(samples, rate_hz, band=(low_hz, high_hz))


def filter_samples(samples: tuple[float, ...], rate_hz: int, *, band: tuple[int, int] | None = None,
                   notch: bool = False) -> tuple[float, ...]:
    """Apply a causal Butterworth band-pass and/or a 60 Hz notch to a window.

    The band-pass has an order 4 prototype. NaN values mark missing data. They
    are preserved, and each contiguous run is filtered on its own, started in the
    steady state of its first sample so that an electrode offset does not produce
    a start-up spike. With the notch, a run of at least 0.1 s is also primed so
    that mains hum is already rejected at its first sample.

    Args:
        samples: One channel in PCM units, oldest first.
        rate_hz: Sample rate in Hz.
        band: ``(low, high)`` cut-offs in Hz, or ``None`` for no band-pass.
        notch: Reject ``NOTCH_HZ``. Harmonics are not affected.

    Returns:
        Filtered samples with the same length and gap positions. ``samples``
        itself is returned when neither stage is requested.

    Raises:
        ValueError: If the band does not satisfy ``0 < low < high < rate / 2``,
            or the rate cannot represent the notch frequency.
    """
    if band is not None and not 0 < band[0] < band[1] < rate_hz / 2:
        raise ValueError("Banda inválida para a taxa de amostragem do sEMG.")
    if notch and rate_hz <= 2 * NOTCH_HZ:
        raise ValueError("A taxa de amostragem do sEMG não comporta o notch de 60 Hz.")
    if band is None and not notch:
        return samples
    if not samples:
        return ()
    # Imported on first use: scipy is slow to load. GUI callers wait for SCIPY_LOADER first.
    import numpy as np
    from scipy.signal import butter, iirnotch, sosfilt, sosfilt_zi, tf2sos

    stages = []
    if band is not None:
        stages.append(butter(FILTER_ORDER, band, "bandpass", fs=rate_hz, output="sos"))
    if notch:
        stages.append(tf2sos(*iirnotch(NOTCH_HZ, NOTCH_Q, fs=rate_hz)))
    sos = np.vstack(stages)
    steady = sosfilt_zi(sos)
    prime = rate_hz // 10 if notch else 0
    data = np.asarray(samples, dtype=np.float64)
    output = np.full(data.shape, np.nan)
    valid = np.concatenate(([False], np.isfinite(data), [False]))
    edges = np.flatnonzero(valid[1:] != valid[:-1])
    for start, end in zip(edges[::2], edges[1::2]):
        run = data[start:end]
        lead = np.tile(run[:prime], PRIME_REPEATS) if prime and len(run) >= prime else run[:0]
        padded = np.concatenate((lead, run))
        filtered, _ = sosfilt(sos, padded, zi=steady * padded[0])
        output[start:end] = filtered[len(lead):]
    return tuple(output.tolist())


def rms_gate(samples: tuple[float, ...], rate_hz: int, threshold: float) -> tuple[float, ...]:
    """Zero the samples while the recent RMS stays at or below a threshold.

    The RMS covers the last ``GATE_WINDOW_MS`` (causal; samples before a run
    count as zero, so the gate starts closed). Once open it stays open for
    ``GATE_HOLD_MS`` after the RMS falls back. Weak activity below the threshold
    is removed together with the noise, and so is the onset of a burst until the
    window RMS crosses the threshold.

    Args:
        samples: One channel, oldest first; NaN marks gaps and restarts the gate.
        rate_hz: Sample rate in Hz.
        threshold: RMS in the units of ``samples``, greater than zero.

    Returns:
        Gated samples with the same length and gap positions.

    Raises:
        ValueError: If the threshold is not positive.
    """
    if not threshold > 0:
        raise ValueError("O limiar do gate sEMG deve ser maior que zero.")
    window = max(1, rate_hz * GATE_WINDOW_MS // 1000)
    hold_samples = rate_hz * GATE_HOLD_MS // 1000
    limit = float(threshold) * float(threshold) * window
    squares = [0.0] * window
    total, index, hold = 0.0, 0, 0
    output = []
    for value in samples:
        if not math.isfinite(value):
            squares = [0.0] * window
            total, index, hold = 0.0, 0, 0
            output.append(value)
            continue
        square = value * value
        total += square - squares[index]
        squares[index] = square
        index = (index + 1) % window
        if total > limit:
            hold = hold_samples
            output.append(value)
        elif hold:
            hold -= 1
            output.append(value)
        else:
            output.append(0.0)
    return tuple(output)


def remove_mains(signal, rate_hz: int, limit_hz: float):
    """Remove offset, 60 Hz and its harmonics from a complete recording.

    A clipped mains wave spreads over every harmonic, so one notch is placed at
    each multiple of ``NOTCH_HZ`` below ``limit_hz``, after a 20 Hz high-pass. The
    filtering runs forwards and backwards (no phase shift), with transients of a
    few tenths of a second at both ends. It cannot restore what clipping erased.

    Args:
        signal: 1D array of finite samples; it is not modified.
        rate_hz: Sample rate of ``signal`` in Hz.
        limit_hz: Highest frequency to treat, normally half the capture rate.

    Returns:
        A new ``float32`` array of the same length.
    """
    import numpy as np
    from scipy.signal import butter, iirnotch, sosfiltfilt, tf2sos

    data = np.asarray(signal, dtype=np.float64)
    if len(data) < 2:
        return np.zeros(len(data), dtype=np.float32)
    top = min(limit_hz, rate_hz / 2) - NYQUIST_MARGIN_HZ
    stages = [butter(FILTER_ORDER, MAINS_HIGHPASS_HZ, "highpass", fs=rate_hz, output="sos")]
    for hz in range(NOTCH_HZ, int(top) + 1, NOTCH_HZ):
        stages.append(tf2sos(*iirnotch(hz, hz / MAINS_NOTCH_WIDTH_HZ, fs=rate_hz)))
    padding = min(len(data) - 1, rate_hz)
    return sosfiltfilt(np.vstack(stages), data, padlen=padding).astype(np.float32)
