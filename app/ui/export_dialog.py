"""Choosing how something is exported."""

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QMessageBox,
    QPushButton, QRadioButton, QVBoxLayout)

from app.engine.exporting import chosen, safe_name, separate_paths
from app.engine.io import FORMATS
from app.engine.mixer import channel_gains
from app.engine.separation import PROJECT
from app.ui.style import STEM_COLORS


class _Dialog(QDialog):
    """Format, quality and where to save. Subclasses add to `body`."""

    def __init__(self, parent, title, name, hint):
        super().__init__(parent)
        self.setWindowTitle(title)
        self._name = name
        self.path = None
        self.body = QVBoxLayout()
        self.body.setSpacing(14)

        self._format = QComboBox()
        self._format.addItems(FORMATS)
        self._quality = QComboBox()
        self._format.currentTextChanged.connect(self._update_qualities)
        self._update_qualities()
        form = QFormLayout()
        form.setSpacing(10)
        form.addRow("Format", self._format)
        form.addRow("Quality", self._quality)
        note = QLabel(hint, objectName="hint", wordWrap=True)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self._save = QPushButton("Choose where to save…", objectName="primary")
        self._save.setDefault(True)
        self._save.clicked.connect(self._choose)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(cancel)
        buttons.addWidget(self._save)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(14)
        layout.addLayout(self.body)
        layout.addLayout(form)
        layout.addWidget(note)
        layout.addLayout(buttons)
        self.setMinimumWidth(400)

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
        self.path = self._choose_path(folder)
        if self.path:
            self.accept()

    def _choose_path(self, folder):
        extension = FORMATS[self.format_name][0]
        path, _ = QFileDialog.getSaveFileName(
            self, "Export", str(folder / f"{safe_name(self._name)}{extension}"),
            f"{self.format_name} (*{extension})")
        if not path:
            return None
        path = Path(path)
        return path if path.suffix.lower() == extension else path.with_name(path.name + extension)


class MixExportDialog(_Dialog):
    """Exporting the whole mix from the Mixer."""

    def __init__(self, parent, name):
        super().__init__(parent, "Export mix", name,
                         "Exports the whole mix as you hear it, with master effects. "
                         "Muted tracks are left out.")


class ExportDialog(_Dialog):
    """Exporting stems from the Stem Lab straight to files."""

    def __init__(self, parent, song_name, channels):
        super().__init__(parent, "Export to files", f"{song_name}_remix",
                         "Effects and volume are included. Mute and solo only affect playback.")
        self._song_name = song_name
        self._channels = channels
        self._parts = {}
        parts = QHBoxLayout()
        for name, channel in channels.items():
            box = QCheckBox(name.capitalize())
            box.setStyleSheet(f"color: {STEM_COLORS[name]}")
            box.setChecked(channel.export)
            box.toggled.connect(lambda on, n=name: self._on_toggled(n, on))
            self._parts[name] = box
            parts.addWidget(box)
        match = QPushButton("Match playback")
        match.setToolTip("Choose the parts you can hear now")
        match.setAutoDefault(False)
        match.clicked.connect(self.match_playback)
        top = QHBoxLayout()
        top.addWidget(QLabel("Parts to export", objectName="heading"), 1)
        top.addWidget(match)
        self._mix = QRadioButton("Mix them into one file")
        self._mix.setChecked(True)
        self._separate = QRadioButton("Save each part as a separate file")
        self.body.addLayout(top)
        self.body.addLayout(parts)
        self.body.addWidget(self._mix)
        self.body.addWidget(self._separate)
        self._save.setEnabled(bool(chosen(channels)))

    @property
    def separate(self):
        return self._separate.isChecked()

    def _on_toggled(self, name, on):
        self._channels[name].export = on
        self._save.setEnabled(bool(chosen(self._channels)))

    def match_playback(self):
        for name, gain in channel_gains(self._channels).items():
            self._parts[name].setChecked(gain > 0)

    def _choose_path(self, folder):
        if not self.separate:
            return super()._choose_path(folder)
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
