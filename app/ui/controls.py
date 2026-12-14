"""Small controls shared by several panels."""

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QGridLayout, QLabel, QPushButton, QSlider, QWidget


def toggle(text, object_name, tip, width=28):
    button = QPushButton(text, objectName=object_name, checkable=True)
    button.setFixedSize(width, 26)
    button.setToolTip(tip)
    button.setAccessibleName(tip)
    return button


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
