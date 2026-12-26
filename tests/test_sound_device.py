"""Checks that the sound moves when Windows plays to another device. Nothing is played: the sound
library and the list of devices are pretend ones.

Run: .venv\\Scripts\\python tests\\test_sound_device.py"""

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

WORK = Path(tempfile.mkdtemp(prefix="remixer-device-"))
os.environ["REMIXER_PROJECTS"] = str(WORK / "projects")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.engine import mixer, synth_player  # noqa: E402
from app.engine.synth import Note  # noqa: E402
from app.ui import sound_device  # noqa: E402


class PretendSound:
    """Like sounddevice: the default device is the one there was when it was last initialized."""

    CallbackStop = StopIteration

    def __init__(self):
        self.windows = self.known = "Jack"
        self.open = []
        sound = self

        class OutputStream:
            latency = 0.1

            def __init__(self, callback=None, **_settings):
                self.callback, self.device, self.active = callback, sound.known, False

            def start(self):
                self.active = True
                sound.open.append(self)

            def close(self):
                self.active = False
                if self in sound.open:
                    sound.open.remove(self)

        self.OutputStream = OutputStream

    def _terminate(self):
        assert not self.open, "a stream was open while the sound system restarted"

    def _initialize(self):
        self.known = self.windows

    def query_hostapis(self):
        return [{"name": "Windows WASAPI", "default_output_device": 0}]

    def query_devices(self, _device, _kind):
        return {"default_samplerate": 48000}


class PretendDevice:
    def __init__(self, name):
        self.name = name

    def id(self):
        return self.name.encode()

    def description(self):
        return self.name


class Tune(mixer.Output):
    length = 10 ** 6

    def _fill(self, out):
        self.position += len(out)
        return True


def main():
    app = QApplication([])
    sound = PretendSound()
    mixer.sd = synth_player.sd = sound
    sound_device.QMediaDevices.defaultAudioOutput = staticmethod(lambda: PretendDevice(sound.windows))
    from app.ui.main_window import MainWindow
    window = MainWindow()
    window.show()
    said = []
    window.sound_device.moved.connect(said.append)

    def switch(name):
        sound.windows = name
        for _ in range(3):
            window.sound_device._devices.audioOutputsChanged.emit()

    def wait(condition, timeout=5):
        end = time.time() + timeout
        while not condition() and time.time() < end:
            app.processEvents()
            time.sleep(0.005)
        return condition()

    player = window.synth.player
    window.synth.set_notes([Note(0.0, 1.0, 60, 0.8)])
    window.synth.toggle_play()
    assert [s.device for s in sound.open] == ["Jack"] and player.playing
    switch("Speaker")
    assert wait(lambda: said == ["Speaker"]), said
    assert [s.device for s in sound.open] == ["Speaker"] and player.playing
    out = np.zeros((4800, 2), dtype=np.float32)
    sound.open[0].callback(out, len(out), None, None)
    assert np.abs(out).max() > 0.01
    print("PASS  a hum that is playing moves to the speaker that connects, and keeps playing")

    microphone = window.synth.hum.microphone
    microphone._stream = sound.OutputStream()
    switch("Jack")
    assert not wait(lambda: len(said) > 1, 1.2) and [s.device for s in sound.open] == ["Speaker"]
    microphone._stream = None
    assert wait(lambda: said == ["Speaker", "Jack"]) and [s.device for s in sound.open] == ["Jack"]
    print("PASS  a recording isn't cut off: the sound moves when it's over")
    window.synth.stop()

    tune = Tune()
    tune.play()
    tune._callback(np.zeros((500, 2)), 500, None, None)
    switch("Speaker")
    assert wait(lambda: len(said) == 3) and tune.playing and tune.position == 500
    assert {s.device for s in sound.open} == {"Speaker"}
    print("PASS  a song or mix moves too, and carries on from where it was")
    tune.stop()

    player.close()
    switch("Jack")
    assert wait(lambda: len(said) == 4) and not sound.open
    window.synth.toggle_play()
    assert [s.device for s in sound.open] == ["Jack"]
    count = len(said)
    window.sound_device._devices.audioOutputsChanged.emit()
    assert not wait(lambda: len(said) > count, 0.8)
    print("PASS  with nothing playing, the next sound goes to the new device")
    window.close()
    app.processEvents()
    assert not sound.open
    shutil.rmtree(WORK, ignore_errors=True)
    print("\nALL PASSED")


if __name__ == "__main__":
    main()
