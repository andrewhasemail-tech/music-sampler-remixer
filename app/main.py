"""Start the app: python -m app.main [SONG]"""

import ctypes
import logging
import sys

from PySide6.QtCore import QLockFile
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from app.engine.project import PROJECTS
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

    # Gives the app its own taskbar button and icon instead of Python's.
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MusicSamplerRemixer.App")
    app = QApplication(sys.argv)
    app.setWindowIcon(QIcon(str(PROJECT / "assets" / "icon.ico")))
    app.setStyle("Fusion")
    app.setStyleSheet(STYLESHEET)
    # Two copies would overwrite each other's autosaved mix.
    PROJECTS.mkdir(exist_ok=True)
    lock = QLockFile(str(PROJECTS / "app.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        QMessageBox.information(None, "Music Sampler & Remixer", "The app is already open.")
        return
    window = MainWindow()
    screen = app.primaryScreen().availableGeometry()
    window.resize(min(1400, int(screen.width() * 0.94)), min(900, int(screen.height() * 0.9)))
    window.show()
    if len(sys.argv) > 1:
        window.open_song(sys.argv[1])
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
