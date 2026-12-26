"""Checks humming: made-up hums and beatboxing with known answers, guitar sounds, and the Hum
strip in the Synth tab with a pretend microphone. Plays nothing out loud, records nothing.
Run: .venv\\Scripts\\python tests\\test_humming.py [notes|window|tools|talking]   (all by default)"""

import os
import shutil
import sys
import tempfile
import threading
import time
from concurrent.futures import ProcessPoolExecutor
from difflib import SequenceMatcher
from pathlib import Path

WORK = Path(tempfile.mkdtemp(prefix="remixer-hum-"))
os.environ["REMIXER_PROJECTS"] = str(WORK / "projects")  # never touch the real ones
os.environ["REMIXER_SILENT"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import numpy as np

from app.engine import guitar, humming, microphone
from app.engine.synth import Note
from voices import SR, beatbox, hum

TWINKLE = [(0, 1, 57), (1, 1, 57), (2, 1, 64), (3, 1, 64), (4, 1, 66), (5, 1, 66), (6, 2, 64),
           (8, 1, 62), (9, 1, 62), (10, 1, 61), (11, 1, 61), (12, 1, 59), (13, 1, 59), (14, 2, 57)]
RIFF = [(0, 1, 52), (1, .5, 55), (1.5, 1, 57), (2.5, .5, 52), (3, .5, 55), (3.5, .5, 58), (4, 1.5, 57),
        (6, 1, 52), (7, .5, 55), (7.5, 1, 57), (8.5, .5, 55), (9, 2, 52)]
BASS = [(0, .75, 45), (.75, .25, 45), (1, .5, 45), (1.5, .5, 48), (2, .75, 50), (2.75, .25, 50), (3, .5, 52),
        (3.5, .5, 50), (4, .75, 45), (4.75, .25, 45), (5, .5, 45), (5.5, .5, 43), (6, 1, 40)]
SLOW = [(0, 2, 60), (2, 1, 62), (3, 1, 64), (4, 3, 67), (7, 1, 65), (8, 2, 64), (10, 2, 62), (12, 4, 60)]
BEAT = [(b + 4 * bar, d) for bar in range(2) for b, d in (
    (0, "kick"), (.5, "hat"), (1, "snare"), (1.5, "hat"), (2, "kick"), (2.5, "kick"), (3, "snare"), (3.5, "hat"))]
DRUM = {"kick": 36, "snare": 38, "hat": 42}


def passed(text):
    print("PASS ", text, flush=True)


def score(want, got):
    """F-measure of (start, pitch), forgiving a hum that is a semitone or two off overall."""
    best = 0
    for shift in range(-2, 3):
        moved = {(b, p + shift) for b, _, p in want}
        found = {(n.start, n.pitch) for n in got}
        best = max(best, 2 * len(moved & found) / (len(moved) + len(found)))
    return best


SINGERS = {"steady": dict(cents=35, wander=0.02),
           "wobbly": dict(cents=-45, drift=-0.7, jitter=0.03, wander=0.04, vibrato=0.45, noise=0.006),
           "sliding": dict(legato=True, jitter=0.015)}
TUNES = {"tune": (TWINKLE, 110), "riff": (RIFF, 112), "bassline": (BASS, 96), "slow tune": (SLOW, 76)}


def sing(job):
    """One hum: whether the pitches are right, the score when the tempo is known (as after a
    count-in), and whether the tempo is found without that."""
    singer, tune, seed = job
    notes, bpm = TUNES[tune]
    pitch, loud = humming.follow_pitch(hum(notes, bpm, seed=seed, **SINGERS[singer]))
    free = humming.melody(None, heard=(pitch, loud))
    counted = humming.melody(None, bpm=bpm, heard=(pitch, loud))
    found, want = [n.pitch for n in free.notes], [p for _, _, p in notes]
    # The share of notes right, in order, allowing for a missed or an extra one.
    alike = max(SequenceMatcher(None, [p + s for p in want], found, False).ratio() for s in range(-2, 3))
    return singer, alike, score(notes, counted.notes), abs(free.bpm / bpm - 1) < 0.05


def check_notes():
    # Sliding between two notes of the same pitch can't be heard, so only tunes without any.
    jobs = [(singer, tune, seed) for singer in SINGERS for tune in TUNES for seed in (3, 4, 5)
            if singer != "sliding" or tune in ("riff", "slow tune")]
    with ProcessPoolExecutor(3) as pool:
        results = list(pool.map(sing, jobs))
    least = {"steady": (0.9, 0.9, 0.8), "wobbly": (0.85, 0.75, 0.6), "sliding": (0.9, 0.85, 0.8)}
    for singer in SINGERS:
        means = [float(np.mean([r[i] for r in results if r[0] == singer])) for i in (1, 2, 3)]
        print(f"      {singer}: pitches {means[0]:.0%}, notes on the right beat when counted in {means[1]:.0%}, "
              f"tempo found without counting in {means[2]:.0%}", flush=True)
        assert all(m >= l for m, l in zip(means, least[singer])), (singer, means)
    passed(f"{len(jobs)} made-up hums become the right notes")

    for bpm in (85, 125):
        heard = humming.listen(beatbox(BEAT, bpm, seed=5))
        want = {(b, DRUM[d]) for b, d in BEAT}
        found = {(n.start, n.pitch) for n in heard.notes}
        assert heard.kind == "drums" and abs(heard.bpm - bpm) <= 2, (heard.kind, heard.bpm)
        assert len(want & found) >= 0.9 * len(want | found), (want ^ found)
    passed("beatboxing becomes the right kicks, snares and hi-hats, at the right tempo")

    bass = humming.listen(hum(BASS, 96, seed=1), home=humming.HOMES["bass"])
    assert 28 <= np.median([n.pitch for n in bass.notes]) <= 44
    kept = humming.listen(hum(RIFF, 108, seed=1), bpm=112)
    assert kept.bpm == 112 and score(RIFF, kept.notes) >= 0.85
    passed("a hum moves to the instrument's range, and fits a tempo it is given")
    for sound in (np.zeros(SR), np.random.default_rng(1).normal(0, 0.001, SR * 2)):
        try:
            humming.listen(sound)
            raise AssertionError("heard something in silence")
        except humming.NothingHeard:
            pass
    passed("silence and room noise give a clear message, not notes")


def check_guitar():
    for name in guitar.GUITARS:
        for pitch in (40, 57, 76):
            sound = guitar.pluck(name, pitch)[8000:60000]
            spectrum = np.abs(np.fft.rfft(sound * np.hanning(len(sound)), 1 << 19))
            freqs = np.fft.rfftfreq(1 << 19, 1 / SR)
            want = 440 * 2 ** ((pitch - 69) / 12)
            near = (freqs > want * 0.95) & (freqs < want * 1.05)
            cents = 1200 * np.log2(freqs[near][np.argmax(spectrum[near])] / want)
            assert abs(cents) < 5, (name, pitch, cents)
    clean = guitar.Guitar("Guitar: Clean")
    audio = clean.render([Note(0, 1, 52), Note(1, 1, 55)], 120, 4)
    assert np.isfinite(audio).all() and 0.05 < np.abs(audio).max() <= 1
    assert np.abs(audio[int(1.2 * SR):]).max() < 1e-4       # stops when the notes end
    passed("every guitar is in tune (within 5 cents) and stops when its notes do")


def check_ending():
    mic = microphone.Microphone()
    rng = np.random.default_rng(0)
    block = int(SR * 0.02)
    def feed(level, seconds):
        for _ in range(int(seconds / 0.02)):
            mic.add(rng.normal(0, level, block).astype(np.float32))
    feed(0.0008, 3)
    assert not mic.heard_something and not mic.finished
    feed(0.08, 2)
    feed(0.0008, 1)
    assert mic.heard_something and not mic.finished
    feed(0.0008, 1.2)
    assert mic.finished
    mic.cancel()
    mic._loud, mic._voice = 0, 0.0
    feed(0.1, 3)            # someone starts at once, in a room with a loud fan
    feed(0.009, 1)
    assert mic.heard_something and not mic.finished
    feed(0.009, 1.2)
    assert mic.finished
    passed("recording waits for a sound, keeps going through a short rest, and ends after quiet")


class PretendMicrophone(microphone.Microphone):
    """Plays a prepared sound into the recording, at the speed it would really arrive."""
    sound = None
    begin = None          # when its first sample is, on time.perf_counter()

    def start(self):
        self.cancel()
        self._loud, self._voice, self._broken = 0, 0.0, False
        self._stream = type("Stream", (), {"close": lambda s: None})()
        self._latency = 0.0
        threading.Thread(target=self._feed, args=(self._stream,), daemon=True).start()

    def _feed(self, stream):
        size, begun, at = int(SR * 0.02), time.perf_counter(), 0
        rng = np.random.default_rng(2)
        while self._stream is stream:
            if time.perf_counter() - begun < (at + size) / SR:
                time.sleep(0.004)
                continue
            block = rng.normal(0, 0.0008, size).astype(np.float32)
            where = round((begun + at / SR - (self.begin or begun)) * SR)
            piece = self.sound[max(0, where):max(0, where + size)]
            block[size - len(piece) if where < 0 else 0:][:len(piece)] += piece
            self.add(block)
            at += size


def check_window():
    from PySide6.QtWidgets import QApplication

    from app.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])

    def wait(condition, timeout=60):
        end = time.time() + timeout
        while not condition():
            assert time.time() < end, "timed out"
            app.processEvents()
            time.sleep(0.005)

    window = MainWindow()
    window.show()
    window.show_page("synth")
    view, bar = window.synth, window.synth.hum
    bar.microphone = PretendMicrophone()
    problems, placed = [], []
    bar.problem.connect(problems.append)
    bar.placed.connect(placed.append)

    bar.microphone.sound = hum(RIFF[:7], 112, seed=4)
    bar.sound_box.setCurrentText("Distorted guitar")
    bar.button.click()
    assert bar.microphone.recording
    wait(lambda: placed or problems)
    assert not problems, problems
    assert view.instrument == "Guitar: Distorted" and score(RIFF[:7], view.notes) >= 0.85, view.notes
    assert view.player.playing and not bar.microphone.recording and abs(view.bpm_box.value() - 112) < 6
    passed(f"hum, go quiet, and it plays as a guitar by itself ({bar.status.text()})")

    before = [n.start for n in view.notes]
    bar.sound_box.setCurrentText("Synth bass")
    bar.again()
    wait(lambda: len(placed) == 2)
    assert view.instrument == "Synth" and view.patch.name == "Fat Bass" and [n.start for n in view.notes] == before
    assert np.median([n.pitch for n in view.notes]) < 48
    passed("the same hum can be played with another sound, without humming again")

    sent = []
    view.send_to_mixer(on_done=lambda: sent.append(1), on_failed=problems.append)
    wait(lambda: sent or problems)
    assert not problems and window.mixer.project.bpm == view.bpm_box.value()
    bpm = window.mixer.project.bpm

    # The Mixer now has a beat: the next hum is counted in and kept to it. Come in on beat 2.
    late = [(b, d) for b, d in ((1, "snare"), (1.5, "hat"), (2, "kick"), (2.5, "hat"), (3, "snare"), (3.5, "hat"))]
    bar.microphone.sound = beatbox([(b - 1, d) for b, d in late], bpm, seed=1)
    placed.clear()
    bar.start(sound="Drums")
    assert bar._counting is not None and view.player.playing
    bar.microphone.begin = bar._counting + 1 * 60 / bpm - 0.4      # voices.py leaves 0.4 s first
    wait(lambda: placed or problems)
    assert not problems, problems
    assert view.instrument == "Drums: Acoustic-ish" and view.bpm_box.value() == bpm
    assert {(n.start, n.pitch) for n in view.notes} == {(b, DRUM[d]) for b, d in late}, view.notes
    passed("with a mix, it counts in and puts the drums on the right beats of its tempo")

    kept = list(view.notes)
    bar.start(tempo="Follow my tempo")
    bar.cancel()
    assert view.notes == kept and not bar.busy and not bar.microphone.recording
    bar.microphone.sound, bar.microphone.begin = np.zeros(10, dtype=np.float32), None
    bar.start(tempo="Count me in")
    bar.cancel()
    assert view.notes == kept and view.player.notes == kept
    bar.start(tempo="Follow my tempo")
    wait(lambda: bar.microphone.seconds > 0.5)
    bar.button.click()
    wait(lambda: not bar.busy)
    assert view.notes == kept and not problems and "Nothing was heard" in bar.status.text(), bar.status.text()
    passed("cancelling or humming nothing leaves the part as it was")
    window.close()
    app.processEvents()


