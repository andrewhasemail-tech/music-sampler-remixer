"""Real instruments, played from short recordings: piano, brass, saxophones, woodwinds, strings.

The recordings are in the sound bank that comes with the pretty-midi package (TimGM6mb.sf2, by
Tim Brechbill, GPL-2). They are short, so the held part of each is looped. What a player adds is
made here: a tone that opens up as the note starts, gets brighter when played harder, and
wavers a little while it is held. Struck and plucked instruments die away instead.
"""

import importlib.util
import math
import struct
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pedalboard
from scipy import signal

from app.engine.io import SAMPLE_RATE
from app.engine.synth import note_events



class Recipe(NamedTuple):
    parts: tuple            # (program in the sound bank, which of its layers, semitones up, level)
    vibrato: float          # cents
    attack: float           # seconds the note takes to speak: longer for bigger instruments
    home: int               # the middle of its range, where a hum is moved to
    ring: float = 0         # seconds middle C takes to die away; 0 for one that holds its notes
    release: float = 0.09   # seconds it takes to stop


# A few borrow from a neighbour, because their own recordings are too short to sound alive.
RECIPES = {
    "Piano: Clean": Recipe(((0, 0, 0, 1.0),), 0, 0.001, 62, 7, 0.25),
    "Piano: Honky-tonk": Recipe(((3, 0, -0.07, 1.0), (3, 1, 0.07, 0.9)), 0, 0.001, 62, 6, 0.25),
    "Electric piano: Clean": Recipe(((4, 0, 0, 1.0), (4, 1, 0, 0.5)), 0, 0.002, 62, 7, 0.2),
    "Trumpet: Clean": Recipe(((56, 0, 0, 1.0),), 9, 0.012, 69),
    "Trumpet: Muted": Recipe(((59, 0, 0, 1.0),), 9, 0.012, 69),
    "Trombone: Clean": Recipe(((57, 0, 0, 1.0), (60, 1, 0, 0.5)), 7, 0.025, 55),
    "French horn: Clean": Recipe(((60, 1, 0, 1.0),), 4, 0.03, 58),
    "Tuba: Clean": Recipe(((58, 0, 0, 1.0), (60, 1, 0, 0.6)), 3, 0.045, 40),
    "Brass section: Clean": Recipe(((56, 0, 0, 0.8), (57, 0, 0, 0.7), (60, 1, 0, 0.5), (57, 0, -12, 0.6)), 5, 0.015, 64),
    "Alto sax: Clean": Recipe(((65, 0, 0, 1.0),), 9, 0.012, 64),
    "Tenor sax: Clean": Recipe(((67, 0, 0, 1.0), (66, 0, 0, 0.4)), 9, 0.015, 57),
    "Baritone sax: Clean": Recipe(((67, 0, 0, 1.0),), 6, 0.015, 47),
    "Flute: Clean": Recipe(((73, 0, 0, 1.0),), 10, 0.03, 74),
    "Clarinet: Clean": Recipe(((71, 0, 0, 1.0),), 3, 0.025, 65),
    "Oboe: Clean": Recipe(((68, 0, 0, 1.0),), 8, 0.02, 72),
    "Violin: Clean": Recipe(((40, 0, 0, 1.0),), 14, 0.05, 72, 0, 0.13),
    "Cello: Clean": Recipe(((42, 0, 0, 0.7), (41, 0, 0, 0.8)), 16, 0.06, 50, 0, 0.15),
    "String section: Clean": Recipe(((48, 5, 0, 1.0),), 5, 0.09, 62, 0, 0.3),
    "Double bass: Clean": Recipe(((32, 0, 0, 1.0),), 0, 0.002, 38, 3, 0.09),
}
RECORDED = tuple(RECIPES)
LOWEST, HIGHEST = 24, 96
STEADY, HELD = 1.0, 2.2      # seconds: where the held part starts, and about how long it is
LOUDNESS = 0.13


def home(name):
    """The middle of an instrument's range, as a MIDI note."""
    return RECIPES[name].home


# ---- the recordings ----

def _bank_path():
    package = importlib.util.find_spec("pretty_midi")
    path = Path(package.origin).parent / "TimGM6mb.sf2" if package else None
    if path is None or not path.exists():
        raise RuntimeError("The instrument recordings are missing. Run setup again to install pretty-midi.")
    return path


