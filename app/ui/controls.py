"""Small controls shared by several panels."""

import re

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QValidator
from PySide6.QtWidgets import QDoubleSpinBox, QGridLayout, QLabel, QPushButton, QSlider, QWidget


def toggle(text, object_name, tip, width=28):
    button = QPushButton(text, objectName=object_name, checkable=True)
    button.setFixedSize(width, 26)
    button.setToolTip(tip)
    button.setAccessibleName(tip)
    return button


class SectionDrag:
    """Choosing a section of time with the mouse: drag to make one, or drag an edge of the
    current one. A press without a drag is just a click."""

    EDGE = 7   # pixels from an edge that count as grabbing it
    MOVED = 5  # pixels before a press becomes a drag

    def __init__(self, seconds):
        self._seconds = seconds  # turns an x position into a time
        self._pressed = None
        self._fixed = None       # the time of the end that stays put
        self.section = None      # while dragging

    def edge_at(self, x, left, right):
        """Which end is under the mouse, given where they are. None for neither."""
        if right <= left or min(abs(x - left), abs(x - right)) > self.EDGE:
            return None
        return "start" if abs(x - left) < abs(x - right) else "end"

    def press(self, x, current=None, edge=None):
        self._pressed, self.section = x, None
        self._fixed = None if edge is None else current[1 if edge == "start" else 0]

    def move(self, x):
        """Returns whether there is now a section to show."""
        if self._pressed is None:
            return False
        if self.section is None and abs(x - self._pressed) < self.MOVED:
            return False
        fixed = self._seconds(self._pressed) if self._fixed is None else self._fixed
        self.section = tuple(sorted((fixed, self._seconds(x))))
        return True

    @property
    def active(self):
        return self._pressed is not None

    def release(self, x):
        """Returns the chosen section, or None if it was a click."""
        self.move(x)
        section, self.section, self._pressed = self.section, None, None
        return section


class TimeBox(QDoubleSpinBox):
    """A time, shown as minutes and seconds. Accepts 1:05, 1:05.5 or 65."""

    def __init__(self, name):
        super().__init__(decimals=2, singleStep=0.25)
        self.setAccessibleName(name)
        self.setToolTip(f"{name}. Type a time such as 1:05 or 65, then press Enter.")
        self.setKeyboardTracking(False)
        self.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        self.setMinimumWidth(78)
        self.lineEdit().returnPressed.connect(self.clearFocus)

    def textFromValue(self, value):
        hundredths = round(value * 100)
        return f"{hundredths // 6000}:{hundredths % 6000 / 100:05.2f}"

    def valueFromText(self, text):
        minutes, _, seconds = text.strip().replace(",", ".").rpartition(":")
        try:
            return int(minutes or 0) * 60 + float(seconds or 0)
        except ValueError:
            return self.value()

    def validate(self, text, position):
        good = re.fullmatch(r"\s*(\d*:)?\d*([.,]\d*)?\s*", text)
        state = QValidator.State.Acceptable if good else QValidator.State.Invalid
        return state, text, position


class SliderGrid(QWidget):
    """Labelled sliders. Each spec is (field, label, lowest, highest, steps per 1.0, format)."""

    changed = Signal()

    def __init__(self, specs):
        super().__init__(objectName="plain")
        self.sliders = {}  # field -> (slider, steps per 1.0)
        self._loading = False
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setVerticalSpacing(9)
        for row, (field, label, low, high, scale, text) in enumerate(specs):
            slider = QSlider(Qt.Orientation.Horizontal, minimum=low, maximum=high)
            slider.setAccessibleName(label)
            value = QLabel(objectName="hint")
            value.setFixedWidth(48)
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            slider.valueChanged.connect(
                lambda number, v=value, s=scale, t=text: v.setText(t.format(number / s)))
            slider.valueChanged.emit(slider.value())
            slider.valueChanged.connect(self._emit)
            self.sliders[field] = (slider, scale)
            grid.addWidget(QLabel(label), row, 0)
            grid.addWidget(slider, row, 1)
            grid.addWidget(value, row, 2)

    def _emit(self):
        if not self._loading:
            self.changed.emit()

    def values(self):
        return {field: slider.value() / scale for field, (slider, scale) in self.sliders.items()}

    def show_values(self, source):
        """Set every slider from the attributes of `source`, without reporting a change."""
        self._loading = True
        for field, (slider, scale) in self.sliders.items():
            if not slider.isSliderDown():
                slider.setValue(round(getattr(source, field) * scale))
        self._loading = False


class Toast(QLabel):
    """A short message that shows over the window for a moment."""

    def __init__(self, parent):
        super().__init__(parent, objectName="toast")
        self._timer = QTimer(self, singleShot=True, interval=3500)
        self._timer.timeout.connect(self.hide)
        self.hide()

    def say(self, text):
        self.setText(text)
        self.adjustSize()
        area = self.parentWidget().rect()
        self.move((area.width() - self.width()) // 2, area.height() - self.height() - 90)
        self.show()
        self.raise_()
        self._timer.start()
