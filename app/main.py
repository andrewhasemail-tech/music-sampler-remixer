"""Start the app: python -m app.main [SONG]"""

import logging
import sys

from PySide6.QtWidgets import QApplication

from app.engine.separation import PROJECT
from app.ui.main_window import MainWindow
from app.ui.style import STYLESHEET


def main():
    logs = PROJECT / "logs"
    logs.mkdir(exist_ok=True)
    logging.basicConfig(
        filename=logs / "app.log", filemode="w", encoding="utf-8", level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s")
    sys.excepthook = lambda *error: logging.error("Unexpected error", exc_info=error)

    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLESHEET)
    window = MainWindow()
    screen = app.primaryScreen().availableGeometry()
    window.resize(min(1280, int(screen.width() * 0.94)), min(780, int(screen.height() * 0.9)))
    window.show()
    if len(sys.argv) > 1:
        window.open_song(sys.argv[1])
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
