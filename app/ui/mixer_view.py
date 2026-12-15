"""The Mixer: tracks on a timeline, with a master track."""

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QScrollArea, QScrollBar, QSlider, QVBoxLayout, QWidget)

from app.engine import project as edits
from app.engine.io import SAMPLE_RATE, AudioError
from app.ui.controls import TimeBox, toggle
from app.ui.export_dialog import MixExportDialog
from app.ui.timeline_view import ROW, Ruler, Timeline, View

HEADER = 236
FILES = "Mixer project (*.msrproj)"


def clock(seconds):
    return f"{int(seconds) // 60}:{seconds % 60:04.1f}"


class TrackHeader(QFrame):
    """The controls at the left of a track."""

    def __init__(self, session, track_id):
        super().__init__(objectName="trackHeader")
        self._session, self._id = session, track_id
        self.setFixedSize(HEADER, ROW)
        self.name = QLineEdit(objectName="trackName")
        self.name.setAccessibleName("Track name")
        self.name.editingFinished.connect(self._rename)
        self.mute = toggle("M", "mute", "Mute this track")
        self.solo = toggle("S", "solo", "Solo this track")
        self.mute.toggled.connect(lambda on: self._change(None, muted=on))
        self.solo.toggled.connect(lambda on: self._change(None, solo=on))
        delete = QPushButton("✕", objectName="delete")
        delete.setFixedSize(26, 26)
        delete.setToolTip("Delete this track (Ctrl+Z brings it back)")
        delete.setAccessibleName("Delete this track")
        delete.clicked.connect(self._delete)
        self.volume = QSlider(Qt.Orientation.Horizontal, minimum=0, maximum=150)
        self.volume.setAccessibleName("Track volume")
        self.volume.valueChanged.connect(lambda v: self._change("volume", volume=v / 100))
        self.pan = QSlider(Qt.Orientation.Horizontal, minimum=-100, maximum=100)
        self.pan.setAccessibleName("Track pan")
        self.pan.valueChanged.connect(lambda v: self._change("pan", pan=v / 100))
        self._volume_text = QLabel(objectName="hint")
        self._pan_text = QLabel(objectName="hint")
        for label in (self._volume_text, self._pan_text):
            label.setFixedWidth(38)

        top = QHBoxLayout()
        top.setSpacing(5)
        top.addWidget(self.name, 1)
        for button in (self.mute, self.solo, delete):
            top.addWidget(button)
        grid = QGridLayout()
        grid.setVerticalSpacing(4)
        for row, (text, slider, value) in enumerate((
                ("Vol", self.volume, self._volume_text), ("Pan", self.pan, self._pan_text))):
            grid.addWidget(QLabel(text, objectName="hint"), row, 0)
            grid.addWidget(slider, row, 1)
            grid.addWidget(value, row, 2)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 6, 8, 6)
        layout.setSpacing(4)
        layout.addLayout(top)
        layout.addLayout(grid)

    def show_track(self, track, selected):
        controls = (self.name, self.mute, self.solo, self.volume, self.pan)
        for control in controls:
            control.blockSignals(True)
        if not self.name.hasFocus() or not self.name.isModified():
            if self.name.text() != track.name:
                self.name.setText(track.name)
                self.name.setCursorPosition(0)
        self.name.setToolTip(f"{track.name}\nClick to rename")
        self.name.setStyleSheet(f"color: {track.color}")
        self.mute.setChecked(track.muted)
        self.solo.setChecked(track.solo)
        if not self.volume.isSliderDown():
            self.volume.setValue(round(track.volume * 100))
        if not self.pan.isSliderDown():
            self.pan.setValue(round(track.pan * 100))
        for control in controls:
            control.blockSignals(False)
        self._volume_text.setText(f"{round(track.volume * 100)}%")
        pan = round(track.pan * 100)
        self._pan_text.setText("Mid" if pan == 0 else f"{abs(pan)}{'L' if pan < 0 else 'R'}")
        if self.property("selected") != selected:
            self.setProperty("selected", selected)
            self.style().unpolish(self)
            self.style().polish(self)

    def _change(self, merge, **changes):
        self._session.select(self._id, self._session.selected_clip)
        self._session.edit(edits.change_track(self._session.project, self._id, **changes),
                           merge and (merge, self._id))

    def _rename(self):
        track = next((t for t in self._session.project.tracks if t.id == self._id), None)
        if track is not None and self.name.isModified():
            text = self.name.text().strip() or track.name
            self.name.setText(text)
            self._session.edit(edits.change_track(self._session.project, self._id, name=text))
        self.name.clearFocus()

    def _delete(self):
        self._session.edit(edits.delete_track(self._session.project, self._id))

    def mousePressEvent(self, event):
        self._session.select(self._id, self._session.selected_clip)
        super().mousePressEvent(event)


