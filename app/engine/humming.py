"""Turning a hum, a sung riff or a beatboxed rhythm into notes.

People don't hum like instruments: they slide into notes, wobble, go flat over time and have
no click to follow. So this doesn't reuse the song transcriber. It
- follows the pitch, and lets a note wobble without breaking it into several notes,
- works out how far off concert pitch the person is (and how far they drift) and which key fits,
- works out the tempo and the rhythm together, letting the tempo breathe a little,
- for beatboxing, hears each hit as a kick, snare or hi-hat by where its energy is.
"""

import math
from dataclasses import dataclass, field

import numpy as np
from scipy import signal

from app.engine import analysis, synth
from app.engine.io import SAMPLE_RATE, AudioError
from app.engine.synth import Note

RATE = 11025                    # enough for a voice, and quick
HOP = 128
STEP = HOP / RATE               # about 12 ms
LOWEST, HIGHEST = 60.0, 1100.0  # Hz
UNIT = 0.25                     # rhythms are written in sixteenth notes
KICK, SNARE, HAT = 36, 38, 42
SHORTEST = 0.09                 # seconds: anything shorter is a slide or a click

# The middle of the range each kind of instrument plays in: the hum moves there by octaves.
HOMES = {"bass": 38, "guitar": 55, "lead": 67, "keys": 62}


@dataclass
class Heard:
    """What was hummed."""
    kind: str                            # "melody" or "drums"
    notes: list = field(default_factory=list)
    bpm: float = 120.0
    start: float = 0.0                   # seconds into the recording of beat 0
    key: str = None                      # such as "A minor", for a melody with enough notes
    off_pitch: int = 0                   # how far from concert pitch it was sung, in cents


class NothingHeard(AudioError):
    pass


def mono(audio):
    audio = np.asarray(audio, dtype=np.float32)
    return audio.mean(axis=1) if audio.ndim > 1 else audio


# ---- pitch ----

def _loudness(data, frames):
    import librosa
    rms = librosa.feature.rms(y=data, frame_length=512, hop_length=HOP)[0]
    rms = np.pad(rms, (0, max(0, frames - len(rms))))[:frames]
    return 20 * np.log10(rms + 1e-7)


def follow_pitch(audio, rate=SAMPLE_RATE):
    """(pitch in semitones or nan, loudness in dB) every STEP seconds."""
    import librosa
    data = librosa.resample(mono(audio), orig_sr=rate, target_sr=RATE, res_type="soxr_hq")
    high_pass = signal.butter(2, 55, "highpass", fs=RATE, output="sos")
    data = signal.sosfiltfilt(high_pass, data).astype(np.float32)      # rumble and mic handling
    hz, voiced, _ = librosa.pyin(data, fmin=LOWEST, fmax=HIGHEST, sr=RATE, hop_length=HOP,
                                 frame_length=1024, resolution=0.2, max_transition_rate=60)
    loud = _loudness(data, len(hz))
    pitch = np.where(voiced & np.isfinite(hz), 69 + 12 * np.log2(np.nan_to_num(hz, nan=440.0) / 440), np.nan)
    pitch[loud < max(_floor(loud), loud.max() - 38)] = np.nan
    return pitch, loud


def _floor(loud):
    """Loudness below which it's the room, not the person."""
    return min(np.percentile(loud, 10) + 8, loud.max() - 15)


def _steady_path(pitch):
    """The most likely note (or -1 for none) at each moment, where changing notes costs
    something, so wobbling and sliding don't."""
    heard = pitch[np.isfinite(pitch)]
    low, high = int(np.floor(heard.min())) - 1, int(np.ceil(heard.max())) + 1
    states = np.arange(low, high + 1)
    count = len(states) + 1                       # the last state is silence
    off = np.abs(pitch[:, None] - states[None, :])
    cost = np.minimum(off ** 2 / 0.3, 5.0)
    cost = np.where(np.isfinite(pitch)[:, None], cost, 1.0)
    quiet = np.where(np.isfinite(pitch), 2.5, 0.0)
    cost = np.hstack([cost, quiet[:, None]])
    change = np.full(count, 6.0)
    change[-1] = 3.0
    total, back = cost[0].copy(), np.zeros((len(pitch), count), dtype=np.int32)
    for i in range(1, len(pitch)):
        best = int(np.argmin(total))
        jump = total[best] + change
        stay = total <= jump
        back[i] = np.where(stay, np.arange(count), best)
        total = np.where(stay, total, jump) + cost[i]
    path = np.empty(len(pitch), dtype=int)
    path[-1] = int(np.argmin(total))
    for i in range(len(pitch) - 1, 0, -1):
        path[i - 1] = back[i][path[i]]
    return np.where(path == count - 1, -1, path + low)


