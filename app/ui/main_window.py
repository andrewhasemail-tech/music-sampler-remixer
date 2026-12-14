"""The main window."""

import os
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFileDialog, QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QProgressBar,
    QPushButton, QScrollArea, QSlider, QVBoxLayout, QWidget)

from app.engine import exporting, io, separation
from app.engine.effects import StemSettings, render
from app.engine.mixer import Channel, Player, channel_gains
from app.ui.assistant_panel import AssistantPanel
from app.ui.effects_panel import EffectsPanel
from app.ui.export_dialog import ExportDialog
from app.ui.track_row import TrackRow
from app.ui.workers import Separation, Task

APP_NAME = "Music Sampler & Remixer"
NOTHING_CHOSEN = "Turn on Export for at least one part"


def clock(seconds):
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setAcceptDrops(True)

        self.song = None            # Path of the open song
        self.stems = {}             # separated stems without effects
        self.settings = {}          # what each stem should sound like
        self.rendered_with = {}     # the settings each playing stem was made with
        self.channels = {}
        self.rows = {}
        self.selected = None
        self.player = Player()
        self._separation = None
        self._busy = False          # loading or exporting
        self._rendering = False
        self._generation = 0        # rises per song, so late results are ignored

        self._render_timer = QTimer(self, singleShot=True, interval=350)
        self._render_timer.timeout.connect(self._render_changes)
        self._position_timer = QTimer(self, interval=40)
        self._position_timer.timeout.connect(self._show_position)
        self._position_timer.start()

        self._build()
        self._update_buttons()
        space = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        space.activated.connect(self._toggle_play)

    # ---- layout ----

    def _build(self):
        self._song_label = QLabel("No song open", objectName="hint")
        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.addWidget(QLabel(APP_NAME, objectName="title"))
        titles.addWidget(self._song_label)
        self._open_button = QPushButton("Open song")
        self._open_button.clicked.connect(self._choose_song)
        self._separate_button = QPushButton("Separate", objectName="primary")
        self._separate_button.clicked.connect(self._toggle_separation)
        self._export_button = QPushButton("Export")
        self._export_button.clicked.connect(self._export)
        header = QHBoxLayout()
        header.addLayout(titles, 1)
        for button in (self._open_button, self._separate_button, self._export_button):
            header.addWidget(button)

        self._rows_layout = QVBoxLayout()
        self._rows_layout.setSpacing(8)
        self._empty = QLabel("Drop a song or video here, or click Open song", objectName="hint")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._rows_layout.addWidget(self._empty, 1)

        self._status = QLabel("", objectName="hint")
        self._progress = QProgressBar(maximum=1000, textVisible=False)
        self._progress.hide()
        status = QHBoxLayout()
        status.addWidget(self._status)
        status.addWidget(self._progress, 1)
        status.addStretch()
        self._match_button = QPushButton("Match playback")
        self._match_button.setToolTip("Set the Export buttons to the parts you can hear now")
        self._match_button.clicked.connect(self._match_playback)
        self._match_button.hide()
        status.addWidget(self._match_button)

        self._play_button = QPushButton("Play")
        self._play_button.setFixedWidth(80)
        self._play_button.clicked.connect(self._toggle_play)
        self._stop_button = QPushButton("Stop")
        self._stop_button.clicked.connect(self._stop)
        self._position = QSlider(Qt.Orientation.Horizontal, maximum=1000)
        self._position.setAccessibleName("Position")
        self._position.sliderMoved.connect(
            lambda value: self.player.seek(self.player.length * value / 1000))
        self._time = QLabel("0:00 / 0:00", objectName="time")
        transport = QFrame(objectName="card")
        bar = QHBoxLayout(transport)
        bar.setContentsMargins(14, 10, 14, 10)
        bar.setSpacing(10)
        bar.addWidget(self._play_button)
        bar.addWidget(self._stop_button)
        bar.addWidget(self._position, 1)
        bar.addWidget(self._time)

        left = QVBoxLayout()
        left.setSpacing(10)
        left.addLayout(self._rows_layout, 1)
        left.addLayout(status)
        left.addWidget(transport)

        self._effects = EffectsPanel()
        self._effects.changed.connect(self._on_effects_changed)
        self.assistant = AssistantPanel(self)
        side = QWidget(objectName="plain")
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(0, 0, 0, 0)
        side_layout.setSpacing(10)
        side_layout.addWidget(self._effects)
        side_layout.addWidget(self.assistant, 1)
        scroll = QScrollArea(widgetResizable=True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(side)
        scroll.setFixedWidth(370)

        body = QHBoxLayout()
        body.setSpacing(12)
        body.addLayout(left, 1)
        body.addWidget(scroll)
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)
        layout.addLayout(header)
        layout.addLayout(body, 1)
        self.setCentralWidget(central)

    @property
    def separating(self):
        return self._separation is not None

    @property
    def idle(self):
        return not self._busy and not self.separating

    def _update_buttons(self):
        separating, idle = self.separating, self.idle
        self._open_button.setEnabled(idle)
        self._separate_button.setText("Cancel" if separating else "Separate")
        self._separate_button.setEnabled(
            separating or (idle and self.song is not None and not self.stems))
        any_chosen = bool(self.stems) and bool(exporting.chosen(self.channels))
        self._export_button.setEnabled(idle and any_chosen)
        nothing_chosen = bool(self.stems) and not any_chosen
        self._export_button.setToolTip(NOTHING_CHOSEN if nothing_chosen else "")
        self._match_button.setVisible(bool(self.stems))
        for widget in (self._play_button, self._stop_button, self._position):
            widget.setEnabled(bool(self.player.tracks))

    def _say(self, text, progress=None):
        self._status.setText(text)
        self._progress.setVisible(progress is not None)
        if progress is not None:
            self._progress.setValue(round(progress * 1000))

    def _show_error(self, message):
        self._say("")
        QMessageBox.warning(self, APP_NAME, message)

    # ---- opening ----

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if self._open_button.isEnabled() and urls and urls[0].isLocalFile():
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.open_song(event.mimeData().urls()[0].toLocalFile())

    def _choose_song(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open a song or video", "",
            "Audio and video (*.mp3 *.wav *.flac *.m4a *.aac *.ogg *.opus *.aiff *.aif *.wma "
            "*.mp4 *.mkv *.mov *.avi *.webm);;All files (*)")
        if path:
            self.open_song(path)

    def open_song(self, path):
        path = Path(path)
        self._start_busy("Opening…")

        def load():
            audio = io.decode(path)
            folder = separation.cache_folder(path)
            stems = separation.load_stems(folder) if separation.is_cached(folder) else None
            return audio, stems

        def done(result):
            audio, stems = result
            self._busy = False
            self.song = path
            self._song_label.setText(path.name)
            self.assistant.new_song()
            if stems:
                self._show_stems(stems)
                self._say("Loaded the stems from last time")
            else:
                self.stems, self.settings, self.rendered_with = {}, {}, {}
                self._show_tracks({"original": audio})
                self._say("Ready. Click Separate to split it into stems.")
            self._update_buttons()

        self._run(load, done)

    def _start_busy(self, text):
        self._busy = True
        self._say(text)
        self._update_buttons()

    def _run(self, function, done, failed=None):
        task = Task(self, function)
        task.succeeded.connect(done)
        task.failed.connect(failed or self._on_busy_failed)
        task.start()

    def _on_busy_failed(self, message):
        self._busy = False
        self._update_buttons()
        self._show_error(message)

    def _show_tracks(self, tracks):
        """Show a newly opened song, with every control back at its default."""
        self._generation += 1
        self.channels = {name: Channel() for name in tracks}
        self.player.load(tracks, self.channels)
        for row in self.rows.values():
            self._rows_layout.removeWidget(row)
            row.deleteLater()
        self._empty.hide()
        self.rows = {}
        for name in tracks:
            row = TrackRow(name, self.channels[name])
            row.selected.connect(self._select)
            row.export_changed.connect(self._on_export_changed)
            row.seek.connect(lambda seconds: self.player.seek(seconds * io.SAMPLE_RATE))
            self.rows[name] = row
            self._rows_layout.addWidget(row, 1)
        self.selected = None
        self._effects.clear()
        self._draw_waveforms(tracks)

    def _draw_waveforms(self, names):
        duration = self.player.length / io.SAMPLE_RATE
        for name in names:
            self.rows[name].show_audio(self.player.tracks[name], duration)

    def _show_stems(self, stems):
        self.stems = stems
        self.settings = {name: StemSettings() for name in stems}
        self.rendered_with = dict(self.settings)
        self._show_tracks(stems)
        self._select("bass")

    # ---- separating ----

    def _toggle_separation(self):
        if self._separation is not None:
            self._separation.cancel()
            self._end_separation("Separation cancelled")
        else:
            self.start_separation()

    def start_separation(self):
        self._separation = Separation(self, self.song)
        self._separation.progress.connect(
            lambda value, text: self._say(f"{text}… {value:.0%}", value))
        self._separation.succeeded.connect(self._on_separated)
        self._separation.failed.connect(self._on_separation_failed)
        self._say("Starting…", 0)
        self._update_buttons()

    def _end_separation(self, text):
        self._separation.deleteLater()
        self._separation = None
        self._say(text)
        self._update_buttons()

    def _on_separated(self, folder):
        self._end_separation("")
        self._start_busy("Loading stems…")

        def done(stems):
            self._busy = False
            self._show_stems(stems)
            self._say("Done. Click a stem to change how it sounds.")
            self._update_buttons()

        self._run(lambda: separation.load_stems(Path(folder)), done)

    def _on_separation_failed(self, message):
        self._end_separation("")
        self._show_error(message)

    # ---- effects ----

    def _select(self, name):
        if name not in self.stems or name == self.selected:
            return
        self.selected = name
        for row in self.rows.values():
            row.set_selected(row.name == name)
        duration = len(self.stems[name]) / io.SAMPLE_RATE
        self._effects.show_stem(name, self.settings[name], duration)

    def _on_effects_changed(self, settings):
        self.settings[self.selected] = settings
        if self._effects.link_tempo.isChecked():
            self.settings = {name: replace(old, tempo=settings.tempo)
                             for name, old in self.settings.items()}
        self._render_timer.start()

    def change_effects(self, name, settings, all_tempos=None):
        """Change effects from code, moving the controls to match."""
        if all_tempos is not None:
            self._effects.link_tempo.setChecked(all_tempos)
        self._select(name)
        self._effects.show_stem(name, settings, len(self.stems[name]) / io.SAMPLE_RATE)
        self._on_effects_changed(settings)

    def _render_changes(self):
        """Re-render the stems whose settings changed since they were last made."""
        changed = {name: new for name, new in self.settings.items()
                   if new != self.rendered_with[name]}
        if self._rendering or not changed:
            return
        self._rendering = True
        if not self._busy:
            self._say(f"Applying effects to {', '.join(changed)}…")
        generation, stems = self._generation, self.stems
        old_length = self.player.length

        def done(tracks):
            self._rendering = False
            if generation != self._generation:
                self._render_changes()
                return
            new_length = max(len(track) for track in {**self.player.tracks, **tracks}.values())
            self.player.replace_tracks(tracks, new_length / old_length)
            self.rendered_with.update(changed)
            # A new length changes the time scale of every waveform.
            self._draw_waveforms(tracks if new_length == old_length else self.rows)
            if not self._busy:
                self._say("Effects applied")
            self._render_changes()

        def failed(message):
            self._rendering = False
            if generation == self._generation:
                self.rendered_with.update(changed)  # don't retry the same settings forever
            self._show_error(message)

        task = Task(self, lambda: {name: render(stems[name], new) for name, new in changed.items()})
        task.succeeded.connect(done)
        task.failed.connect(failed)
        task.start()

    # ---- playing ----

    def _toggle_play(self):
        if self.player.playing:
            self.player.pause()
            return
        try:
            self.player.play()
        except Exception as error:
            self._show_error(f"Could not play sound. Check your speakers or headphones.\n{error}")

    def _stop(self):
        self.player.stop()

    def _show_position(self):
        length = self.player.length
        frame = self.player.position
        self._play_button.setText("Pause" if self.player.playing else "Play")
        if not self._position.isSliderDown():
            self._position.setValue(round(1000 * frame / length) if length else 0)
        seconds = frame / io.SAMPLE_RATE
        self._time.setText(f"{clock(seconds)} / {clock(length / io.SAMPLE_RATE)}")
        for row in self.rows.values():
            row.set_playhead(seconds)

    # ---- exporting ----

    def _on_export_changed(self):
        if not self._busy:
            self._say("" if exporting.chosen(self.channels) else NOTHING_CHOSEN)
        self._update_buttons()

    def _match_playback(self):
        for name, gain in channel_gains(self.channels).items():
            self.rows[name].set_export(gain > 0)

    def _export(self):
        dialog = ExportDialog(self, self.song.stem, self.channels)
        if dialog.exec():
            self.export_to(dialog.path, dialog.format_name, dialog.quality, dialog.separate)

    def export_to(self, path, format_name, quality, separate=False, song_name=None,
                  on_done=None, on_failed=None):
        """Export the chosen stems: one mix to a file, or separate files to a folder.

        The result is shown in a message box, unless `on_done` and `on_failed` are given.
        """
        # Copies, so changes made during the export don't end up in it.
        tracks, settings = dict(self.player.tracks), dict(self.settings)
        rendered_with, stems = dict(self.rendered_with), self.stems
        channels = {name: replace(channel) for name, channel in self.channels.items()}
        song_name = song_name or self.song.stem
        self._start_busy("Exporting…")

        def work():
            for name in exporting.chosen(channels):
                if settings[name] != rendered_with[name]:
                    tracks[name] = render(stems[name], settings[name])
            if separate:
                return exporting.export_separate(
                    tracks, channels, path, song_name, format_name, quality)
            return exporting.export_mix(tracks, channels, path, format_name, quality)

        def done(files):
            self._busy = False
            self._update_buttons()
            self._say(f"Exported and checked {len(files)} file{'s' if len(files) > 1 else ''}")
            if on_done:
                on_done(files)
                return
            box = QMessageBox(self)
            box.setWindowTitle("Export finished")
            box.setText("Saved and checked:\n\n" + "\n".join(
                f"{file.name}  ({clock(info['duration'])}, {info['size'] / 1048576:.1f} MB)"
                for file, info in files.items()))
            show = box.addButton("Open folder", QMessageBox.ButtonRole.ActionRole)
            box.addButton("Done", QMessageBox.ButtonRole.AcceptRole)
            box.exec()
            if box.clickedButton() is show:
                os.startfile(next(iter(files)).parent)

        def failed(message):
            self._busy = False
            self._say("")
            self._update_buttons()
            on_failed(message)

        self._run(work, done, failed if on_failed else None)

    def closeEvent(self, event):
        self.assistant.shutdown()
        self.player.stop()
        self._render_timer.stop()
        self._position_timer.stop()
        if self._separation is not None:
            self._separation.cancel()
        for task in self.findChildren(Task):
            task.wait()
        super().closeEvent(event)
