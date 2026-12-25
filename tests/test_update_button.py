"""Checks the update button in the window. Run: .venv\\Scripts\\python tests\\test_update_button.py

The window is real. Looking on GitHub and installing are stand-ins (test_updater.py checks those).
"""

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
work = Path(tempfile.mkdtemp(prefix="remixer-update-button-"))
os.environ["REMIXER_PROJECTS"] = str(work / "projects")
os.environ["REMIXER_ASSISTANT_SETTINGS"] = str(work / "settings" / "assistant.json")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QMessageBox

from app import updater
from app.ui.main_window import MainWindow

app = QApplication([])
os.environ[updater.UPDATED] = "1"
window = MainWindow()
window.show()
button = window.update_button
shown, started, press = [], [], []


def answer(box):
    shown.append(f"{box.text()} {box.informativeText()}")
    if press:
        next(b for b in box.buttons() if b.text() == press[0]).click()


def wait(condition, seconds=20):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "took too long"
        app.processEvents()
        time.sleep(0.01)


QMessageBox.exec = answer
updater.start_installer = started.append
wait(lambda: "up to date" in window._toast.text())


def click(result):
    def check():
        if isinstance(result, Exception):
            raise result
        return result
    updater.check = check
    count = len(shown)
    button.click()
    assert not button.isEnabled()
    wait(lambda: len(shown) > count and button.isEnabled())
    return shown[count:]


assert "newest" in click(None)[0]
assert "no internet" in click(updater.UpdateError("no internet"))[0]
assert "Something went wrong" in click(ValueError("odd"))[0]
new = updater.Update("abc", ["Better humming"], ["x"], True)
press[:] = ["Not now"]
assert "Better humming" in click(new)[0] and "new packages" in shown[-1] and not started
press[:] = ["Update and restart"]
window._busy = True
shown_now = click(new)
wait(lambda: "still opening or exporting" in shown[-1])
assert not started and window.isVisible()
window._busy = False
click(new)
wait(lambda: not window.isVisible())
assert started == ["abc"]
print("ok  the button asks first, waits for work to finish, then closes the app and installs")

shutil.rmtree(work, ignore_errors=True)
print("All update button checks passed")