def _dips(loud, first, last, depth=4.5):
    """Where the same note is sung again: the loudness dips and comes back ("da da da")."""
    span = int(0.18 / STEP)
    smooth = signal.medfilt(loud, 3)
    found = []
    for i in range(first + 5, last - 5):
        near = smooth[max(first, i - 4):min(last, i + 5)]
        if smooth[i] > near.min():
            continue
        before = smooth[max(first, i - span):i].max()
        after = smooth[i + 1:min(last, i + span)].max()
        if min(before, after) - smooth[i] >= depth and (not found or (i - found[-1]) * STEP >= SHORTEST):
            found.append(i)
    return found


def find_notes(pitch, loud):
    """[[first frame, last frame, sung pitch (not rounded), loudness in dB]]"""
    if np.isfinite(pitch).sum() < 6:
        return []
    path = _steady_path(pitch)
    edges = np.flatnonzero(np.diff(path)) + 1
    pieces = [(int(a), int(b)) for a, b in zip(np.r_[0, edges], np.r_[edges, len(path)]) if path[a] >= 0]
    # A short piece leading straight into (or trailing off) a longer note is a slide: join it.
    joined = []
    for a, b in pieces:
        joined.append([a, b, a, b])              # whole stretch, and the steady part of it
    i = 0
    while i < len(joined):
        a, b, _sa, _sb = joined[i]
        if (b - a) * STEP < SHORTEST:
            after = joined[i + 1] if i + 1 < len(joined) and joined[i + 1][0] - b <= 2 else None
            before = joined[i - 1] if i and a - joined[i - 1][1] <= 2 else None
            if after is not None:
                after[0] = a
            elif before is not None:
                before[1] = b
            del joined[i]
        else:
            i += 1
    notes = []
    for a, b, sa, sb in joined:
        cuts = [a, *_dips(loud, a, b), b]
        for start, end in zip(cuts[:-1], cuts[1:]):
            first, last = max(start, sa), min(end, sb)
            inside = pitch[first:last]
            inside = inside[np.isfinite(inside)]
            if (end - start) * STEP < SHORTEST * 0.8 or len(inside) < 3:
                continue
            trim = len(inside) // 5              # leave out the slide in and the fall at the end
            notes.append([start, end, float(np.median(inside[trim:len(inside) - trim or None])),
                          float(loud[start:end].max())])
    # Joining can leave two notes of the same pitch with no gap or dip between them: one note.
    result = []
    for note in notes:
        last = result[-1] if result else None
        if last and note[0] == last[1] and abs(note[2] - last[2]) < 0.4 and note[0] not in _dips(loud, last[0], note[1]):
            last[1], last[3] = note[1], max(last[3], note[3])
        else:
            result.append(note)
    return result


