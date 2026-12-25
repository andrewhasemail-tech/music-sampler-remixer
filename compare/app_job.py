"""Gives the app's assistant one job on a throwaway copy of a test project, and reports what the
project ended up with. music-tasks.mjs starts this once for every job and model.

    python compare/app_job.py fixtures FOLDER
    python compare/app_job.py run FIXTURE OUT --model sonnet --ask "..."

It is the real app with its window hidden, and the real assistant. Only these differ: no sound
is played, the microphone is out of reach, and projects, splits and exports go to OUT.
"""

import argparse
import json
import os
import shutil
import sys
import time
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")


def prepare(folder):
    """Point the app at `folder`, before any of it is loaded."""
    os.environ.update(QT_QPA_PLATFORM="offscreen", REMIXER_SILENT="1",
                      REMIXER_PROJECTS=str(folder / "projects"),
                      REMIXER_ASSISTANT_SETTINGS=str(folder / "assistant.json"))
    import sounddevice as sd

    class SilentStream:
        active = False

        def __init__(self, **_options):
            pass

        def start(self):
            self.active = True

        def close(self):
            self.active = False

    def no_microphone(**_options):
        raise OSError("No microphone in a comparison")

    sd.OutputStream, sd.InputStream = SilentStream, no_microphone

    from app.assistant import tools
    from app.engine import separation
    separation.CACHE = folder / "cache"
    tools.PROJECT = folder  # where exports go


class App:
    def __init__(self, folder):
        prepare(folder)
        from PySide6.QtWidgets import QApplication, QMessageBox
        from app.ui.main_window import MainWindow
        self.problems = []
        QMessageBox.exec = lambda box: self.problems.append(box.text())
        QMessageBox.warning = lambda _parent, _title, text: self.problems.append(text)
        self.qt = QApplication([])
        self.window = MainWindow()
        self.window.synth.hum.start = lambda *_a, on_failed=None, **_k: on_failed("No microphone was found.")
        self.parts = {}   # track id -> the synth notes it was made from
        self.calls = []   # every tool the assistant used
        self._watch()

    def wait(self, condition, seconds=300):
        end = time.time() + seconds
        while not condition():
            if time.time() > end:
                return False
            self.qt.processEvents()
            time.sleep(0.01)
        return True

    def _watch(self):
        """Remember the notes behind each track (the Mixer keeps only their sound) and the tools used."""
        view, tools = self.window.synth, self.window.assistant.bridge._tools
        send, call = view.send_to_mixer, tools.call

        def send_to_mixer(track_id=None, on_done=None, **options):
            before = {t.id for t in self.window.mixer.project.tracks}
            part = {"notes": [asdict(n) for n in view.notes], "bpm": view.bpm_box.value(),
                    "bars": view.bars_box.value(), "sound": view.sound_name}

            def done():
                made = [t.id for t in self.window.mixer.project.tracks if t.id not in before]
                self.parts[made[0] if made else track_id] = part
                if on_done:
                    on_done()
            send(track_id, on_done=done, **options)

        def watched(name, arguments, reply):
            entry, started = {"tool": name, "arguments": arguments}, time.time()
            self.calls.append(entry)

            def answer(result):
                if isinstance(result, dict) and "error" in result:
                    entry["error"] = result["error"]
                entry["seconds"] = round(time.time() - started, 2)
                reply(result)
            call(name, arguments, answer)

        view.send_to_mixer, tools.call = send_to_mixer, watched

    def tool(self, name, /, **arguments):
        replies = []
        self.window.assistant.bridge._tools.call(name, arguments, replies.append)
        assert self.wait(lambda: replies), f"{name} did not answer"
        assert "error" not in replies[0], replies[0]
        return replies[0]

    def open_song(self, song):
        self.window.open_song(song)
        assert self.wait(lambda: self.window.stems), "the test song has no split"
        assert self.wait(lambda: self.window.idle)

    def state(self):
        """What the project holds now, read from the app itself and not from the assistant."""
        tools, view = self.window.assistant.bridge._tools, self.window.synth
        return {"lab": tools.get_state(), "mixer": tools.get_mixer(), "parts": dict(self.parts),
                "bars_end": {t: b for t, b in view.sent_bars.items()},
                "synth": {"notes": [asdict(n) for n in view.notes], "sound": view.sound_name}}

    def save_mix(self, path):
        done = []
        self.window.mixer.export(path, "WAV", "Standard", done.append, done.append)
        self.wait(lambda: done)
        return isinstance(done[0], dict)

    def close(self):
        self.window.close()


# The melody job: C major, except one C# that clashes (the ninth note).
MELODY = [(0, 60), (1, 64), (2, 67), (3, 64), (4, 65), (5, 69), (6, 67), (7, 64),
          (8, 61), (9, 62), (10, 65), (11, 64), (12, 67), (13, 65), (14, 62), (15, 60)]


def make_fixtures(folder):
    """The starting projects. All the sound in them is made here, none of it is the user's."""
    import subprocess
    if folder.exists():
        shutil.rmtree(folder)
    jobs = []
    for name in ("empty", "groove", "melody", "stems"):   # one process each: the app reads its folders once
        jobs.append(subprocess.Popen([sys.executable, __file__, "fixture", name, str(folder / name)]))
    if any([job.wait() for job in jobs]):
        sys.exit("A test project could not be made.")


