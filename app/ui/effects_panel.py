"""Effect controls for a stem, a mixer track or the master."""

from dataclasses import replace

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout)

from app.engine.effects import StemSettings
from app.engine.project import Master
from app.ui.controls import SliderGrid
from app.ui.style import STEM_COLORS

# field, label, slider range, slider units per 1.0, how to show the value
SLIDERS = (
    ("gain_db", "Gain", -24, 24, 1, "{:+.0f} dB"),
    ("pitch", "Pitch", -12, 12, 1, "{:+.0f} st"),
    ("tempo", "Tempo", 50, 200, 100, "{:.2f}x"),
    ("low_db", "Low EQ", -18, 18, 1, "{:+.0f} dB"),
    ("high_db", "High EQ", -18, 18, 1, "{:+.0f} dB"),
    ("reverb", "Reverb", 0, 100, 100, "{:.0%}"),
)
MASTER_SLIDERS = (
    ("low_db", "Low EQ", -18, 18, 1, "{:+.0f} dB"),
    ("high_db", "High EQ", -18, 18, 1, "{:+.0f} dB"),
    ("compressor", "Compressor", 0, 100, 100, "{:.0%}"),
    ("reverb", "Reverb", 0, 100, 100, "{:.0%}"),
)
TITLE_WIDTH = 230


class Panel(QFrame):
    """A title, a Reset button and some sliders."""

    changed = Signal(object)

    def __init__(self, specs):
        super().__init__(objectName="card")
        self._title = QLabel("Effects", objectName="heading")
        self._reset = QPushButton("Reset")
        self._reset.clicked.connect(self._on_reset)
        header = QHBoxLayout()
        header.addWidget(self._title, 1)
        header.addWidget(self._reset)
        self._grid = SliderGrid(specs)
        self._grid.changed.connect(self._emit)
        self._sliders = self._grid.sliders
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(14, 12, 14, 12)
        self._layout.setSpacing(10)
        self._layout.addLayout(header)
        self._layout.addWidget(self._grid)

    def _set_title(self, text, color=None):
        self._title.setStyleSheet(f"color: {color}" if color else "")
        self._title.setToolTip(text)
        self._title.setText(self._title.fontMetrics().elidedText(
            text, Qt.TextElideMode.ElideRight, TITLE_WIDTH))


class EffectsPanel(Panel):
    """Effects for one stem in the Stem Lab."""

    def __init__(self):
        super().__init__(SLIDERS)
        self._loading = False
        self.link_tempo = QCheckBox("Tempo changes all stems")
        self.link_tempo.setChecked(True)
        self.link_tempo.setToolTip("Turn off to change one stem's speed. It will drift out of time.")

        self._start = self._seconds_box("Trim start")
        self._end = self._seconds_box("Trim end")
        trim = QHBoxLayout()
        trim.addWidget(QLabel("Keep"))
        trim.addWidget(self._start, 1)
        trim.addWidget(QLabel("to"))
        trim.addWidget(self._end, 1)
        self._loop = QCheckBox("Loop this section through the song")
        self._loop.toggled.connect(self._emit)
        self._layout.addWidget(self.link_tempo)
        self._layout.addLayout(trim)
        self._layout.addWidget(self._loop)
        self.clear()

    def _seconds_box(self, name):
        box = QDoubleSpinBox(decimals=2, singleStep=0.25, suffix=" s")
        box.setAccessibleName(name)
        box.setKeyboardTracking(False)
        box.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        box.valueChanged.connect(self._emit)
        return box

    def clear(self):
        self._show(StemSettings(), 0)
        self.link_tempo.setChecked(True)
        self._set_title("Effects")
        self.setEnabled(False)

    def show_stem(self, name, settings, duration):
        self._duration = duration
        self._set_title(f"{name.capitalize()} effects", STEM_COLORS[name])
        self.setEnabled(True)
        self._show(settings, duration)

    def _show(self, settings, duration):
        self._loading = True
        self._grid.show_values(settings)
        for box in (self._start, self._end):
            box.setRange(0, duration)
        self._start.setValue(settings.trim_start)
        self._end.setValue(settings.trim_end or duration)
        self._loop.setChecked(settings.loop)
        self._loading = False

    def _settings(self):
        at_end = self._end.value() >= self._end.maximum()
        return StemSettings(
            **self._grid.values(), trim_start=self._start.value(),
            trim_end=0.0 if at_end else self._end.value(), loop=self._loop.isChecked())

    def _emit(self):
        if not self._loading:
            self.changed.emit(self._settings())

    def _on_reset(self):
        self._show(StemSettings(), self._duration)
        self._emit()


class TrackPanel(Panel):
    """Effects for one mixer track."""

    def __init__(self):
        super().__init__(SLIDERS)

    def show_track(self, track):
        self._set_title(track.name, track.color)
        self._grid.show_values(track.effects)

    def _emit(self):
        self.changed.emit(StemSettings(**self._grid.values()))

    def _on_reset(self):
        self._grid.show_values(StemSettings())
        self._emit()


class MasterPanel(Panel):
    """Effects for the whole mix."""

    def __init__(self):
        super().__init__(MASTER_SLIDERS)
        self._set_title("Master effects")
        self._master = Master()
        self._limiter = QCheckBox("Limiter (prevents distortion)")
        self._limiter.toggled.connect(self._emit)
        self._layout.addWidget(self._limiter)

    def show_master(self, master):
        self._master = master
        self._grid.show_values(master)
        self._limiter.blockSignals(True)
        self._limiter.setChecked(master.limiter)
        self._limiter.blockSignals(False)

    def _emit(self):
        self.changed.emit(replace(
            self._master, **self._grid.values(), limiter=self._limiter.isChecked()))

    def _on_reset(self):
        self.changed.emit(Master(volume=self._master.volume))