def tune(sung, times, weights):
    """Whole semitones for the sung pitches. Finds how sharp or flat the singing is, whether it
    drifts, and which scale fits best, all together. Returns (pitches, cents off, key)."""
    sung, times, weights = np.asarray(sung), np.asarray(times), np.asarray(weights, dtype=float)
    weights = np.sqrt(weights) / np.sqrt(weights).sum()
    length = max(1.0, times[-1] - times[0])
    middle = (times - times.mean()) / length
    drifts = np.linspace(-1.5, 1.5, 13) if len(sung) >= 6 else (0.0,)
    major = np.zeros(12, dtype=bool)
    major[list(synth.SCALES["major"])] = True
    best = None
    for drift in drifts:
        for offset in np.arange(-0.5, 0.5, 0.05):
            true = sung - offset - drift * middle
            whole = np.round(true).astype(int)
            miss = np.sum(weights * (true - whole) ** 2)
            for tonic in range(12):
                outside = np.sum(weights * ~major[(whole - tonic) % 12])
                cost = miss + 0.06 * outside + 0.02 * abs(drift) + 0.01 * abs(offset)
                if best is None or cost < best[0] - 1e-12:
                    best = (cost, offset, drift, tonic)
    _, offset, drift, tonic = best
    true = sung - offset - drift * middle
    pitches = []
    for value in true:
        options = [p for p in range(int(value) - 1, int(value) + 3)]
        pitches.append(min(options, key=lambda p: abs(value - p) + (0 if major[(p - tonic) % 12] else 0.2)))
    key = None
    if len(set(p % 12 for p in pitches)) >= 4:
        profile = np.zeros(12)
        for p, w in zip(pitches, weights):
            profile[p % 12] += w
        profile[pitches[-1] % 12] += 0.1         # tunes tend to end, and start, on the home note
        profile[pitches[0] % 12] += 0.05
        row, root = np.unravel_index(np.argmax(analysis._key_scores(profile)), (2, 12))
        key = analysis.key_name(int(root), bool(row))
    return pitches, round(100 * offset), key


# ---- rhythm ----

PLACES = np.array([0.0, 1.6, 0.6, 1.6] * 4)       # cost of landing on each sixteenth of a bar
PLACES[[4, 12]] = 0.1
PLACES[8] = 0.05
# Drums say more about where the beat is: snares belong on beats 2 and 4, kicks on 1 and 3.
DRUM_PLACES = {KICK: PLACES + 0.0, SNARE: PLACES + 0.0, HAT: PLACES * 0.8}
DRUM_PLACES[SNARE][[0, 8]] = 1.5
DRUM_PLACES[KICK][[4, 12]] = 0.5


def fit_rhythm(onsets, bpm=None, loose=0.08, first_beat=0.0, places=None):
    """Beats (on the sixteenth grid) for onset times in seconds, and the tempo.

    Tries every tempo at once and lets it breathe from note to note. Landing on the beat is
    likelier than between beats, which settles what is a beat and what is a sixteenth. With
    `bpm` the tempo stays near it. The first onset is at `first_beat`. `places` can give each
    onset its own costs for the sixteenths of a bar."""
    onsets = np.asarray(onsets, dtype=float)
    if bpm:
        tempos = bpm * np.exp(np.linspace(-loose, loose, 9))
        prior = 20 * np.log(tempos / bpm) ** 2
    else:
        tempos = np.exp(np.arange(np.log(62), np.log(182), 0.02))
        away = np.log(tempos / 100)              # people hum at 70 to 130 far more than at 170
        prior = (away / np.where(away > 0, 0.25, 0.45)) ** 2
    if len(onsets) < 2:
        return np.array([first_beat]), float(bpm or 120.0)
    units = 60 / tempos * UNIT
    places = places if places is not None else [PLACES] * len(onsets)
    steps = np.arange(1, 65)
    size = len(PLACES)
    total = np.full((len(tempos), size), np.inf)
    begin = int(round(first_beat / UNIT))
    total[:, begin % size] = prior
    history = []
    for gap, strength in zip(np.diff(onsets), places[1:]):
        # The tempo may move a little between notes.
        shifted = np.stack([np.pad(total, ((2, 2), (0, 0)), constant_values=np.inf)[2 + d:2 + d + len(tempos)]
                            + 0.35 * abs(d) for d in (-2, -1, 0, 1, 2)])
        came_tempo = np.argmin(shifted, axis=0)
        before = np.min(shifted, axis=0)
        miss = (gap - steps[None, :] * units[:, None]) / (0.036 + 0.03 * np.minimum(gap, 1.5))
        fit = np.minimum(0.5 * miss ** 2, 25)
        new = np.full_like(total, np.inf)
        came_step = np.zeros(total.shape, dtype=int)
        for place in range(size):
            source = (place - steps) % size
            options = before[:, source] + fit + strength[place]
            came_step[:, place] = np.argmin(options, axis=1)
            new[:, place] = np.min(options, axis=1)
        history.append((came_tempo, came_step))
        total = new
    tempo, place = np.unravel_index(np.argmin(total), total.shape)
    jumps, used = [], []
    for came_tempo, came_step in reversed(history):
        step = int(steps[came_step[tempo, place]])
        jumps.append(step)
        used.append(tempos[tempo])
        place = (place - step) % size
        tempo = np.clip(tempo + came_tempo[tempo, place] - 2, 0, len(tempos) - 1)
    beats = first_beat + np.r_[0, np.cumsum(jumps[::-1])] * UNIT
    if bpm:
        return beats, float(bpm)
    # The tempo that spreads the beats best over the whole recording.
    slope = np.polyfit(beats, onsets, 1)[0] if len(beats) > 2 else 60 / used[0]
    return beats, float(np.clip(round(60 / slope), 40, 240))


