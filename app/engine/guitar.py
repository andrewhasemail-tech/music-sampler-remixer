"""Guitar sounds made from scratch: a plucked string (Karplus-Strong), through a small amp.

The synth's oscillators can't make a string that is plucked and then dies away brighter to
duller, which is what makes a guitar sound like one.
"""

import math

import numba
import numpy as np
from scipy import signal

from app.engine.io import SAMPLE_RATE
from app.engine.synth_player import DrumSampler

GUITARS = ("Guitar: Clean", "Guitar: Distorted", "Guitar: Power chords", "Guitar: Plucked bass")
LOWEST, HIGHEST = 24, 96
RELEASE = 0.06       # seconds a string takes to stop when the note ends


@numba.njit(cache=True)
def _string(pluck, period, frames, keep, dull):
    """A burst of noise going round a string of `period` samples, losing brightness each time."""
    size = int(period)
    fraction = period - size
    line = np.zeros(size + 2)
    line[:len(pluck)] = pluck
    out = np.empty(frames)
    count = size + 2
    at, last = 0, 0.0
    for i in range(frames):
        new = line[at]                                   # the oldest, `count` samples ago
        a = line[(at + 1) % count] * fraction + line[(at + 2) % count] * (1 - fraction)
        out[i] = new
        last = (1 - dull) * a + dull * last
        line[at] = last * keep
        at = (at + 1) % count
    return out


def _pluck(pitch, seconds, rate, dull, ring, seed, position=0.18):
    hz = 440 * 2 ** ((pitch - 69) / 12)
    # The averaging filter delays the wave a little too, which would make the string flat.
    omega = 2 * math.pi * hz / rate
    late = math.atan2(dull * math.sin(omega), 1 - dull * math.cos(omega)) / omega
    period = rate / hz - late
    rng = np.random.default_rng(seed)
    size = int(period)
    noise = rng.uniform(-1, 1, size)
    noise = signal.lfilter([0.5, 0.5], [1], noise)
    where = max(1, int(size * position))
    noise = noise - np.roll(noise, where)                # plucked near the bridge, not the middle
    noise -= noise.mean()
    keep = 10 ** (-3 / (ring * hz))                      # quiet (-60 dB) after `ring` seconds
    return _string(noise / (np.abs(noise).max() + 1e-9), period, int(seconds * rate), keep, dull)


def _amp(sound, rate, drive, low, high):
    if drive:
        sound = np.tanh(sound * drive) + 0.15 * np.tanh(sound * drive * 2) ** 2
    speaker = signal.butter(2, [low, high], "bandpass", fs=rate, output="sos")
    return signal.sosfilt(speaker, sound)


def pluck(name, pitch, rate=SAMPLE_RATE):
    """One note of a guitar, as mono audio."""
    if name == "Guitar: Clean":
        sound = _amp(_pluck(pitch, 3.0, rate, 0.25, 3.5, pitch), rate, 0, 70, 6500)
    elif name == "Guitar: Distorted":
        sound = _amp(_pluck(pitch, 3.0, rate, 0.2, 6, pitch), rate, 14, 90, 4500)
    elif name == "Guitar: Power chords":
        strings = sum(_pluck(pitch + up, 3.0, rate, 0.2, 6, pitch + up) for up in (0, 7, 12))
        sound = _amp(strings / 2, rate, 12, 80, 4200)
    else:
        sound = _amp(_pluck(pitch, 3.0, rate, 0.55, 5, pitch, 0.25), rate, 1.5, 35, 2500)
    ending = min(len(sound), int(0.3 * rate))
    sound[-ending:] *= np.linspace(1, 0, ending)
    # Even loudness from string to string, without letting the pluck itself get too loud.
    loud, peak = np.sqrt((sound[:rate // 2] ** 2).mean()), np.abs(sound).max()
    return (sound * min(0.15 / (loud + 1e-9), 0.7 / (peak + 1e-9))).astype(np.float32)


class Guitar:
    """Every note of one guitar, each made the first time it is needed."""

    def __init__(self, name):
        if name not in GUITARS:
            raise ValueError(f"No guitar called {name}.")
        self.name = name
        self._made = {}

    def sound(self, pitch, rate=SAMPLE_RATE):
        if not LOWEST <= pitch <= HIGHEST:
            return None
        if (pitch, rate) not in self._made:
            mono = pluck(self.name, pitch, rate)
            self._made[pitch, rate] = np.repeat(mono[:, None], 2, axis=1)
        return self._made[pitch, rate]

    def prepare(self, notes, rate=SAMPLE_RATE):
        for pitch in {n.pitch for n in notes}:
            self.sound(pitch, rate)

    def sampler(self, rate):
        return GuitarSampler(self, rate)

    def render(self, notes, bpm, beats=None, tail=1.0):
        """Play notes, as stereo audio from beat 0."""
        beat = 60 / bpm
        end = max([n.start + n.length for n in notes] + [beats or 0]) * beat + tail
        out = np.zeros((int(end * SAMPLE_RATE) + 1, 2), dtype=np.float32)
        fade = int(RELEASE * SAMPLE_RATE)
        for note in notes:
            sound = self.sound(note.pitch)
            if sound is None:
                continue
            start, held = round(note.start * beat * SAMPLE_RATE), round(note.length * beat * SAMPLE_RATE)
            piece = sound[:min(held + fade, len(out) - start)].copy()
            if len(piece) > held:
                piece[held:] *= np.linspace(1, 0, fade, dtype=np.float32)[:len(piece) - held, None]
            out[start:start + len(piece)] += piece * note.velocity ** 1.3
        peak = float(np.abs(out).max())
        return out / peak * 0.95 if peak > 0.95 else out


class GuitarSampler(DrumSampler):
    """Plays a Guitar live. Unlike a drum, a string stops when its key is let go."""

    def __init__(self, guitar, rate):
        super().__init__({}, rate)
        self.sounds_at_44k = guitar      # what SynthPlayer hands back when the sound rate changes
        self.guitar, self.rate = guitar, rate
        self.fade = int(RELEASE * rate)

    def note_on(self, pitch, velocity=0.8):
        self.note_off(pitch)
        sound = self.guitar.sound(pitch, self.rate)
        if sound is not None:
            self.hits = self.hits[-15:] + [[sound, 0, float(velocity) ** 1.3, pitch, None]]

    def note_off(self, pitch):
        for hit in self.hits:
            if hit[3] == pitch and hit[4] is None:
                hit[4] = 0                                # frames of the fade played

    def render(self, frames):
        out = np.zeros((frames, 2), dtype=np.float32)
        kept = []
        for hit in self.hits:
            sound, done, gain, _pitch, fading = hit
            piece = sound[done:done + frames] * gain
            if fading is not None:
                level = 1 - (fading + np.arange(len(piece), dtype=np.float32)) / self.fade
                piece = piece * np.maximum(level, 0)[:, None]
                hit[4] = fading + frames
            out[:len(piece)] += piece
            hit[1] += frames
            if hit[1] < len(sound) and (hit[4] is None or hit[4] < self.fade):
                kept.append(hit)
        self.hits = kept
        return out
