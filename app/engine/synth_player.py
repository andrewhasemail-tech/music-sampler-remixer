"""Playing the synth live: notes from the keyboard, a part on a loop, a metronome, recording.

It has its own sound stream with low latency (WASAPI on Windows), separate from the song and
mix players, so notes sound as soon as a key is pressed.
"""

import math
import os
import threading

import numpy as np
import sounddevice as sd

from app.engine import mixer
from app.engine.io import SAMPLE_RATE
from app.engine.synth import Note, Patch, Synth, note_events

CLICK_SECONDS = 0.03


def _click(rate, frequency, level):
    t = np.arange(int(CLICK_SECONDS * rate)) / rate
    wave = level * np.sin(2 * np.pi * frequency * t) * np.exp(-t * 120)
    return np.stack([wave, wave], axis=1).astype(np.float32)


def _open_stream(callback):
    """A low-latency output stream. Returns (stream, sample rate)."""
    attempts = []
    for api in sd.query_hostapis():
        if "WASAPI" in api["name"] and api["default_output_device"] >= 0:
            attempts.append(api["default_output_device"])
    attempts.append(None)  # the system default
    error = None
    for device in attempts:
        try:
            rate = int(sd.query_devices(device, "output")["default_samplerate"])
            stream = sd.OutputStream(device=device, samplerate=rate, channels=2, dtype="float32",
                                     latency="low", callback=callback)
            stream.start()
            return stream, rate
        except Exception as problem:  # try the next way to play
            error = problem
    raise RuntimeError(f"No sound output could be opened: {error}")


