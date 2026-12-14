"""Effect controls for the selected stem."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSlider,
    QVBoxLayout)

from app.engine.effects import StemSettings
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


class EffectsPanel(QFrame):
    changed = Signal(object)  # StemSettings

    def __init__(self):
        super().__init__(objectName="card")
        self._sliders = {}
        self._loading = False

        self._title = QLabel("Effects", objectName="heading")
        self._reset = QPushButton("Reset")
        self._reset.clicked.connect(self._on_reset)
        header = QHBoxLayout()
        header.addWidget(self._title, 1)
        header.addWidget(self._reset)

        grid = QGridLayout()
        grid.setVerticalSpacing(9)
        for row, (field, label, low, high, scale, text) in enumerate(SLIDERS):
            slider = QSlider(Qt.Orientation.Horizontal, minimum=low, maximum=high)
            slider.setAccessibleName(label)
            value = QLabel(objectName="hint")
            value.setFixedWidth(48)
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            slider.valueChanged.connect(
                lambda number, v=value, s=scale, t=text: v.setText(t.format(number / s)))
            slider.valueChanged.connect(self._emit)
            self._sliders[field] = (slider, scale)
            grid.addWidget(QLabel(label), row, 0)
            grid.addWidget(slider, row, 1)
            grid.addWidget(value, row, 2)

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

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)
        layout.addLayout(header)
        layout.addLayout(grid)
        layout.addWidget(self.link_tempo)
        layout.addLayout(trim)
        layout.addWidget(self._loop)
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
        self._title.setText("Effects")
        self._title.setStyleSheet("")
        self.setEnabled(False)

    def show_stem(self, name, settings, duration):
        self._duration = duration
        self._title.setText(f"{name.capitalize()} effects")
        self._title.setStyleSheet(f"color: {STEM_COLORS[name]}")
        self.setEnabled(True)
        self._show(settings, duration)

    def _show(self, settings, duration):
        self._loading = True
        for (field, (slider, scale)), spec in zip(self._sliders.items(), SLIDERS):
            slider.setValue(round(getattr(settings, field) * scale))
            slider.valueChanged.emit(slider.value())  # refresh the text even if unchanged
        for box in (self._start, self._end):
            box.setRange(0, duration)
        self._start.setValue(settings.trim_start)
        self._end.setValue(settings.trim_end or duration)
        self._loop.setChecked(settings.loop)
        self._loading = False

    def _settings(self):
        values = {field: slider.value() / scale for field, (slider, scale) in self._sliders.items()}
        at_end = self._end.value() >= self._end.maximum()
        return StemSettings(
            **values, trim_start=self._start.value(),
            trim_end=0.0 if at_end else self._end.value(), loop=self._loop.isChecked())

    def _emit(self):
        if not self._loading:
            self.changed.emit(self._settings())

    def _on_reset(self):
        self._show(StemSettings(), self._duration)
        self._emit()
