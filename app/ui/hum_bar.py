"""The Hum strip in the Synth tab: hum a tune, sing a riff or beatbox, and hear it played back by
an instrument."""

import time

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton

from app.engine import humming, transcribe
from app.engine.guitar import GUITARS
from app.engine.io import SAMPLE_RATE, AudioError
from app.engine.microphone import Microphone
from app.engine.recorded import RECORDED, home
from app.engine.synth import PRESET_NAMES
from app.ui.controls import toggle
from app.ui.instrument_picker import DRUM_KITS, FAMILIES, InstrumentPicker
from app.ui.workers import Task

SYNTH = "Synth"
DRUMS = "Drums: Acoustic-ish"
FITS = "Whatever fits"
# What to play the hum with, by type of instrument: (name shown, preset or instrument)
SOUNDS = (("", ((FITS, None),)), *FAMILIES, ("Synths", (
    ("Lead synth", "Super Lead"), ("Synth keys", "Electric Keys"), ("Organ", "Organ"), ("Synth strings", "Strings"),
    ("Synth brass", "Brass"), ("Synth bass", "Fat Bass"))), ("Drums", DRUM_KITS))
SHOWN = {name: sound for _family, names in SOUNDS for name, sound in names}
# Names people and the assistant may also use.
ALSO = {"Bass": "Fat Bass", "Guitar": "Guitar: Clean", "Keys": "Electric Keys", "Piano": "Piano: Clean", "Drums": DRUMS,
        "Trumpet": "Trumpet: Clean", "Tuba": "Tuba: Clean", "French horn": "French horn: Clean"}
BASSES = ("Fat Bass", "808 Sub", "Acid Line", "Guitar: Plucked bass", "Guitar: Power chords")
AUTO, FREE, CLICK = "Tempo: auto", "Follow my tempo", "Count me in"


def sound_for(name):
    """(melody/drums/auto, preset or instrument, the middle of its range as a MIDI note) for a name
    from the list, a synth preset, an instrument or a drum kit."""
    if name in (None, FITS):
        return "auto", None, None
    sound = SHOWN.get(name) or ALSO.get(name, name)
    if sound.startswith("Drums: "):
        return "drums", sound, None
    if sound in RECORDED:
        return "melody", sound, home(sound)
    if sound in GUITARS or sound in PRESET_NAMES:
        middle = "bass" if sound in BASSES else "guitar" if sound in GUITARS else "lead" if sound == "Super Lead" else "keys"
        return "melody", sound, humming.HOMES[middle]
    raise ValueError(f"There is no sound called {name}.")