def check_tools():
    from PySide6.QtWidgets import QApplication

    from app.engine import writing
    from app.ui.main_window import MainWindow

    beat = writing.drum_steps({"kick": "x...", "hat": "..x."}, 4)
    assert [n.start for n in beat if n.pitch == 36] == [0, 1, 2, 3] and [n.start for n in beat if n.pitch == 42] == [.5, 1.5, 2.5, 3.5]
    line = writing.note_steps("A2 - . C3 | E3+G3 - - -", 4)
    assert [(n.start, n.length, n.pitch) for n in line] == [
        (0, .5, 45), (.75, .25, 48), (1, 1, 52), (1, 1, 55), (2, .5, 45), (2.75, .25, 48), (3, 1, 52), (3, 1, 55)], line
    for rhythm in writing.COMPING:
        chords = writing.chord_part(["Am7", "F", "Bb", "G7"], 32, rhythm)
        assert chords and max(n.start + n.length for n in chords) <= 32 and all(45 <= n.pitch <= 78 for n in chords), rhythm
        assert {n.pitch % 12 for n in chords if n.start < 4} == {9, 0, 4, 7} and {n.pitch % 12 for n in chords if 8 <= n.start < 12} == {10, 2, 5}, rhythm
    passed("drum steps, note steps and every chord rhythm write the right notes")

    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.show()
    tools = window.assistant.bridge._tools
    window.mixer.player.play = lambda: None      # nothing out loud

    def ask(tool, **arguments):
        answers, end = [], time.time() + 60
        tools.call(tool, arguments, answers.append)
        while not answers:
            assert time.time() < end, "timed out"
            app.processEvents()
            time.sleep(0.005)
        return answers[0]

    drums = ask("write_part", name="Disco beat", sound="Drums: 808", bpm=118, bars=4,
                drums={"kick": "x...x...x...x...", "snare": "....x.......x...", "hat": "..x...x...x...x."})
    organ = ask("write_part", name="Organ", sound="Organ", bars=4, chords=["Am7", "Dm7", "G7", "Cmaj7"], chord_rhythm="disco")
    bass = ask("write_part", name="Bass", sound="Guitar: Plucked bass", bars=4, notes="A1 . A2 . A1 . A2 .", step_beats=0.5)
    assert "error" not in {**drums, **organ, **bass}, (drums, organ, bass)
    project = window.mixer.project
    assert len(project.tracks) == 3 and project.bpm == 118 and bass["bpm"] == 118
    assert abs(project.loop[1] - project.loop[0] - 16 * 60 / 118) < 0.01, project.loop
    again = ask("write_part", name="Bass", sound="Fat Bass", bars=4, notes="A1 - - .", replace_track=bass["track"])
    assert len(window.mixer.project.tracks) == 3 and len(window.mixer.project.track(bass["track"]).clips) == 1, again
    for wrong in (dict(sound="Organ", drums={"kick": "x"}), dict(sound="Organ", chords=["Hm"]), dict(sound="Kazoo", notes="C4"),
                  dict(sound="Organ", notes="C4", bpm=90), dict(sound="Organ"), dict(sound="Organ", notes="C4", replace_track="nope")):
        assert "error" in ask("write_part", name="x", **wrong), wrong
    assert len(window.mixer.project.tracks) == 3
    passed("the assistant writes drums, chords and bass straight onto tracks, in time, and can rewrite one")

    window.synth.hum.microphone = PretendMicrophone()
    window.synth.hum.microphone.sound = hum(RIFF[:7], 112, seed=4)
    heard = ask("listen_to_hum", sound="Distorted guitar", tempo="follow_me")
    assert heard["heard"] == "melody" and heard["instrument"] == "Guitar: Distorted" and len(heard["notes"]) == 7, heard
    other = ask("play_hum_with", sound="Brass")
    assert other["sound"] == "Brass" and len(other["notes"]) == 7
    assert "error" in ask("listen_to_hum", sound="Kazoo") and not window.synth.hum.busy
    passed("the assistant listens to a hum and plays it with another sound")
    window.close()
    app.processEvents()