def make_fixture(name, folder):
    folder.mkdir(parents=True)
    app = App(folder)
    if name == "groove":     # F minor at 104 BPM: chords and drums that want a bassline
        app.tool("write_part", name="chords", sound="Electric Keys", bars=8, bpm=104,
                 chords=["Fm", "Db", "Bbm", "C"], chord_rhythm="funk", play=False)
        app.tool("write_part", name="beat", sound="Drums: Acoustic-ish", bars=8, play=False, drums={
            "kick": "x..x..x...x.....", "snare": "....x.......x..o", "hat": "x.x.x.x.x.x.x.xx"})
        app.tool("set_track", track="t1", changes={"name": "Keys"})
        app.tool("set_track", track="t2", changes={"name": "Drums"})
        print("the app hears:", json.dumps(app.tool("analyze_key", source="mix"))[:500])
    elif name == "melody":
        from app.engine.synth import Note
        app.window.synth.set_notes([Note(float(beat), 0.9, pitch, 0.8) for beat, pitch in MELODY])
    elif name == "stems":
        import numpy as np
        from app.engine import io, separation
        sys.path.insert(0, str(ROOT / "tests"))
        from test_pipeline import make_tune
        song = folder / "test song.wav"
        io.export(make_tune(16), song, "WAV", "Standard")
        separation.separate(song, "4")
        app.open_song(song)
        from app.ui.workers import Task   # let it finish listening for instruments, which the cache keeps
        app.wait(lambda: all(task.isFinished() for task in app.window.findChildren(Task)), 90)
    app.window.synth.save()
    app.close()
    shutil.rmtree(folder / "projects" / "analysis", ignore_errors=True)   # each model waits for the same analysis


def run(fixture, out, model, ask, minutes, script=None):
    """`script` is for testing the checks: tool calls and a reply to use in place of a model."""
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(fixture, out)
    app = App(out)
    from app.assistant import claude, models
    song = out / "test song.wav"
    if song.exists():
        app.open_song(song)
    panel = app.window.assistant
    talk = panel.conversation
    command = talk.command
    talk.command = lambda: [*command(), "--no-session-persistence"]   # nothing added to the user's history
    if script:
        def pretend(text):
            for name, arguments in script["calls"]:
                app.tool(name, **arguments)
            panel._reply_text = script["reply"]
            talk._result = {}
            talk.finished.emit()
            return True
        panel.ask, panel._state = pretend, "ready"
        panel.check_model = lambda: None
    else:
        panel.use_model({"connection": models.CLAUDE, "model": model})
    if not app.wait(lambda: panel._state in ("ready", "missing", "signed_out", "not_plan"), 60) or panel._state != "ready":
        return {"failed": f"Claude Code is not ready: {panel._state}", "code": "setup"}

    before, ended = app.state(), []
    talk.finished.connect(lambda: ended.append(None))
    talk.failed.connect(ended.append)
    started = time.time()
    assert panel.ask(ask)
    if not app.wait(lambda: ended, minutes * 60):
        talk.stop()
        return {"failed": f"Not finished after {minutes} minutes.", "code": "timeout", "calls": app.calls}
    seconds = time.time() - started
    result = talk._result or {}
    if ended[0]:
        limit = "limit" in ended[0].lower()
        return {"failed": ended[0], "code": "limit" if limit else "failed", "calls": app.calls, "result": result}
    app.wait(lambda: not app.window.mixer.rendering, 60)
    after = app.state()
    report = {"before": before, "after": after, "reply": panel._reply_text, "calls": list(app.calls),
              "seconds": round(seconds, 1), "models": sorted(result.get("modelUsage", {})),
              "usage": result.get("modelUsage"), "api_price": result.get("total_cost_usd"),
              "turns": result.get("num_turns"), "problems": app.problems,
              "exports": [p.name for p in (out / "exports").glob("*")] if (out / "exports").exists() else []}
    mixer = app.window.mixer
    if mixer.project.end:
        report["mix_wav"] = "mix.wav" if app.save_mix(out / "mix.wav") else None
    new = [t["id"] for t in after["mixer"]["tracks"] if t["id"] not in {b["id"] for b in before["mixer"]["tracks"]}]
    if len(new) == 1:   # the added part on its own, at the level it has in the mix
        app.tool("set_track", track=new[0], changes={"solo": True})
        app.wait(lambda: not mixer.rendering, 60)
        report["part_wav"] = "part.wav" if app.save_mix(out / "part.wav") else None
    app.close()
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("what", choices=["fixtures", "fixture", "run"])
    parser.add_argument("name")
    parser.add_argument("out", nargs="?")
    parser.add_argument("--model")
    parser.add_argument("--ask")
    parser.add_argument("--script", type=json.loads)
    parser.add_argument("--minutes", type=float, default=8)
    options = parser.parse_args()
    if options.what == "fixtures":
        make_fixtures(Path(options.name).resolve())
    elif options.what == "fixture":
        make_fixture(options.name, Path(options.out).resolve())
    else:
        out = Path(options.out).resolve()
        report = run(Path(options.name).resolve(), out, options.model, options.ask, options.minutes, options.script)
        (out / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
