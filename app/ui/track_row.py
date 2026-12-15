"""One track: name, mute, solo, volume and waveform."""

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QSlider, QVBoxLayout

from app.engine.io import SAMPLE_RATE
from app.ui.controls import SectionDrag, toggle
from app.ui.style import STEM_COLORS

POINTS = 1200


def envelope(audio):
    """Loudest level in each of up to POINTS slices, and each slice's time."""
    mono = np.abs(audio).max(axis=1)
    size = max(1, len(mono) // POINTS)
    count = len(mono) // size
    return np.arange(count) * size / SAMPLE_RATE, mono[:count * size].reshape(count, size).max(axis=1)


class Waveform(pg.PlotWidget):
    clicked = Signal(float)           # seconds
    section_chosen = Signal(float, float)
    section_cleared = Signal()

    def __init__(self, color, sections):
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
        self._sections = sections  # whether part of it can be chosen
        self._drag = SectionDrag(self._seconds)
        self._shown = None         # the chosen section
        self._region = pg.LinearRegionItem(
            brush=pg.mkBrush(224, 176, 60, 40), pen=pg.mkPen("#e0b03c", width=2), movable=False)
        self._region.hide()
        self.addItem(self._region)
        if sections:
            self.setToolTip("Drag to choose a section, or drag its edges to change it.\n"
                            "Double-click for the whole song again. Click to move the playhead.")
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

    # ---- choosing a section ----

    def show_section(self, section):
        """Mark a section given as (start, end) in seconds, or None for no mark."""
        self._shown = section
        self._draw_section(section)

    def _draw_section(self, section):
        self._region.setVisible(section is not None)
        if section is not None:
            self._region.setRegion(section)

    def _seconds(self, x):
        low, high = self.plotItem.vb.viewRange()[0]
        point = self.plotItem.vb.mapSceneToView(self.mapToScene(round(x), 0))
        return min(max(low, point.x()), high)

    def x_of(self, seconds):
        """Where a time is, in pixels."""
        scene = self.plotItem.vb.mapViewToScene(pg.Point(seconds, 0))
        return self.mapFromScene(scene).x()

    def _edge(self, x):
        if self._shown is None:
            return None
        return self._drag.edge_at(x, self.x_of(self._shown[0]), self.x_of(self._shown[1]))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            x = event.position().x()
            self._drag.press(x, self._shown, self._edge(x))

    def mouseMoveEvent(self, event):
        if not self._sections:
            return
        x = event.position().x()
        if self._drag.move(x):
            self._draw_section(self._drag.section)
        elif not self._drag.active:
            self.setCursor(Qt.CursorShape.SizeHorCursor if self._edge(x)
                           else Qt.CursorShape.ArrowCursor)

    def mouseReleaseEvent(self, event):
        if not self._drag.active:
            return
        x = event.position().x()
        section = self._drag.release(x)
        if section is None or not self._sections:
            self.clicked.emit(self._seconds(x))
        elif section[1] - section[0] >= 0.1:
            self.section_chosen.emit(*section)
        else:
            self._draw_section(self._shown)

    def mouseDoubleClickEvent(self, _event):
        if self._sections:
            self.section_cleared.emit()


class TrackRow(QFrame):
    selected = Signal(str)
    seek = Signal(float)
    section = Signal(str, object)  # stem, and (start, end) in seconds or None for all of it
    send = Signal(str, object)  # stem, and a mixer track's id or None for a new track
    split = Signal(str)  # stem to split into smaller parts

    def __init__(self, name, channel, mixer_tracks, title=None):
        """`mixer_tracks()` lists the mixer's tracks, for the menu. `title` is the label shown."""
        super().__init__(objectName="card")
        self.name = name
        self._channel = channel

        label = QLabel(title or name.capitalize(), objectName="heading")
        self.title = label.text()
        self._label = label
        label.setStyleSheet(f"color: {STEM_COLORS[name]}")
        self._mute = toggle("M", "mute", f"Mute {name}")
        self._solo = toggle("S", "solo", f"Solo {name}")
        self._volume = QSlider(Qt.Orientation.Horizontal, minimum=0, maximum=150, value=100)
        self._volume.setAccessibleName(f"{name} volume")
        self._volume.setToolTip("Volume")
        self._percent = QLabel("100%", objectName="hint")
        self._percent.setFixedWidth(38)
        self._mixer_tracks = mixer_tracks
        self._send = QPushButton("Send to Mixer", objectName="send")
        self._send.setToolTip(f"Add {name}, as it sounds now, to the Mixer on a new track")
        self._send.setAccessibleName(f"Send {name} to the Mixer")
        self._send.clicked.connect(lambda: self.send.emit(self.name, None))
        self._send_to = QPushButton("▾", objectName="send")
        self._send_to.setFixedWidth(28)
        self._send_to.setToolTip("Choose which mixer track to add it to")
        self._send_to.setAccessibleName(f"Choose a mixer track for {name}")
        self._send_to.clicked.connect(self._choose_track)
        for button in (self._send, self._send_to):
            button.setFixedHeight(26)
            if name == "original":
                button.hide()  # never show() here: without a parent yet, it would open a window
        self._mute.toggled.connect(self._update_channel)
        self._solo.toggled.connect(self._update_channel)
        self._volume.valueChanged.connect(self._update_channel)

        top = QHBoxLayout()
        top.addWidget(label, 1)
        if name == "drums":
            self._split = QPushButton("Split", objectName="mute")
            self._split.setFixedSize(44, 26)
            self._split.setToolTip("Split the drums into kick, snare, toms, hi-hat, ride and crash.\n"
                                   "Takes about 4 times the song's length.")
            self._split.setAccessibleName("Split the drums into kick, snare, hi-hat and more")
            self._split.clicked.connect(lambda: self.split.emit(self.name))
            top.addWidget(self._split)
        top.addWidget(self._mute)
        top.addWidget(self._solo)
        bottom = QHBoxLayout()
        bottom.addWidget(self._volume, 1)
        bottom.addWidget(self._percent)
        sending = QHBoxLayout()
        sending.setSpacing(2)
        sending.addWidget(self._send, 1)
        sending.addWidget(self._send_to)
        controls = QVBoxLayout()
        controls.addStretch()
        controls.addLayout(top)
        controls.addLayout(bottom)
        controls.addLayout(sending)
        controls.addStretch()

        self._waveform = Waveform(STEM_COLORS[name], sections=name != "original")
        self._waveform.section_chosen.connect(
            lambda start, end: self.section.emit(self.name, (start, end)))
        self._waveform.section_cleared.connect(lambda: self.section.emit(self.name, None))
        self._waveform.clicked.connect(self._on_waveform_clicked)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 8, 14, 8)
        layout.setSpacing(14)
        layout.addLayout(controls)
        layout.addWidget(self._waveform, 1)
        controls.setContentsMargins(0, 0, 0, 0)
        self._volume.setFixedWidth(170)

    def _update_channel(self):
        self._channel.muted = self._mute.isChecked()
        self._channel.solo = self._solo.isChecked()
        self._channel.volume = self._volume.value() / 100
        self._percent.setText(f"{self._volume.value()}%")

    def _choose_track(self):
        menu = QMenu(self)
        menu.addAction("New track", lambda: self.send.emit(self.name, None))
        menu.addSeparator()
        for track in self._mixer_tracks():
            # "&" would otherwise underline the next letter.
            menu.addAction(track.name.replace("&", "&&"),
                           lambda t=track.id: self.send.emit(self.name, t))
        menu.exec(self._send_to.mapToGlobal(self._send_to.rect().bottomLeft()))
        menu.deleteLater()

    def set_volume(self, percent):
        self._volume.setValue(percent)

    def set_mute(self, checked):
        self._mute.setChecked(checked)

    def set_solo(self, checked):
        self._solo.setChecked(checked)

    def _on_waveform_clicked(self, seconds):
        self.selected.emit(self.name)
        self.seek.emit(seconds)

    def mousePressEvent(self, event):
        self.selected.emit(self.name)
        super().mousePressEvent(event)

    def set_title(self, title):
        self.title = title
        self._label.setText(title)

    def set_selected(self, selected):
        self.setProperty("selected", selected)
        self.style().unpolish(self)
        self.style().polish(self)

    def show_audio(self, audio, duration):
        self._waveform.show_audio(audio, duration)

    def show_section(self, section):
        self._waveform.show_section(section)

    def set_playhead(self, seconds):
        self._waveform.set_playhead(seconds)