class DrumSampler:
    """Plays one-shot sounds, one per note: a drum kit."""

    def __init__(self, sounds, rate):
        from math import gcd
        from scipy.signal import resample_poly
        self.sounds_at_44k = sounds
        if rate == SAMPLE_RATE:
            self.sounds = {pitch: np.asarray(s, dtype=np.float32) for pitch, s in sounds.items()}
        else:
            common = gcd(rate, SAMPLE_RATE)
            self.sounds = {pitch: resample_poly(s, rate // common, SAMPLE_RATE // common, axis=0).astype(np.float32)
                           for pitch, s in sounds.items()}
        self.hits = []          # [sound, frames played, gain]

    def note_on(self, pitch, velocity=0.8):
        sound = self.sounds.get(pitch)
        if sound is not None:
            self.hits = self.hits[-31:] + [[sound, 0, float(velocity) ** 1.5]]

    def note_off(self, pitch):
        pass  # a drum hit rings out by itself

    def all_off(self):
        self.hits = []

    def render(self, frames):
        out = np.zeros((frames, 2), dtype=np.float32)
        kept = []
        for hit in self.hits:
            sound, done, gain = hit
            piece = sound[done:done + frames]
            out[:len(piece)] += piece * gain
            hit[1] += len(piece)
            if hit[1] < len(sound):
                kept.append(hit)
        self.hits = kept
        return out


def _sampler(kit, rate):
    """Plays a drum kit ({midi note: sound}) or a guitar."""
    if isinstance(kit, dict):
        return DrumSampler(kit, rate)
    from app.engine.guitar import GuitarSampler
    return GuitarSampler(kit, rate)


class SynthPlayer:
    """The synth's live side. All public methods are safe to call from the window."""

    def __init__(self, patch=None, device=None):
        """With `device` False nothing is played: tests call `_render` themselves. By default it
        plays, unless REMIXER_SILENT is set."""
        self._device = device if device is not None else not os.environ.get("REMIXER_SILENT")
        self._lock = threading.RLock()
        self._stream = None
        self.rate = 48000
        self.synth = Synth(patch or Patch(), rate=self.rate)
        self.bpm = 120.0
        self.beats = 16.0                # the part's length: it loops
        self.notes = []                  # the part
        self.metronome = True
        self.playing = False
        self.recording = False
        self.position = 0                # frames from the part's start; negative while counting in
        self._events = []
        self._next_event = 0
        self._held = {}                  # pitch -> (start beat, velocity) while recording
        self.recorded = []               # notes recorded in this take
        self._clicks = (_click(self.rate, 1600, 0.35), _click(self.rate, 1000, 0.25))
        self._click = None               # (buffer, how far it has played)
        self.kit = None                  # a DrumSampler plays the notes instead of the synth
        mixer.Output.restarting.append(self._restart)

    # ---- the stream ----

    def open(self):
        """Start the sound stream, if it isn't running."""
        with self._lock:
            if self._stream is not None or not self._device:
                return
            stream, rate = _open_stream(self._callback)
            if rate != self.rate:
                self.rate = rate
                self.synth = Synth(self.synth.patch, self.bpm, rate=rate)
                if self.kit is not None:
                    self.kit = _sampler(self.kit.sounds_at_44k, rate)
                self._clicks = (_click(rate, 1600, 0.35), _click(rate, 1000, 0.25))
                self._schedule()
            self._stream = stream

    def close(self):
        with self._lock:
            self.stop()
            if self._stream is not None:
                self._stream.close()
                self._stream = None

    def _restart(self, closing):
        """The other players restart the sound system: let go of the stream, then reopen it."""
        if closing:
            with self._lock:
                had = self._stream is not None
                if had:
                    self._stream.close()
                    self._stream = None
                self._reopen = had
        elif getattr(self, "_reopen", False):
            self._reopen = False
            self.open()

    # ---- sound settings ----

    def set_patch(self, patch):
        self.synth.set_patch(patch, self.bpm)

    def set_kit(self, kit):
        """Play the notes with drum sounds ({midi note: stereo audio at 44.1 kHz}), or with
        the synth again when `kit` is None. A Guitar can take the place of the drum sounds."""
        with self._lock:
            self._source.all_off()
            self.kit = _sampler(kit, self.rate) if kit else None

    @property
    def _source(self):
        return self.kit if self.kit is not None else self.synth

    @property
    def patch(self):
        return self.synth.patch

    def set_bpm(self, bpm):
        with self._lock:
            beat = self.beat
            self.bpm = float(bpm)
            self.synth.set_patch(self.synth.patch, self.bpm)
            self.position = round(beat * self.frames_per_beat)
            self._schedule()

    @property
    def frames_per_beat(self):
        return self.rate * 60 / self.bpm

    @property
    def beat(self):
        return self.position / self.frames_per_beat

    # ---- notes from the keyboard ----

    def note_on(self, pitch, velocity=0.8):
        self.open()
        with self._lock:
            self._source.note_on(pitch, velocity)
            if self.recording and self.position >= 0:
                self._held[pitch] = (self.beat % self.beats, velocity)

    def note_off(self, pitch):
        with self._lock:
            self._source.note_off(pitch)
            if pitch in self._held:
                self._finish(pitch, self.beat % self.beats)

    def _finish(self, pitch, end):
        start, velocity = self._held.pop(pitch)
        if end < start:  # the part looped while the key was held
            end += self.beats
        self.recorded.append(Note(round(start, 4), round(max(0.05, end - start), 4), pitch, velocity))

    # ---- the part ----

    def set_notes(self, notes, beats=None):
        with self._lock:
            self.notes = list(notes)
            if beats:
                self.beats = float(beats)
            self._schedule()

    def _schedule(self):
        self._events = note_events([n for n in self.notes if n.start < self.beats], self.bpm, self.rate)
        position = max(0, self.position)
        self._next_event = next((i for i, e in enumerate(self._events) if e[0] >= position),
                                len(self._events))

    def play(self, from_beat=0.0):
        self.open()
        with self._lock:
            self._source.all_off()
            self.position = round(from_beat * self.frames_per_beat)
            self._schedule()
            self.playing = True

    def record(self, count_in_beats=4):
        """Count in, then play the part and add what is played to it, round and round."""
        self.open()
        with self._lock:
            self.play()
            self.position = -round(count_in_beats * self.frames_per_beat)
            self._held, self.recorded = {}, []
            self.recording = True

    def stop(self):
        """Stop playing. Returns the notes recorded in this take (not yet in the part)."""
        with self._lock:
            if self.recording:
                for pitch in list(self._held):
                    self._finish(pitch, self.beat % self.beats)
            taken, self.recorded = self.recorded, []
            self.playing = self.recording = False
            self.position = 0
            self._source.all_off()
            self._click = None
            return taken

    # ---- the sound device asks for more ----

    def _callback(self, out, frames, _time, _status):
        try:
            with self._lock:
                out[:] = self._render(frames)
        except Exception:
            out.fill(0)

    def _render(self, frames):
        if not self.playing:
            return self._source.render(frames)
        sound = np.zeros((frames, 2), dtype=np.float32)
        done = 0
        per_beat = self.frames_per_beat
        loop = round(self.beats * per_beat)
        while done < frames:
            self._happen(loop)
            # Render up to the next thing that happens: a note, a beat or the end of the loop.
            step = frames - done
            if self.position >= 0:
                if self._next_event < len(self._events):
                    step = min(step, self._events[self._next_event][0] - self.position)
                step = min(step, loop - self.position)
            else:
                step = min(step, -self.position)
            next_beat = round((math.floor(self.position / per_beat + 1e-9) + 1) * per_beat)
            step = max(1, min(step, next_beat - self.position))
            part = self._source.render(step)
            self._add_click(part)
            sound[done:done + step] = part
            done += step
            self.position += step
        if self.position >= loop:
            self._happen(loop)  # wrap now, so a key pressed before the next block lands at the start
        return sound

    def _happen(self, loop):
        """Start whatever happens at the current position."""
        if self.position >= loop:
            if self.recording:  # a key held over the end carries on from the start
                for pitch, (_start, velocity) in list(self._held.items()):
                    self._finish(pitch, self.beats)
                    self._held[pitch] = (0.0, velocity)
            for _frame, is_on, pitch, _velocity in self._events:
                if is_on and not (self.recording and pitch in self._held):
                    self._source.note_off(pitch)
            self.position, self._next_event = 0, 0
        per_beat = self.frames_per_beat
        beat = round(self.position / per_beat)
        if self.metronome and round(beat * per_beat) == self.position:
            self._click = (self._clicks[0 if beat % 4 == 0 else 1], 0)
        if self.position >= 0:
            while (self._next_event < len(self._events)
                   and self._events[self._next_event][0] <= self.position):
                _frame, is_on, pitch, velocity = self._events[self._next_event]
                if is_on:
                    self._source.note_on(pitch, velocity)
                else:
                    self._source.note_off(pitch)
                self._next_event += 1

    def _add_click(self, part):
        if self._click is None:
            return
        buffer, at = self._click
        size = min(len(part), len(buffer) - at)
        part[:size] += buffer[at:at + size]
        self._click = None if at + size >= len(buffer) else (buffer, at + size)
