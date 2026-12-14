"""One track: name, mute, solo, volume and waveform."""

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout

from app.engine.io import SAMPLE_RATE
from app.ui.style import STEM_COLORS

POINTS = 1200


def envelope(audio):
    """Loudest level in each of up to POINTS slices, and each slice's time."""
    mono = np.abs(audio).max(axis=1)
    size = max(1, len(mono) // POINTS)
    count = len(mono) // size
    return np.arange(count) * size / SAMPLE_RATE, mono[:count * size].reshape(count, size).max(axis=1)


class Waveform(pg.PlotWidget):
    clicked = Signal(float)  # seconds

    def __init__(self, color):
        super().__init__(background=None)
        self.setStyleSheet("background: transparent; border: none;")
        self.setMenuEnabled(False)
        self.setMouseEnabled(False, False)
        self.hideButtons()
        self.hideAxis("left")
        self.hideAxis("bottom")
        self.setMinimumHeight(54)
        fill = pg.mkColor(color)
        self._top = pg.PlotDataItem(pen=pg.mkPen(fill))
        self._bottom = pg.PlotDataItem(pen=pg.mkPen(fill))
        fill.setAlpha(150)
        self.addItem(self._top)
        self.addItem(self._bottom)
        self.addItem(pg.FillBetweenItem(self._top, self._bottom, brush=fill))
        self._playhead = pg.InfiniteLine(0, pen=pg.mkPen("#ffffff", width=1))
        self.addItem(self._playhead)

    def show_audio(self, audio, duration):
        times, levels = envelope(audio)
        self._top.setData(times, levels)
        self._bottom.setData(times, -levels)
        self.setXRange(0, max(duration, 0.01), padding=0)
        height = max(0.1, float(levels.max(initial=0)))
        self.setYRange(-height, height, padding=0.05)

    def set_playhead(self, seconds):
        self._playhead.setValue(seconds)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            point = self.plotItem.vb.mapSceneToView(self.mapToScene(event.position().toPoint()))
            self.clicked.emit(max(0.0, point.x()))
        super().mousePressEvent(event)


class TrackRow(QFrame):
    selected = Signal(str)
    seek = Signal(float)
    export_changed = Signal()

    def __init__(self, name, channel):
        super().__init__(objectName="card")
        self.name = name
        self._channel = channel

        label = QLabel(name.capitalize(), objectName="heading")
        label.setStyleSheet(f"color: {STEM_COLORS[name]}")
        self._mute = self._toggle("M", "mute", f"Mute {name}")
        self._solo = self._toggle("S", "solo", f"Solo {name}")
        self._volume = QSlider(Qt.Orientation.Horizontal, minimum=0, maximum=150, value=100)
        self._volume.setAccessibleName(f"{name} volume")
        self._volume.setToolTip("Volume")
        self._percent = QLabel("100%", objectName="hint")
        self._percent.setFixedWidth(38)
        self._export = self._toggle("Export", "export", f"Include {name} when exporting", 56)
        self._export.setChecked(channel.export)
        self._export.setVisible(name != "original")
        self._export.toggled.connect(self._on_export_toggled)
        self._mute.toggled.connect(self._update_channel)
        self._solo.toggled.connect(self._update_channel)
        self._volume.valueChanged.connect(self._update_channel)

        top = QHBoxLayout()
        top.addWidget(label, 1)
        top.addWidget(self._mute)
        top.addWidget(self._solo)
        top.addWidget(self._export)
        bottom = QHBoxLayout()
        bottom.addWidget(self._volume, 1)
        bottom.addWidget(self._percent)
        controls = QVBoxLayout()
        controls.addStretch()
        controls.addLayout(top)
        controls.addLayout(bottom)
        controls.addStretch()

        self._waveform = Waveform(STEM_COLORS[name])
        self._waveform.clicked.connect(self._on_waveform_clicked)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 8, 14, 8)
        layout.setSpacing(14)
        layout.addLayout(controls)
        layout.addWidget(self._waveform, 1)
        controls.setContentsMargins(0, 0, 0, 0)
        self._volume.setFixedWidth(170)

    @staticmethod
    def _toggle(text, object_name, tip, width=28):
        button = QPushButton(text, objectName=object_name, checkable=True)
        button.setFixedSize(width, 26)
        button.setToolTip(tip)
        button.setAccessibleName(tip)
        return button

    def _update_channel(self):
        self._channel.muted = self._mute.isChecked()
        self._channel.solo = self._solo.isChecked()
        self._channel.volume = self._volume.value() / 100
        self._percent.setText(f"{self._volume.value()}%")

    def _on_export_toggled(self, checked):
        self._channel.export = checked
        self.export_changed.emit()

    def set_volume(self, percent):
        self._volume.setValue(percent)

    def set_mute(self, checked):
        self._mute.setChecked(checked)

    def set_solo(self, checked):
        self._solo.setChecked(checked)

    def set_export(self, checked):
        self._export.setChecked(checked)

    def _on_waveform_clicked(self, seconds):
        self.selected.emit(self.name)
        self.seek.emit(seconds)

    def mousePressEvent(self, event):
        self.selected.emit(self.name)
        super().mousePressEvent(event)

    def set_selected(self, selected):
        self.setProperty("selected", selected)
        self.style().unpolish(self)
        self.style().polish(self)

    def show_audio(self, audio, duration):
        self._waveform.show_audio(audio, duration)

    def set_playhead(self, seconds):
        self._waveform.set_playhead(seconds)