@lru_cache(maxsize=1)
def _bank():
    """The parts of the SoundFont file, by name."""
    data = _bank_path().read_bytes()
    chunks = {}

    def walk(at, end):
        while at + 8 <= end:
            name, size = data[at:at + 4], struct.unpack_from("<I", data, at + 4)[0]
            if name in (b"RIFF", b"LIST"):
                walk(at + 12, at + 8 + size)
            else:
                chunks[name.decode("latin-1")] = data[at + 8:at + 8 + size]
            at += 8 + size + (size & 1)

    walk(0, len(data))
    layouts = {"phdr": "<20sHHHIII", "pbag": "<HH", "pgen": "<HH", "inst": "<20sH", "ibag": "<HH",
               "igen": "<HH", "shdr": "<20sIIIIIBbHH"}
    bank = {name: list(struct.iter_unpack(layout, chunks[name])) for name, layout in layouts.items()}
    bank["smpl"] = np.frombuffer(chunks["smpl"], dtype="<i2")
    return bank


KEYS, SAMPLE, INSTRUMENT, ROOT = 43, 53, 41, 58     # setting numbers in a SoundFont


def _zones(bags, settings, first, last):
    return [dict(settings[bags[i][0]:bags[i + 1][0]]) for i in range(first, last)]


@lru_cache(maxsize=None)
def _recordings(program, layer):
    """[(lowest key, highest key, audio, loop start, loop end, rate, its pitch in Hz)]"""
    bank = _bank()
    presets = bank["phdr"]
    number = next(i for i, p in enumerate(presets) if p[1] == program and p[2] == 0)
    layers = [z for z in _zones(bank["pbag"], bank["pgen"], presets[number][3], presets[number + 1][3])
              if INSTRUMENT in z]
    which = layers[layer][INSTRUMENT]
    found = []
    for zone in _zones(bank["ibag"], bank["igen"], bank["inst"][which][1], bank["inst"][which + 1][1]):
        if SAMPLE not in zone:
            continue
        _name, start, end, loop, loop_end, rate, root, cents, _link, _kind = bank["shdr"][zone[SAMPLE]]
        keys = zone.get(KEYS, 127 << 8)
        audio = bank["smpl"][start:end].astype(np.float32) / 32768
        near = 440 * 2 ** ((zone.get(ROOT, root) - 69 - cents / 100) / 12)
        found.append((keys & 255, keys >> 8, audio, loop - start, loop_end - start, rate,
                      _measure(audio[loop - start:loop_end - start], rate, near)))
    return found


def _measure(loop, rate, near):
    """The pitch the loop really plays at, close to the one the sound bank says."""
    held = np.tile(loop, math.ceil(2 * rate / len(loop)))[:2 * rate]
    size = 1 << 19
    spectrum = np.abs(np.fft.rfft(held * np.hanning(len(held)), size))
    # A player's own waver spreads each harmonic out, so take the middle of it, not the top.
    hz = near
    for reach in (80, 50, 50):                          # cents
        found, weight = 0, 0
        for h in range(1, 6):
            low, high = (int(hz * h * 2 ** (c / 1200) * size / rate) for c in (-reach, reach))
            power = spectrum[low:high] ** 2
            if len(power):
                found += np.sum(power * np.arange(low, low + len(power))) * rate / size / h
                weight += power.sum()
        hz = found / weight
    return hz


# ---- one note ----

def _wander(rng, length):
    """A slow, smooth random movement between about -1 and 1 that ends where it began."""
    turns = np.arange(1, 5)
    t = np.linspace(0, 1, 400)
    slow = sum(rng.normal(0, 0.5 / n) * np.sin(2 * np.pi * (n * 2 * t + rng.random())) for n in turns)
    return np.interp(np.arange(length) / length, t, slow)


