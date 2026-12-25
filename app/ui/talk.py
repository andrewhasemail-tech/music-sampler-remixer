"""Talking to the assistant: records a spoken message, turns it into text on this computer, and
turns anything hummed in it into notes. Can read replies out loud with the voice in Windows."""

import re
import threading

from PySide6.QtCore import QObject, QTimer, Signal

from app.engine import speech
from app.engine.microphone import Microphone
from app.engine.transcriber import transcriber
from app.ui.workers import Task


class Talk(QObject):
    changed = Signal(str)        # what is going on, or "" when it's over
    heard = Signal(str)          # the message, ready to send
    failed = Signal(str)

    def __init__(self, window):
        super().__init__(window)
        self._window = window
        self.microphone = Microphone()
        self.working = False
        self._voice = None
        self._timer = QTimer(self, interval=60)
        self._timer.timeout.connect(self._tick)

    @property
    def listening(self):
        return self.microphone.recording

    def toggle(self):
        if self.listening:
            self.finish()
        elif not self.working:
            self.start()

    def start(self):
        problem = speech.missing()
        if problem is None and self._window.synth.hum.busy:
            problem = "The Synth is listening to a hum. Finish that first."
        if problem:
            self.failed.emit(problem)
            return
        self.hush()
        for player in (self._window.player, self._window.mixer.player):
            player.pause()               # or the microphone hears the music
        self._window.synth.stop()
        try:
            self.microphone.start()
        except Exception as error:
            self.failed.emit(str(error))
            return
        threading.Thread(target=speech.warm_up, daemon=True).start()
        self._timer.start()
        self.changed.emit("Listening… talk, or hum. Go quiet to send.")

    def _tick(self):
        if self.microphone.finished:
            self.finish()
        else:
            bars = "▁▂▃▄▅▆▇█"[min(7, int(self.microphone.level * 8))]
            self.changed.emit(f"{bars} Listening… talk, or hum. Go quiet to send.")

    def finish(self):
        self._timer.stop()
        something = self.microphone.heard_something
        audio, rate = self.microphone.stop(), self.microphone.rate
        if not something:
            self.changed.emit("")
            self.failed.emit("Nothing was heard. Check that the right microphone is on and not muted.")
            return
        self.working = True
        self.changed.emit("Working out what you said…")
        task = Task(self, lambda: speech.listen(audio, rate))
        task.succeeded.connect(lambda message: self._understood(message, audio, rate))
        task.failed.connect(self._fail)
        task.start()

    def cancel(self):
        self._timer.stop()
        self.microphone.cancel()
        self.changed.emit("")

    def _fail(self, message):
        self.working = False
        self.changed.emit("")
        self.failed.emit(message)

    def _understood(self, message, audio, rate):
        if not message.hums:
            if not message.text:
                self._fail("No words were heard. Try again, a little closer to the microphone.")
                return
            self._send(message.text)
            return
        # The Synth holds one part, so the longest hum is the one that counts.
        start, end = max(message.hums, key=lambda hum: hum[1] - hum[0])
        piece = audio[int(start * rate):int((end + 0.1) * rate)]
        self.changed.emit("Turning your hum into notes…")
        window = self._window

        def done(heard):
            what = "a beat" if heard.kind == "drums" else "a tune" + (f" in {heard.key}" if heard.key else "")
            note = f"[hum: {what}, {len(heard.notes)} notes at {heard.bpm:.0f} BPM, now in the Synth]"
            self._send(self._with_hum(message.text, note) if message.text != speech.HUM else f"Here's my hum. {note}")

        window.show_page("synth")
        window.synth.hum.use(piece, on_done=done, on_failed=lambda _problem: self._send(
            self._with_hum(message.text, "[hum: it couldn't be turned into notes]")))

    @staticmethod
    def _with_hum(text, note):
        first = text.replace(speech.HUM, note, 1)
        return re.sub(r"\s+", " ", first.replace(speech.HUM, "")).strip()

    def _send(self, text):
        self.working = False
        self.changed.emit("")
        self.heard.emit(text)

    # ---- reading replies out loud ----

    def say(self, text):
        if self._voice is None:
            from PySide6.QtTextToSpeech import QTextToSpeech
            self._voice = QTextToSpeech(self)
        self._voice.say(re.sub(r"[*_`#]|\[[^\]]*\]\([^)]*\)", "", text))

    def hush(self):
        if self._voice is not None:
            self._voice.stop()

    def shutdown(self):
        self._timer.stop()
        self.microphone.cancel()
        self.hush()
        transcriber.stop()
