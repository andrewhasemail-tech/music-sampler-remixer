"""The main window."""

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QScrollArea,
    QButtonGroup, QFileDialog, QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
    QProgressBar, QPushButton, QScrollArea, QSlider, QStackedWidget, QVBoxLayout, QWidget)

from app.engine import analysis, exporting, io, project as edits, separation
from app.engine.beats import detect_beat
from app.engine.effects import StemSettings, render
from app.engine.mixer import Channel, Player
from app.ui.assistant_panel import AssistantPanel
from app.ui.controls import Toast
from app.ui.effects_panel import EffectsPanel, MasterPanel, TrackPanel
from app.ui.export_dialog import ExportDialog
from app.ui.fade_panel import FadePanel
from app.ui.mixer_view import MixerView
from app.ui.session import MixerSession
from app.ui.style import STEM_COLORS
from app.ui import reproduce, sources
from app.ui.analysis_panel import AnalysisPanel
from app.ui.sound_device import SoundDevice
from app.ui.synth_view import SynthView
from app.ui.track_row import TrackRow
from app.ui.update_button import UpdateButton
from app.ui.workers import Separation, Task

PAGES = ("mixer", "lab", "synth")

APP_NAME = "Music Sampler & Remixer"


def clock(seconds):
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setAcceptDrops(True)

        self.song = None            # Path of the open song
        self.stems = {}             # separated stems without effects
        self.info = {}              # what is known about the split: instruments heard etc.
        self.settings = {}          # what each stem should sound like
        self._memory = {}           # each stem's slow effects, to reuse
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

        self.mixer = MixerSession(self)
        self._build()
        self.mixer.changed.connect(self._show_panel)
        self.mixer.selection_changed.connect(self._show_panel)
        self.mixer.restore()
        self.show_page("mixer")
        self._update_buttons()
        space = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        space.activated.connect(self._on_space)

    # ---- layout ----

    def _build(self):
        self._tabs = {}
        tabs = QHBoxLayout()
        tabs.setSpacing(6)
        tabs.addWidget(QLabel(APP_NAME, objectName="title"))
        tabs.addSpacing(24)
        group = QButtonGroup(self)
        for page, text, tip in (
                ("mixer", "Mixer", "Build a mix from parts of any songs"),
                ("lab", "Stem Lab", "Open a song, split it and change its parts"),
                ("synth", "Synth", "Play, record and design sounds on a synthesizer")):
            tab = QPushButton(text, objectName="tab", checkable=True)
            tab.setToolTip(tip)
            tab.clicked.connect(lambda _checked, p=page: self.show_page(p))
            group.addButton(tab)
            tabs.addWidget(tab)
            self._tabs[page] = tab
        tabs.addStretch()
        self.update_button = UpdateButton(self)
        tabs.addWidget(self.update_button)

        self._song_label = QLabel("No song open", objectName="heading")
        self._open_button = QPushButton("Open song")
        self._open_button.clicked.connect(self._choose_song)
        self._separate_button = QPushButton("Separate", objectName="primary")
        self._separate_button.clicked.connect(self._toggle_separation)
        self._mode = QComboBox()
        self._mode.addItems(["Auto", "4 parts", "6 parts"])
        self._mode.setAccessibleName("How many parts")
        self._mode.setToolTip(
            "How many parts to split into.\n"
            "Auto: listens first, and adds Guitar and Piano parts only if it hears them.\n"
            "4 parts: drums, bass, vocals, other.\n"
            "6 parts: drums, bass, vocals, guitar, piano, other.")
        self._mode.currentIndexChanged.connect(lambda _index: self._update_buttons())
        self._heard = QLabel("", objectName="hint")
        self._heard.setToolTip("Instruments the app heard in this song")
        self._heard.hide()
        self._export_button = QPushButton("Export to files")
        self._export_button.setToolTip("Save parts of this song without using the Mixer")
        self._export_button.clicked.connect(self._export)
        header = QHBoxLayout()
        header.addWidget(self._song_label, 1)
        header.addWidget(self._open_button)
        header.addWidget(self._mode)
        header.addWidget(self._separate_button)
        self._analyze_button = QPushButton("Analyze")
        self._analyze_button.setToolTip("Find the tempo, key, chords, sections, loudness and tone of this song")
        self._analyze_button.clicked.connect(lambda: self.analyze("song"))
        header.addWidget(self._analyze_button)
        header.addWidget(self._export_button)
        heard = QHBoxLayout()
        heard.addWidget(self._heard)
        heard.addStretch()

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
        self._send_all_button = QPushButton("Send all to Mixer", objectName="send")
        self._send_all_button.setFixedHeight(28)
        self._send_all_button.setToolTip("Add every part to the Mixer, each on its own track")
        self._send_all_button.clicked.connect(lambda: self.send_to_mixer(list(self.stems)))
        status.addWidget(self._send_all_button)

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

        lab = QWidget()
        left = QVBoxLayout(lab)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(10)
        left.addLayout(header)
        left.addLayout(heard)
        # Parts fill the space, and scroll when there are too many to fit (such as split drums).
        rows = QWidget(objectName="plain")
        rows.setLayout(self._rows_layout)
        self._rows_layout.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(widgetResizable=True, frameShape=QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(rows)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")
        left.addWidget(scroll, 1)
        left.addLayout(status)
        left.addWidget(transport)

        self._toast = Toast(self)
        self.mixer_view = MixerView(self.mixer, self._toast.say)
        self.mixer_view.want_stem_lab.connect(lambda: self.show_page("lab"))
        self._pages = QStackedWidget()
        self.synth = SynthView(self.mixer)
        self.synth.sent.connect(self._toast.say)
        self.synth.problem.connect(self._show_error)
        self._pages.addWidget(self.mixer_view)
        self._pages.addWidget(lab)
        self._pages.addWidget(self.synth)

        self._effects = EffectsPanel()
        self._effects.changed.connect(self._on_panel_changed)
        self._track_panel = TrackPanel()
        self._track_panel.changed.connect(self._on_track_effects)
        self._master_panel = MasterPanel()
        self._master_panel.changed.connect(lambda master: self.mixer.edit(
            replace(self.mixer.project, master=master), "master effects"))
        self._fade_panel = FadePanel(self.mixer)
        self.mixer_view.fade_toggled.connect(self._show_panel)
        self.analysis_panel = AnalysisPanel()
        self.analysis_panel.closed.connect(lambda: self._set_analysis(None))
        self._analysis_page = None   # the page whose analysis is showing
        self.mixer_view.analyze_requested.connect(lambda: self.analyze("mix"))
        self.assistant = AssistantPanel(self)
        self.sound_device = SoundDevice(
            lambda: self.synth.hum.microphone.recording or self.assistant.talk.microphone.recording, self)
        self.sound_device.moved.connect(lambda name: self._toast.say(f"Sound now plays on {name}."))
        self.sound_device.failed.connect(self._toast.say)
        side = QWidget(objectName="plain")
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(0, 0, 0, 0)
        side_layout.setSpacing(10)
        for panel in (self.analysis_panel, self._fade_panel, self._effects, self._track_panel,
                      self._master_panel, self.synth.panel):
            side_layout.addWidget(panel)
        side_layout.addWidget(self.assistant, 1)
        scroll = QScrollArea(widgetResizable=True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(side)
        scroll.setFixedWidth(370)

        body = QHBoxLayout()
        body.setSpacing(12)
        body.addWidget(self._pages, 1)
        body.addWidget(scroll)
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)
        layout.addLayout(tabs)
        layout.addLayout(body, 1)
        self.setCentralWidget(central)

    # ---- the two views ----

    @property
    def page(self):
        return PAGES[self._pages.currentIndex()]

    def show_page(self, page):
        self._pages.setCurrentIndex(PAGES.index(page))
        self._tabs[page].setChecked(True)
        self._show_panel()

    def _show_panel(self):
        """Show the effects that belong to what is selected."""
        track = self.mixer.selected_track
        self._effects.setVisible(self.page == "lab")
        self.synth.panel.setVisible(self.page == "synth")
        self.analysis_panel.setVisible(self._analysis_page is not None and self._analysis_page == self.page)
        self._fade_panel.setVisible(self.page == "mixer" and self.mixer_view.fade.isChecked())
        self._track_panel.setVisible(self.page == "mixer" and track is not None)
        self._master_panel.setVisible(self.page == "mixer" and track is None)
        if track is not None:
            self._track_panel.show_track(self.mixer.project.track(track))
        self._master_panel.show_master(self.mixer.project.master)

    def _on_track_effects(self, effects):
        track = self.mixer.selected_track
        self.mixer.edit(
            edits.set_effects(self.mixer.project, track, effects), ("effects", track))

    def _on_space(self):
        if self.page == "synth":
            if self.synth.player.recording:
                self.synth.stop()
            else:
                self.synth.toggle_play()
        elif self.page == "lab":
            self._toggle_play()
        else:
            self.mixer_view.toggle_play()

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
            separating or (idle and self.song is not None and self._mode_differs()))
        self._mode.setEnabled(idle)
        self._export_button.setEnabled(idle and bool(self.stems))
        self._send_all_button.setVisible(bool(self.stems))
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
        if self.idle and urls and urls[0].isLocalFile():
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
        self.show_page("lab")
        self._start_busy("Opening…")

        def load():
            audio = io.decode(path)
            folder = separation.cached(path)
            stems = separation.load_stems(folder) if folder else None
            return audio, stems, folder and separation.read_info(folder)

        def done(result):
            audio, stems, info = result
            self._busy = False
            self.song = path
            self._song_label.setText(path.name)
            self.assistant.new_song()
            if stems:
                self._show_stems(stems, info, path)
                self._say("Loaded the stems from last time")
            else:
                self.info = {}
                self._show_heard()
                self.stems, self.settings, self.rendered_with, self._memory = {}, {}, {}, {}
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
            row = TrackRow(name, self.channels[name], lambda: self.mixer.project.tracks,
                           self.stem_title(name))
            row.selected.connect(self._select)
            row.section.connect(self._on_section)
            row.send.connect(lambda stem, track: self.send_to_mixer([stem], track))
            row.split.connect(lambda _stem: self.split_drums())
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
        self._show_sections()

    def _show_sections(self):
        for name, settings in self.settings.items():
            section = None
            if settings.trim_start > 0 or settings.trim_end > 0:
                # The waveform shows the song at the tempo it was last made with.
                tempo = self.rendered_with[name].tempo
                end = settings.trim_end or len(self.stems[name]) / io.SAMPLE_RATE
                section = settings.trim_start / tempo, end / tempo
            self.rows[name].show_section(section)

    def stem_title(self, name):
        """A part's name as shown, such as "Other (synth, strings)"."""
        extra = self.info.get("other") if name == "other" else None
        if extra:
            return f"Other ({', '.join(extra)})"
        return {"hh": "Hi-hat"}.get(name, name.capitalize())

    def heard_instruments(self):
        heard = self.info.get("heard") or {}
        found = [(level, name) for name, level in heard.items() if level >= separation.HEARD]
        return [name for _, name in sorted(found, reverse=True)]

    def _show_heard(self):
        found = self.heard_instruments()
        text = "   ".join(f"<span style='color:{STEM_COLORS.get(name, '#c8ced8')}'>● {name}</span>"
                          for name in found)
        self._heard.setText(f"Heard in this song:&nbsp;&nbsp; {text}" if found else "")
        self._heard.setVisible(bool(found))

    def _mode_differs(self):
        """Whether Separate would give different parts from the ones shown."""
        if not self.stems:
            return True
        mode = separation.MODES[self._mode.currentIndex()]
        six = {"guitar", "piano"} <= set(self.stems)
        return (mode == "4" and bool({"guitar", "piano"} & set(self.stems))) or (mode == "6" and not six)

    def _describe_later(self, folder, song):
        """Listen to a song split before the app could, then name what's in Other."""
        from app.engine import instruments
        if not instruments.is_ready() or "heard" in self.info:
            return

        def done(info):
            if self.song != song or not self.stems:
                return
            self.info = info
            self._show_heard()
            if "other" in self.rows:
                self.rows["other"].set_title(self.stem_title("other"))

        self._run(lambda: separation.describe(folder), done, lambda _message: None)

    def _show_stems(self, stems, info=None, song=None):
        self.info = info or {}
        self._show_heard()
        self.stems = stems
        self.settings = {name: StemSettings() for name in stems}
        self.rendered_with = dict(self.settings)
        self._memory = {name: {} for name in stems}
        self._show_tracks(stems)
        self._select("bass")
        folder = separation.cached(song or self.song)
        if folder:
            self._describe_later(folder, song or self.song)

    # ---- separating ----

    def _toggle_separation(self):
        if self._separation is not None:
            self._separation.cancel()
            self._end_separation("Separation cancelled")
        else:
            self.start_separation()

    def split_drums(self):
        """Split the drums part into kick, snare, toms, hi-hat, ride and crash."""
        if self.idle and "drums" in self.stems:
            self.start_separation("drums")

    def start_separation(self, mode=None):
        if mode in separation.MODES:
            self._mode.setCurrentIndex(separation.MODES.index(mode))
        if mode != "drums":
            mode = separation.MODES[self._mode.currentIndex()]
        self._separation = Separation(self, self.song, mode)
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

        def load():
            return separation.load_stems(Path(folder)), separation.read_info(Path(folder))

        def done(result):
            stems, info = result
            self._busy = False
            self._show_stems(stems, info)
            self._say(f"Done: {len(stems)} parts. Click one to change how it sounds.")
            self._update_buttons()

        self._run(load, done)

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

    def _on_section(self, name, section):
        """A section was dragged out on a waveform, or cleared."""
        old = self.settings[name]
        if section is None:
            new = replace(old, trim_start=0.0, trim_end=0.0, loop=False)
        else:
            tempo, length = self.rendered_with[name].tempo, len(self.stems[name]) / io.SAMPLE_RATE
            start, end = (round(time * tempo, 2) for time in section)
            new = replace(old, trim_start=start, trim_end=0.0 if end >= length - 0.02 else end)
        self.change_effects(name, new)

    def _on_panel_changed(self, settings):
        old = self.settings[self.selected]
        if settings.loop and not old.loop and not settings.trim_start and not settings.trim_end:
            # Looping the whole song would change nothing, so begin with a short section.
            length = len(self.stems[self.selected]) / io.SAMPLE_RATE
            section = min(8, length / 2)
            start = self.player.position / io.SAMPLE_RATE * self.rendered_with[self.selected].tempo
            start = round(max(0.0, min(start, length - section)), 2)
            self._toast.say("Drag the yellow edges on the waveform, or type times, to change the loop")
            self.change_effects(self.selected, replace(
                settings, trim_start=start, trim_end=round(start + section, 2)))
            return
        self._on_effects_changed(settings)

    def _on_effects_changed(self, settings):
        self.settings[self.selected] = settings
        if self._effects.link_tempo.isChecked():
            self.settings = {name: replace(old, tempo=settings.tempo)
                             for name, old in self.settings.items()}
        self._show_sections()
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
        generation, stems, memory = self._generation, self.stems, self._memory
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

        def work():
            with ThreadPoolExecutor() as pool:
                made = pool.map(
                    lambda name: render(stems[name], changed[name], memory[name]), changed)
                return dict(zip(changed, made))

        task = Task(self, work)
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
        if self.page != "lab":
            return
        length = self.player.length
        frame = self.player.position
        self._play_button.setText("Pause" if self.player.playing else "Play")
        if not self._position.isSliderDown():
            self._position.setValue(round(1000 * frame / length) if length else 0)
        seconds = frame / io.SAMPLE_RATE
        self._time.setText(f"{clock(seconds)} / {clock(length / io.SAMPLE_RATE)}")
        for row in self.rows.values():
            row.set_playhead(seconds)

    # ---- sending to the mixer ----

    # ---- analysing and copying parts ----

    def _set_analysis(self, page):
        self._analysis_page = page
        self._show_panel()

    def analyze(self, kind, name=None, on_done=None, on_failed=None, start=None, end=None):
        """Analyse a source (see app.ui.sources) and show it in the Analyze panel."""
        try:
            identity, work = sources.find(self, kind, name)
        except sources.SourceError as error:
            (on_failed or self._show_error)(str(error))
            return
        what = {"song": "the song", "mix": "the mix", "synth": "the Synth part"}.get(kind, name)
        page = "mixer" if kind in ("mix", "track") else "lab" if kind in ("song", "stem") else self.page
        if page != "synth":
            self.analysis_panel.busy(what)
            self._set_analysis(page)

        def job():
            audio, harmonic = work()
            audio, harmonic = sources.cut(audio, start, end), sources.cut(harmonic, start, end)
            return analysis.remembered(["overview", identity, start, end],
                                       lambda: analysis.overview(audio, harmonic))

        def done(result):
            if page != "synth":
                self.analysis_panel.show_result(what, result, judge=kind in ("song", "mix"))
            if on_done:
                on_done(result)

        def failed(message):
            self.analysis_panel.failed(message)
            (on_failed or self._show_error)(message)

        self._run(job, done, failed)

    def reproduce(self, stem, on_done=None, on_failed=None):
        """Copy a part of the song into the Synth tab and the Mixer (see app.ui.reproduce)."""
        reproduce.start(self, stem, on_done, on_failed)

    def send_to_mixer(self, names, track_id=None, on_done=None, on_failed=None):
        """Add stems to the mixer as they sound now, on new tracks or on an existing one."""
        song = self.song.stem[:80]
        stems, tracks = self.stems, dict(self.player.tracks)
        settings, rendered_with = dict(self.settings), dict(self.rendered_with)
        volumes = {name: self.channels[name].volume for name in names}

        def make(name):
            wanted = settings[name]
            start, end = 0.0, len(stems[name]) / io.SAMPLE_RATE
            trimmed = (wanted.trim_start > 0 or wanted.trim_end > 0) and not wanted.loop
            if trimmed:
                # Send the whole part and trim the clip instead, so it can be extended again.
                start, end = wanted.trim_start, min(wanted.trim_end or end, end)
                wanted = replace(wanted, trim_start=0.0, trim_end=0.0)
            same = wanted == rendered_with[name]
            audio = tracks[name] if same else render(stems[name], wanted)
            if volumes[name] != 1:
                audio = audio * np.float32(volumes[name])
            place = start / wanted.tempo
            length = min(len(audio) / io.SAMPLE_RATE, end / wanted.tempo) - place
            return (audio, f"{self.stem_title(name)} – {song}", STEM_COLORS[name],
                    place, place, length)

        def parts():
            with ThreadPoolExecutor(3) as pool:
                return list(pool.map(make, names))

        def find_beat():
            # Drums show the beat best, even if it's another part that is sent.
            drums = stems.get("drums")
            if drums is None:  # the drums were split into kick, snare and so on
                drums = sum(stems[name] for name in separation.DRUM_PARTS if name in stems)
            beat, tempo = detect_beat(drums), settings[names[0]].tempo
            return beat and (round(beat[0] * tempo, 2), beat[1] / tempo)

        def done():
            what = self.stem_title(names[0]) if len(names) == 1 else f"{len(names)} parts"
            self._toast.say(f"{what} added to the Mixer")
            if on_done:
                on_done()

        self._toast.say("Sending to the Mixer…")
        self.mixer.add_parts(parts, find_beat, track_id, done, on_failed or self._show_error)

    # ---- exporting ----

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
            (on_done or self.show_exported)(files)

        def failed(message):
            self._busy = False
            self._say("")
            self._update_buttons()
            on_failed(message)

        self._run(work, done, failed if on_failed else None)

    def show_exported(self, files):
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

    def closeEvent(self, event):
        self.hide()  # work that is still running may take a moment to finish
        self.sound_device.shutdown()
        self.mixer.shutdown()
        self.synth.shutdown()
        self.assistant.shutdown()
        self.player.stop()
        self._render_timer.stop()
        self._position_timer.stop()
        if self._separation is not None:
            self._separation.cancel()
        for task in self.findChildren(Task):
            task.wait()
        super().closeEvent(event)
