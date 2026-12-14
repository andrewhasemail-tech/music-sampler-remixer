"""Drives the Mixer view without showing it. Run: .venv\\Scripts\\python tests\\test_mixer_window.py

Sends parts of two songs to the mixer, edits them with the mouse and keyboard,
and exports, saves and reopens the mix. Plays nothing out loud.
"""

import os
import shutil
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

WORK = Path(tempfile.mkdtemp(prefix="remixer-mixer-window-"))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["REMIXER_PROJECTS"] = str(WORK / "projects")  # never touch the real ones
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from app.engine import io, project as edits, separation
from app.ui import mixer_view
from app.ui.main_window import MainWindow
from app.ui.style import STYLESHEET
from app.ui.timeline_view import ROW
from test_mixer import tone
from test_pipeline import make_tune, peak_frequency

SR = io.SAMPLE_RATE


def main():
    def crash(*error):
        sys.__excepthook__(*error)
        os._exit(1)

    sys.excepthook = crash
    app = QApplication([])
    app.setStyleSheet(STYLESHEET)
    messages = []
    QMessageBox.exec = lambda box: messages.append(box.text())
    QMessageBox.warning = lambda _parent, _title, text: messages.append("WARNING " + text)

    def wait(condition, timeout=60):
        end = time.time() + timeout
        while not condition():
            assert time.time() < end, f"timed out {messages}"
            app.processEvents()
            time.sleep(0.005)

    def pause(seconds):
        end = time.time() + seconds
        wait(lambda: time.time() > end)

    # Two "songs" that are already split, so this needn't wait for the real thing.
    songs, folders = [], []
    for name, seconds, notes in (("first", 8, (110, 220, 440)), ("second", 12, (147, 294, 588))):
        song = WORK / f"{name}.wav"
        tune = make_tune(seconds)
        io.export(tune + tone(notes[0], seconds, 0.01), song, "WAV", "Standard")
        folder = separation.cache_folder(song)
        stems = [tune, *(tone(note, seconds) for note in notes)]
        separation.save_stems(folder, dict(zip(separation.STEMS, stems)))
        songs.append(song)
        folders.append(folder)

    window = MainWindow()
    window.resize(1400, 900)
    window.show()
    mixer, view = window.mixer, window.mixer_view
    project = lambda: mixer.project
    assert window.page == "mixer" and view._empty.isVisible() and not view._export.isEnabled()

    def open_song(path):
        window.song = None
        window.open_song(path)
        wait(lambda: window.song)

    def settled():
        pause(0.35)
        wait(lambda: not mixer.rendering)

    # ---- sending ----
    open_song(songs[0])
    assert window.page == "lab"
    window.rows["bass"].set_volume(50)
    window.rows["bass"]._send.click()
    wait(lambda: len(project().tracks) == 1)
    window._effects._sliders["pitch"][0].setValue(12)
    window._effects._start.setValue(2)
    window._effects._end.setValue(5)
    window.rows["bass"]._send.click()
    wait(lambda: len(project().tracks) == 2)
    open_song(songs[1])  # resets the Stem Lab, but not the mixer
    window.rows["vocals"]._send.click()
    wait(lambda: len(project().tracks) == 3)
    first, second, third = project().tracks
    assert [t.name for t in project().tracks] == ["Bass – first", "Bass – first", "Vocals – second"]
    assert third.end == 12 and first.end == 8
    cut = second.clips[0]
    assert (cut.start, cut.offset, cut.length) == (2, 2, 3) and edits.audio_length(cut.file) == 8
    quiet, high = edits.load_audio(first.clips[0].file), edits.load_audio(cut.file)
    assert abs(np.abs(quiet[SR:2 * SR]).max() - 0.1) < 0.002
    assert abs(peak_frequency(high) - 220) < 2, peak_frequency(high)
    assert window._toast.text() == "Vocals added to the Mixer"
    print("PASS  parts arrive as they sound, at their place, from two songs")

    window.send_to_mixer(["vocals"], first.id)
    wait(lambda: len(project().track(first.id).clips) == 2)
    assert project().track(first.id).clips[1].start == 8
    window._send_all_button.click()
    wait(lambda: len(project().tracks) == 7)
    assert abs(project().bpm - 120) < 2, project().bpm  # from the drums, though bass came first
    for _ in range(2):
        mixer.undo()
    assert len(project().tracks) == 3 and len(project().tracks[0].clips) == 1
    print("PASS  sending onto an existing track, and sending all parts")

    # ---- editing with the mouse and keyboard ----
    window.show_page("mixer")
    settled()
    pause(0.1)
    timeline = view._timeline
    mixer.edit(replace(project(), snap=False, bpm=120, beat_offset=0))
    clip_id = third.clips[0].id

    def at(seconds, row):
        return QPoint(round(view._view.x(seconds)), row * ROW + 50)

    def drag(begin, end, row):
        QTest.mousePress(timeline, Qt.MouseButton.LeftButton, pos=at(begin, row))
        for step in (0.5, 1):
            QTest.mouseMove(timeline, at(begin + (end - begin) * step, row))
            pause(0.02)
        QTest.mouseRelease(timeline, Qt.MouseButton.LeftButton, pos=at(end, row))

    clip = lambda: project().find(clip_id)[1]
    near = 2 / view._view.scale  # two pixels
    drag(3, 5, 2)
    assert abs(clip().start - 2) < near and mixer.selected_clip == clip_id
    assert window._track_panel.isVisible() and not window._master_panel.isVisible()
    QTest.keyClick(window, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert clip().start == 0
    QTest.keyClick(window, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    assert abs(clip().start - 2) < near
    view._snap.setChecked(True)
    drag(5, 6.2, 2)
    assert clip().start in (3.0, 3.5), clip()
    mixer.edit(edits.move_clip(project(), clip_id, 3))
    drag(3 + near, 5.1, 2)
    assert (clip().start, clip().offset, clip().length) == (5, 2, 10)
    drag(15 - near, 11.9, 2)
    assert (clip().start, clip().length) == (5, 7)
    print("PASS  drag, trim, snap, undo and redo")

    # ---- looping ----
    ruler = view._ruler

    def drag_x(widget, begin, end, y):
        begin, end = (round(view._view.x(time)) for time in (begin, end))
        QTest.mousePress(widget, Qt.MouseButton.LeftButton, pos=QPoint(begin, y))
        for x in ((begin + end) // 2, end):
            QTest.mouseMove(widget, QPoint(x, y))
            pause(0.02)
        assert view._view.loop is not None
        QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, pos=QPoint(end, y))
        assert view._view.loop is None

    loop = lambda: (project().loop_start, project().loop_end)
    steps = project()
    view._loop.click()  # with nothing chosen: four bars, not the whole mix
    assert project().loop == (0, 8) and view._loop_end.value() == 8
    QTest.mouseDClick(ruler, Qt.MouseButton.LeftButton, pos=QPoint(50, 5))
    assert project().loop is None and loop() == (0, 0) and not view._loop.isChecked()
    drag_x(ruler, 2.05, 6.1, 10)
    assert project().loop == (2, 6)  # snapped to the beat
    assert (view._loop_start.text(), view._loop_end.text()) == ("0:02.00", "0:06.00")
    drag_x(ruler, 6, 9, 10)
    drag_x(ruler, 2, 4, 30)
    assert project().loop == (4, 9)  # by its edges
    drag_x(timeline, 1, 3, 3 * ROW + 40)
    assert project().loop == (1, 3)  # below the tracks

    def type_in(box, text):
        box.setFocus()
        box.lineEdit().selectAll()
        QTest.keyClicks(box.lineEdit(), text)
        QTest.keyClick(box.lineEdit(), Qt.Key.Key_Return)
        assert not box.hasFocus()

    view._loop.click()
    assert project().loop is None and loop() == (1, 3)
    type_in(view._loop_end, "0:05.25")
    type_in(view._loop_start, "2,5")
    assert project().loop == (2.5, 5.25) and view._loop.isChecked()
    type_in(view._loop_start, "1:05")  # past the end, so the whole section moves
    assert project().loop == (65, 67.75)
    view._loop_clip.click()
    assert project().loop == (5, 12)
    mixer.undo()
    type_in(view._loop_start, "2")
    type_in(view._loop_end, "3")
    player = mixer.player
    player.seek(2.9 * SR)
    for _ in range(10):  # 0.23 s, so it has to wrap
        player._callback(np.empty((1024, 2), dtype=np.float32), 1024, None, None)
    assert player.position == round(2.9 * SR) + 10240 - SR, player.position / SR
    mixer.edit(steps)
    print("PASS  loop by dragging, by its edges, by typing and by clip, and playback wraps")

    # ---- fades ----
    panel = window._fade_panel
    assert not panel.isVisible()
    mixer.select(None)
    QTest.keyClick(window, Qt.Key.Key_F)
    assert panel.isVisible() and "Whole mix" in panel._title.text()
    length = project().end
    type_in(panel.boxes["out"]["start"], "0:10")
    assert edits.fade_times(project(), None, "out") == (10, length)
    assert mixer.player.plan.ramps[0].end == round(length * SR)
    window._master_panel._reset.click()
    assert project().master.fade_out.length  # Reset is for the effects only
    panel.removes["out"].click()
    assert not project().master.fade_out.length and not mixer.player.plan.ramps

    mixer.select(third.id, clip_id)  # it runs from 5 to 12
    fade = lambda which: edits.fade_times(project(), clip_id, which)
    boxes = panel.boxes
    assert "Vocals" in panel._title.text() and boxes["in"]["start"].text() == "0:05.00"
    type_in(boxes["in"]["end"], "0:07.5")
    assert fade("in") == (5, 7.5) and boxes["in"]["length"].value() == 2.5
    type_in(boxes["in"]["start"], "6")
    assert fade("in") == (6, 7.5)
    type_in(boxes["out"]["length"], "3")
    assert fade("out") == (9, 12) and boxes["out"]["start"].text() == "0:09.00"
    type_in(boxes["out"]["start"], "0:01")  # before the clip
    assert fade("out") == (5, 12) and boxes["out"]["start"].value() == 5
    panel.curves["out"].setCurrentIndex(1)
    assert clip().fade_out.curve == "smooth" and clip().fade_in.curve == "linear"
    mixer.undo()
    assert clip().fade_out.curve == "linear" and panel.curves["out"].currentData() == "linear"
    panel.removes["in"].click()
    panel.removes["out"].click()
    assert fade("in") == (5, 5) and fade("out") == (12, 12)

    def drag_handle(begin, end):
        top = 2 * ROW + 11
        begin, end = (round(view._view.x(time)) for time in (begin, end))
        QTest.mousePress(timeline, Qt.MouseButton.LeftButton, pos=QPoint(begin, top))
        for x in ((begin + end) // 2, end):
            QTest.mouseMove(timeline, QPoint(x, top))
            pause(0.02)
        QTest.mouseRelease(timeline, Qt.MouseButton.LeftButton, pos=QPoint(end, top))

    drag_handle(5 + 2 * near, 6.1)
    drag_handle(12 - 2 * near, 10.1)
    assert fade("in") == (5, 6) and fade("out") == (10, 12)  # snapped to the beat
    drag_handle(6, 8)
    assert fade("in") == (5, 8) and (clip().start, clip().length) == (5, 7)
    QTest.keyClick(window, Qt.Key.Key_F)
    assert not panel.isVisible()
    for which in ("in", "out"):
        mixer.edit(edits.set_fade(project(), clip_id, which, 0, 0))
    print("PASS  fades by typing and by handle, for a clip and the whole mix")

    view.seek(8)
    QTest.keyClick(window, Qt.Key.Key_S)
    track = project().track(third.id)
    assert [(c.start, c.length) for c in track.clips] == [(5, 3), (8, 4)]
    QTest.keyClick(window, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier)
    track = project().track(third.id)
    assert len(track.clips) == 3 and track.clips[-1].start == 12
    assert mixer.selected_clip == track.clips[-1].id
    QTest.keyClick(window, Qt.Key.Key_Delete)
    assert len(project().track(third.id).clips) == 2 and mixer.selected_clip is None

    name = view._headers[third.id].name
    name.setFocus()
    name.selectAll()
    QTest.keyClicks(name, "Sad singer")  # an S here must not split, nor a space play
    QTest.keyClick(name, Qt.Key.Key_Return)
    assert project().track(third.id).name == "Sad singer" and not name.hasFocus()
    assert len(project().track(third.id).clips) == 2 and not mixer.player.playing
    print("PASS  split, duplicate, delete and rename, with typing kept apart")

    header = view._headers[third.id]
    steps = len(mixer._undo)
    for value in (90, 80, 70):
        header.volume.setValue(value)
    assert len(mixer._undo) == steps + 1 and project().track(third.id).volume == 0.7
    header.pan.setValue(-50)
    header.mute.click()
    assert mixer.player.plan.gains[third.id] == (0, 0)
    header.mute.click()
    assert np.allclose(mixer.player.plan.gains[third.id], (0.7, 0.35))
    window._track_panel._sliders["pitch"][0].setValue(-12)
    assert mixer.player.plan.pieces, "the old sound plays until the new one is ready"
    settled()
    assert project().track(third.id).effects.pitch == -12
    made = mixer.rendered_clip(*project().find(project().track(third.id).clips[0].id))
    assert abs(peak_frequency(made.audio[:4 * SR]) - 147) < 2
    mixer.select(None)
    assert window._master_panel.isVisible() and not window._track_panel.isVisible()
    window._master_panel._sliders["compressor"][0].setValue(50)
    view._master_volume.setValue(80)
    assert project().master.compressor == 0.5 and project().master.volume == 0.8
    print("PASS  volume, pan, mute, track effects and master, one undo step per slider move")

    # ---- export ----
    for path, format_name in ((WORK / "mix.mp3", "MP3"), (WORK / "mix.wav", "WAV")):
        dialog = mixer_view.MixExportDialog

        class Chosen(dialog):
            def exec(self):
                self.path = path
                self._format.setCurrentText(format_name)
                return True

        mixer_view.MixExportDialog = Chosen
        view._export.click()
        mixer_view.MixExportDialog = dialog
        assert mixer.exporting and not view._export.isEnabled()
        wait(lambda: not mixer.exporting)
        assert "Saved and checked" in messages[-1], messages
        assert abs(io.probe(path)["duration"] - project().end) < 0.1 and project().end == 12
    mixed = io.decode(WORK / "mix.wav")
    spectrum = np.abs(np.fft.rfft(mixed[5 * SR:8 * SR].mean(axis=1)))
    level = lambda hz: spectrum[round(hz * 3) - 3:round(hz * 3) + 4].max()
    assert min(level(110), level(147)) > 20 * level(350)  # from the first and second song
    print("PASS  exported MP3 and WAV hold both songs' parts, at the right length")

    # ---- saving ----
    saved = WORK / "My mix.msrproj"
    QFileDialog.getSaveFileName = lambda *_args: (str(saved.with_suffix("")), "")
    QTest.keyClick(window, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
    assert saved.exists() and not mixer.unsaved and view._title.text() == "My mix"
    kept = project()
    view._headers[third.id].volume.setValue(20)
    assert mixer.unsaved and "not saved" in view._title.text()
    changed = project()
    window.close()

    window = MainWindow()  # as if the app was started again
    window.show()
    mixer, view = window.mixer, window.mixer_view
    assert mixer.project == changed and mixer.unsaved and mixer.name == "My mix"
    assert window.page == "mixer" and view._board.isVisible()
    answers = [QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Discard]
    QMessageBox.question = lambda *_args: answers.pop(0)
    QFileDialog.getOpenFileName = lambda *_args: (str(saved), "")
    view.new()
    assert mixer.project == changed  # cancelled
    view.open()
    assert mixer.project == kept and not mixer.unsaved and not mixer.can_undo
    settled()
    view.new()
    assert not mixer.project.tracks and view._empty.isVisible()
    (WORK / "bad.msrproj").write_text("{}")
    QFileDialog.getOpenFileName = lambda *_args: (str(WORK / "bad.msrproj"), "")
    view.open()
    assert messages[-1].startswith("WARNING This isn't a mixer project")
    print("PASS  save, reopen, autosave after closing, and a damaged file")

    (edits.CLIPS / kept.tracks[0].clips[0].file).unlink()
    mixer.open(saved)
    settled()
    assert "can't be found" in messages[-1], messages
    count = len(messages)
    assert mixer.player.plan.pieces  # the rest still plays
    mixer.export(WORK / "no.mp3", "MP3", "High", messages.append, messages.append)
    wait(lambda: not mixer.exporting)
    assert len(messages) == count + 1 and "can't be found" in messages[-1]
    print("PASS  a missing sound is explained, and the rest keeps working")

    window.close()
    for folder in folders:
        shutil.rmtree(folder)
    shutil.rmtree(WORK)
    print("\nALL PASSED")


if __name__ == "__main__":
    main()