# ---- melodies ----

def _velocities(levels):
    levels = np.asarray(levels, dtype=float)
    return np.clip(0.85 + (levels - np.median(levels)) / 40, 0.4, 1.0).round(2)


def melody(audio, bpm=None, rate=SAMPLE_RATE, home=None, first_beat=None, heard=None):
    """A hummed or sung tune as notes. `home` is the middle of the range to move it to, by
    octaves. `first_beat(seconds)` says which beat a moment is on, when there was a count-in."""
    pitch, loud = heard if heard is not None else follow_pitch(audio, rate)
    found = find_notes(pitch, loud)
    if not found:
        raise NothingHeard("No tune was heard. Hum a little louder, or closer to the microphone.")
    starts = np.array([n[0] * STEP for n in found])
    ends = np.array([n[1] * STEP for n in found])
    pitches, cents, key = tune([n[2] for n in found], starts, ends - starts)
    begin = max(0.0, round(float(first_beat(starts[0])) / UNIT) * UNIT) if first_beat else 0.0
    beats, tempo = fit_rhythm(starts, bpm, first_beat=begin)
    if home is not None:
        middle = float(np.average(pitches, weights=ends - starts))
        shift = 12 * round((home - middle) / 12)
        pitches = [p + shift for p in pitches]
    beat = 60 / tempo
    notes = []
    for i, velocity in enumerate(_velocities([n[3] for n in found])):
        length = max(UNIT, round((ends[i] - starts[i]) / beat / UNIT) * UNIT)
        if i + 1 < len(found):
            room = beats[i + 1] - beats[i]
            silent = starts[i + 1] - ends[i]
            # Notes sung straight after each other touch; no note runs into the next.
            length = room if silent < 0.09 or length > room else length
        notes.append(Note(round(float(beats[i]), 4), round(float(length), 4), int(np.clip(pitches[i], 24, 108)),
                          float(velocity)))
    return Heard("melody", notes, tempo, float(starts[0] - beats[0] * beat), key, cents)


# ---- beatboxing ----

def _hits(audio, rate):
    """(seconds, dB) of each beatboxed hit."""
    data = mono(audio)
    hop = int(rate * 0.004)
    size = len(data) // hop
    if size < 10:
        return np.array([]), np.array([])
    # Each band's sudden rises, so a quiet "ts" right after a loud "boom" still counts.
    rises = np.zeros(size)
    for low, high in ((40, 300), (300, 3000), (3000, 14000)):
        band = signal.sosfilt(signal.butter(3, [low, min(high, rate * 0.45)], "bandpass", fs=rate, output="sos"), data)
        level = np.sqrt((band[:size * hop].reshape(size, hop) ** 2).mean(axis=1))
        level = 20 * np.log10(signal.lfilter([0.5, 0.5], [1], level) + 1e-6)
        level = np.maximum(level, max(np.percentile(level, 15) + 6, level.max() - 34))
        rise = np.zeros(size)
        rise[4:] = np.maximum(0, level[4:] - level[:-4])
        rises = np.maximum(rises, rise * (1.0 if low > 40 else 0.8))
    peaks, _ = signal.find_peaks(rises, height=9, distance=int(0.075 / 0.004))
    whole = 20 * np.log10(np.sqrt((data[:size * hop].reshape(size, hop) ** 2).mean(axis=1)) + 1e-6)
    levels = np.array([whole[p:p + 15].max() for p in peaks])
    if len(peaks):
        keep = levels > np.percentile(levels, 90) - 30
        peaks, levels = peaks[keep], levels[keep]
    return np.maximum(0, peaks - 3) * 0.004, levels


