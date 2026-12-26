"""The Synth view: play with the mouse, computer keyboard or a MIDI keyboard, record into a
piano roll, change the sound, and send the part to the Mixer."""

import json
import os
import threading
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu,
    QPushButton, QScrollArea, QSlider, QSpinBox, QVBoxLayout, QWidget)

import numpy as np
import soundfile as sf

from app.engine import project as edits
from app.engine import transcribe
from app.engine.guitar import GUITARS, Guitar
from app.engine.io import SAMPLE_RATE
from app.engine.recorded import RECORDED, Recorded, home
from app.engine.synth import (
    FILTERS, LFO_WAVES, PRESET_NAMES, PRESETS, WAVES, Note, Patch, make_pattern, preset,
    quantize, read_midi, render_notes, write_midi)
from app.engine.synth_player import SynthPlayer
from app.ui.controls import toggle
from app.ui.hum_bar import HumBar
from app.ui.instrument_picker import DRUM_KITS, FAMILIES, InstrumentPicker

SYNTH_COLOR = "#e879f9"
COPY_COLOR = "#a78bfa"
SYNTH = "Synth"
SONG_KIT = "Song's own drums"
DRUMS = (*(f"Drums: {name}" for name in transcribe.KITS), f"Drums: {SONG_KIT}")
INSTRUMENTS = (SYNTH, *RECORDED, *GUITARS, *DRUMS)
PICKS = (("", (("Synth sounds", SYNTH),)), *FAMILIES, ("Drums", (*DRUM_KITS, (SONG_KIT, f"Drums: {SONG_KIT}"))))
MOST_BARS = 256
SAVED = "synth.json"
NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
BLACK = {1, 3, 6, 8, 10}
# Computer keys, in the layout of a piano: the A row is white keys, the Q row black ones.
KEYS = {Qt.Key.Key_A: 0, Qt.Key.Key_W: 1, Qt.Key.Key_S: 2, Qt.Key.Key_E: 3, Qt.Key.Key_D: 4,
        Qt.Key.Key_F: 5, Qt.Key.Key_T: 6, Qt.Key.Key_G: 7, Qt.Key.Key_Y: 8, Qt.Key.Key_H: 9,
        Qt.Key.Key_U: 10, Qt.Key.Key_J: 11, Qt.Key.Key_K: 12, Qt.Key.Key_O: 13, Qt.Key.Key_L: 14,
        Qt.Key.Key_P: 15, Qt.Key.Key_Semicolon: 16}
GRIDS = (("1/16 note", 0.25), ("1/8 note", 0.5), ("1/4 note", 1.0), ("1/32 note", 0.125),
         ("1/8 triplet", 1 / 3), ("Off", 0.0))
LOW, HIGH = 24, 108  # the piano roll's notes, C1 to C8


def note_name(pitch):
    return f"{NAMES[pitch % 12]}{pitch // 12 - 1}"


