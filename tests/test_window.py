"""Drives the Stem Lab without showing it. Run: .venv\\Scripts\\python tests\\test_window.py

Opens a generated tune, separates it, changes effects and exports. Plays
nothing out loud.
"""

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["REMIXER_PROJECTS"] = tempfile.mkdtemp(prefix="remixer-projects-")  # not the real ones
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np
from PySide6.QtWidgets import QApplication, QMessageBox

from app.engine import io, separation
from app.engine.effects import StemSettings
from app.engine.mixer import Channel, Player
from app.ui.export_dialog import ExportDialog
from app.ui.main_window import MainWindow
from app.ui.style import STYLESHEET
from test_pipeline import make_tune


def main():
    def crash(*error):
        sys.__excepthook__(*error)
        os._exit(1)  # errors inside Qt callbacks would otherwise be ignored

    sys.excepthook = crash
    app = QApplication([])
    app.setStyleSheet(STYLESHEET)
    messages = []
    QMessageBox.exec = lambda box: messages.append(box.text())
    QMessageBox.warning = lambda _parent, _title, text: messages.append("WARNING " + text)
    work = Path(tempfile.mkdtemp(prefix="remixer-window-"))

    def wait(condition, timeout=180):
        end = time.time() + timeout
        while not condition():
            assert time.time() < end, "timed out"
            app.processEvents()
            time.sleep(0.01)

    song = work / "tune.wav"
    io.export(make_tune(8), song, "WAV", "Standard")
    shutil.rmtree(separation.cache_folder(song), ignore_errors=True)

    window = MainWindow()
    window.show()
    window.open_song(song)
    wait(lambda: window.song)
    assert list(window.rows) == ["original"] and window._separate_button.isEnabled()

    window._separate_button.click()
    wait(lambda: window._progress.value() > 0)
    window._separate_button.click()
    assert window._separation is None and not window.stems
    print("PASS  cancel")

    window._separate_button.click()
    longest, last = 0.0, time.time()
    while not window.stems:
        app.processEvents()
        longest, last = max(longest, time.time() - last), time.time()
        time.sleep(0.005)
    assert list(window.rows) == list(separation.STEMS), messages
    print(f"PASS  separate; longest window pause {longest * 1000:.0f} ms")

    before = window.player.tracks["bass"]
    window._effects._sliders["pitch"][0].setValue(-2)
    window._effects._sliders["tempo"][0].setValue(125)
    wait(lambda: window.rendered_with == window.settings and not window._rendering
         and window.settings["bass"].pitch == -2)
    lengths = {len(track) for track in window.player.tracks.values()}
    assert lengths == {round(len(before) / 1.25)}, lengths
    assert window.settings["drums"].pitch == 0
    print("PASS  pitch on bass only, tempo on all stems")

    window.rows["drums"]._mute.setChecked(True)
    assert all(channel.export for channel in window.channels.values())
    dialog = ExportDialog(window, window.song.stem, window.channels)
    dialog.match_playback()
    assert [n for n, c in window.channels.items() if c.export] == ["bass", "vocals", "other"]
    for name in ("bass", "vocals", "other"):
        dialog._parts[name].click()
    assert not dialog._save.isEnabled()
    dialog._parts["drums"].click()
    dialog._parts["bass"].click()
    assert dialog._save.isEnabled()
    print("PASS  choosing parts to export, match playback, nothing chosen")

    assert not dialog.separate
    dialog._separate.setChecked(True)
    assert dialog.separate
    folder = work / "parts"
    folder.mkdir()
    window.export_to(folder, "FLAC", "Standard", separate=True)
    wait(lambda: not window._busy)
    assert sorted(p.name for p in folder.iterdir()) == ["tune_bass.flac", "tune_drums.flac"], messages
    print("PASS  separate files")

    out = work / "remix.mp3"
    window.export_to(out, "MP3", "High")
    wait(lambda: not window._busy)
    assert out.exists() and abs(io.probe(out)["duration"] - 6.4) < 0.1, messages
    assert "Saved and checked" in messages[-1]
    print("PASS  export")

    player = Player()  # feed the playback callback by hand
    player.load(window.player.tracks, window.channels)
    blocks = []
    for _ in range(50):
        block = np.empty((1024, 2), dtype=np.float32)
        player._callback(block, 1024, None, None)
        blocks.append(block)
    expected = sum(window.player.tracks[n] for n in ("bass", "vocals", "other"))[:50 * 1024]
    assert np.allclose(np.concatenate(blocks), np.clip(expected, -1, 1), atol=1e-5)
    print("PASS  live mix matches, with drums muted")

    def change_everything():
        for row in window.rows.values():
            row._mute.setChecked(True)
            row._solo.setChecked(True)
            row._volume.setValue(45)
        for channel in window.channels.values():
            channel.export = False
        for name in separation.STEMS:
            window._select(name)
            for slider, _ in window._effects._sliders.values():
                slider.setValue(slider.maximum() - 1)
            window._effects._start.setValue(1)
            window._effects._end.setValue(3)
            window._effects._loop.setChecked(True)
        window._effects.link_tempo.setChecked(False)
        assert all(s != StemSettings() for s in window.settings.values())

    def open_next(path):
        window.song = None
        window.open_song(path)
        wait(lambda: window.song)

    def assert_defaults():
        assert all(channel == Channel() for channel in window.channels.values())
        for row in window.rows.values():
            assert not row._mute.isChecked() and not row._solo.isChecked()
            assert row._volume.value() == 100
        assert window._effects.link_tempo.isChecked()
        assert window.player.position == 0

    change_everything()
    open_next(song)  # at once, while the changes are still waiting to be applied
    assert list(window.rows) == list(separation.STEMS)
    assert_defaults()
    for name in separation.STEMS:
        window._select(name)
        assert window._effects._settings() == StemSettings(), name
    saved = separation.load_stems(separation.cache_folder(song))

    def settle():
        end = time.time() + 1
        wait(lambda: time.time() > end and not window._rendering)

    settle()
    assert all(np.array_equal(window.player.tracks[n], saved[n]) for n in saved)
    print("PASS  reopening a split song resets everything")

    unsplit = work / "another.wav"
    io.export(make_tune(5), unsplit, "WAV", "Standard")
    shutil.rmtree(separation.cache_folder(unsplit), ignore_errors=True)
    for during_render in (False, True):
        open_next(song)
        change_everything()
        if during_render:
            wait(lambda: window._rendering)
        count = len(messages)
        open_next(unsplit)
        settle()
        assert list(window.player.tracks) == ["original"] and len(messages) == count, messages
        assert_defaults()
    print("PASS  opening a new song drops unfinished changes")
    open_next(song)

    (work / "bad.mp3").write_text("hello")
    window.open_song(work / "bad.mp3")
    wait(lambda: not window._busy)
    assert messages[-1].startswith("WARNING Could not read") and window.song == song
    print("PASS  bad file shows an error and keeps the current song")

    window.close()
    shutil.rmtree(work)
    shutil.rmtree(os.environ["REMIXER_PROJECTS"])
    print("\nALL PASSED")


if __name__ == "__main__":
    main()
