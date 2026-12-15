"""Running slow work away from the window."""

import json
import logging
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QThread, Signal

from app.engine.io import AudioError
from app.engine.separation import PROJECT


class Task(QThread):
    """Runs one function in a background thread."""

    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, parent, function):
        super().__init__(parent)
        self._function = function
        self.finished.connect(self.deleteLater)

    def run(self):
        try:
            result = self._function()
        except AudioError as error:
            self.failed.emit(str(error))
        except Exception as error:
            logging.exception("Background task failed")
            self.failed.emit(f"Something went wrong: {error}")
        else:
            self.succeeded.emit(result)


class Separation(QObject):
    """Runs Demucs in its own process and reports progress."""

    progress = Signal(float, str)
    succeeded = Signal(str)
    failed = Signal(str)

    def __init__(self, parent, song, mode="auto"):
        super().__init__(parent)
        self._buffer = b""
        self._folder = self._error = None
        self._cancelled = False
        self._process = QProcess(self)
        self._process.setWorkingDirectory(str(PROJECT))
        self._process.readyReadStandardOutput.connect(self._read)
        self._process.readyReadStandardError.connect(self._log)
        self._process.finished.connect(self._finish)
        self._process.errorOccurred.connect(self._on_error)
        python = Path(sys.executable).with_name("python.exe")  # not pythonw: it has no output
        self._process.start(str(python), ["-m", "app.engine.separation", str(song), mode])

    def cancel(self):
        self._cancelled = True
        self._process.kill()
        self._process.waitForFinished(3000)

    def _read(self):
        self._buffer += self._process.readAllStandardOutput().data()
        *lines, self._buffer = self._buffer.split(b"\n")
        for line in lines:
            try:
                message = json.loads(line)
            except ValueError:
                continue  # output from a library, not from us
            if "progress" in message:
                self.progress.emit(message["progress"], message["message"])
            self._folder = message.get("folder", self._folder)
            self._error = message.get("error", self._error)

    def _log(self):
        text = self._process.readAllStandardError().data().decode("utf-8", "replace").strip()
        if text:
            logging.info("separation: %s", text)

    def _on_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.failed.emit("The separation process could not be started.")

    def _finish(self, code, _status):
        self._read()
        if self._cancelled:
            return
        if code == 0 and self._folder:
            self.succeeded.emit(self._folder)
        else:
            self.failed.emit(self._error or "Separation stopped unexpectedly. See logs/app.log.")
