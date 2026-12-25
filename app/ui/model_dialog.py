"""Choosing the model that runs the assistant."""

import logging
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QVBoxLayout, QWidget)

from app.assistant import models


class Lookup(QObject):
    """Asks a connection for its models without holding up the window."""

    found = Signal(str, list, str)  # the connection, its models, and what is wrong if anything

    def start(self, connection, model=None):
        """With a model, also check that the connection still has it."""
        def look():
            result, problem = [], ""
            try:
                result = [models.find(connection, model)] if model else models.available(connection)
            except models.ModelError as error:
                problem = str(error)
            except Exception:
                logging.exception("looking for models")
                problem = "The list of models couldn't be read."
            try:
                self.found.emit(connection, result, problem)
            except RuntimeError:
                pass  # the window was closed meanwhile

        threading.Thread(target=look, daemon=True).start()


class ModelDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Choose the assistant's model")
        self._ready = False  # whether the list of models has arrived
        self._lookup = Lookup(self)
        self._lookup.found.connect(self._on_found)

        self._where = QComboBox()
        self._where.setAccessibleName("Where the model runs")
        for name, about in models.CONNECTIONS.items():
            self._where.addItem(f"{about['label']} · {about['cost']}", name)
        self._what = QComboBox(editable=True)
        self._what.setAccessibleName("Model")
        self._what.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._what.setMinimumContentsLength(34)
        self._what.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._what.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self._what.completer().setCompletionMode(self._what.completer().CompletionMode.PopupCompletion)
        self._what.editTextChanged.connect(lambda: self._update())
        form = QFormLayout()
        form.setSpacing(10)
        form.addRow("Runs", self._where)
        form.addRow("Model", self._what)
        self._note = QLabel(objectName="hint", wordWrap=True)
        self._problem = QLabel(wordWrap=True)
        self._problem.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self._key = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        self._key.setAccessibleName("OpenRouter key")
        save_key = QPushButton("Save key")
        save_key.clicked.connect(lambda: self._key.text() and self._change(
            lambda: models.set_key(self._key.text())))
        self._remove_key = QPushButton("Remove key")
        self._remove_key.clicked.connect(lambda: self._change(lambda: models.set_key("")))
        self._limit = QDoubleSpinBox(prefix="$", minimum=0.01, maximum=1000, value=5)
        self._limit.setAccessibleName("Most to spend a month")
        self._turn_on = QPushButton()
        self._turn_on.clicked.connect(lambda: self._change(
            lambda: models.set_paid(True, round(self._limit.value(), 2))))
        self._turn_off = QPushButton("Turn off")
        self._turn_off.clicked.connect(lambda: self._change(lambda: models.set_paid(False)))
        self._spent = QLabel(objectName="hint", wordWrap=True)
        self._paid = QWidget(objectName="plain")
        paid = QVBoxLayout(self._paid)
        paid.setContentsMargins(0, 0, 0, 0)
        for widgets in ((self._key, save_key, self._remove_key),
                        (QLabel("Stop at, each month"), self._limit, self._turn_on, self._turn_off)):
            row = QHBoxLayout()
            for widget in widgets:
                row.addWidget(widget)
            paid.addLayout(row)
        paid.addWidget(self._spent)

        again = QPushButton("Check again")
        again.clicked.connect(self._look)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self._use = QPushButton("Use this model", objectName="primary")
        self._use.clicked.connect(self._on_use)
        for button in (save_key, self._remove_key, self._turn_on, self._turn_off, again, cancel):
            button.setAutoDefault(False)  # so Enter in a box doesn't press them
        buttons = QHBoxLayout()
        buttons.addWidget(again)
        buttons.addStretch()
        buttons.addWidget(cancel)
        buttons.addWidget(self._use)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(14)
        layout.addLayout(form)
        for widget in (self._note, self._problem, self._paid):
            layout.addWidget(widget)
        layout.addStretch()
        layout.addLayout(buttons)
        self.setMinimumWidth(470)

        self._now = {}
        try:
            self._now = models.choice()
        except models.ModelError:
            pass  # _look shows the problem
        self._where.setCurrentIndex(max(0, self._where.findData(self._now.get("connection"))))
        self._where.currentIndexChanged.connect(self._look)
        self._look()

    @property
    def connection(self):
        return self._where.currentData()

    @property
    def model(self):
        """The id of the picked model. A name that isn't in the list is taken as an id."""
        text = self._what.currentText().strip()
        index = self._what.findText(text, Qt.MatchFlag.MatchFixedString)
        return text if index < 0 else self._what.itemData(index)

    def _change(self, action):
        try:
            action()
        except models.ModelError as error:
            self._problem.setText(str(error))
            self._problem.show()
            return
        self._key.clear()
        self._look()

    def _look(self):
        about = models.CONNECTIONS[self.connection]
        self._note.setText(about["note"] + ("" if about["offline"] else
                           " Your messages, the names of songs and tracks, and the control settings "
                           "are sent over the internet. The audio is not."))
        self._what.clear()
        self._ready = False
        self._problem.setText("Looking for models…")
        self._problem.show()
        self._paid.setVisible(self.connection == models.OPENROUTER)
        self._update()
        self._lookup.start(self.connection)

    def _on_found(self, connection, found, problem):
        if connection != self.connection:
            return  # the user has moved on
        self._what.clear()
        for model in found:
            self._what.addItem(model["name"], model["id"])
        if self._now.get("connection") == connection:
            index = self._what.findData(self._now["model"])
            if index >= 0:
                self._what.setCurrentIndex(index)
        self._ready = not problem
        self._problem.setText(problem)
        self._problem.setVisible(bool(problem))
        self._update()
        self.adjustSize()

    def _update(self):
        paid_on = True
        if self.connection == models.OPENROUTER:
            try:
                settings = models.load()
                spent = models.spent()
            except models.ModelError:
                settings, spent = {}, 0
            paid_on = bool(settings.get("paid_on"))
            limit = settings.get("monthly_limit", 0)
            has_key = bool(settings.get("key"))
            self._key.setPlaceholderText("Key saved. Paste a new one to replace it" if has_key
                                         else "Paste the key")
            self._remove_key.setVisible(has_key)
            self._turn_on.setText("Change limit" if paid_on else "Turn on paid models")
            self._turn_off.setVisible(paid_on)
            self._spent.setText(f"Spent this month: ${spent:.4f} of ${limit:.2f}. Prices are for a "
                                "million tokens (about 750,000 words)." if paid_on else
                                "Paid models are off. Nothing can be spent.")
        self._use.setEnabled(self._ready and paid_on and bool(self._what.currentText().strip()))

    def _on_use(self):
        try:
            models.choose(self.connection, self.model)
        except models.ModelError as error:
            self._problem.setText(str(error))
            self._problem.show()
            return
        self.accept()