def _tone(program, layer, pitch, rate, vibrato, rng, frames=None):
    """(sound, where its held part starts): the held part can go round and round. With `frames`,
    a struck or plucked note of that length, without a player's wavering."""
    keys = _recordings(program, layer)
    _low, _high, audio, loop, loop_end, own_rate, own_hz = next(
        (r for r in keys if r[0] <= round(pitch) <= r[1]), min(keys, key=lambda r: abs(r[0] - pitch)))
    hz = 440 * 2 ** ((pitch - 69) / 12)
    steady = int(STEADY * rate)
    held = round(round(HELD * hz) / hz * rate)          # a whole number of waves
    blend = int(0.15 * rate)
    struck, frames = frames is not None, frames or steady + held
    t = np.arange(frames) / rate
    # The waver starts after a moment, and fits the held part a whole number of times.
    speed = round(5.2 * held / rate) / (held / rate)
    amount = np.clip((t - 0.3) / 0.6, 0, 1)
    drift = np.resize(np.roll(_wander(rng, held), steady % held), frames)
    cents = amount * vibrato * np.sin(2 * np.pi * speed * (t - STEADY)) + 2.5 * drift
    cents -= 22 * np.exp(-t / 0.02)                     # lips slide up into the note
    if struck:
        cents = np.zeros(frames)
    where = np.concatenate([[0], np.cumsum(2 ** (cents / 1200))[:-1]]) * (hz / own_hz * own_rate / rate)
    # Repeat the recording's own loop for long enough, then read it at those places.
    times = max(0, math.ceil((where[-1] + 8 - loop) / (loop_end - loop)))
    source = np.concatenate([audio[:loop], np.tile(audio[loop:loop_end], times)])
    fine = signal.resample_poly(source, 4, 1)
    sound = np.interp(where * 4, np.arange(len(fine)), fine)
    if struck:
        return sound, 0
    sound *= 1 + 0.05 * np.resize(np.roll(_wander(rng, held), steady % held), frames)
    # Join the end of the held part to its start.
    fade = np.linspace(0, 1, blend)
    sound[-blend:] = sound[-blend:] * (1 - fade) + sound[steady - blend:steady] * fade
    return sound, steady


