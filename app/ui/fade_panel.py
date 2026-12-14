"""Fade in and fade out, for the selected clip or the whole mix."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout)

from app.engine import project as edits
from app.ui.controls import TimeBox

CURVES = {"linear": "Linear", "smooth": "Smooth", "exponential": "Exponential"}
TIPS = {"in": "Fade in: the sound rises from silence to full volume",
        "out": "Fade out: the sound sinks from full volume to silence"}
USUAL = 2.0  # seconds, when only one end is given


class FadePanel(QFrame):
    def __init__(self, session):
        super().__init__(objectName="card")
        self._session = session
        self._title = QLabel(objectName="heading")
        self._whole = QPushButton("Whole mix", objectName="tool")
        self._whole.setToolTip("Fade the whole mix instead of one clip")
        self._whole.clicked.connect(lambda: session.select(None))
        self._hint = QLabel(objectName="hint", wordWrap=True)
        header = QHBoxLayout()
        header.addWidget(self._title, 1)
        header.addWidget(self._whole)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        layout.addLayout(header)
        layout.addWidget(self._hint)
        self.boxes, self.curves, self.removes = {}, {}, {}
        for which, name in (("in", "Fade in"), ("out", "Fade out")):
            layout.addLayout(self._section(which, name))
        session.changed.connect(self.refresh)
        session.selection_changed.connect(self.refresh)
        self.refresh()

    def _section(self, which, name):
        label = QLabel(name)
        label.setToolTip(TIPS[which])
        curve = self.curves[which] = QComboBox()
        for value, text in CURVES.items():
            curve.addItem(text, value)
        curve.setAccessibleName(f"{name} shape")
        curve.setToolTip("Linear: steady.  Smooth: gentle at both ends.  "
                         "Exponential: stays quiet longer, close to how ears judge volume.")
        curve.currentIndexChanged.connect(lambda: self._apply(which))
        remove = self.removes[which] = QPushButton("Remove", objectName="tool")
        remove.clicked.connect(lambda: self._session.edit(edits.set_fade(
            self._session.project, self._session.selected_clip, which, 0, 0)))
        grid = QGridLayout()
        grid.setVerticalSpacing(4)
        grid.addWidget(label, 0, 0)
        grid.addWidget(curve, 0, 1)
        grid.addWidget(remove, 0, 2)
        boxes = self.boxes[which] = {}
        for column, part in enumerate(("start", "end", "length")):
            caption = QLabel(part.capitalize(), objectName="hint")
            box = boxes[part] = TimeBox(f"{name} {part}")
            box.setRange(0, 24 * 3600)
            box.valueChanged.connect(lambda value, p=part: self._typed(which, p, value))
            grid.addWidget(caption, 1, column)
            grid.addWidget(box, 2, column)
            grid.setColumnStretch(column, 1)
        return grid

    def refresh(self):
        project, clip = self._session.project, self._session.selected_clip
        name = "Whole mix" if clip is None else project.find(clip)[0].name
        self._title.setText(self._title.fontMetrics().elidedText(
            f"Fade: {name}", Qt.TextElideMode.ElideRight, 220))
        self._title.setToolTip(name)
        self._whole.setEnabled(clip is not None)
        self._hint.setText("Click a clip to fade only that one. Times are on the mixer's timeline."
                           if clip is None else
                           "Type times, or drag the round handles at the clip's top corners.")
        self.setEnabled(bool(project.end))
        for which, boxes in self.boxes.items():
            start, end = edits.fade_times(project, clip, which)
            fade = edits.get_fade(project, clip, which)
            for part, value in (("start", start), ("end", end), ("length", end - start)):
                boxes[part].blockSignals(True)
                boxes[part].setValue(value)
                boxes[part].blockSignals(False)
            curve = self.curves[which]
            if fade.length:  # without a fade, keep the shape chosen for the next one
                curve.blockSignals(True)
                curve.setCurrentIndex(curve.findData(fade.curve))
                curve.blockSignals(False)
            self.removes[which].setEnabled(fade.length > 0)

    def _typed(self, which, part, value):
        project, clip = self._session.project, self._session.selected_clip
        low, high = edits.fade_limits(project, clip)
        start, end = edits.fade_times(project, clip, which)
        usual = end - start or USUAL
        if part == "start":
            start = value
            if end <= start:
                end = start + usual
        elif part == "end":
            end = value
            if start >= end:
                start = end - usual
        elif which == "in":
            end = start + value
        else:
            start = end - value
        start, end = max(low, min(start, high)), max(low, min(end, high))
        self._apply(which, start, end)
        self.refresh()  # shows what was kept, if the time was outside the clip

    def _apply(self, which, start=None, end=None):
        project, clip = self._session.project, self._session.selected_clip
        if start is None:
            start, end = edits.fade_times(project, clip, which)
        self._session.edit(edits.set_fade(
            project, clip, which, start, end, self.curves[which].currentData()))
