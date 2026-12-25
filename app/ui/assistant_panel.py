"""The chat with the assistant."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from app.assistant import models
from app.assistant.claude import Account, Conversation
from app.assistant.tools import Bridge, Tools
from app.ui.controls import toggle
from app.ui.model_dialog import Lookup, ModelDialog
from app.ui.talk import Talk

SUGGESTIONS = (
    "Make a funky disco groove",
    "Let me hum a riff for the guitar",
    "Suggest a remix idea",
    "Make the bass punchier",
    "Isolate the drums for a sample",
    "Export just the vocals as MP3",
)

ACTIVITY = {
    "get_state": "Looking at your song…",
    "set_volume": "Setting the volume…",
    "set_mute": "Changing mute…",
    "set_solo": "Changing solo…",
    "set_effect": "Changing effects…",
    "reset_effects": "Resetting effects…",
    "set_export_selection": "Choosing what to export…",
    "playback": "Controlling playback…",
    "separate": "Starting separation…",
    "split_drums": "Splitting the drums…",
    "export": "Exporting…",
    "get_mixer": "Looking at your mix…",
    "send_to_mixer": "Sending to the Mixer…",
    "set_track": "Changing a track…",
    "set_track_effects": "Changing a track's effects…",
    "delete_track": "Deleting a track…",
    "edit_clip": "Editing a clip…",
    "set_fade": "Setting a fade…",
    "set_master": "Changing the master…",
    "mixer_playback": "Controlling playback…",
    "set_mixer_loop": "Setting the loop…",
    "undo_mixer": "Undoing…",
    "export_mix": "Exporting the mix…",
    "get_synth": "Looking at the synth…",
    "set_synth": "Changing the synth sound…",
    "make_synth_pattern": "Writing notes…",
    "synth_playback": "Controlling the synth…",
    "send_synth_to_mixer": "Sending the synth part to the Mixer…",
    "export_synth_midi": "Saving a MIDI file…",
    "analyze": "Analysing…",
    "analyze_tempo": "Finding the tempo…",
    "analyze_key": "Finding the key and chords…",
    "analyze_loudness": "Measuring loudness…",
    "analyze_spectrum": "Looking at the tone…",
    "analyze_sections": "Finding the sections…",
    "analyze_stereo": "Looking at the stereo…",
    "analyze_melody": "Listening for the melody…",
    "detect_instruments": "Listening for instruments…",
    "compare_parts": "Comparing parts…",
    "reproduce_part": "Copying the part (a minute or two)…",
    "ab_compare": "Switching A/B…",
    "transpose_part": "Transposing…",
    "change_part_key": "Changing the key…",
    "change_rhythm": "Changing the rhythm…",
    "reharmonize_part": "Fitting new chords…",
    "edit_synth_notes": "Changing notes…",
    "listen_to_hum": "Listening. Follow the Synth tab, then hum…",
    "play_hum_with": "Playing your hum with another sound…",
    "write_part": "Writing a part…",
}

NOTICES = {
    "checking": ("Checking the model…", None),
    "missing": ("The assistant needs Claude Code, which isn't installed. Install it by running "
                "this in PowerShell, then click Check again:\n\n"
                "irm https://claude.ai/install.ps1 | iex\n\n"
                "Or click the model's name above to pick another.", "Check again"),
    "signed_out": ("Sign in with your Claude account to use the assistant. Your browser will "
                   "open, and you only need to do this once.", "Sign in"),
    "signing_in": ("Finish signing in with your browser. If nothing opened, follow the steps in "
                   "the black window.", "Check again"),
    "not_plan": ("Claude Code is signed in with something other than a Claude plan, which may be "
                 "billed separately. Sign in with your Claude plan to use it here.", "Sign in"),
}


class AssistantPanel(QFrame):
    def __init__(self, window):
        super().__init__(objectName="card")
        self._state = "checking"
        self._reply = None       # label of the reply being written
        self._reply_text = ""
        self.bridge = Bridge(self, Tools(window))
        self.conversation = Conversation(self, self.bridge)
        self.conversation.text.connect(self._on_text)
        self.conversation.new_block.connect(self._on_new_block)
        self.conversation.using_tool.connect(
            lambda name: self._activity.setText(ACTIVITY.get(name, "Working…")))
        self.conversation.finished.connect(self._end_turn)
        self.conversation.failed.connect(self._on_failed)
        self.account = Account(self)
        self.account.changed.connect(self._on_account)
        self._lookup = Lookup(self)  # whether a model other than Claude can be used
        self._lookup.found.connect(self._on_lookup)
        self.talk = Talk(window)
        self.talk.changed.connect(self._on_talk)
        self.talk.heard.connect(self._on_heard)
        self.talk.failed.connect(lambda message: self._bubble(message, "error"))
        self._talking = ""       # what the microphone is doing
        self._build()
        try:
            self.conversation.choice = models.choice()
        except models.ModelError as error:
            self._set_state("unavailable", str(error))
        else:
            self._set_state("checking")
            QTimer.singleShot(0, self.check_model)
        self._show_model()

    def _build(self):
        self._notice = QLabel(wordWrap=True)
        self._notice.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._fix = QPushButton(objectName="primary")
        self._fix.clicked.connect(self._on_fix)

        self._messages = QWidget(objectName="plain")
        self._list = QVBoxLayout(self._messages)
        self._list.setContentsMargins(0, 0, 6, 0)
        self._list.setSpacing(8)
        self._chips = []
        for text in SUGGESTIONS:
            chip = QPushButton(text, objectName="chip")
            chip.clicked.connect(lambda _checked, t=text: self.ask(t))
            self._chips.append(chip)
            self._list.addWidget(chip)
        self._list.addStretch()
        self._scroll = QScrollArea(widgetResizable=True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setWidget(self._messages)
        bar = self._scroll.verticalScrollBar()
        bar.rangeChanged.connect(lambda _low, high: bar.setValue(high))

        self._activity = QLabel(objectName="hint")
        self._input = QLineEdit(placeholderText="Ask for help or ideas…")
        self._input.setAccessibleName("Message to the assistant")
        self._input.returnPressed.connect(self._on_send)
        self._send = QPushButton("Send", objectName="primary")
        self._send.clicked.connect(self._on_send)
        self._stop = QPushButton("Stop")
        self._stop.clicked.connect(self._on_stop)
        self._talk = QPushButton("Talk", objectName="record")
        self._talk.setToolTip("Say what you want, and hum or beatbox if you like (F2). It is sent when you go quiet.")
        self._talk.clicked.connect(self.talk.toggle)
        shortcut = QShortcut(QKeySequence("F2"), self.talk.parent())
        shortcut.activated.connect(lambda: self._talk.isEnabled() and self.talk.toggle())
        entry = QHBoxLayout()
        entry.addWidget(self._talk)
        entry.addWidget(self._input, 1)
        entry.addWidget(self._send)
        entry.addWidget(self._stop)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        self._model = QPushButton(objectName="option")
        self._model.setAccessibleName("Choose the model that runs the assistant")
        self._model.setToolTip("Choose the model that runs the assistant")
        self._model.clicked.connect(self._pick_model)
        top = QHBoxLayout()
        top.addWidget(QLabel("Assistant", objectName="heading"))
        top.addStretch()
        self._aloud = toggle("Speak", "option", "Read replies out loud", 56)
        self._aloud.toggled.connect(lambda on: None if on else self.talk.hush())
        top.addWidget(self._aloud)
        top.addWidget(self._model)
        layout.addLayout(top)
        layout.addWidget(self._notice)
        layout.addWidget(self._fix)
        layout.addWidget(self._scroll, 1)
        layout.addWidget(self._activity)
        layout.addLayout(entry)
        self.setMinimumHeight(290)

    # ---- which model, and can it be used? ----

    def _show_model(self):
        name = self.conversation.choice["model"]
        if self.conversation.choice["connection"] == models.CLAUDE:
            name = f"Claude {name.capitalize()}"
        name = self._model.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, 190)
        self._model.setText(f"{name} ▾")

    def _pick_model(self):
        if ModelDialog(self).exec():
            self.use_model(models.choice())

    def use_model(self, choice):
        before = self.conversation.choice
        if choice["connection"] != before["connection"]:
            # Each connection has its own memory of the conversation.
            self.conversation.restart()
            if self._list.count() - 1 > len(self._chips):  # there are messages
                self._bubble("The new model hasn't seen the messages above.", "hint")
        self.conversation.choice = choice
        self._show_model()
        self._set_state("checking")
        self.check_model()

    def check_model(self):
        choice = self.conversation.choice
        connection, model = choice["connection"], choice["model"]
        if connection == models.CLAUDE:
            self.account.refresh()
        else:
            self._lookup.start(connection, model)

    def _on_account(self, state):
        if self.conversation.choice["connection"] == models.CLAUDE:
            self._set_state(state)

    def _on_lookup(self, connection, _found, problem):
        if self.conversation.choice["connection"] == connection:
            self._set_state("unavailable" if problem else "ready", problem)

    def _set_state(self, state, problem=""):
        self._state = state
        text, button = NOTICES.get(state, (problem, "Check again" if problem else None))
        self._notice.setText(text)
        self._notice.setVisible(bool(text))
        self._fix.setText(button or "")
        self._fix.setVisible(button is not None)
        self._update()

    def _on_fix(self):
        if self._state in ("signed_out", "not_plan"):
            self.account.sign_in()
            self._set_state("signing_in")
        else:
            self.check_model()

    def _update(self):
        ready, busy = self._state == "ready", self.conversation.busy
        self._scroll.setVisible(ready)
        self._model.setEnabled(not busy)
        self._input.setEnabled(ready)
        self._send.setEnabled(ready)
        self._send.setVisible(not busy)
        self._stop.setVisible(busy)
        self._activity.setVisible(busy or bool(self._talking))
        self._talk.setEnabled(ready and not busy and not self.talk.working)
        self._talk.setText("Done" if self.talk.listening else "Talk")

    # ---- talking ----

    def _on_talk(self, doing):
        self._talking = doing
        if doing:
            self._activity.setText(doing)
        self._update()

    def _on_heard(self, text):
        if not self.ask(text):       # it can't answer now: keep the words
            self._input.setText(text)

    # ---- chatting ----

    def _bubble(self, text, name):
        label = QLabel(text, objectName=name, wordWrap=True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._list.insertWidget(self._list.count() - 1, label)
        return label

    def _on_send(self):
        text = self._input.text().strip()
        if text and self.ask(text):
            self._input.clear()

    def ask(self, text):
        if self._state != "ready" or self.conversation.busy:
            return False
        for chip in self._chips:
            chip.hide()
        self._bubble(text, "fromUser")
        self._reply, self._reply_text = None, ""
        self._activity.setText("Thinking…")
        self.conversation.send(text)
        self._update()
        return True

    def _on_new_block(self):
        if self._reply_text:
            self._reply_text += "\n\n"

    def _on_text(self, text):
        self._reply_text += text
        if self._reply is None:
            self._reply = self._bubble("", "fromAssistant")
            self._reply.setTextFormat(Qt.TextFormat.MarkdownText)
        self._reply.setText(self._reply_text)

    def _end_turn(self):
        self._update()
        if self._aloud.isChecked() and self._reply_text:
            self.talk.say(self._reply_text)
        self._input.setFocus()

    def _on_stop(self):
        self.conversation.stop()
        self._bubble("Stopped. Changes already made are still in place.", "hint")
        self._end_turn()

    def _on_failed(self, message):
        self._bubble(f"The assistant couldn't answer. {message}", "error")
        self._end_turn()
        self.check_model()  # perhaps the login has ended or Ollama was closed

    def new_song(self):
        """Start a fresh conversation."""
        self.conversation.restart()
        for index in reversed(range(self._list.count())):
            widget = self._list.itemAt(index).widget()
            if widget is not None and widget not in self._chips:
                self._list.takeAt(index)
                widget.deleteLater()
        for chip in self._chips:
            chip.show()
        self._reply, self._reply_text = None, ""
        self._update()

    def shutdown(self):
        self.talk.shutdown()
        self.conversation.stop()
        self.account.shutdown()
