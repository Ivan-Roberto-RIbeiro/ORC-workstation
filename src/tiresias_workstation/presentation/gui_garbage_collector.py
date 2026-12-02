"""Run Python's cycle collector only on the Qt GUI thread.

CPython runs the cycle collector in whichever thread happens to allocate when a
threshold is crossed. This application has Python worker threads (BLE and ORC
asyncio loops, the fitting thread pool). If one of them triggers a collection,
Qt widgets that ended in a reference cycle are destroyed off the GUI thread,
which Qt does not allow: the process aborts or its memory is corrupted. That
was the cause of the intermittent aborts and hangs in ``tests/test_orc.py``.

This module disables automatic collection and performs it from a ``QTimer`` on
the GUI thread instead, following the approach of pyqtgraph's
``GarbageCollector``. Reference counting is unaffected: objects that are not
part of a cycle are still freed immediately, in the thread that drops them.
"""

from __future__ import annotations

import gc

from PySide6.QtCore import QCoreApplication, QObject, QTimer


class GuiGarbageCollector(QObject):
    """Own the GUI-thread timer that replaces Python's automatic cycle collection.

    Attributes:
        timer: Repeating timer that checks the collection thresholds.
    """

    #: Seconds between threshold checks on the GUI thread.
    INTERVAL_S = 1.0
    #: Checks between full collections, so old cycles are freed at least every 30 s.
    FULL_EVERY = 30

    _instance: GuiGarbageCollector | None = None

    def __init__(self, app: QCoreApplication) -> None:
        """Create the collector as a child of ``app`` and start its timer.

        Args:
            app: The application whose thread will run every collection.
        """
        super().__init__(app)
        self._checks = 0
        self.timer = QTimer(self)
        self.timer.setInterval(int(self.INTERVAL_S * 1000))
        self.timer.timeout.connect(self.collect_due)
        self.timer.start()

    @classmethod
    def install(cls, app: QCoreApplication) -> GuiGarbageCollector:
        """Disable automatic collection and start collecting on the GUI thread.

        Must be called from the GUI thread, after the application exists and
        before worker threads start. Calling it again returns the same collector.

        Args:
            app: The running Qt application.

        Returns:
            The process-wide collector.
        """
        if cls._instance is None:
            # Collect what is already pending while still on the GUI thread, then
            # make sure no later allocation in a worker can start a collection.
            gc.collect()
            gc.disable()
            cls._instance = cls(app)
        return cls._instance

    @classmethod
    def instance(cls) -> GuiGarbageCollector | None:
        """Return the installed collector, or ``None`` before :meth:`install`."""
        return cls._instance

    def collect_due(self, *, full: bool = False) -> None:
        """Collect on the current (GUI) thread if Python's thresholds were passed.

        Called by the timer about once per second. The young generation is
        collected when its allocation count exceeds the first threshold, as the
        automatic collector would; a full collection runs every ``FULL_EVERY``
        checks so long-lived cycles are not kept forever.

        Args:
            full: Force a full collection now.
        """
        self._checks += 1
        if full or self._checks >= self.FULL_EVERY:
            self._checks = 0
            gc.collect()
            return
        if gc.get_count()[0] > gc.get_threshold()[0]:
            gc.collect(1)