class HumBar(QFrame):
    placed = Signal(object)      # a Heard whose notes are now in the Synth
    problem = Signal(str)
    said = Signal(str)

    def __init__(self, view):
        super().__init__(objectName="card")
        self.view = view
        self.microphone = Microphone()
        self.audio = None            # the last hum, to play it with something else
        self._first_beat = None
        self._bpm = None
        self._origin = None
        self._then = self._failed = None
        self._counting = None        # when the first beat after the count-in is
        self._own_notes = None
        self._take = 0

        self.button = QPushButton("● Hum it", objectName="record")
        self.button.setToolTip("Hum a tune, sing a riff or beatbox, then stop. It plays back as an instrument.")
        self.button.clicked.connect(self.toggle)
        self.sound_box = InstrumentPicker(SOUNDS)
        self.sound_box.setAccessibleName("Play my hum with")
        self.sound_box.setToolTip("What plays your hum. Change it afterwards to hear the same hum with another sound.")
        self.sound_box.activated.connect(lambda _name: self.again())
        self.tempo_box = QComboBox()
        self.tempo_box.addItems((AUTO, FREE, CLICK))
        self.tempo_box.setAccessibleName("Tempo of the hum")
        self.tempo_box.setToolTip("Auto counts you in when the Mixer has a beat to match, and otherwise follows you.")
        self.mix_button = toggle("With the mix", "option", "Play the Mixer while you hum. Use headphones, or the "
                                 "microphone hears it too.", 96)
        self.meter = QProgressBar(maximum=100, textVisible=False)
        self.meter.setFixedWidth(110)
        self.meter.setAccessibleName("Microphone level")
        self.status = QLabel("", objectName="hint", wordWrap=True)
        self.status.setMinimumWidth(80)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 6, 10, 6)
        row.addWidget(self.button)
        row.addWidget(QLabel("Play it with"))
        for widget in (self.sound_box, self.tempo_box, self.mix_button, self.meter):
            row.addWidget(widget)
        row.addWidget(self.status, 1)
        self._timer = QTimer(self, interval=40)
        self._timer.timeout.connect(self._tick)
        self._rest()

    def _rest(self):
        self.button.setText("● Hum it")
        self.meter.setValue(0)
        if self.audio is None:
            self.status.setText("Hum, sing \"da da\" or beatbox \"boom ts kah\". It stops when you do.")

    @property
    def busy(self):
        return self._then is not None

    # ---- recording ----

    def toggle(self):
        if self.microphone.recording:
            self.finish()
        elif not self.busy:
            self.start()

    def _match_mixer(self):
        project = self.view.mixer.project
        return project.bpm > 0 and bool(project.end)

    def start(self, sound=None, tempo=None, with_mix=None, on_done=None, on_failed=None):
        """Record a hum, then put it in the Synth and play it. `tempo` is one of the tempo
        choices. Answers through on_done(heard) or on_failed(message)."""
        if self.busy:
            (on_failed or self.problem.emit)("It's already listening to a hum.")
            return
        if sound is not None:
            sound_for(sound)         # refuse an unknown sound before recording
        view, project = self.view, self.view.mixer.project
        self._sound = sound or self.sound_box.currentText()
        tempo = tempo or self.tempo_box.currentText()
        with_mix = self.mix_button.isChecked() if with_mix is None else with_mix
        with_mix = with_mix and self._match_mixer()
        if tempo == AUTO:
            tempo = CLICK if self._match_mixer() else FREE
        view.stop()
        self._then, self._failed = on_done or (lambda _heard: None), on_failed or (lambda _message: None)
        self._bpm = self._first_beat = self._origin = self._counting = None
        try:
            if with_mix:
                self._follow_mix(project)
            elif tempo == CLICK:
                if self._match_mixer():
                    view.bpm_box.setValue(project.bpm)
                self._bpm = view.bpm_box.value()
                self._count_in()
            else:
                view.mixer.player.pause()
            self.microphone.start()
        except Exception as error:
            if on_failed is None:
                self.problem.emit(str(error))
            self._fail(str(error))
            return
        self.button.setText("■ Done")
        self.status.setText("Listening… hum now.")
        self._timer.start()

    def _count_in(self):
        """Four clicks, with the part itself silent. The clicks stop before the humming starts,
        so that the microphone doesn't hear them."""
        player = self.view.player
        self._own_notes, self._own_click = list(self.view.notes), player.metronome
        player.set_notes([], self.view.bars_box.value() * 4.0)
        player.metronome = True
        player.play(from_beat=-4)
        self._counting = time.perf_counter() + 4 * 60 / self._bpm

    def _end_count_in(self):
        if self._own_notes is not None:
            self.view.player.stop()
            self.view.player.metronome = self._own_click
            self.view.player.set_notes(self._own_notes, self.view.bars_box.value() * 4.0)
            self._own_notes = None

    def _follow_mix(self, project):
        player = self.view.mixer.player
        player.pause()
        self._bpm = project.bpm
        bar = 4 * 60 / project.bpm
        position = max(0.0, player.position / SAMPLE_RATE)
        if position >= project.end - bar:
            position = 0.0
        number = max(0, int((position - project.beat_offset) / bar + 1e-6))
        self._mix_bar = project.beat_offset + number * bar     # song time of the bar it starts in
        player.seek(int(max(0.0, self._mix_bar) * SAMPLE_RATE))
        player.play()

    def _tick(self):
        microphone = self.microphone
        self.meter.setValue(round(100 * microphone.level))
        if self._counting is not None:
            left = self._counting - time.perf_counter()
            if left > 0:
                self.status.setText(f"Get ready… {int(left / 60 * self._bpm) + 1}")
                if left < 0.4 * 60 / self._bpm:
                    self._silence_clicks()
                microphone.forget_sounds()
                return
            self.status.setText("Now! Hum, then go quiet to finish.")
        elif microphone.heard_something:
            self.status.setText("Got you. Go quiet, or press Done, to finish.")
        if microphone.finished:
            self.finish()

    def _silence_clicks(self):
        if self._own_notes is not None:
            self.view.player.metronome = False

    def finish(self):
        """Stop recording and work out the notes."""
        if not self.microphone.recording and not self._timer.isActive():
            return
        self._timer.stop()
        started = self.microphone.started
        audio = self.microphone.stop()
        bpm, origin = self._bpm, None
        first_beat = None
        if self._counting is not None:
            # Beat 0 comes this far into the recording. Leave out the clicks before it, but keep
            # a little in case the person came in early.
            zero = self._counting + self._output_delay() - started
            cut = max(0.0, zero - 0.12)
            audio = audio[int(cut * self.microphone.rate):]
            first_beat = lambda seconds, z=zero - cut, b=bpm: (seconds - z) * b / 60
        elif bpm is not None:        # humming along to the mix
            player = self.view.mixer.player
            now, position = time.perf_counter(), player.position / SAMPLE_RATE
            player.pause()
            zero = now - (position - self._mix_bar) + self._output_delay(player) - started
            first_beat = lambda seconds, z=zero, b=bpm: (seconds - z) * b / 60
            origin = self._mix_bar
        self._end_count_in()
        self._rest()
        self.audio, self._how = audio, (bpm, first_beat, origin)
        self._understand()

    def _output_delay(self, player=None):
        stream = getattr(player or self.view.player, "_stream", None)
        try:
            return float(stream.latency)
        except Exception:
            return 0.0

    def cancel(self):
        if self._timer.isActive():
            self._timer.stop()
            self.microphone.cancel()
            self._end_count_in()
            self._rest()
            self._fail("Stopped listening.")

    def _fail(self, message):
        """Show what went wrong in the strip, where a pop-up would only be in the way."""
        self._timer.stop()
        self.microphone.cancel()
        self._end_count_in()
        self._rest()
        failed, self._then, self._failed = self._failed, None, None
        self.status.setText(message)
        if failed is not None:
            failed(message)

    # ---- understanding it ----

    def again(self, sound=None, on_done=None, on_failed=None):
        """The last hum once more, played with another sound."""
        if self.audio is None or self.busy or self.microphone.recording:
            if on_failed is not None:
                on_failed("There is no hum to use yet." if self.audio is None else "It's still listening.")
            return
        self._sound = sound or self.sound_box.currentText()
        self._then, self._failed = on_done or (lambda _heard: None), on_failed or (lambda _message: None)
        self._understand()

    def use(self, audio, sound=None, on_done=None, on_failed=None):
        """A hum that was recorded elsewhere, such as in a spoken message."""
        if self.busy:
            (on_failed or self.problem.emit)("It's still working on another hum.")
            return
        bpm = self.view.mixer.project.bpm if self._match_mixer() else None
        self.audio, self._how = audio, (bpm, None, None)
        self.again(sound or FITS, on_done, on_failed)

    def _understand(self):
        kind, _sound, middle = sound_for(self._sound)
        bpm, first_beat, _origin = self._how
        audio, rate = self.audio, self.microphone.rate
        self.status.setText("Working out the notes…")
        self.button.setEnabled(False)
        task = Task(self, lambda: humming.listen(audio, kind, bpm, rate, middle, first_beat))
        task.succeeded.connect(self._place)
        task.failed.connect(self._not_heard)
        task.start()

    def _not_heard(self, message):
        self.button.setEnabled(True)
        self._fail(message)

    def _place(self, heard):
        view = self.view
        self.button.setEnabled(True)
        _kind, sound, _home = sound_for(self._sound)
        if sound is None:            # whatever fits
            middle = sorted(n.pitch for n in heard.notes)[len(heard.notes) // 2]
            sound = DRUMS if heard.kind == "drums" else "Fat Bass" if middle < 48 else "Electric Keys"
        view.stop()
        view.unlink()
        view.bpm_box.setValue(heard.bpm)
        if sound in PRESET_NAMES:
            view.set_instrument(SYNTH)
            view.choose_preset(sound)
        else:
            view.set_instrument(sound)
        view.set_notes(heard.notes)
        view.bars_box.setValue(humming.bars(heard.notes))
        view.origin = self._how[2]
        view.part_name = "hummed part"
        if self._sound in SHOWN:
            self.sound_box.setCurrentText(self._sound)
        view.show_notes()
        text = self._describe(heard)
        self.status.setText(text)
        then, self._then, self._failed = self._then, None, None
        if view.isVisible():
            view.click_button.setChecked(False)
            try:
                view.toggle_play()
            except Exception as error:
                self.problem.emit(f"Could not play sound: {error}")
        self.placed.emit(heard)
        then(heard)

    def _describe(self, heard):
        count = len(heard.notes)
        if heard.kind == "drums":
            counts = {}
            for note in heard.notes:
                name = transcribe.DRUM_NAMES[note.pitch].lower()
                counts[name] = counts.get(name, 0) + 1
            what = ", ".join(f"{number} {name}" for name, number in counts.items())
        else:
            what = f"{count} note{'s' if count != 1 else ''}" + (f", {heard.key}" if heard.key else "")
        return f"Heard {what}, {heard.bpm:.0f} BPM. Not right? Fix the notes below, or hum it again."

    def shutdown(self):
        self._timer.stop()
        self.microphone.cancel()