def check_talking():
    from PySide6.QtWidgets import QApplication

    from app.engine import speech
    from app.engine.speech import HUM, Word
    from app.ui.main_window import MainWindow

    tokens = speech.join_tokens([" Play", " this", " on", " a", " gui", "tar", "."], [0.1, .4, .6, .7, .8, 1.0, 1.2], 9)
    assert [w.text for w in tokens] == ["Play", "this", "on", "a", "guitar."]
    # 1.4 s of talking (noise will do here), then a hum, then more talking.
    rng = np.random.default_rng(3)
    tune = hum(RIFF[:7], 112, seed=4)
    voice = lambda seconds: (0.1 * rng.normal(0, 1, int(seconds * SR))).astype(np.float32)
    quiet = np.zeros(int(0.3 * SR), dtype=np.float32)
    sound = np.concatenate([voice(1.4), quiet, tune, quiet, voice(0.8)])
    begin, end = 1.7, 1.7 + len(tune) / SR
    after = [Word("then", end + .3, end + .6), Word("stop", end + .6, end + 1.1)]
    for between in ([], [Word("Da", begin + .5, begin + .8), Word("dum,", begin + .9, begin + 1.2), Word("mm-hmm.", begin + 2, begin + 2.4)]):
        message = speech.understand(sound, tokens + between + after)
        assert message.text == f"Play this on a guitar. {HUM} then stop", message
        assert len(message.hums) == 1 and abs(message.hums[0][0] - begin - .4) < .15, (message, begin)
    said = speech.understand(sound[:int(1.4 * SR)], tokens)
    assert said.text == "Play this on a guitar." and not said.hums
    assert speech.understand(tune, []).text == HUM
    passed("a spoken message is split into its words and its hum")

    # The more accurate model gets the spoken parts only, and Parakeet's words stand if it fails.
    lengths = []

    class Pretend:
        def text(self, audio):
            lengths.append(len(audio) / speech.RATE)
            return ["Play it on a guitar.", "Then stop."][len(lengths) - 1]

    kept = speech.installed, speech.transcriber, speech.warm_up
    speech.installed, speech.transcriber = lambda: True, Pretend()
    found = tokens + after
    better = speech.reread(sound, speech.understand(sound, found), found)
    assert better.text == f"Play it on a guitar. {HUM} Then stop." and len(better.hums) == 1, better
    # What it was given (each with 0.2 s of quiet added) is what isn't the hum.
    hummed = better.hums[0][1] - better.hums[0][0]
    assert hummed > 2 and abs(sum(lengths) - 0.4 + hummed - len(sound) / SR) < 0.05, (lengths, better)
    lengths.clear()
    assert speech.reread(tune, speech.understand(tune, []), []).text == HUM and not lengths

    class Broken:
        def text(self, audio):
            raise OSError("stopped")

    speech.transcriber = Broken()
    assert speech.reread(sound, speech.understand(sound, found), found).text == f"Play this on a guitar. {HUM} then stop"
    speech.installed, speech.warm_up = lambda: False, lambda: None      # not in the rest of this check
    passed("the more accurate model rereads the words around a hum, and isn't needed")

    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.show()
    panel, sent = window.assistant, []
    panel._set_state("ready")
    panel.conversation.send = sent.append
    panel.check_model = lambda: None
    shown = lambda: [panel._list.itemAt(i).widget().text() for i in range(panel._list.count()) if panel._list.itemAt(i).widget()]
    real = speech.missing, speech.words
    speech.missing = lambda: "The speech model isn't installed yet."
    panel._talk.click()
    assert "isn't installed" in shown()[-1] and not panel.talk.listening
    speech.missing = lambda: None
    speech.words = lambda audio, rate=SR: tokens
    panel.talk.microphone = PretendMicrophone()
    for sound, want in ((voice(1.4), "Play this on a guitar."), (np.concatenate([voice(1.4), quiet, tune]), "[hum: a tune")):
        panel.talk.microphone.sound = sound
        panel._set_state("ready")
        panel._talk.click()
        assert panel._talk.text() == "Done"
        end, count = time.time() + 60, len(sent)
        while len(sent) == count:
            assert time.time() < end, "timed out"
            app.processEvents()
            time.sleep(0.005)
        assert want in sent[-1] and sent[-1].startswith("Play this on a guitar."), sent
    assert len(window.synth.notes) == 7 and panel._talk.text() == "Talk" and not panel.talk.working
    speech.missing, speech.words = real
    speech.installed, speech.transcriber, speech.warm_up = kept
    passed(f"the Talk button sends what was said, with the hum as notes: {sent[-1]}")
    window.close()
    app.processEvents()


def forget_projects():
    """Each section starts with an empty mix, not the one the section before it saved."""
    shutil.rmtree(WORK / "projects", ignore_errors=True)


def main():
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    if which in ("notes", "all"):
        check_notes()
        check_guitar()
        check_ending()
    if which in ("window", "all"):
        forget_projects()
        check_window()
    if which in ("tools", "all"):
        forget_projects()
        check_tools()
    if which in ("talking", "all"):
        forget_projects()
        check_talking()
    shutil.rmtree(WORK, ignore_errors=True)
    print("\nALL PASSED")


if __name__ == "__main__":
    main()