class MixerView(QWidget):
    want_stem_lab = Signal()
    fade_toggled = Signal()
    analyze_requested = Signal()

    def __init__(self, session, say):
        super().__init__()
        self.session = session
        self._say = say  # shows a short message
        self._view = View()
        self._headers = {}
        self._fit_wanted = True
        self._following = False  # the playhead was in view
        self._build()
        session.changed.connect(self._show_project)
        session.selection_changed.connect(self._show_project)
        session.rendered.connect(self._on_rendered)
        # Queued, so a problem while starting is shown once the window is there.
        session.problem.connect(self._show_problem, Qt.ConnectionType.QueuedConnection)
        self._timer = QTimer(self, interval=40)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self._add_shortcuts()
        self._show_project()

    # ---- layout ----

    def _build(self):
        def button(text, tip, action, name="tool"):
            made = QPushButton(text, objectName=name)
            made.setToolTip(tip)
            made.clicked.connect(lambda: action())
            return made

        self._title = QLabel(objectName="heading")
        self._undo = button("Undo", "Ctrl+Z", self.session.undo)
        self._redo = button("Redo", "Ctrl+Y", self.session.redo)
        self._split = button("Split", "Cut the selected clip at the playhead (S)", self.split)
        self._duplicate = button("Duplicate", "Copy the selected clip (Ctrl+D)", self.duplicate)
        self._delete = button("Delete", "Delete the selected clip (Del)", self.delete)
        self.fade = QPushButton("Fade", objectName="loop", checkable=True)
        self.fade.setToolTip("Fade the selected clip, or the whole mix, in or out (F)")
        self.fade.toggled.connect(lambda: self.fade_toggled.emit())
        self._snap = QCheckBox("Snap")
        self._snap.setToolTip("Line clips up with the beat when you drag them")
        self._snap.toggled.connect(
            lambda on: self.session.edit(replace(self.session.project, snap=on)))
        self._bpm = QDoubleSpinBox(decimals=2, maximum=300, specialValueText="–")
        self._bpm.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        self._bpm.setKeyboardTracking(False)
        self._bpm.setFixedWidth(66)
        self._bpm.setAccessibleName("Beats per minute")
        self._bpm.valueChanged.connect(
            lambda bpm: self.session.edit(replace(self.session.project, bpm=bpm), "bpm"))
        self._bpm.editingFinished.connect(self._bpm.clearFocus)
        self._detect = button("Detect", "Work out the tempo of the selected track", self._find_beat)

        files = QHBoxLayout()
        files.setSpacing(6)
        files.addWidget(self._title)
        files.addStretch()
        for made in (button("New", "Start an empty mix", self.new),
                     button("Open", "Open a saved mix (Ctrl+O)", self.open),
                     button("Save", "Save this mix (Ctrl+S)", self.save),
                     button("Save as", "Save a copy under a new name", self.save_as)):
            files.addWidget(made)
        tools = QHBoxLayout()
        tools.setSpacing(6)
        for made in (self._undo, self._redo, self._split, self._duplicate, self._delete,
                     self.fade):
            tools.addWidget(made)
        tools.addStretch()
        tools.addWidget(self._snap)
        tools.addWidget(QLabel("BPM", objectName="hint"))
        tools.addWidget(self._bpm)
        tools.addWidget(self._detect)
        tools.addWidget(button("Analyze", "Find the tempo, key, chords, sections, loudness and tone of the mix",
                               self.analyze_requested.emit))
        tools.addSpacing(8)
        tools.addWidget(button("−", "Zoom out (Ctrl+mouse wheel)", lambda: self._zoom(1 / 1.5)))
        tools.addWidget(button("+", "Zoom in (Ctrl+mouse wheel)", lambda: self._zoom(1.5)))
        tools.addWidget(button("Fit", "Show the whole mix", self.fit))

        self._ruler = Ruler(self.session, self._view)
        self._ruler.loop_cleared.connect(self.clear_loop)
        self._timeline = Timeline(self.session, self._view)
        for area in (self._ruler, self._timeline):
            area.seek.connect(self.seek)
            area.loop_chosen.connect(self.set_loop)
            area.loop_dragged.connect(self._redraw)
        self._timeline.zoom.connect(self._zoom)
        self._timeline.scrolled.connect(
            lambda pixels: self._scroll.setValue(self._scroll.value() + round(pixels)))
        self._header_list = QVBoxLayout()
        self._header_list.setContentsMargins(0, 0, 0, 0)
        self._header_list.setSpacing(0)
        self._header_list.addStretch()
        inside = QWidget(objectName="plain")
        inside_layout = QHBoxLayout(inside)
        inside_layout.setContentsMargins(0, 0, 0, 0)
        inside_layout.setSpacing(0)
        inside_layout.addLayout(self._header_list)
        inside_layout.addWidget(self._timeline, 1)
        self._tracks = QScrollArea(widgetResizable=True)
        self._tracks.setWidget(inside)
        self._tracks.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll = QScrollBar(Qt.Orientation.Horizontal)
        self._scroll.valueChanged.connect(self._on_scroll)

        self._empty = QWidget()
        text = QLabel("Your mix is empty.\n\nIn the Stem Lab, open a song, separate it, and press "
                      "Send to Mixer on the parts you want.\nYou can mix parts from different songs.",
                      objectName="hint")
        text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        go = button("Go to the Stem Lab", "", self.want_stem_lab.emit, "primary")
        empty_layout = QVBoxLayout(self._empty)
        empty_layout.addStretch()
        empty_layout.addWidget(text)
        empty_layout.addWidget(go, 0, Qt.AlignmentFlag.AlignCenter)
        empty_layout.addStretch()

        ruler_row = QHBoxLayout()
        ruler_row.setSpacing(0)
        ruler_row.addSpacing(HEADER)
        ruler_row.addWidget(self._ruler, 1)
        scroll_row = QHBoxLayout()
        scroll_row.setSpacing(0)
        scroll_row.addSpacing(HEADER)
        scroll_row.addWidget(self._scroll, 1)
        self._board = QWidget()
        board_layout = QVBoxLayout(self._board)
        board_layout.setContentsMargins(0, 0, 0, 0)
        board_layout.setSpacing(0)
        board_layout.addLayout(ruler_row)
        board_layout.addWidget(self._tracks, 1)
        board_layout.addLayout(scroll_row)

        self._play = button("Play", "Space", self.toggle_play, "")
        self._play.setFixedWidth(76)
        self._stop = button("Stop", "Stop and go back to the start", self.stop, "")
        self._loop = QPushButton("Loop", objectName="loop", checkable=True)
        self._loop.setToolTip("Repeat the yellow section while playing")
        self._loop.clicked.connect(self._toggle_loop)
        self._loop_start, self._loop_end = TimeBox("Loop start"), TimeBox("Loop end")
        for box in (self._loop_start, self._loop_end):
            box.setRange(0, 24 * 3600)
        self._loop_start.valueChanged.connect(lambda time: self._type_loop(start=time))
        self._loop_end.valueChanged.connect(lambda time: self._type_loop(end=time))
        self._loop_clip = button("Loop clip", "Loop the selected clip (L)", self.loop_clip, "")
        self._time = QLabel(objectName="time")
        self._time.setMinimumWidth(120)
        self._master_volume = QSlider(Qt.Orientation.Horizontal, minimum=0, maximum=150)
        self._master_volume.setAccessibleName("Master volume")
        self._master_volume.setMinimumWidth(110)
        self._master_volume.valueChanged.connect(self._on_master_volume)
        self._master_text = QLabel(objectName="hint")
        self._master_text.setFixedWidth(38)
        self._master_effects = button("Effects", "Show the master effects on the right",
                                      lambda: self.session.select(None), "")
        self._export = button("Export mix", "Save the whole mix as an audio file", self.export, "primary")
        self._master = QFrame(objectName="card")
        transport = QHBoxLayout()
        transport.setSpacing(10)
        for widget in (self._play, self._stop, self._time):
            transport.addWidget(widget)
        transport.addStretch()
        for widget in (self._loop, QLabel("from", objectName="hint"), self._loop_start,
                       QLabel("to", objectName="hint"), self._loop_end, self._loop_clip):
            transport.addWidget(widget)
        bar = QHBoxLayout()
        bar.setSpacing(10)
        bars = QVBoxLayout(self._master)
        bars.setContentsMargins(14, 10, 14, 10)
        bars.setSpacing(10)
        bars.addLayout(transport)
        bars.addLayout(bar)
        bar.addWidget(QLabel("Master", objectName="heading"))
        bar.addWidget(self._master_volume, 1)
        for widget in (self._master_text, self._master_effects, self._export):
            bar.addWidget(widget)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addLayout(files)
        layout.addLayout(tools)
        layout.addWidget(self._empty, 1)
        layout.addWidget(self._board, 1)
        layout.addWidget(self._master)

    def _add_shortcuts(self):
        self._shortcuts = []
        for keys, action in (
                ("Ctrl+Z", self.session.undo), ("Ctrl+Y", self.session.redo),
                ("Ctrl+Shift+Z", self.session.redo), ("Ctrl+D", self.duplicate), ("S", self.split),
                ("F", self.fade.toggle), ("L", self.loop_clip), ("Delete", self.delete), ("Ctrl+S", self.save), ("Ctrl+O", self.open)):
            shortcut = QShortcut(QKeySequence(keys), self, context=Qt.ShortcutContext.WindowShortcut)
            shortcut.activated.connect(action)
            self._shortcuts.append(shortcut)

    # ---- showing ----

    def _show_problem(self, text):
        QMessageBox.warning(self, "Mixer", text)

    def _show_project(self):
        session, project = self.session, self.session.project
        self._title.setText(session.name + ("  •  not saved" if session.unsaved else ""))
        self._fit_wanted = self._fit_wanted or not project.tracks
        self._empty.setVisible(not project.tracks)
        self._board.setVisible(bool(project.tracks))

        ids = [track.id for track in project.tracks]
        for track_id in [i for i in self._headers if i not in ids]:
            header = self._headers.pop(track_id)
            self._header_list.removeWidget(header)
            header.hide()
            header.deleteLater()
        for index, track in enumerate(project.tracks):
            header = self._headers.get(track.id)
            if header is None:
                header = self._headers[track.id] = TrackHeader(session, track.id)
            if self._header_list.indexOf(header) != index:
                self._header_list.removeWidget(header)
                self._header_list.insertWidget(index, header)
            header.show_track(track, track.id == session.selected_track)
        self._timeline.setMinimumHeight(len(ids) * ROW)

        self._undo.setEnabled(session.can_undo)
        self._redo.setEnabled(session.can_redo)
        for widget in (self._split, self._duplicate, self._delete, self._loop_clip):
            widget.setEnabled(session.selected_clip is not None)
        self._detect.setEnabled(session.selected_track is not None)
        self._export.setEnabled(bool(project.end) and not session.exporting)
        self._export.setText("Exporting…" if session.exporting else "Export mix")
        for widget in (self._play, self._stop, self._loop, self._loop_start, self._loop_end):
            widget.setEnabled(bool(project.end))
        for widget, show in (
                (self._snap, lambda: self._snap.setChecked(project.snap)),
                (self._bpm, lambda: self._bpm.setValue(project.bpm)),
                (self._loop, lambda: self._loop.setChecked(project.loop_on)),
                (self._loop_start, lambda: self._loop_start.setValue(project.loop_start)),
                (self._loop_end, lambda: self._loop_end.setValue(project.loop_end)),
                (self._master_volume, lambda: self._master_volume.isSliderDown()
                 or self._master_volume.setValue(round(project.master.volume * 100)))):
            widget.blockSignals(True)
            show()
            widget.blockSignals(False)
        self._master_text.setText(f"{round(project.master.volume * 100)}%")
        self._update_scroll()
        self._redraw()

    def _redraw(self):
        self._ruler.update()
        self._timeline.update()

    def _on_rendered(self):
        self._timeline.update()

    def _tick(self):
        if not self.isVisible():
            return
        if self._fit_wanted and self.session.project.tracks and self._timeline.width() > 100:
            self._fit_wanted = False
            self.fit()
        player = self.session.player
        playing = player.playing
        self._play.setText("Pause" if playing else "Play")
        seconds = player.position / SAMPLE_RATE
        self._time.setText(f"{clock(seconds)} / {clock(self.session.project.end)}")
        in_view = 0 <= self._view.x(seconds) < self._timeline.width() - 20
        if playing and self._following and not in_view:
            self._scroll.setValue(round(seconds * self._view.scale))
            in_view = True
        self._following = in_view
        self._timeline.move_playhead()
        self._ruler.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_scroll()

    def _update_scroll(self):
        width = max(1, self._timeline.width())
        total = round((self.session.project.end + 15) * self._view.scale)
        self._scroll.setPageStep(width)
        self._scroll.setSingleStep(60)
        self._scroll.setRange(0, max(0, total - width))
        self._scroll.setVisible(total > width)

    def _on_scroll(self, value):
        self._view.scroll = value / self._view.scale
        self._redraw()

    def _zoom(self, factor, x=None):
        x = self._timeline.width() / 2 if x is None else x
        fixed = self._view.seconds(x)
        self._view.scale = max(1.0, min(400.0, self._view.scale * factor))
        self._update_scroll()
        self._scroll.setValue(round(fixed * self._view.scale - x))
        self._on_scroll(self._scroll.value())

    def fit(self):
        length = max(self.session.project.end, 4) * 1.03
        self._view.scale = max(1.0, min(400.0, self._timeline.width() / length))
        self._update_scroll()
        self._scroll.setValue(0)
        self._on_scroll(0)

    # ---- playing ----

    def seek(self, seconds):
        self.session.player.seek(seconds * SAMPLE_RATE)
        self._redraw()

    def toggle_play(self):
        player = self.session.player
        if player.playing:
            player.pause()
            return
        try:
            player.play()
        except Exception as error:
            QMessageBox.warning(self, "Mixer", "Could not play sound. Check your speakers or "
                                f"headphones.\n{error}")

    def stop(self):
        self.session.player.stop()
        self._redraw()

    def set_loop(self, start, end):
        """Choose the section to loop, and turn looping on."""
        self.session.edit(replace(
            self.session.project, loop_on=True, loop_start=start, loop_end=end))
        player = self.session.player
        if player.playing and not start <= player.position / SAMPLE_RATE < end:
            self.seek(start)  # otherwise it might never reach the section

    def clear_loop(self):
        self.session.edit(replace(
            self.session.project, loop_on=False, loop_start=0.0, loop_end=0.0))

    def _type_loop(self, start=None, end=None):
        project = self.session.project
        length = project.loop_end - project.loop_start
        if length < edits.SHORTEST:
            length = self._usual_loop()
        if start is not None:
            end = project.loop_end if project.loop_end > start else start + length
        else:
            end = max(end, edits.SHORTEST)
            start = project.loop_start if project.loop_start < end else max(0.0, end - length)
        self.set_loop(start, end)

    def _usual_loop(self):
        """Four bars, or 8 seconds if the tempo isn't known."""
        bpm = self.session.project.bpm
        return 16 * 60 / bpm if bpm > 0 else 8.0

    def _toggle_loop(self, on):
        project = self.session.project
        if not on:
            self.session.edit(replace(project, loop_on=False))
        elif project.loop_end - project.loop_start >= edits.SHORTEST:
            self.set_loop(project.loop_start, project.loop_end)
        else:
            # Begin with a short section at the playhead, so there are edges to drag.
            length = min(self._usual_loop(), project.end)
            start = min(self.session.player.position / SAMPLE_RATE, project.end - length)
            self.set_loop(start, start + length)
            self._say("Drag the yellow edges at the top, or type times, to change the loop")

    def loop_clip(self):
        if self.session.selected_clip:
            track, clip = self.session.project.find(self.session.selected_clip)
            self.set_loop(clip.start, track.clip_end(clip))

    # ---- editing ----

    def split(self):
        clip = self.session.selected_clip
        if clip is None:
            return
        time = self.session.player.position / SAMPLE_RATE
        result = edits.split_clip(self.session.project, clip, time)
        if result is self.session.project:
            self._say("Move the playhead inside the selected clip first")
        self.session.edit(result)

    def duplicate(self):
        if self.session.selected_clip:
            track = self.session.selected_track
            result, copy = edits.duplicate_clip(self.session.project, self.session.selected_clip)
            self.session.edit(result)
            self.session.select(track, copy)

    def delete(self):
        if self.session.selected_clip:
            self.session.edit(edits.delete_clip(self.session.project, self.session.selected_clip))

    def _find_beat(self):
        self._say("Listening for the beat…")
        self.session.find_beat(self.session.selected_track, lambda beat: self._say(
            f"Tempo set to {self.session.project.bpm:g} BPM" if beat
            else "No clear beat found. You can type the BPM yourself."))

    def _on_master_volume(self, value):
        master = replace(self.session.project.master, volume=value / 100)
        self.session.edit(replace(self.session.project, master=master), "master volume")

    # ---- files ----

    def _may_replace(self):
        """Ask about unsaved changes. Returns False to stay with this mix."""
        if not self.session.unsaved or not self.session.project.tracks:
            return True
        buttons = QMessageBox.StandardButton
        answer = QMessageBox.question(
            self, "Save this mix?", f"Save the changes to {self.session.name} first?",
            buttons.Save | buttons.Discard | buttons.Cancel)
        return self.save() if answer == buttons.Save else answer == buttons.Discard

    def new(self):
        if self._may_replace():
            self.session.new()

    def open(self):
        if not self._may_replace():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Open a mix", str(edits.PROJECTS), FILES)
        if path:
            try:
                self.session.open(path)
                self._fit_wanted = True
            except AudioError as error:
                QMessageBox.warning(self, "Mixer", str(error))

    def save(self):
        return self._save_to(self.session.path) if self.session.path else self.save_as()

    def save_as(self):
        edits.PROJECTS.mkdir(parents=True, exist_ok=True)
        start = edits.PROJECTS / (self.session.name + edits.EXTENSION)
        path, _ = QFileDialog.getSaveFileName(self, "Save this mix", str(start), FILES)
        if not path:
            return False
        path = Path(path)
        if path.suffix.lower() != edits.EXTENSION:
            path = path.with_name(path.name + edits.EXTENSION)
        return self._save_to(path)

    def _save_to(self, path):
        try:
            self.session.save(path)
        except OSError as error:
            QMessageBox.warning(self, "Mixer", f"Could not save there. Try another folder.\n{error}")
            return False
        self._say(f"Saved {self.session.name}")
        return True

    def export(self):
        dialog = MixExportDialog(self, self.session.name)
        if dialog.exec():
            self.session.export(
                dialog.path, dialog.format_name, dialog.quality, self.window().show_exported,
                lambda message: QMessageBox.warning(self, "Mixer", message))
