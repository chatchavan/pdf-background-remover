import sys

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from pdfbg.ui.main_window import MainWindow


def pdf_from_argv(argv: list[str]) -> str | None:
    """The first non-option argument after the program name."""
    for arg in argv[1:]:
        if not arg.startswith("-"):
            return arg
    return None


class BackgroundRemoverApplication(QApplication):
    """Opens PDFs handed over by macOS (`open -a`, dropping on the Dock
    icon) as QFileOpenEvents. One that arrives before the window exists is
    kept until `window` is set."""

    def __init__(self, argv: list[str]) -> None:
        super().__init__(argv)
        self._window: MainWindow | None = None
        self._pending: str | None = None

    @property
    def window(self) -> MainWindow | None:
        return self._window

    @window.setter
    def window(self, window: MainWindow) -> None:
        self._window = window
        if self._pending:
            path, self._pending = self._pending, None
            window.open_file(path)

    def event(self, e: QEvent) -> bool:  # noqa: N802 - Qt override
        if e.type() == QEvent.Type.FileOpen and e.file():
            if self._window is not None:
                self._window.open_file(e.file())
            else:
                self._pending = e.file()
            return True
        return super().event(e)


def main() -> int:
    app = BackgroundRemoverApplication(sys.argv)
    window = MainWindow()
    window.show()
    path = pdf_from_argv(app.arguments())
    if path:
        window.open_file(path)
    app.window = window
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
