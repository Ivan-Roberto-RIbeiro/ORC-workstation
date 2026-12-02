"""Shared Qt application for the tests, with cycle collection kept on the GUI thread."""

from PySide6.QtWidgets import QApplication

from tiresias_workstation.presentation.gui_garbage_collector import GuiGarbageCollector


def qt_app() -> QApplication:
    """Return the process-wide ``QApplication``, creating it on first use.

    The application gets the same garbage-collection policy as the real app, so
    objects left behind by one test are never destroyed by a worker thread of
    the next one.

    Returns:
        The single ``QApplication`` of the test process.
    """
    app = QApplication.instance() or QApplication([])
    GuiGarbageCollector.install(app)
    return app
