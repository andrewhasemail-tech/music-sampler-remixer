"""Keeps the app's sound on the speaker or headphones that Windows is using.

The sound library only knows the devices that were there when it started, and a stream stays on the
device it was opened on. So when Windows moves to another device, the sound has to be moved too."""

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtMultimedia import QMediaDevices

from app.engine import mixer


class SoundDevice(QObject):
    moved = Signal(str)          # the name of the device that plays now
    failed = Signal(str)

    def __init__(self, busy, parent=None):
        """`busy()` is whether the microphone is recording, which moving would cut off."""
        super().__init__(parent)
        self._busy = busy
        self._devices = QMediaDevices(self)
        self._now = self._current()[0]
        # A device that connects is announced several times within a moment.
        self._wait = QTimer(self, interval=400, singleShot=True)
        self._wait.timeout.connect(self._check)
        self._devices.audioOutputsChanged.connect(self._wait.start)

    def _current(self):
        device = QMediaDevices.defaultAudioOutput()
        return bytes(device.id()), device.description()

    def _check(self):
        device, name = self._current()
        if device == self._now:
            return
        if self._busy():
            self._wait.start()          # once the recording is over
            return
        self._now = device
        if not device:
            return                      # nothing to play on; the next one that connects is used
        try:
            mixer.follow_device()
        except Exception as error:
            self.failed.emit(f"Could not play sound on {name}: {error}")
        else:
            self.moved.emit(name)

    def shutdown(self):
        self._devices.audioOutputsChanged.disconnect(self._wait.start)
        self._wait.stop()
