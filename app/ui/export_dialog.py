"""Choosing what to export and how."""

import re
from pathlib import Path

from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout)

from app.engine.io import FORMATS
from app.engine.separation import PROJECT

MIX = "Full mix"


class ExportDialog(QDialog):
    def __init__(self, parent, song_name, stems):
        super().__init__(parent)
        self.setWindowTitle("Export")
        self._song_name = song_name
        self.path = None

        self._source = QComboBox()
        self._source.addItem(MIX)
        self._source.addItems([name.capitalize() for name in stems])
        self._format = QComboBox()
        self._format.addItems(FORMATS)
        self._quality = QComboBox()
        self._format.currentTextChanged.connect(self._update_qualities)
        self._update_qualities()

        form = QFormLayout()
        form.setSpacing(10)
        form.addRow("What", self._source)
        form.addRow("Format", self._format)
        form.addRow("Quality", self._quality)
        hint = QLabel("The full mix sounds as it does now, with your volume, mute and solo "
                      "choices. A single stem includes its effects and volume.", objectName="hint")
        hint.setWordWrap(True)

        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        save = QPushButton("Choose where to save…", objectName="primary")
        save.setDefault(True)
        save.clicked.connect(self._choose)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(cancel)
        buttons.addWidget(save)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(14)
        layout.addLayout(form)
        layout.addWidget(hint)
        layout.addLayout(buttons)
        self.setMinimumWidth(400)

    @property
    def stem(self):
        """The chosen stem's name, or None for the full mix."""
        text = self._source.currentText()
        return None if text == MIX else text.lower()

    @property
    def format_name(self):
        return self._format.currentText()

    @property
    def quality(self):
        return self._quality.currentText()

    def _update_qualities(self):
        self._quality.clear()
        self._quality.addItems(FORMATS[self.format_name][1])

    def _choose(self):
        extension = FORMATS[self.format_name][0]
        folder = PROJECT / "exports"
        folder.mkdir(exist_ok=True)
        name = re.sub(r'[<>:"/\\|?*]', "_", f"{self._song_name} - {self.stem or 'remix'}")
        path, _ = QFileDialog.getSaveFileName(
            self, "Export", str(folder / (name + extension)),
            f"{self.format_name} (*{extension})")
        if path:
            path = Path(path)
            if path.suffix.lower() != extension:
                path = path.with_name(path.name + extension)
            self.path = path
            self.accept()
