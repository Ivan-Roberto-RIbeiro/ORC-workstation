"""Create and run the Tiresias Workstation Qt application."""

import sys

def main() -> int:
    """Start the Tiresias Workstation application.

    Returns:
        Process exit code returned by Qt's application event loop.
    """
    if sys.argv[1:] == ["--orc-audio-worker"]:
        # Packaged apps relaunch their own executable for isolated audio.
        from tiresias_workstation.presentation.orc_audio_worker import main as audio_main
        return audio_main()

    from PySide6.QtWidgets import QApplication
    from tiresias_workstation.presentation.main_window import MainWindow
    from tiresias_workstation.presentation.theme import apply_light_theme

    app = QApplication(sys.argv)
    app.setApplicationName("Tiresias Workstation")
    apply_light_theme(app)

    window = MainWindow()
    window.show()

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