def _drum(piece, rate):
    """Which drum one hit sounds like: a "boom" is low, a "ts" is all hiss, a "kah" is between."""
    spectrum = np.abs(np.fft.rfft(piece * np.hanning(len(piece)))) ** 2
    freqs = np.fft.rfftfreq(len(piece), 1 / rate)
    low = spectrum[(freqs > 40) & (freqs < 350)].sum()
    middle = spectrum[(freqs >= 350) & (freqs < 3500)].sum()
    high = spectrum[(freqs >= 3500) & (freqs < 16000)].sum()
    whole = low + middle + high + 1e-12
    if high / whole > 0.6 and low / whole < 0.2:
        return HAT
    if low / whole > 0.5 and high / whole < 0.2:
        return KICK
    return SNARE


def drums(audio, bpm=None, rate=SAMPLE_RATE, first_beat=None):
    data = mono(audio)
    times, levels = _hits(data, rate)
    if len(times) < 2:
        raise NothingHeard("No beat was heard. Try clear sounds, such as \"boom\", \"kah\" and \"ts\".")
    sounds = [_drum(data[int(t * rate):int(min(t + 0.09, later) * rate)], rate)
              for t, later in zip(times, np.r_[times[1:], np.inf])]
    begin = max(0.0, round(float(first_beat(times[0])) / UNIT) * UNIT) if first_beat else 0.0
    beats, tempo = fit_rhythm(times, bpm, first_beat=begin, places=[DRUM_PLACES[p] for p in sounds])
    notes = {}
    for pitch, beat, velocity in zip(sounds, beats, _velocities(levels)):
        notes[(beat, pitch)] = Note(round(float(beat), 4), UNIT, pitch, float(velocity))
    return Heard("drums", sorted(notes.values(), key=lambda n: (n.start, n.pitch)), tempo,
                 float(times[0] - beats[0] * 60 / tempo))


# ---- which is it? ----

def sounds_like_drums(audio, pitch, loud):
    """Whether it's a beatboxed rhythm rather than a tune: little of it holds a pitch."""
    active = loud > max(_floor(loud), loud.max() - 25)
    if active.sum() < 5:
        return False
    held = np.isfinite(pitch)
    steady = held.copy()
    steady[1:] &= np.abs(np.diff(np.nan_to_num(pitch, nan=-99))) < 0.35
    runs = signal.medfilt(steady.astype(float), 7) > 0
    return (runs & active).sum() / active.sum() < 0.4


def listen(audio, kind="auto", bpm=None, rate=SAMPLE_RATE, home=None, first_beat=None):
    """The hum as notes. kind: "melody", "drums" or "auto"."""
    data = mono(audio)
    block = int(rate * 0.02)
    levels = np.sqrt((data[:len(data) // block * block].reshape(-1, block) ** 2).mean(axis=1))
    if len(levels) < 12 or np.percentile(levels, 97) < 0.003:      # silence, or only the room
        raise NothingHeard("Nothing was heard. Check that the right microphone is on and not muted.")
    if kind == "drums":
        return drums(data, bpm, rate, first_beat)
    heard = follow_pitch(data, rate)
    if kind == "auto" and sounds_like_drums(data, *heard):
        return drums(data, bpm, rate, first_beat)
    return melody(data, bpm, rate, home, first_beat, heard)


def bars(notes):
    """How many whole bars of 4 beats the notes need."""
    end = max((n.start + n.length for n in notes), default=4)
    start = max((n.start for n in notes), default=0)
    # A last note held just over the bar line doesn't need a bar of its own.
    return max(1, math.ceil(end / 4 - 1e-6) if end - 4 * math.floor(end / 4) > 0.5 or start >= 4 * math.floor(end / 4)
               else math.floor(end / 4))
