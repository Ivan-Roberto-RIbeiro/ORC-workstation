"""Field diagnostics: a persistent log, stall detection and crash stacks.

The workstation starts without a console (``pythonw``), so a freeze or a
native crash used to leave no trace. This module, installed by ``main.py``,
writes to ``%LOCALAPPDATA%\\ORC-workstation``:

* ``orc_diag.log``: timestamped lines from every ``tiresias_workstation``
  logger (connections, link losses with their reason, recordings, errors),
  slow garbage collections, and a dump of every thread's Python stack whenever
  a watched thread stops responding;
* ``orc_crash.log``: written by :mod:`faulthandler` on a native crash, and
  when the GUI thread blocks while holding the GIL (where no Python code,
  including the watchdog, can run).

Watched threads call :meth:`Diagnostics.beat` periodically: the GUI through a
Qt timer (:meth:`Diagnostics.gui_tick`), asyncio loops through a task started
by :meth:`Diagnostics.watch_loop`. A daemon watchdog thread reports a channel
that has not beaten for ``stall_s`` seconds, and its recovery.

The module has no Qt or Bleak dependency; it only observes.
"""

from __future__ import annotations

import asyncio
import faulthandler
import gc
import logging
import os
from pathlib import Path
import platform
import sys
import tempfile
import threading
import time
import traceback

PACKAGE_LOGGER = "tiresias_workstation"
LOG_NAME = "orc_diag.log"
CRASH_NAME = "orc_crash.log"
# A log bigger than this is moved to ``orc_diag.log.1`` at start-up.
MAX_LOG_BYTES = 5 * 1024 * 1024

_current: Diagnostics | None = None


def default_directory() -> Path:
    """Return ``%LOCALAPPDATA%\\ORC-workstation``, or a temp folder if unavailable."""
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return Path(base) / "ORC-workstation"


