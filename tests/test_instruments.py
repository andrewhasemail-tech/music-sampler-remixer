"""Checks the recorded instruments: tuning, long notes, live playing, choosing them in the Synth tab, playing a
hum with them, and the assistant's tools. Plays nothing out loud.
Run: .venv\\Scripts\\python tests\\test_instruments.py [sound|window]   (all by default)"""

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

WORK = Path(tempfile.mkdtemp(prefix="remixer-instruments-"))
os.environ["REMIXER_PROJECTS"] = str(WORK / "projects")  # never touch the real ones
os.environ["REMIXER_SILENT"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import numpy as np

from app.engine import recorded
from app.engine.synth import Note
from app.engine.synth_player import SynthPlayer
from voices import SR, hum


def passed(text):
    print(f"  ok  {text}", flush=True)


def cents_off(sound, pitch):
    """How far the first harmonics are from where they should be, weighing louder ones more. The
    waver of a held note spreads each one out, so this takes the middle of its energy."""
    size, want = 1 << 19, 440 * 2 ** ((pitch - 69) / 12)
    power = np.abs(np.fft.rfft(sound * np.hanning(len(sound)), size)) ** 2
    cents = 1200 * np.log2(np.maximum(np.fft.rfftfreq(size, 1 / SR), 1e-3) / want)
    total = weight = 0
    for harmonic in range(1, 6):
        away = cents - 1200 * np.log2(harmonic)
        near = np.abs(away) < 60
        total += np.sum(power[near] * away[near])
        weight += power[near].sum()
    return total / weight


def check_sound():
    for name in recorded.RECORDED:
        middle = recorded.home(name)
        for pitch in (middle - 11, middle, middle + 10):
            soft, hard, steady = recorded.blow(name, pitch)
            assert np.isfinite(hard).all() and np.abs(hard).max() <= 0.81
            rings = recorded.RECIPES[name].ring
            heard = hard[2000:60000] if rings else hard[steady:]
            assert abs(cents_off(heard, pitch)) < 6, (name, pitch, cents_off(heard, pitch))
            assert not rings or np.sqrt(np.mean(hard[:9000] ** 2)) > 1.5 * np.sqrt(np.mean(hard[40000:49000] ** 2)), (name, pitch)
            # Going round again must not click: no bigger step there than anywhere else.
            assert abs(hard[steady] - hard[-1]) <= np.abs(np.diff(hard[steady:])).max() * 1.2 + 1e-6, (name, pitch)
            bright = [np.sum(np.abs(np.diff(wave))) / np.sum(np.abs(wave)) for wave in (soft, hard)]
            assert bright[1] > bright[0], (name, pitch, bright)
    passed("every instrument is in tune, loops without a click, and is brighter when played harder")

    tuba = recorded.Recorded("Tuba: Clean")
    audio = tuba.render([Note(0, 20, 38), Note(22, 1, 40)], 120, 24)      # a 10 second note
    level = [np.sqrt(np.mean(audio[int(s * SR):int((s + 0.5) * SR)] ** 2)) for s in (1, 5, 9)]
    assert max(level) < 1.4 * min(level) and np.abs(audio[int(10.8 * SR):int(10.95 * SR)]).max() < 0.02, level
    passed("a long note lasts, and stops when it ends")

    player = SynthPlayer(device=False)
    player.metronome = False
    player.set_kit(recorded.Recorded("Trumpet: Clean"))
    player.note_on(69)
    held = np.concatenate([player._render(480) for _ in range(500)])
    player.note_off(69)
    after = np.concatenate([player._render(480) for _ in range(150)])
    assert np.abs(held[-4800:]).max() > 0.05 and np.abs(after[-4800:]).max() < 1e-3
    passed("a horn plays live for as long as a key is held")


def check_window():
    from PySide6.QtWidgets import QApplication, QMessageBox

    from app.assistant.tools import Tools
    from app.engine.synth import PRESET_NAMES
    from app.ui.hum_bar import SOUNDS, sound_for
    from app.ui.instrument_picker import FAMILIES
    from app.ui.main_window import MainWindow
    from app.ui.synth_view import INSTRUMENTS, PICKS
    from test_humming import PretendMicrophone

    app = QApplication.instance() or QApplication([])

    def wait(condition, timeout=60):
        end = time.time() + timeout
        while not condition():
            assert time.time() < end, "timed out"
            app.processEvents()
            time.sleep(0.005)

    window = MainWindow()
    window.resize(1366, 768)
    window.show()
    window.show_page("synth")
    view, bar = window.synth, window.synth.hum
    for box in (view.instrument_box, bar.sound_box):
        for family, wanted in (("Piano", "Clean piano"), ("Brass", "Clean French horn"), ("Guitar", "Clean guitar"), ("Drums", "Clean drums")):
            assert wanted in [action.text() for action in box.families[family].actions()], (family, wanted)
    for family, names in FAMILIES:
        for action, (shown, name) in zip(view.instrument_box.families[family].actions(), names, strict=True):
            action.trigger()
            assert view.instrument == name and view.instrument_box.currentText() == action.text() == shown
            view.set_notes([Note(0, 1, 50), Note(1, 1, 54)])
            assert np.abs(view.render()).max() > 0.03, name
    assert set(INSTRUMENTS) == {name for _family, names in PICKS for _shown, name in names}
    said = []
    QMessageBox.warning = lambda *_args: None      # a pop-up would wait for a click
    view.problem.connect(said.append)
    view.instrument_box.families["Drums"].actions()[-1].trigger()          # no song has been copied
    assert said and view.instrument_box.currentText() == "Clean double bass", said
    for _family, names in SOUNDS:
        for shown, name in names:
            assert name is None or sound_for(shown)[1] == name in (*INSTRUMENTS, *PRESET_NAMES), shown
    view.set_notes([Note(0, 1, 60), Note(1, 1, 64)])
    assert np.abs(view.render()).max() > 0.05
    passed("every instrument can be picked from its type, and makes a sound")

    placed, problems = [], []
    bar.microphone = PretendMicrophone()
    bar.placed.connect(placed.append)
    bar.problem.connect(problems.append)
    bar.microphone.sound = hum([(0, 1, 57), (1, 1, 59), (2, 1, 61), (3, 1, 62), (4, 2, 64)], 112, seed=4)
    bar.sound_box.setCurrentText("Clean French horn")
    bar.button.click()
    wait(lambda: placed or problems)
    assert not problems and view.instrument == "French horn: Clean" and view.player.playing, problems
    for shown, want in (("Clean tuba", "Tuba: Clean"), ("Clean trumpet", "Trumpet: Clean"), ("Clean piano", "Piano: Clean")):
        count = len(placed)
        bar.sound_box.setCurrentText(shown)
        bar.again()
        wait(lambda: len(placed) > count)
        middle = np.median([n.pitch for n in view.notes])
        assert view.instrument == want and abs(middle - recorded.home(want)) <= 7, (shown, middle)
    passed("a hum plays as a French horn, then as a tuba, a trumpet and a piano, each in its own range")

    tools = Tools(window)
    tools.set_synth(instrument="Trombone: Clean")
    assert view.instrument == "Trombone: Clean" and "Tuba: Clean" in tools.get_synth()["instruments"]
    answers = []
    tools.write_part(answers.append, name="Low brass", sound="Tuba: Clean", bars=2, bpm=100, notes="E2 - . E2 G2 - A2 .",
                     step_beats=0.5, play=False)
    wait(lambda: answers)
    assert "error" not in answers[0] and "Tuba" in answers[0]["name"], answers
    tools.play_hum_with(answers.append, "Alto sax: Clean")
    wait(lambda: len(answers) == 2)
    assert answers[1].get("instrument") == "Alto sax: Clean", answers[1]
    passed("the assistant can pick a horn, write a part for one, and play a hum with one")
    window.close()


def main():
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    if which in ("sound", "all"):
        check_sound()
    if which in ("window", "all"):
        check_window()
    shutil.rmtree(WORK, ignore_errors=True)
    print("\nALL PASSED")


if __name__ == "__main__":
    main()