def blow(name, pitch, rate=SAMPLE_RATE):
    """One note: (played softly, played hard, where the held part starts), mono."""
    parts, vibrato, attack, _home, ring, _release = RECIPES[name]
    if ring:
        return _strike(parts, attack, ring, pitch, rate)
    hz = 440 * 2 ** ((pitch - 69) / 12)
    total = 0
    for number, (program, layer, up, level) in enumerate(parts):
        rng = np.random.default_rng([pitch, number])
        sound, steady = _tone(program, layer, pitch + up, rate, vibrato, rng)
        held = sound[steady:]
        sound = sound / (np.sqrt(np.mean(held ** 2)) + 1e-9) * level
        total = total + sound if number == 0 else _add(total, sound, steady)
    length = len(total)
    sound = np.concatenate([total, total[steady:steady + rate // 4]])   # so the filters see it go round
    rumble = signal.butter(2, max(20, hz * 0.4), "highpass", fs=rate, output="sos")
    sound = signal.sosfiltfilt(rumble, sound)
    mellow = signal.butter(1, min(0.4 * rate, max(500, hz * 2.5)), "lowpass", fs=rate, output="sos")
    soft = signal.sosfiltfilt(mellow, sound)[:length]
    sound = sound[:length]
    t = np.arange(len(sound)) / rate
    opening = 1 - 0.8 * np.exp(-t / (3 * attack))            # the tone opens as the note starts
    hard = soft + (sound - soft) * opening
    start = np.minimum(1, t / attack)
    swell = 1 + 0.25 * np.exp(-((t - 0.07) / 0.06) ** 2)
    result = []
    for wave in (soft, hard):
        wave = wave * start * swell
        level = np.sqrt(np.mean(wave[steady:] ** 2)) + 1e-9
        peak = np.abs(wave).max() + 1e-9
        result.append((wave * min(LOUDNESS / level, 0.8 / peak)).astype(np.float32))
    return result[0], result[1], steady


def _strike(parts, attack, ring, pitch, rate):
    """A piano or a plucked string: bright at first, then duller as it dies away."""
    hz = 440 * 2 ** ((pitch - 69) / 12)
    seconds = min(12.0, max(0.6, ring * 2 ** ((60 - pitch) / 18)))       # low notes ring longer
    frames = int(min(6.0, seconds) * rate)
    sound = 0
    for number, (program, layer, up, level) in enumerate(parts):
        one, _held = _tone(program, layer, pitch + up, rate, 0, np.random.default_rng([pitch, number]), frames)
        sound = sound + one / (np.sqrt(np.mean(one[:rate // 2] ** 2)) + 1e-9) * level
    t = np.arange(frames) / rate
    mellow = signal.butter(1, min(0.4 * rate, max(700, hz * 3)), "lowpass", fs=rate, output="sos")
    soft = signal.sosfiltfilt(mellow, sound)
    hard = soft + (sound - soft) * np.exp(-3 * t / seconds)
    shape = np.minimum(1, t / attack) * 10 ** (-3 * t / seconds)
    ending = int(0.3 * rate)
    shape[-ending:] *= np.linspace(1, 0, ending)
    result = []
    for wave in (soft, hard):
        wave = wave * shape
        level, peak = np.sqrt(np.mean(wave[:rate // 2] ** 2)) + 1e-9, np.abs(wave).max() + 1e-9
        wave = wave * min(LOUDNESS / level, 0.8 / peak)
        result.append(np.concatenate([wave, np.zeros(rate // 50)]).astype(np.float32))
    return result[0], result[1], frames              # what goes round is silence


def _add(total, sound, steady):
    """Add another player. Their held parts can differ in length by less than one wave."""
    if len(sound) < len(total):
        sound = np.concatenate([sound, sound[steady:steady + len(total) - len(sound)]])
    return total + sound[:len(total)]


class Recorded:
    """Every note of one instrument, each made the first time it is needed."""

    def __init__(self, name):
        if name not in RECIPES:
            raise ValueError(f"No instrument called {name}.")
        self.name = name
        self._made = {}

    def sound(self, pitch, rate=SAMPLE_RATE):
        if not LOWEST <= pitch <= HIGHEST:
            return None
        if (pitch, rate) not in self._made:
            self._made[pitch, rate] = blow(self.name, pitch, rate)
        return self._made[pitch, rate]

    def prepare(self, notes, rate=SAMPLE_RATE):
        for pitch in {n.pitch for n in notes}:
            self.sound(pitch, rate)

    def sampler(self, rate):
        return RecordedSampler(self, rate)

    def render(self, notes, bpm, beats=None, tail=1.5):
        """Play notes, as stereo audio from beat 0."""
        end = max([n.start + n.length for n in notes] + [beats or 0]) * 60 / bpm + tail
        total = int(end * SAMPLE_RATE) + 1
        player, out, at = self.sampler(SAMPLE_RATE), np.zeros((total, 2), dtype=np.float32), 0
        for frame, is_on, pitch, velocity in note_events(notes, bpm) + [(total, 0, -1, 0)]:
            frame = min(frame, total)
            if frame > at:
                out[at:frame] = player.render(frame - at)
                at = frame
            if is_on:
                player.note_on(pitch, velocity)
            else:
                player.note_off(pitch)
        peak = float(np.abs(out).max())
        return out / peak * 0.95 if peak > 0.95 else out


class RecordedSampler:
    """Plays a Recorded instrument live, for as long as each note is held, in a small room."""

    def __init__(self, instrument, rate):
        self.sounds_at_44k = instrument  # what SynthPlayer hands back when the sound rate changes
        self.instrument, self.rate = instrument, rate
        self.fade = int(RECIPES[instrument.name].release * rate)
        self.breaths = []                # [soft, hard, held from, frames played, gain, hardness, pitch, fading]
        self._room = pedalboard.Reverb(room_size=0.35, damping=0.6, wet_level=0.1, dry_level=0.9, width=1.0)

    def note_on(self, pitch, velocity=0.8):
        self.note_off(pitch)
        made = self.instrument.sound(pitch, self.rate)
        if made is not None:
            velocity = min(1.0, max(0.0, float(velocity)))
            self.breaths = self.breaths[-15:] + [[*made, 0, velocity ** 1.3, velocity, pitch, None]]

    def note_off(self, pitch):
        for breath in self.breaths:
            if breath[6] == pitch and breath[7] is None:
                breath[7] = 0                            # frames of the fade played

    def all_off(self):
        for breath in self.breaths:
            if breath[7] is None:
                breath[7] = 0

    def render(self, frames):
        out = np.zeros(frames, dtype=np.float32)
        kept = []
        for breath in self.breaths:
            soft, hard, steady, done, gain, hardness, _pitch, fading = breath
            where = done + np.arange(frames)
            over = where >= len(hard)
            where[over] = steady + (where[over] - steady) % (len(hard) - steady)
            piece = (soft[where] * (1 - hardness) + hard[where] * hardness) * gain
            if fading is not None:
                level = 1 - (fading + np.arange(frames, dtype=np.float32)) / self.fade
                piece = piece * np.maximum(level, 0) ** 2
                breath[7] = fading + frames
            out += piece
            breath[3] = done + frames
            if breath[7] is None or breath[7] < self.fade:
                kept.append(breath)
        self.breaths = kept
        return np.ascontiguousarray(self._room(np.stack([out, out]), self.rate, reset=False).T)
