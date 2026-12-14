"""Choosing how the selected stems are exported."""

from pathlib import Path

from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QMessageBox, QPushButton,
    QRadioButton, QVBoxLayout)

from app.engine.exporting import chosen, safe_name, separate_paths
from app.engine.io import FORMATS
from app.engine.separation import PROJECT


class ExportDialog(QDialog):
    def __init__(self, parent, song_name, channels):
        super().__init__(parent)
        self.setWindowTitle("Export")
        self._song_name = song_name
        self._channels = channels
        self.path = None  # a file for a mix, a folder for separate files

        names = chosen(channels)
        parts = QLabel("Exporting: " + ", ".join(name.capitalize() for name in names),
                       objectName="heading")
        self._mix = QRadioButton("Mix them into one file")
        self._mix.setChecked(True)
        self._separate = QRadioButton("Save each part as a separate file")

        self._format = QComboBox()
        self._format.addItems(FORMATS)
        self._quality = QComboBox()
        self._format.currentTextChanged.connect(self._update_qualities)
        self._update_qualities()
        form = QFormLayout()
        form.setSpacing(10)
        form.addRow("Format", self._format)
        form.addRow("Quality", self._quality)

        hint = QLabel("Effects and volume are included. Mute and solo only affect playback.",
                      objectName="hint")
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
        layout.addWidget(parts)
        layout.addWidget(self._mix)
        layout.addWidget(self._separate)
        layout.addLayout(form)
        layout.addWidget(hint)
        layout.addLayout(buttons)
        self.setMinimumWidth(400)

    @property
    def separate(self):
        return self._separate.isChecked()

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
        folder = PROJECT / "exports"
        folder.mkdir(exist_ok=True)
        self.path = self._choose_folder(folder) if self.separate else self._choose_file(folder)
        if self.path:
            self.accept()

    def _choose_file(self, folder):
        extension = FORMATS[self.format_name][0]
        path, _ = QFileDialog.getSaveFileName(
            self, "Export", str(folder / f"{safe_name(self._song_name)}_remix{extension}"),
            f"{self.format_name} (*{extension})")
        if not path:
            return None
        path = Path(path)
        return path if path.suffix.lower() == extension else path.with_name(path.name + extension)

    def _choose_folder(self, folder):
        picked = QFileDialog.getExistingDirectory(self, "Choose a folder for the files", str(folder))
        if not picked:
            return None
        picked = Path(picked)
        paths = separate_paths(self._channels, picked, self._song_name, self.format_name)
        existing = [path.name for path in paths.values() if path.exists()]
        if existing:
            answer = QMessageBox.question(
                self, "Replace files?", "These files already exist:\n\n" + "\n".join(existing)
                + "\n\nReplace them?")
            if answer != QMessageBox.StandardButton.Yes:
                return None
        return picked