class PianoRoll(QWidget):
    """Notes on a grid: click to add, drag to move, drag the right end to lengthen,
    right-click or Delete to remove."""

    changed = Signal()
    audition = Signal(int)  # a note to hear, when one is added or moved

    ROW = 12
    GUTTER = 44

    def __init__(self):
        super().__init__()
        self.notes = []
        self.beats = 16.0
        self.grid = 0.25
        self.playhead = None
        self.selected = set()
        self._drag = None
        self._length = 1.0
        self.labels = {}    # pitch -> name, for drums
        self.setMinimumHeight((HIGH - LOW + 1) * self.ROW)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setAccessibleName("Piano roll")

    # geometry
    def _per_beat(self):
        return (self.width() - self.GUTTER) / max(1.0, self.beats)

    def _x(self, beat):
        return self.GUTTER + beat * self._per_beat()

    def _y(self, pitch):
        return (HIGH - pitch) * self.ROW

    def _beat_at(self, x):
        return max(0.0, (x - self.GUTTER) / self._per_beat())

    def _pitch_at(self, y):
        return max(LOW, min(HIGH, HIGH - int(y // self.ROW)))

    def _snap(self, beat):
        return round(beat / self.grid) * self.grid if self.grid else round(beat, 3)

    def _rect(self, note):
        return QRectF(self._x(note.start), self._y(note.pitch) + 1,
                      max(3.0, note.length * self._per_beat()), self.ROW - 2)

    def _note_at(self, pos):
        for index in reversed(range(len(self.notes))):
            if self._rect(self.notes[index]).contains(pos):
                return index
        return None

    def set_notes(self, notes):
        self.notes = list(notes)
        self.selected = {index for index in self.selected if index < len(self.notes)}
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        width, per_beat = self.width(), self._per_beat()
        painter.fillRect(self.rect(), QColor("#16181d"))
        for pitch in range(LOW, HIGH + 1):
            y = self._y(pitch)
            black = pitch % 12 in BLACK
            painter.fillRect(QRectF(self.GUTTER, y, width, self.ROW), QColor("#1b1e24" if black else "#20232a"))
            painter.fillRect(QRectF(0, y, self.GUTTER - 2, self.ROW - 1), QColor("#2b2f38" if black else "#d5d9e0"))
            label = self.labels.get(pitch) if self.labels else (note_name(pitch) if pitch % 12 == 0 else None)
            if pitch % 12 == 0:
                painter.setPen(QColor("#3a3f4b"))
                painter.drawLine(self.GUTTER, y + self.ROW, width, y + self.ROW)
            if label:
                if self.labels:
                    painter.fillRect(QRectF(0, y, self.GUTTER - 2, self.ROW - 1), QColor("#fbbf77"))
                painter.setPen(QColor("#1b1e24"))
                painter.setFont(QFont(painter.font().family(), 7))
                painter.drawText(QRectF(2, y, self.GUTTER - 6, self.ROW), Qt.AlignmentFlag.AlignVCenter, label)
        step = self.grid or 0.25
        beat = 0.0
        while beat <= self.beats + 1e-6:
            x = self._x(beat)
            bar = abs(beat / 4 - round(beat / 4)) < 1e-6
            whole = abs(beat - round(beat)) < 1e-6
            painter.setPen(QPen(QColor("#5b6272" if bar else "#343945" if whole else "#262a32"), 1))
            painter.drawLine(int(x), 0, int(x), self.height())
            beat += step if per_beat * step >= 6 else 1.0
        for index, note in enumerate(self.notes):
            rect = self._rect(note)
            color = QColor(SYNTH_COLOR if index not in self.selected else "#fdf4ff")
            color.setAlphaF(0.45 + 0.55 * note.velocity)
            painter.fillRect(rect, color)
            painter.setPen(QColor("#701a75"))
            painter.drawRect(rect)
        if self.playhead is not None:
            painter.setPen(QPen(QColor("#f8fafc"), 2))
            x = int(self._x(self.playhead))
            painter.drawLine(x, 0, x, self.height())

    def mousePressEvent(self, event):
        pos = event.position()
        if pos.x() < self.GUTTER:
            self.audition.emit(self._pitch_at(pos.y()))
            return
        index = self._note_at(pos)
        if event.button() == Qt.MouseButton.RightButton:
            if index is not None:
                del self.notes[index]
                self.selected.clear()
                self.changed.emit()
                self.update()
            return
        if index is None:
            beat = self._beat_at(pos.x())
            start = int(beat / self.grid) * self.grid if self.grid else round(beat, 3)
            note = Note(round(start, 4), self._length, self._pitch_at(pos.y()), 0.8)
            self.notes.append(note)
            index = len(self.notes) - 1
            self.audition.emit(note.pitch)
            self._drag = ("end", index, pos, note)
        else:
            note = self.notes[index]
            edge = self._rect(note).right() - pos.x() < 6
            self._drag = ("end" if edge else "move", index, pos, note)
            if not edge:
                self.audition.emit(note.pitch)
        if not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.selected.clear()
        self.selected.add(index)
        self.update()

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self._drag is None:
            index = self._note_at(pos)
            near_end = index is not None and self._rect(self.notes[index]).right() - pos.x() < 6
            self.setCursor(Qt.CursorShape.SizeHorCursor if near_end else Qt.CursorShape.ArrowCursor)
            return
        kind, index, pressed, original = self._drag
        moved = (pos.x() - pressed.x()) / self._per_beat()
        if kind == "move":
            start = max(0.0, self._snap(original.start + moved))
            pitch = self._pitch_at(pos.y())
            if pitch != self.notes[index].pitch:
                self.audition.emit(pitch)
            self.notes[index] = replace(original, start=round(start, 4), pitch=pitch)
        else:
            end = self._snap(original.start + original.length + moved)
            least = self.grid or 0.05
            self.notes[index] = replace(original, length=round(max(least, end - original.start), 4))
        self.update()

    def mouseReleaseEvent(self, _event):
        if self._drag is not None:
            self._length = self.notes[self._drag[1]].length
            self._drag = None
            self.changed.emit()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self.selected:
            self.notes = [note for i, note in enumerate(self.notes) if i not in self.selected]
            self.selected.clear()
            self.changed.emit()
            self.update()
        else:
            event.ignore()


class Keyboard(QWidget):
    """A clickable piano keyboard that shows which notes are down."""

    pressed = Signal(int)
    released = Signal(int)

    def __init__(self):
        super().__init__()
        self.low = 48           # the leftmost C
        self.octaves = 3
        self.down = set()
        self._mouse = None
        self.setFixedHeight(84)
        self.setAccessibleName("Piano keyboard")

    def _whites(self):
        return [p for p in range(self.low, self.low + 12 * self.octaves + 1) if p % 12 not in BLACK]

    def _key_rects(self):
        whites = self._whites()
        width = self.width() / len(whites)
        rects = {}
        for i, pitch in enumerate(whites):
            rects[pitch] = QRectF(i * width, 0, width, self.height())
        blacks = {}
        for i, pitch in enumerate(whites):
            if (pitch + 1) % 12 in BLACK and pitch + 1 < self.low + 12 * self.octaves:
                blacks[pitch + 1] = QRectF((i + 1) * width - width * 0.3, 0, width * 0.6, self.height() * 0.6)
        return rects, blacks

    def pitch_at(self, pos):
        whites, blacks = self._key_rects()
        for pitch, rect in blacks.items():
            if rect.contains(pos):
                return pitch
        for pitch, rect in whites.items():
            if rect.contains(pos):
                return pitch
        return None

    def paintEvent(self, _event):
        painter = QPainter(self)
        whites, blacks = self._key_rects()
        for pitch, rect in whites.items():
            painter.fillRect(rect.adjusted(1, 0, -1, 0), QColor(SYNTH_COLOR if pitch in self.down else "#e5e7eb"))
            if pitch % 12 == 0:
                painter.setPen(QColor("#4b5563"))
                painter.drawText(rect.adjusted(0, 0, 0, -4), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom, note_name(pitch))
        for pitch, rect in blacks.items():
            painter.fillRect(rect, QColor(SYNTH_COLOR if pitch in self.down else "#111827"))

    def mousePressEvent(self, event):
        self._mouse = self.pitch_at(event.position())
        if self._mouse is not None:
            self.pressed.emit(self._mouse)

    def mouseMoveEvent(self, event):
        pitch = self.pitch_at(event.position())
        if self._mouse is not None and pitch != self._mouse and pitch is not None:
            self.released.emit(self._mouse)
            self._mouse = pitch
            self.pressed.emit(pitch)

    def mouseReleaseEvent(self, _event):
        if self._mouse is not None:
            self.released.emit(self._mouse)
            self._mouse = None


def _slider_row(grid, row, label, low, high, value, scale, text, on_change):
    slider = QSlider(Qt.Orientation.Horizontal, minimum=round(low * scale), maximum=round(high * scale))
    slider.setAccessibleName(label)
    shown = QLabel(objectName="hint")
    shown.setFixedWidth(52)
    shown.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    slider.valueChanged.connect(lambda number: shown.setText(text(number / scale)))
    slider.setValue(round(value * scale))
    shown.setText(text(value))
    slider.valueChanged.connect(lambda number: on_change(number / scale))
    grid.addWidget(QLabel(label), row, 0)
    grid.addWidget(slider, row, 1)
    grid.addWidget(shown, row, 2)
    return slider


def _seconds(value):
    return f"{value * 1000:.0f} ms" if value < 1 else f"{value:.2f} s"


class SynthPanel(QFrame):
    """The synth's sound settings, for the side column."""

    changed = Signal(object)  # the new Patch

    # (field, label, low, high, steps per 1.0, how to show it)
    SECTIONS = (
        ("Oscillators", None),
        ("Filter", (("cutoff", "Cutoff", 20, 18000, 1, lambda v: f"{v:.0f} Hz"),
                    ("resonance", "Resonance", 0, 1, 100, lambda v: f"{v:.0%}"),
                    ("filter_env", "Envelope", -4, 6, 10, lambda v: f"{v:+.1f} oct"),
                    ("key_track", "Key follow", 0, 1, 100, lambda v: f"{v:.0%}"))),
        ("Filter envelope", (("filter_attack", "Attack", 0.001, 5, 1000, _seconds),
                             ("filter_decay", "Decay", 0.005, 5, 1000, _seconds),
                             ("filter_sustain", "Sustain", 0, 1, 100, lambda v: f"{v:.0%}"),
                             ("filter_release", "Release", 0.005, 8, 1000, _seconds))),
        ("Volume envelope", (("attack", "Attack", 0.001, 5, 1000, _seconds),
                             ("decay", "Decay", 0.005, 5, 1000, _seconds),
                             ("sustain", "Sustain", 0, 1, 100, lambda v: f"{v:.0%}"),
                             ("release", "Release", 0.005, 8, 1000, _seconds))),
        ("Wobble (LFO)", (("lfo_rate", "Speed", 0.05, 20, 100, lambda v: f"{v:.2f} Hz"),
                          ("lfo_pitch", "Pitch", 0, 1200, 1, lambda v: f"{v:.0f} ct"),
                          ("lfo_filter", "Filter", 0, 4, 100, lambda v: f"{v:.2f} oct"),
                          ("lfo_amp", "Volume", 0, 1, 100, lambda v: f"{v:.0%}"))),
        ("Effects", (("drive", "Drive", 0, 1, 100, lambda v: f"{v:.0%}"),
                     ("chorus", "Chorus", 0, 1, 100, lambda v: f"{v:.0%}"),
                     ("phaser", "Phaser", 0, 1, 100, lambda v: f"{v:.0%}"),
                     ("delay", "Echo", 0, 1, 100, lambda v: f"{v:.0%}"),
                     ("delay_beats", "Echo time", 0.125, 2, 1000, lambda v: f"{v:.3g} beat"),
                     ("delay_feedback", "Echo repeats", 0, 0.9, 100, lambda v: f"{v:.0%}"),
                     ("reverb", "Reverb", 0, 1, 100, lambda v: f"{v:.0%}"),
                     ("glide", "Glide", 0, 1, 1000, _seconds),
                     ("volume", "Volume", 0, 1, 100, lambda v: f"{v:.0%}"))),
    )

    def __init__(self):
        super().__init__(objectName="card")
        self.patch = Patch()
        self._loading = False
        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        self._title = QLabel("Synth sound", objectName="heading")
        layout.addWidget(self._title)
        self._body = QVBoxLayout()
        layout.addLayout(self._body)
        self._build()

    def _build(self):
        while self._body.count():
            item = self._body.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)  # off the screen now, not only when deleted
                widget.deleteLater()
        patch = self.patch
        for title, specs in self.SECTIONS:
            box = QWidget(objectName="plain")
            grid = QGridLayout(box)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setVerticalSpacing(6)
            grid.addWidget(QLabel(title, objectName="subheading"), 0, 0, 1, 3)
            row = 1
            if specs is None:
                for number in (1, 2, 3):
                    wave = QComboBox()
                    wave.addItems(WAVES)
                    wave.setCurrentText(getattr(patch, f"osc{number}_wave"))
                    wave.setAccessibleName(f"Oscillator {number} wave")
                    wave.currentTextChanged.connect(lambda text, n=number: self._set(**{f"osc{n}_wave": text}))
                    octave = QSpinBox(minimum=-3, maximum=3, value=getattr(patch, f"osc{number}_octave"))
                    octave.setPrefix("Oct ")
                    octave.setAccessibleName(f"Oscillator {number} octave")
                    octave.valueChanged.connect(lambda value, n=number: self._set(**{f"osc{n}_octave": value}))
                    semi = QSpinBox(minimum=-12, maximum=12, value=getattr(patch, f"osc{number}_semi"))
                    semi.setSuffix(" st")
                    semi.setAccessibleName(f"Oscillator {number} semitones")
                    semi.valueChanged.connect(lambda value, n=number: self._set(**{f"osc{n}_semi": value}))
                    line = QHBoxLayout()
                    line.addWidget(QLabel(f"Osc {number}"))
                    line.addWidget(wave, 1)
                    line.addWidget(octave)
                    line.addWidget(semi)
                    grid.addLayout(line, row, 0, 1, 3)
                    row += 1
                    _slider_row(grid, row, "Level", 0, 1, getattr(patch, f"osc{number}_level"), 100,
                                lambda v: f"{v:.0%}", lambda v, n=number: self._set(**{f"osc{n}_level": v}))
                    row += 1
                    _slider_row(grid, row, "Detune", -100, 100, getattr(patch, f"osc{number}_detune"), 1,
                                lambda v: f"{v:+.0f} ct", lambda v, n=number: self._set(**{f"osc{n}_detune": v}))
                    row += 1
                _slider_row(grid, row, "Noise", 0, 1, patch.noise, 100, lambda v: f"{v:.0%}", lambda v: self._set(noise=v))
                row += 1
                _slider_row(grid, row, "Unison", 1, 7, patch.unison, 1, lambda v: f"{v:.0f}", lambda v: self._set(unison=round(v)))
                row += 1
                _slider_row(grid, row, "Spread", 0, 100, patch.unison_detune, 1, lambda v: f"{v:.0f} ct", lambda v: self._set(unison_detune=v))
                row += 1
                _slider_row(grid, row, "Width", 0, 1, patch.width, 100, lambda v: f"{v:.0%}", lambda v: self._set(width=v))
                row += 1
            else:
                if title == "Filter":
                    kind = QComboBox()
                    kind.addItems(FILTERS)
                    kind.setCurrentText(patch.filter_type)
                    kind.setAccessibleName("Filter type")
                    kind.currentTextChanged.connect(lambda text: self._set(filter_type=text))
                    grid.addWidget(QLabel("Type"), row, 0)
                    grid.addWidget(kind, row, 1, 1, 2)
                    row += 1
                if title.startswith("Wobble"):
                    wave = QComboBox()
                    wave.addItems(LFO_WAVES)
                    wave.setCurrentText(patch.lfo_wave)
                    wave.setAccessibleName("LFO wave")
                    wave.currentTextChanged.connect(lambda text: self._set(lfo_wave=text))
                    grid.addWidget(QLabel("Shape"), row, 0)
                    grid.addWidget(wave, row, 1, 1, 2)
                    row += 1
                for field, label, low, high, scale, text in specs:
                    _slider_row(grid, row, label, low, high, getattr(patch, field), scale, text,
                                lambda v, f=field: self._set(**{f: v}))
                    row += 1
                if title == "Effects":
                    mono = toggle("One note at a time", "option", "Play one note at a time (mono), sliding between notes with Glide", 150)
                    mono.setChecked(patch.mono)
                    mono.toggled.connect(lambda on: self._set(mono=on))
                    grid.addWidget(mono, row, 0, 1, 3)
            self._body.addWidget(box)

    def show_patch(self, patch):
        self.patch = patch
        self._loading = True
        self._build()
        self._loading = False

    def _set(self, **changes):
        if self._loading:
            return
        self.patch = self.patch.changed(**changes)
        self.changed.emit(self.patch)


class SynthView(QWidget):
    """The Synth page."""

    sent = Signal(str)       # a message for the user
    problem = Signal(str)

    def __init__(self, session):
        super().__init__()
        self.mixer = session
        self.player = SynthPlayer()
        self.panel = SynthPanel()
        self.panel.changed.connect(self._on_patch)
        self.notes = []
        self.part_name = "Synth part"
        self.instrument = SYNTH
        self.song_kit = {}
        self.sent_bars = {}     # Mixer track -> the bar its part ends at, without the ringing out
        self._played = None     # the last guitar or recorded instrument used, which keeps the notes it has made
        self.origin = None      # for a reproduced part: the song time (s) of beat 0
        self.linked = {}        # for a reproduced part: its stem, and the Mixer tracks to A/B
        self.octave = 4
        self._keys_down = {}   # computer key -> pitch
        self._midi = None
        self._history = []

        self.preset_box = QComboBox()
        self.preset_box.addItems(PRESET_NAMES)
        self.preset_box.setAccessibleName("Preset sound")
        self.preset_box.setToolTip("Ready-made sounds. Change them in the panel on the right.")
        self.preset_box.activated.connect(lambda _i: self.choose_preset(self.preset_box.currentText()))
        self.bpm_box = QDoubleSpinBox(minimum=40, maximum=240, decimals=1, value=120, suffix=" BPM")
        self.bpm_box.setAccessibleName("Tempo")
        self.bpm_box.setKeyboardTracking(False)
        self.bpm_box.valueChanged.connect(self._on_bpm)
        self.bars_box = QSpinBox(minimum=1, maximum=MOST_BARS, value=4, suffix=" bars")
        self.bars_box.setAccessibleName("Length of the part")
        self.bars_box.valueChanged.connect(self._on_bars)
        self.instrument_box = InstrumentPicker(PICKS)
        self.instrument_box.setAccessibleName("Instrument")
        self.instrument_box.setToolTip("What plays the notes, sorted by type of instrument")
        self.instrument_box.activated.connect(lambda _name: self._pick_instrument())
        self.grid_box = QComboBox()
        for name, _value in GRIDS:
            self.grid_box.addItem(name)
        self.grid_box.setToolTip("Grid: where notes snap to, and what Quantize lines them up to")
        self.grid_box.setAccessibleName("Grid")
        self.grid_box.currentIndexChanged.connect(self._on_grid)

        self.play_button = QPushButton("Play")
        self.play_button.setToolTip("Play the part on a loop (Space)")
        self.play_button.clicked.connect(self.toggle_play)
        self.record_button = QPushButton("● Record", objectName="record")
        self.record_button.setToolTip("Count in one bar, then record what you play, going round the part")
        self.record_button.clicked.connect(self.toggle_record)
        self.click_button = toggle("Click", "option", "Metronome", 52)
        self.click_button.setChecked(True)
        self.click_button.toggled.connect(lambda on: setattr(self.player, "metronome", on))
        quantize_button = QPushButton("Quantize")
        quantize_button.setToolTip("Line the notes up with the grid")
        quantize_button.clicked.connect(self.quantize)
        undo_button = QPushButton("Undo")
        undo_button.clicked.connect(self.undo)
        clear_button = QPushButton("Clear")
        clear_button.setToolTip("Remove every note")
        clear_button.clicked.connect(lambda: self.set_notes([]))

        self.send_button = QPushButton("Send to Mixer", objectName="send")
        self.send_button.setToolTip("Turn the part into sound with this synth sound, on a new Mixer track")
        self.send_button.clicked.connect(lambda: self.send_to_mixer())
        send_to = QPushButton("▾", objectName="send")
        send_to.setFixedWidth(28)
        send_to.setToolTip("Choose which Mixer track to add it to")
        send_to.clicked.connect(self._choose_track)
        self._send_to = send_to
        self.ab_button = QPushButton("A/B")
        self.ab_button.setToolTip("Switch the Mixer between the original part and this copy of it")
        self.ab_button.clicked.connect(lambda: self.ab("copy" if self.linked.get("hearing") == "original" else "original"))
        self.ab_button.setVisible(False)
        self.reproduce_button = QPushButton("Copy a part…")
        self.reproduce_button.setToolTip("Turn a part of the Stem Lab's song into notes and a matching sound here")
        self.reproduce_button.clicked.connect(self._choose_part)
        midi_button = QPushButton("MIDI…")
        midi_button.setToolTip("Save the part as a MIDI file, or open one")
        menu = QMenu(midi_button)
        menu.addAction("Save as MIDI file…", self._export_midi)
        menu.addAction("Open a MIDI file…", self._import_midi)
        midi_button.setMenu(menu)

        top = QHBoxLayout()
        top.addWidget(self.instrument_box)
        top.addWidget(self.preset_box, 1)
        top.addWidget(self.bpm_box)
        top.addWidget(self.bars_box)
        top.addWidget(self.grid_box)
        top.addStretch()
        top.addWidget(self.reproduce_button)
        top.addWidget(self.ab_button)
        top.addWidget(midi_button)
        top.addWidget(self.send_button)
        top.addWidget(send_to)

        self.roll = PianoRoll()
        self.roll.changed.connect(lambda: self.set_notes(self.roll.notes, from_roll=True))
        self.roll.audition.connect(self._audition)
        scroll = QScrollArea(widgetResizable=True, frameShape=QScrollArea.Shape.NoFrame)
        scroll.setWidget(self.roll)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll = scroll

        self.keyboard = Keyboard()
        self.keyboard.pressed.connect(self.press)
        self.keyboard.released.connect(self.release)
        self.hint = QLabel("", objectName="hint", wordWrap=True)
        self.hint.setMinimumWidth(80)
        transport = QHBoxLayout()
        for widget in (self.play_button, self.record_button, self.click_button, quantize_button,
                       undo_button, clear_button):
            transport.addWidget(widget)
        transport.addSpacing(12)
        transport.addWidget(self.hint, 1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addLayout(top)
        self.hum = HumBar(self)
        self.hum.problem.connect(self.problem)
        layout.addWidget(self.hum)
        layout.addWidget(scroll, 1)
        layout.addLayout(transport)
        layout.addWidget(self.keyboard)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._timer = QTimer(self, interval=30)
        self._timer.timeout.connect(self._tick)
        self._save_timer = QTimer(self, singleShot=True, interval=800)
        self._save_timer.timeout.connect(self.save)
        self._restore()
        self._show_hint()

    # ---- the sound ----

    def choose_preset(self, name):
        patch = preset(name)
        self.preset_box.setCurrentText(patch.name)
        self.set_patch(patch)

    def set_patch(self, patch):
        self.player.set_patch(patch)
        self.panel.show_patch(patch)
        if patch.name in PRESET_NAMES:
            self.preset_box.setCurrentText(patch.name)
        self._changed()

    def _pick_instrument(self):
        try:
            self.set_instrument(self.instrument_box.sound)
        except ValueError as error:
            self.instrument_box.show_sound(self.instrument)
            self.problem.emit(str(error))

    def set_instrument(self, name):
        """The synth, a recorded instrument, a guitar, or one of the drum kits."""
        if name not in INSTRUMENTS:
            raise ValueError(f"No instrument called {name}. Choose from: {', '.join(INSTRUMENTS)}")
        kit = None
        if name != SYNTH:
            kit = self.kit(name)
            if not kit:
                raise ValueError("There's no drum kit from a song yet. Copy a song's drums first.")
        self.instrument = name
        self.instrument_box.show_sound(name)
        self.player.set_kit(kit)
        if name in RECORDED:       # have the usual notes ready, so that the keys answer at once
            middle, rate = home(name), self.player.rate
            pitches = sorted(range(middle - 12, middle + 13), key=lambda pitch: abs(pitch - middle))
            threading.Thread(target=lambda: self._make_ahead(kit, pitches, rate), daemon=True).start()
        self.preset_box.setEnabled(name == SYNTH)
        self.panel.setEnabled(name == SYNTH)
        self.roll.labels = dict(transcribe.DRUM_NAMES) if name.startswith("Drums") else {}
        self.roll.update()
        self._changed()

    def _make_ahead(self, instrument, pitches, rate):
        for pitch in pitches:
            if self._played is not instrument:
                return
            instrument.sound(pitch, rate)

    def kit(self, name=None):
        name = name or self.instrument
        if name == SYNTH:
            return None
        if name in GUITARS or name in RECORDED:
            if self._played is None or self._played.name != name:
                self._played = Guitar(name) if name in GUITARS else Recorded(name)
            return self._played
        if name.endswith(SONG_KIT):
            return self.song_kit
        return transcribe.built_in_kit(name.split(": ", 1)[1])

    def set_song_kit(self, kit):
        self.song_kit = kit
        folder = edits.PROJECTS / "kits" / "song"
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob("*.wav"):
            old.unlink()
        for pitch, sound in kit.items():
            sf.write(folder / f"{pitch}.wav", sound, SAMPLE_RATE, subtype="FLOAT")

    def _load_song_kit(self):
        folder = edits.PROJECTS / "kits" / "song"
        kit = {}
        for path in folder.glob("*.wav"):
            try:
                kit[int(path.stem)] = sf.read(path, dtype="float32", always_2d=True)[0]
            except (ValueError, RuntimeError):
                continue
        return kit

    def _on_patch(self, patch):
        self.player.set_patch(patch)
        self._changed()

    @property
    def patch(self):
        return self.player.patch

    def _on_bpm(self, bpm):
        self.player.set_bpm(bpm)
        self._changed()

    def _on_bars(self, bars):
        self.roll.beats = bars * 4.0
        self.player.set_notes(self.notes, bars * 4.0)
        self.roll.update()
        self._changed()

    def _on_grid(self, index):
        self.roll.grid = GRIDS[index][1]
        self.roll.update()

    # ---- playing notes ----

    def press(self, pitch, velocity=0.8):
        self.player.note_on(pitch, velocity)
        self.keyboard.down.add(pitch)
        self.keyboard.update()

    def release(self, pitch):
        self.player.note_off(pitch)
        self.keyboard.down.discard(pitch)
        self.keyboard.update()

    def _audition(self, pitch):
        self.press(pitch)
        QTimer.singleShot(250, lambda: self.release(pitch))

    def keyPressEvent(self, event):
        key = event.key()
        if event.isAutoRepeat() or event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier):
            return super().keyPressEvent(event)
        if key in KEYS and key not in self._keys_down:
            pitch = 12 * (self.octave + 1) + KEYS[key]
            self._keys_down[key] = pitch
            self.press(pitch)
        elif key in (Qt.Key.Key_Z, Qt.Key.Key_X):
            self.octave = max(0, min(8, self.octave + (1 if key == Qt.Key.Key_X else -1)))
            self.keyboard.low = 12 * (self.octave + 1) - 12 if self.octave > 0 else 0
            self.keyboard.update()
            self._show_hint()
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if not event.isAutoRepeat() and event.key() in self._keys_down:
            self.release(self._keys_down.pop(event.key()))
        else:
            super().keyReleaseEvent(event)

    def _show_hint(self):
        self.hint.setText(f"Play with the keys A to K (W, E, T, Y, U are the black keys). Z and X "
                          f"change octave (now C{self.octave}). Click the grid to add a note, "
                          f"right-click to remove one.")

    # ---- the part ----

    def set_notes(self, notes, from_roll=False, remember=True):
        if remember:
            self._history = (self._history + [list(self.notes)])[-50:]
        self.notes = sorted(notes, key=lambda note: (note.start, note.pitch))
        if not from_roll:
            self.roll.set_notes(self.notes)
        else:
            self.roll.notes = list(self.notes)
        self.player.set_notes(self.notes, self.bars_box.value() * 4.0)
        self._changed()

    def show_notes(self):
        """Scroll the piano roll to where the notes are."""
        if self.notes:
            middle = sorted(note.pitch for note in self.notes)[len(self.notes) // 2]
        else:
            middle = 12 * (self.octave + 1) + 6
        QTimer.singleShot(0, lambda: self._scroll.verticalScrollBar().setValue(
            round(self.roll._y(middle) - self._scroll.viewport().height() / 2)))

    def undo(self):
        if self._history:
            self.set_notes(self._history.pop(), remember=False)

    def quantize(self):
        grid = GRIDS[self.grid_box.currentIndex()][1] or 0.25
        self.set_notes(quantize(self.notes, grid))

    def make_pattern(self, style, key, scale, bars=None):
        bars = bars or self.bars_box.value()
        self.bars_box.setValue(bars)
        self.unlink()
        if self.instrument != SYNTH:
            self.set_instrument(SYNTH)
        self.set_notes(make_pattern(style, key, scale, bars))
        self.show_notes()

    def fit_bars(self):
        """Make the part long enough for all its notes."""
        end = max((n.start + n.length for n in self.notes), default=4)
        self.bars_box.setValue(max(1, min(MOST_BARS, int(np.ceil(end / 4 - 1e-6)))))

    def unlink(self):
        """It's a part of its own now, not a copy lined up with a song."""
        self.origin, self.linked = None, {}
        self.ab_button.setVisible(False)

    # ---- transport ----

    @property
    def playing(self):
        return self.player.playing

    def toggle_play(self):
        if self.hum.microphone.recording:
            self.hum.finish()       # Space ends a hum
        elif self.player.playing:
            self.stop()
        else:
            if self.instrument in GUITARS or self.instrument in RECORDED:
                self.kit().prepare(self.notes, self.player.rate)
            self.player.play()
            self._timer.start()
            self._update_buttons()

    def toggle_record(self):
        self.hum.cancel()
        if self.player.recording:
            self.stop()
        else:
            self.player.record(count_in_beats=4)
            self._timer.start()
            self._update_buttons()

    def stop(self):
        was_recording = self.player.recording
        taken = self.player.stop()
        self._timer.stop()
        self.roll.playhead = None
        self.roll.update()
        if was_recording and taken:
            self.set_notes(self.notes + taken)
            self.sent.emit(f"Recorded {len(taken)} note{'s' if len(taken) != 1 else ''}")
        self._update_buttons()

    def _tick(self):
        beat = self.player.beat
        self.roll.playhead = beat if beat >= 0 else None
        self.roll.update()
        if self.player.recording and beat < 0:
            self.hint.setText(f"Get ready… {int(-beat) + 1}")
        elif self.player.recording:
            self.hint.setText("Recording. Press Stop (or Space) when done.")

    def _update_buttons(self):
        self.play_button.setText("Stop" if self.player.playing and not self.player.recording else "Play")
        self.record_button.setText("■ Stop" if self.player.recording else "● Record")
        if not self.player.playing:
            self._show_hint()

    # ---- leaving the app's other views alone ----

    def showEvent(self, event):
        super().showEvent(event)
        bpm = self.mixer.project.bpm
        if bpm > 0 and abs(bpm - self.bpm_box.value()) > 0.01 and not self.notes:
            self.bpm_box.setValue(bpm)  # an empty part takes the Mixer's tempo
        self._open_midi()
        self.setFocus()

    def hideEvent(self, event):
        self.hum.cancel()
        self.stop()
        for pitch in list(self.keyboard.down):
            self.release(pitch)
        self._keys_down.clear()
        self.player.close()  # let go of the speakers while the synth isn't on screen
        super().hideEvent(event)

    def _open_midi(self):
        """Listen to the first MIDI keyboard that is plugged in, if there is one."""
        if self._midi is not None:
            return
        try:
            import mido
            names = mido.get_input_names()
            if names:
                self._midi = mido.open_input(names[0], callback=self._on_midi)
                self.sent.emit(f"Playing from {names[0]}")
        except Exception:
            self._midi = None

    def _on_midi(self, message):
        """From the MIDI device's own thread: the synth is safe to call from any thread."""
        if message.type == "note_on" and message.velocity > 0:
            self.player.note_on(message.note, message.velocity / 127)
        elif message.type in ("note_off", "note_on"):
            self.player.note_off(message.note)

    # ---- sending and saving ----

    def renderer(self):
        """A function that renders the part as it is now, safe to run in the background."""
        notes, patch, bpm, beats = list(self.notes), self.patch, self.bpm_box.value(), self.bars_box.value() * 4.0
        kit = self.kit()
        if self.instrument in GUITARS or self.instrument in RECORDED:
            return lambda: kit.render(notes, bpm, beats)
        if kit is not None:
            return lambda: transcribe.render_drums(notes, kit, bpm, beats)
        return lambda: render_notes(notes, patch, bpm, beats)

    def render(self):
        return self.renderer()()

    @property
    def sound_name(self):
        return self.patch.name if self.instrument == SYNTH else self.instrument

    def send_to_mixer(self, track_id=None, on_done=None, on_failed=None, replace_copy=False):
        """Add the part to the Mixer as sound. A copy of a song's part goes exactly under the
        original; with `replace_copy` it takes the place of the copy sent before."""
        if not self.notes:
            (on_failed or self.problem.emit)("There are no notes to send. Play or draw some first.")
            return
        render, bpm = self.renderer(), self.bpm_box.value()
        beat, bars = 60 / bpm, self.bars_box.value()
        project = self.mixer.project
        origin = self.origin
        if origin is not None:
            start, offset = max(0.0, origin), max(0.0, -origin)
        else:
            start, offset = (project.beat_offset if project.bpm > 0 else 0.0), 0.0
        name = f"{self.sound_name} – {self.part_name}"
        color = COPY_COLOR if self.linked else SYNTH_COLOR
        if replace_copy and self.linked.get("copy"):
            copy = self.linked["copy"]
            try:
                track = project.track(copy)
                for clip in track.clips:
                    project = edits.delete_clip(project, clip.id)
                self.mixer.edit(project)
                track_id = copy
            except KeyError:
                pass
        before = {t.id for t in self.mixer.project.tracks}

        def parts():
            audio = render()
            return [(audio, name, color, start, offset, len(audio) / SAMPLE_RATE - offset)]

        def done():
            made = [t.id for t in self.mixer.project.tracks if t.id not in before]
            for track in made or [track_id]:
                self.sent_bars[track] = start / beat / 4 + bars
            if origin is not None and (made or track_id):
                self.linked["copy"] = made[0] if made else track_id
                self.ab_button.setVisible(bool(self.linked.get("original")))
            self.sent.emit(f"{self.sound_name} part added to the Mixer")
            if on_done:
                on_done()

        def find_beat():
            if origin is None:
                return bpm, 0.0
            return bpm, origin % (60 / bpm)

        self.sent.emit("Sending to the Mixer…")
        self.mixer.add_parts(parts, find_beat, track_id, done, on_failed or self.problem.emit)

    def ab(self, which):
        """Hear the original part, the copy, or both, by muting tracks in the Mixer."""
        originals, copy = self.linked.get("original"), self.linked.get("copy")
        originals = [originals] if isinstance(originals, str) else list(originals or [])
        project = self.mixer.project
        ids = {t.id for t in project.tracks}
        originals = [track for track in originals if track in ids]
        if not originals or copy not in ids:
            raise ValueError("The original and the copy aren't both in the Mixer any more.")
        for original in originals:
            project = edits.change_track(project, original, muted=which == "copy")
        project = edits.change_track(project, copy, muted=which == "original")
        self.mixer.edit(project)
        self.linked["hearing"] = which
        self.ab_button.setText({"original": "A/B: original", "copy": "A/B: copy", "both": "A/B: both"}[which])
        self._changed()
        return which

    def _choose_part(self):
        menu = QMenu(self)
        window = self.window()
        stems = list(getattr(window, "stems", {}) or {})
        if not stems:
            menu.addAction("Open and split a song in the Stem Lab first").setEnabled(False)
        for name in stems:
            title = window.stem_title(name) if hasattr(window, "stem_title") else name
            menu.addAction(title, lambda n=name: window.reproduce(n))
        menu.exec(self.reproduce_button.mapToGlobal(self.reproduce_button.rect().bottomLeft()))

    def _choose_track(self):
        menu = QMenu(self)
        menu.addAction("New track", lambda: self.send_to_mixer())
        tracks = self.mixer.project.tracks
        if tracks:
            menu.addSeparator()
        for track in tracks:
            menu.addAction(track.name, lambda t=track.id: self.send_to_mixer(t))
        menu.exec(self._send_to.mapToGlobal(self._send_to.rect().bottomLeft()))

    def export_midi(self, path):
        write_midi(path, self.notes, self.bpm_box.value(), self.part_name)
        return path

    def _export_midi(self):
        if not self.notes:
            self.problem.emit("There are no notes to save yet.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save as MIDI", str(edits.PROJECTS.parent / "exports" / "synth part.mid"), "MIDI file (*.mid)")
        if path:
            self.export_midi(path)
            self.sent.emit(f"Saved {Path(path).name}")

    def _import_midi(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open a MIDI file", "", "MIDI file (*.mid *.midi)")
        if not path:
            return
        try:
            notes, bpm = read_midi(path)
        except Exception as error:
            self.problem.emit(f"That MIDI file couldn't be read: {error}")
            return
        self.bpm_box.setValue(bpm)
        self.unlink()
        self.set_notes(notes)
        self.fit_bars()
        self.show_notes()
        self.sent.emit(f"Opened {Path(path).name}: {len(notes)} notes")

    def _changed(self):
        self._save_timer.start()

    def _file(self):
        return edits.PROJECTS / SAVED

    def save(self):
        data = {"patch": self.patch.to_dict(), "bpm": self.bpm_box.value(),
                "bars": self.bars_box.value(), "instrument": self.instrument,
                "origin": self.origin, "linked": self.linked, "name": self.part_name,
                "notes": [[n.start, n.length, n.pitch, n.velocity] for n in self.notes]}
        path = self._file()
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(".partial")
        partial.write_text(json.dumps(data), encoding="utf-8")
        os.replace(partial, path)

    def _restore(self):
        try:
            data = json.loads(self._file().read_text(encoding="utf-8"))
            patch = Patch.from_dict(data["patch"])
            notes = [Note(float(s), float(l), int(p), float(v)) for s, l, p, v in data["notes"]]
            self.bpm_box.setValue(float(data["bpm"]))
            self.bars_box.setValue(int(data["bars"]))
            instrument = data.get("instrument", SYNTH)
            self.origin, self.linked = data.get("origin"), data.get("linked") or {}
            self.part_name = data.get("name", self.part_name)
        except Exception:  # nothing saved yet, or it couldn't be read: start fresh
            patch, notes, instrument = PRESETS[0], [], SYNTH
        self.song_kit = self._load_song_kit()
        self._on_bars(self.bars_box.value())
        self.set_patch(patch)
        try:
            self.set_instrument(instrument)
        except ValueError:
            self.set_instrument(SYNTH)
        self.ab_button.setVisible(bool(self.linked.get("original") and self.linked.get("copy")))
        self.set_notes(notes, remember=False)
        self.show_notes()
        self._save_timer.stop()

    def shutdown(self):
        self._save_timer.stop()
        self.hum.shutdown()
        if self._midi is not None:
            self._midi.close()
        self.player.close()