class Diagnostics:
    """Own the diagnostics files, the watchdog thread and the GC timing hook.

    Attributes:
        directory: Folder that holds the log files.
        logger: The ``tiresias_workstation`` package logger the file is attached to.
    """

    def __init__(self, directory: Path, *, stall_s: float = 2.0, poll_s: float = 0.25,
                 slow_gc_ms: float = 100.0) -> None:
        """Open the log files and start watching.

        Args:
            directory: Folder for ``orc_diag.log`` and ``orc_crash.log``; created if missing.
            stall_s: Seconds without a heartbeat before a channel is reported stalled.
            poll_s: Seconds between watchdog checks.
            slow_gc_ms: Garbage collections longer than this, in milliseconds, are logged.
        """
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self._stall_s = stall_s
        self._poll_s = poll_s
        self._slow_gc_s = slow_gc_ms / 1000.0
        self._lock = threading.Lock()
        self._beats: dict[str, float] = {}
        self._stalled: dict[str, float] = {}
        self._loops: dict[str, asyncio.AbstractEventLoop] = {}
        self._closed = threading.Event()
        self._gc_started = 0.0

        log_path = self.directory / LOG_NAME
        if log_path.exists() and log_path.stat().st_size > MAX_LOG_BYTES:
            os.replace(log_path, log_path.with_name(LOG_NAME + ".1"))
        self._handler = logging.FileHandler(log_path, encoding="utf-8")
        self._handler.setFormatter(logging.Formatter(
            "%(asctime)s.%(msecs)03d %(levelname)s [%(threadName)s] %(name)s: %(message)s",
            "%Y-%m-%d %H:%M:%S"))
        self.logger = logging.getLogger(PACKAGE_LOGGER)
        self._previous_level = self.logger.level
        self.logger.setLevel(logging.INFO)
        self.logger.addHandler(self._handler)
        self._log = logging.getLogger(__name__)

        # faulthandler writes from C, without the GIL, so it needs its own open file.
        self._crash_file = open(self.directory / CRASH_NAME, "a", encoding="utf-8")
        self._faulthandler_was_enabled = faulthandler.is_enabled()
        faulthandler.enable(file=self._crash_file, all_threads=True)

        gc.callbacks.append(self._on_gc)
        self._log.info("diagnostics started: pid=%d python=%s pyside6=%s platform=%s executable=%s "
                       "gc_automatic=%s", os.getpid(), platform.python_version(), _pyside_version(),
                       platform.platform(), sys.executable, gc.isenabled())
        self._watchdog = threading.Thread(target=self._watch, name="orc-diag-watchdog", daemon=True)
        self._watchdog.start()

    def beat(self, channel: str) -> None:
        """Record that ``channel`` is alive; safe from any thread.

        Args:
            channel: Name of the watched thread, for example ``"gui"``.
        """
        with self._lock:
            self._beats[channel] = time.monotonic()

    def age(self, channel: str) -> float | None:
        """Return seconds since ``channel`` last beat, or ``None`` if it never did."""
        with self._lock:
            last = self._beats.get(channel)
        return None if last is None else time.monotonic() - last

    def gui_tick(self) -> None:
        """Heartbeat for the GUI thread, called by a Qt timer about twice per second.

        Also re-arms a faulthandler timer: if the GUI thread does not come back
        within ``stall_s + 1`` seconds, every thread's stack is written to
        ``orc_crash.log`` even when the GIL is held and no Python code can run.
        """
        self.beat("gui")
        if not self._closed.is_set():
            faulthandler.dump_traceback_later(self._stall_s + 1.0, repeat=False, file=self._crash_file)

    def watch_loop(self, loop: asyncio.AbstractEventLoop, channel: str) -> None:
        """Start a heartbeat task on ``loop``; call from any thread.

        The channel is forgotten once the loop stops or closes, so an orderly
        shutdown is never reported as a stall.

        Args:
            loop: Event loop owned by a worker thread.
            channel: Name used in the log, for example ``"orc-asyncio"``.
        """
        with self._lock:
            self._loops[channel] = loop
        try:
            loop.call_soon_threadsafe(lambda: loop.create_task(self._loop_heartbeat(channel)))
        except RuntimeError:
            with self._lock:
                self._loops.pop(channel, None)

    async def _loop_heartbeat(self, channel: str) -> None:
        """Beat for ``channel`` from inside its event loop until diagnostics close."""
        interval = min(0.5, self._stall_s / 3)
        while not self._closed.is_set():
            self.beat(channel)
            await asyncio.sleep(interval)

    def close(self) -> None:
        """Stop watching and release the files; used by tests and at exit."""
        if self._closed.is_set():
            return
        self._closed.set()
        self._watchdog.join(timeout=2)
        faulthandler.cancel_dump_traceback_later()
        if self._faulthandler_was_enabled:
            faulthandler.enable(file=sys.__stderr__ or sys.stderr, all_threads=True)
        else:
            faulthandler.disable()
        if self._on_gc in gc.callbacks:
            gc.callbacks.remove(self._on_gc)
        self._log.info("diagnostics stopped")
        self.logger.removeHandler(self._handler)
        self.logger.setLevel(self._previous_level)
        self._handler.close()
        self._crash_file.close()

    def _on_gc(self, phase: str, info: dict) -> None:
        """Log collections slower than the threshold, with the thread that ran them."""
        if phase == "start":
            self._gc_started = time.perf_counter()
            return
        elapsed = time.perf_counter() - self._gc_started
        if elapsed >= self._slow_gc_s:
            self._log.warning("slow gc: generation %d took %.0f ms, collected %d",
                              info.get("generation", -1), elapsed * 1000, info.get("collected", 0))

    def _watch(self) -> None:
        """Report channels that stop beating, and their recovery, until closed."""
        while not self._closed.wait(self._poll_s):
            now = time.monotonic()
            with self._lock:
                for channel, loop in list(self._loops.items()):
                    if loop.is_closed() or not loop.is_running():
                        # Orderly shutdown: stop expecting heartbeats from it.
                        del self._loops[channel]
                        self._beats.pop(channel, None)
                        self._stalled.pop(channel, None)
                beats = dict(self._beats)
            for channel, last in beats.items():
                silent = now - last
                if silent > self._stall_s and channel not in self._stalled:
                    self._stalled[channel] = last
                    self._log.warning("STALL %s: no heartbeat for %.1f s. Thread stacks:\n%s",
                                      channel, silent, _thread_stacks())
                elif silent <= self._stall_s and channel in self._stalled:
                    since = self._stalled.pop(channel)
                    self._log.warning("RECOVERED %s after %.1f s", channel, last - since)


def _thread_stacks() -> str:
    """Return the current Python stack of every thread, labeled with its name."""
    names = {thread.ident: thread.name for thread in threading.enumerate()}
    parts = []
    for ident, frame in sys._current_frames().items():
        parts.append(f"--- thread {names.get(ident, '?')} ({ident})\n" + "".join(traceback.format_stack(frame)))
    return "\n".join(parts)


def _pyside_version() -> str:
    """Return the installed PySide6 version without importing Qt modules."""
    try:
        from importlib.metadata import version
        return version("PySide6")
    except Exception:
        return "unknown"


def install(directory: Path | None = None) -> Diagnostics:
    """Start process-wide diagnostics once and return them.

    Args:
        directory: Log folder; defaults to :func:`default_directory`.

    Returns:
        The process-wide :class:`Diagnostics`.
    """
    global _current
    if _current is None:
        _current = Diagnostics(directory or default_directory())
    return _current


def current() -> Diagnostics | None:
    """Return the process-wide diagnostics, or ``None`` if not installed."""
    return _current


def watch_loop(loop: asyncio.AbstractEventLoop, channel: str) -> None:
    """Watch ``loop`` if diagnostics are installed; otherwise do nothing.

    Lets controllers register their loops without depending on whether the
    application (or a test) enabled diagnostics.
    """
    if _current is not None:
        _current.watch_loop(loop, channel)
