"""Create and run the ORC Workstation Qt application."""

import logging
import os
import sys


def main() -> int:
    """Start the ORC Workstation application.

    Returns:
        Process exit code returned by Qt's application event loop.
    """
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    if sys.argv[1:] == ["--orc-audio-worker"]:
        # Packaged apps relaunch their own executable for isolated audio.
        from tiresias_workstation.presentation.orc_audio_worker import main as audio_main
        return audio_main()

    from tiresias_workstation import diagnostics

    # First, so a crash or freeze anywhere after this point leaves a trace even
    # under pythonw, which has no console (logs in %LOCALAPPDATA%\ORC-workstation).
    diag = diagnostics.install()
    log = logging.getLogger(__name__)
    # Uncaught exceptions in Qt slots would otherwise vanish without a console.
    sys.excepthook = lambda kind, value, trace: log.error("uncaught exception", exc_info=(kind, value, trace))

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    from tiresias_workstation.presentation.gui_garbage_collector import GuiGarbageCollector
    from tiresias_workstation.presentation.main_window import MainWindow
    from tiresias_workstation.presentation.theme import apply_light_theme

    app = QApplication(sys.argv)
    # Before any worker thread exists: cycle collection must only ever run on
    # the GUI thread, or Qt objects may be destroyed by a BLE/asyncio thread.
    GuiGarbageCollector.install(app)
    app.setApplicationName("ORC Workstation")
    apply_light_theme(app)

    # GUI heartbeat for the stall watchdog: a freeze longer than 2 s is logged
    # with every thread's stack.
    heartbeat = QTimer(app)
    heartbeat.setInterval(500)
    heartbeat.timeout.connect(diag.gui_tick)
    heartbeat.start()
    diag.gui_tick()

    window = MainWindow()
    window.show()
    log.info("main window shown")

    code = app.exec()
    log.info("application exiting with code %d", code)
    diag.close()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
