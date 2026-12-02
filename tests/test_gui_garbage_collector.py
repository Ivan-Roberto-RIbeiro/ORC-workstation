"""Cyclic garbage must be collected on the Qt GUI thread, never on a worker thread.

Python runs its cycle collector in whichever thread happens to allocate. When
that is a BLE or asyncio worker, Qt objects held in a cycle are destroyed off
the GUI thread, which aborted ``test_orc`` intermittently.
"""

import gc
import threading
import unittest

from tiresias_workstation.presentation.gui_garbage_collector import GuiGarbageCollector
from helpers.qt_app import qt_app


class _Cycle:
    """Object that references itself and records the thread that destroys it."""

    def __init__(self, destroyed_in: list[str]) -> None:
        """Create the self-reference so only the cycle collector can free it."""
        self.me = self
        self.destroyed_in = destroyed_in

    def __del__(self) -> None:
        """Record the current thread name."""
        self.destroyed_in.append(threading.current_thread().name)


def _allocate_in_worker() -> None:
    """Allocate enough containers in a worker thread to pass every collection threshold."""
    def churn() -> None:
        for _ in range(20):
            junk = [[] for _ in range(50_000)]
            del junk

    worker = threading.Thread(target=churn, name="worker")
    worker.start()
    worker.join()


class GuiGarbageCollectorTest(unittest.TestCase):
    """Collection is moved to the GUI thread and still happens."""

    @classmethod
    def setUpClass(cls) -> None:
        """Share the test Qt application, which installs the collector."""
        cls.app = qt_app()

    def test_worker_allocations_do_not_collect_cycles(self) -> None:
        """A cycle abandoned on the GUI thread survives allocation bursts in a worker."""
        destroyed_in: list[str] = []
        _Cycle(destroyed_in)
        _allocate_in_worker()
        self.assertNotIn("worker", destroyed_in)

    def test_collector_frees_cycles_on_the_gui_thread(self) -> None:
        """The periodic check on the GUI thread frees abandoned cycles."""
        destroyed_in: list[str] = []
        _Cycle(destroyed_in)
        _allocate_in_worker()
        GuiGarbageCollector.instance().collect_due(full=True)
        self.assertEqual(destroyed_in, [threading.current_thread().name])
        self.assertEqual(threading.current_thread(), threading.main_thread())

    def test_automatic_collection_stays_off_and_install_is_idempotent(self) -> None:
        """Installing twice keeps one collector and automatic collection disabled."""
        first = GuiGarbageCollector.instance()
        self.assertIs(GuiGarbageCollector.install(self.app), first)
        self.assertFalse(gc.isenabled())
        self.assertTrue(first.timer.isActive())

    def test_young_collection_runs_when_threshold_is_exceeded(self) -> None:
        """A due check collects without a full pass when only the young threshold is met."""
        destroyed_in: list[str] = []
        _Cycle(destroyed_in)
        for _ in range(gc.get_threshold()[0] + 10):
            [[]]
        filler = [[] for _ in range(gc.get_threshold()[0] + 10)]
        GuiGarbageCollector.instance().collect_due()
        del filler
        self.assertEqual(destroyed_in, [threading.current_thread().name])


if __name__ == "__main__":
    unittest.main()
