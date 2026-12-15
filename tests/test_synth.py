"""Checks the synthesizer: its sound, live playing and recording, the Synth view, sending to the
Mixer, MIDI files and the assistant's synth tools. Plays nothing out loud.
Run: .venv\\Scripts\\python tests\\test_synth.py"""

import asyncio
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

WORK = Path(tempfile.mkdtemp(prefix="remixer-synth-"))
os.environ["REMIXER_PROJECTS"] = str(WORK / "projects")  # never touch the real ones
os.environ["REMIXER_SILENT"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np

from app.engine import synth
from app.engine.synth import Note, Patch
from app.engine.synth_player import SynthPlayer

SR = 44100


def passed(text):
    print("PASS ", text)


def peak_hz(audio, rate=SR):
    mono = audio[:, 0] * np.hanning(len(audio))
    spectrum = np.abs(np.fft.rfft(mono, 8 * len(mono)))
    return np.argmax(spectrum) * rate / (8 * len(mono))


def envelope(audio, step=441):
    mono = np.abs(audio[:, 0])
    mono = mono[:len(mono) // step * step]
    return mono.reshape(-1, step).max(axis=1)  # the loudness every 10 ms


def check_sound():
    pure = Patch(osc1_wave="sine", cutoff=18000, release=0.01, attack=0.001, sustain=1.0)
    for pitch, hz in ((69, 440.0), (60, 261.63), (81, 880.0)):
        audio = synth.render_notes([Note(0, 2, pitch)], pure, 120)
        found = peak_hz(audio[4410:40000])
        assert abs(found - hz) < 0.5, (pitch, found)
    octave = synth.render_notes([Note(0, 2, 69)], pure.changed(osc1_octave=1), 120)
    assert abs(peak_hz(octave[4410:40000]) - 880) < 1
    passed("A4 is 440 Hz, middle C 261.6 Hz, and octave shifts double the pitch")

    shaped = pure.changed(attack=0.2, decay=0.2, sustain=0.5, release=0.3)
    loud = envelope(synth.render_notes([Note(0, 2, 69)], shaped, 120))  # 1 second
    top = int(np.argmax(loud))
    assert 17 <= top <= 23, top                                      # the peak at 0.2 s
    assert abs(loud[5] / loud[top] - 0.25) < 0.08                    # half way up after 0.05 s
    assert abs(loud[80] / loud[top] - 0.5) < 0.05                    # holds the sustain level
    assert loud[100 + 30] < 0.02 * loud[top] and loud[100 + 5] > 0.2 * loud[top]  # then releases
    passed("the envelope rises, falls to the sustain level and dies away after the note")

    def brightness(patch):
        audio = synth.render_notes([Note(0, 1, 45)], patch, 120)[2000:20000]
        power = np.abs(np.fft.rfft(audio[:, 0] * np.hanning(len(audio)))) ** 2
        return power[int(3000 * len(audio) / SR):].sum() / power.sum()

    saw = Patch(osc1_wave="saw", resonance=0, key_track=0)
    assert brightness(saw.changed(cutoff=400)) < 0.1 * brightness(saw.changed(cutoff=18000))
    assert brightness(saw.changed(cutoff=400, filter_type="high-pass")) > brightness(saw.changed(cutoff=400))
    passed("the filter takes out the highs, and high-pass keeps them")

    chords = synth.make_pattern("chords", "A", "minor", 2)
    for patch in synth.PRESETS:
        audio = synth.render_notes(chords, patch, 120)
        assert np.isfinite(audio).all() and 0.02 < np.sqrt((audio ** 2).mean()) and np.abs(audio).max() <= 1.0, patch.name
    passed(f"all {len(synth.PRESETS)} presets play cleanly: {', '.join(synth.PRESET_NAMES)}")

    player = SynthPlayer(synth.preset("Super Lead"), device=False)
    for pitch in range(60, 68):
        player.note_on(pitch)
    start = time.perf_counter()
    for _ in range(200):
        player._render(256)
    per_block = (time.perf_counter() - start) / 200
    assert per_block < 0.5 * 256 / player.rate, per_block
    passed(f"8 notes at once take {per_block * 1000:.2f} ms per {256 / player.rate * 1000:.1f} ms of sound")

    try:
        Patch().changed(cutof=100)
        raise AssertionError("accepted a misspelt setting")
    except ValueError:
        pass
    assert Patch().changed(cutoff=99999).cutoff == 18000 and Patch().changed(unison=3.4).unison == 3
    passed("settings are checked and kept within range")


def check_notes():
    rough = [Note(0.07, 0.9, 60), Note(1.12, 0.4, 64), Note(2.49, 0.2, 67)]
    assert synth.quantize(rough, 0.25) == [Note(0.0, 1.0, 60), Note(1.0, 0.5, 64), Note(2.5, 0.25, 67)]
    passed("quantize snaps starts and lengths to the grid")

    for style in synth.STYLES:
        notes = synth.make_pattern(style, "A", "minor", 4)
        assert notes and max(n.start + n.length for n in notes) <= 16
        assert {n.pitch % 12 for n in notes} <= {(9 + step) % 12 for step in synth.SCALES["minor"]}, style
    assert {n.pitch % 12 for n in synth.make_pattern("chords", "Bb", "major", 4)} <= {
        (10 + step) % 12 for step in synth.SCALES["major"]}
    passed("patterns stay in their key: " + ", ".join(synth.STYLES))

    path = WORK / "part.mid"
    notes = synth.make_pattern("melody", "C", "major", 2)
    synth.write_midi(path, notes, 97)
    back, bpm = synth.read_midi(path)
    assert bpm == 97 and len(back) == len(notes)
    assert all(a.pitch == b.pitch and abs(a.start - b.start) < 0.01 and abs(a.length - b.length) < 0.01
               for a, b in zip(sorted(notes, key=lambda n: (n.start, n.pitch)),
                               sorted(back, key=lambda n: (n.start, n.pitch))))
    passed("MIDI files save and open again with the same notes and tempo")


def check_player():
    player = SynthPlayer(Patch(osc1_wave="sine", cutoff=18000, release=0.01), device=False)
    rate = player.rate
    player.set_bpm(120)
    beat = rate // 2
    player.set_notes([Note(1, 1, 69)], beats=4)
    player.metronome = True
    player.play()
    sound = np.concatenate([player._render(256) for _ in range(int(rate * 2.8 / 256))])
    loud = envelope(sound, rate // 100)
    clicks = [i for i in range(1, len(loud)) if loud[i] > 0.05 and loud[i - 1] < 0.05]
    # Each 10 ms step: beat 1 at 50 (with the note), beat 3 at 150, the loop's start at 200 and
    # its beat 1 at 250. Beat 2 at 100 follows straight on from the note, so it isn't a new onset.
    assert clicks[:4] == [50, 150, 200, 250], clicks
    assert loud[60] > 0.1 and loud[95] > 0.1 and loud[160] < 0.02, "the note plays from beat 1 to 2"
    assert loud[210] < 0.02 and loud[260] > 0.1, "the part loops after 4 beats"
    passed("the part plays on time and loops, with metronome clicks on the beats")

    player.stop()
    player.metronome = False
    player.set_notes([], beats=4)
    player.record(count_in_beats=4)
    assert player.position == -4 * beat
    for _ in range(4 * beat // 256 + 1):
        player._render(256)
    late = player.position
    player.note_on(64)
    for _ in range(beat // 256):
        player._render(256)
    player.note_off(64)
    for _ in range(3 * beat // 256):      # past the end of the loop
        player._render(256)
    player.note_on(67)
    for _ in range(beat // 256):
        player._render(256)
    taken = player.stop()
    assert len(taken) == 2, taken
    first, second = taken
    assert abs(first.start - late / beat) < 0.01 and abs(first.length - 1) < 0.02, first
    assert second.pitch == 67 and second.start < 0.2, second   # recorded again from the top
    assert not player.playing and player.synth.voices == [] or all(v.state[synth.S_GATE] == 0 for v in player.synth.voices)
    passed("recording counts in a bar, then notes land on the beat they were played, round the loop")


def check_window():
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox

    from app.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    messages = []
    QMessageBox.warning = lambda _parent, _title, text: messages.append(text)

    def wait(condition, timeout=120):
        end = time.time() + timeout
        while not condition():
            assert time.time() < end, "timed out"
            app.processEvents()
            time.sleep(0.01)

    window = MainWindow()
    window.resize(1400, 900)
    window.show()
    window.show_page("synth")
    view = window.synth
    assert window.page == "synth" and view.panel.isVisible() and not window._effects.isVisible()
    assert view.patch.name == synth.PRESETS[0].name

    view.setFocus()
    QTest.keyPress(view, Qt.Key.Key_H)
    assert 69 in view.keyboard.down and view.player.synth.voices
    QTest.keyRelease(view, Qt.Key.Key_H)
    QTest.keyClick(view, Qt.Key.Key_X)
    QTest.keyPress(view, Qt.Key.Key_A)
    assert 72 in view.keyboard.down
    QTest.keyRelease(view, Qt.Key.Key_A)
    passed("the computer keyboard plays notes, and X moves up an octave")

    roll = view.roll
    roll.resize(800, roll.height())
    x = roll._x(2.0) + 3
    QTest.mouseClick(roll, Qt.MouseButton.LeftButton, pos=QTestPoint(x, roll._y(60) + 5))
    assert view.notes == [Note(2.0, 1.0, 60, 0.8)], view.notes
    QTest.mouseClick(roll, Qt.MouseButton.RightButton, pos=QTestPoint(x + 5, roll._y(60) + 5))
    assert view.notes == []
    view.undo()
    assert len(view.notes) == 1
    passed("clicking the piano roll adds a note, right-click removes it, Undo brings it back")

    view.choose_preset("Pluck")
    assert view.patch.name == "Pluck" and view.player.patch.name == "Pluck"
    view.panel._set(cutoff=1234)
    assert view.patch.cutoff == 1234
    view.make_pattern("bassline", "E", "minor", 2)
    assert view.bars_box.value() == 2 and len(view.notes) == 12
    passed("presets, the sound panel and patterns change the synth")

    window.mixer_view  # the Mixer is empty: sending sets its tempo from the synth
    view.bpm_box.setValue(100)
    view.send_to_mixer()
    wait(lambda: len(window.mixer.project.tracks) == 1)
    track = window.mixer.project.tracks[0]
    clip = track.clips[0]
    assert window.mixer.project.bpm == 100 and "Pluck" in track.name
    assert abs(clip.length - (8 * 0.6 + view.patch.release + 2.5)) < 0.1, clip.length
    passed(f"Send to Mixer adds the part as sound on a new track ({clip.length:.1f} s), and sets the Mixer's tempo")

    view.save()
    saved = json.loads((WORK / "projects" / "synth.json").read_text())
    assert saved["patch"]["name"] == "Pluck" and saved["bpm"] == 100 and len(saved["notes"]) == 12
    window.close()
    app.processEvents()
    second = MainWindow()
    assert second.synth.patch == view.patch and second.synth.notes == view.notes
    second.close()
    app.processEvents()
    passed("the synth part and sound come back when the app is opened again")
    return app


def check_assistant(app):
    from mcp import Client, StdioServerParameters
    from mcp.client.stdio import stdio_client

    from app.ui.main_window import MainWindow

    window = MainWindow()
    bridge = window.assistant.bridge

    def wait(condition, timeout=120):
        end = time.time() + timeout
        while not condition():
            assert time.time() < end, "timed out"
            app.processEvents()
            time.sleep(0.01)

    calls = [("make_synth_pattern", {"style": "chords", "key": "D", "scale": "major", "bars": 2, "bpm": 90}),
             ("set_synth", {"preset": "Warm Pad", "changes": {"reverb": 0.6, "cutoff": 900}}),
             ("set_synth", {"changes": {"cutoff": "loud"}}),
             ("set_synth", {"preset": "Kazoo"}),
             ("get_synth", {}),
             ("export_synth_midi", {"name": "pad part"}),
             ("send_synth_to_mixer", {})]
    outcome = {}
    server = StdioServerParameters(
        command=sys.executable, args=["-P", str(ROOT / "app/assistant/mcp_server.py")],
        env={**os.environ, "REMIXER_PORT": str(bridge.port), "REMIXER_TOKEN": bridge.token})

    async def run():
        async with Client(stdio_client(server)) as client:
            outcome["results"] = []
            for name, arguments in calls:
                result = await client.call_tool(name, arguments)
                text = result.content[0].text
                outcome["results"].append(text if result.is_error else json.loads(text))

    def target():
        try:
            asyncio.run(run())
        except BaseException as error:
            outcome["failure"] = error

    thread = threading.Thread(target=target)
    thread.start()
    wait(lambda: not thread.is_alive())
    if "failure" in outcome:
        raise outcome["failure"]
    pattern, pad, bad_value, bad_preset, state, midi, sent = outcome["results"]
    assert pattern["note_count"] == 6 and window.synth.bpm_box.value() == 90
    assert pad["sound"]["name"] == "Warm Pad" and pad["sound"]["reverb"] == 0.6 and pad["sound"]["cutoff"] == 900
    assert "error" in bad_value and "Kazoo" in bad_preset["error"], (bad_value, bad_preset)
    assert state["note_count"] == 6 and state["sound"]["name"] == "Warm Pad" and "Pluck" in state["presets"]
    made = Path(midi["saved_in"]) / midi["file"]
    assert made.exists() and synth.read_midi(made)[1] == 90
    made.unlink()
    # The Mixer reopened with the Pluck track sent earlier; this adds a second one.
    assert [t["name"].split(" –")[0] for t in sent["tracks"]] == ["Pluck", "Warm Pad"], sent["tracks"]
    assert window.page == "synth"
    window.close()
    app.processEvents()
    passed("the assistant writes a pattern, sets the sound, refuses bad settings, saves MIDI and sends to the Mixer")


def QTestPoint(x, y):
    from PySide6.QtCore import QPoint
    return QPoint(int(x), int(y))


def main():
    check_sound()
    check_notes()
    check_player()
    app = check_window()
    check_assistant(app)
    shutil.rmtree(WORK, ignore_errors=True)
    print("\nALL PASSED")


if __name__ == "__main__":
    main()
