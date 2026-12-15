"""Turning parts of a song back into notes, so they can be played again, changed and re-sounded.

- Melodic parts (bass, vocals, piano, guitar, other) become notes with basic-pitch
  (Spotify, Apache-2.0), and one-note-at-a-time parts are also tried with pYIN pitch tracking.
  The version whose notes, played back, sound closer to the part is kept.
- Drum parts (after Split drums) become drum hits, and the cleanest hit of each drum is cut out
  of the song to make a drum kit.
- `match_sound` looks for synth settings that sound like the part. It is an approximation.
"""

import math
import os
import tempfile
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal

from app.engine import analysis, synth
from app.engine.io import SAMPLE_RATE
from app.engine.synth import Note, Patch

RATE = analysis.RATE
GRID = 0.25            # notes snap to sixteenth notes
MELODIC = ("bass", "vocals", "piano", "guitar", "other")
ONE_AT_A_TIME = ("bass", "vocals")
RANGES = {"bass": ("E0", "G3"), "vocals": ("C2", "C7"), "piano": ("A0", "C8"),
          "guitar": ("E2", "E6"), "other": ("C1", "C7")}


# ---- the beat grid ----

class Grid:
    """Song time in seconds <-> beats of the part. Beat 0 is a bar line at or before the
    song's start (`origin` seconds, which can be negative), so every note has a beat >= 0."""

    def __init__(self, bpm, first_downbeat, beats_per_bar=4):
        self.bpm = float(bpm)
        self.beat = 60.0 / self.bpm
        bar = self.beat * beats_per_bar
        self.origin = first_downbeat - math.ceil(max(0.0, first_downbeat) / bar - 1e-9) * bar

    def to_beats(self, seconds):
        return (np.asarray(seconds) - self.origin) / self.beat

    def to_seconds(self, beats):
        return self.origin + np.asarray(beats) * self.beat


def snap(value, grid=GRID):
    return round(round(value / grid) * grid, 4)


GRIDS = (0.25, 1 / 6, 0.125, 1 / 12, 1 / 24)   # sixteenths, their triplets, 32nds, finer


def choose_grid(beats, beat_seconds=None, worst=0.03):
    """The coarsest grid the notes really sit on: sixteenths for most parts, triplets or 32nds
    for rolls and swung parts. `worst` is the average distance allowed, in beats (at a 1/16 grid).
    (Judging by the share of notes near the grid instead was tried, and copied melodies worse.)"""
    beats = np.asarray(beats, dtype=float)
    if not len(beats):
        return GRID
    for grid in GRIDS:
        if np.mean(np.abs(beats - np.round(beats / grid) * grid)) < worst * grid / 0.25:
            return grid
    return GRIDS[-1]


def fix_octaves(audio, events):
    """Pitch trackers sometimes hear a note an octave too low. If there's hardly any sound at
    the note's own pitch but plenty an octave up, move it up."""
    data = analysis.mono(audio)
    fixed = []
    for start, end, pitch, level in events:
        first, last = int(start * SAMPLE_RATE), int(min(end, start + 0.5) * SAMPLE_RATE)
        piece = data[first:last]
        if len(piece) < 1024:
            fixed.append((start, end, pitch, level))
            continue
        size = 1 << 15
        spectrum = np.abs(np.fft.rfft(piece * np.hanning(len(piece)), size))
        freqs = np.fft.rfftfreq(size, 1 / SAMPLE_RATE)

        def energy(midi):
            hz = 440 * 2 ** ((midi - 69) / 12)
            band = (freqs > hz * 2 ** (-0.5 / 12)) & (freqs < hz * 2 ** (0.5 / 12))
            return float(spectrum[band].max(initial=0))
        while pitch < 108 and energy(pitch) < 0.2 * energy(pitch + 12):
            pitch += 12
        fixed.append((start, end, pitch, level))
    return fixed


# ---- melodic parts ----

@lru_cache(maxsize=1)
def _basic_pitch_model():
    import logging
    logging.getLogger().setLevel(logging.ERROR)   # it warns about TensorFlow, which isn't needed
    from basic_pitch import ICASSP_2022_MODEL_PATH
    from basic_pitch.inference import Model
    onnx = Path(ICASSP_2022_MODEL_PATH)
    onnx = onnx if onnx.suffix == ".onnx" else onnx.parent / "nmp.onnx"
    return Model(onnx)


def basic_pitch_notes(audio, low="A0", high="C8", onset=0.5, frame=0.3, shortest_ms=80):
    """[(start seconds, end seconds, midi pitch, loudness 0-1)] from basic-pitch."""
    import librosa
    from basic_pitch.inference import predict
    data = analysis.mono(audio)
    low = max(low, "A0", key=librosa.note_to_hz)     # its model hears nothing below A0
    with tempfile.TemporaryDirectory(prefix="remixer-notes-") as folder:
        path = os.path.join(folder, "part.wav")
        sf.write(path, data, SAMPLE_RATE, subtype="FLOAT")
        _, _, events = predict(path, _basic_pitch_model(), onset_threshold=onset, frame_threshold=frame,
                               minimum_note_length=shortest_ms, minimum_frequency=librosa.note_to_hz(low),
                               maximum_frequency=librosa.note_to_hz(high), melodia_trick=True)
    return sorted((float(s), float(e), int(p), float(a)) for s, e, p, a, *_ in events)


def pyin_notes(audio, low, high):
    import librosa
    half = analysis.half_rate(audio)
    hop = 256
    f0, voiced, _ = librosa.pyin(half, fmin=librosa.note_to_hz(low), fmax=librosa.note_to_hz(high),
                                 sr=RATE, hop_length=hop,
                                 frame_length=4096 if librosa.note_to_hz(low) < 60 else 2048)
    loud = librosa.feature.rms(y=half, hop_length=hop)[0]
    loudest = np.percentile(loud, 98) + 1e-9
    attacks = librosa.onset.onset_detect(y=half, sr=RATE, hop_length=hop, units="time", backtrack=True)
    notes = []
    for note in analysis.split_at(analysis.contour_notes(f0, voiced, hop / RATE), attacks):
        frames = loud[int(note["start"] / (hop / RATE)):int(note["end"] / (hop / RATE)) + 1]
        # Dropping quiet notes (often a fading tail heard as a note) was tried: it helped made-up
        # basses but lost real notes in a real song, so every note is kept.
        level = float(np.clip(frames.max() / loudest, 0.15, 1)) if len(frames) else 0.5
        notes.append((note["start"], note["end"], note["pitch"], level))
    return notes


def to_part(events, grid, key=None, scale=None, tidy=True):
    """Seconds -> beats on the grid, then tidy: snap to sixteenths, pull short out-of-key slips
    into the key, and merge repeats of a note that overlap."""
    allowed = None
    step = choose_grid([float(grid.to_beats(e[0])) for e in events], grid.beat) if tidy else GRID
    if key is not None:
        tonic = synth.key_root(key)
        allowed = {(tonic + step) % 12 for step in synth.SCALES[scale or "major"]}
    notes = []
    for start, end, pitch, level in events:
        begin, finish = float(grid.to_beats(start)), float(grid.to_beats(end))
        if finish <= 0:
            continue
        begin = max(0.0, begin)
        if tidy:
            begin, length = snap(begin, step), max(step, snap(finish - begin, step))
            if allowed and pitch % 12 not in allowed and length <= 0.5:
                up, down = pitch + 1, pitch - 1
                pitch = up if up % 12 in allowed else down if down % 12 in allowed else pitch
        else:
            length = max(0.05, finish - begin)
        velocity = round(float(np.clip(0.35 + 0.65 * level, 0.1, 1.0)), 2)
        notes.append(Note(round(begin, 4), round(length, 4), int(pitch), velocity))
    notes.sort(key=lambda n: (n.pitch, n.start))
    merged = []
    for note in notes:
        last = merged[-1] if merged else None
        if last and last.pitch == note.pitch and note.start < last.start + last.length - 1e-6:
            end = max(last.start + last.length, note.start + note.length)
            merged[-1] = replace(last, length=round(end - last.start, 4), velocity=max(last.velocity, note.velocity))
        else:
            merged.append(note)
    return sorted(merged, key=lambda n: (n.start, n.pitch))


# ---- how close notes sound to the original ----

def _onsets(audio):
    import librosa
    half = analysis.half_rate(audio)
    return librosa.onset.onset_detect(y=half, sr=RATE, hop_length=256, units="time", backtrack=False)


def _chroma(audio):
    import librosa
    return librosa.feature.chroma_cqt(y=analysis.half_rate(audio), sr=RATE, hop_length=1024,
                                      fmin=librosa.note_to_hz("C1"), n_octaves=7)


def resemblance(original, notes, grid, onsets=None, chroma=None):
    """How close the notes, played back plainly, are to the original part:
    pitch agreement (chroma, 0-1) and note-start agreement (onset F-measure, 0-1)."""
    import mir_eval
    played = render_plain(notes, grid, len(original))
    if onsets is None:
        onsets = _onsets(original)
    starts = np.unique(np.round(grid.to_seconds([n.start for n in notes]), 3))
    starts = starts[(starts >= 0) & (starts <= len(original) / SAMPLE_RATE)]
    timing = mir_eval.onset.f_measure(np.asarray(onsets), starts, window=0.07)[0] if len(onsets) and len(starts) else 0.0
    want = _chroma(original) if chroma is None else chroma
    got = _chroma(played)
    size = min(want.shape[1], got.shape[1])
    want, got = want[:, :size], got[:, :size]
    energy = want.sum(axis=0)
    active = energy > 0.1 * np.percentile(energy, 95)
    cosine = (want * got).sum(axis=0) / (np.linalg.norm(want, axis=0) * np.linalg.norm(got, axis=0) + 1e-9)
    pitch = float(cosine[active].mean()) if active.any() else 0.0
    return {"pitch_match": round(pitch, 3), "timing_match": round(float(timing), 3),
            "score": round(0.5 * pitch + 0.5 * float(timing), 3)}


PLAIN = Patch(name="Plain", osc1_wave="triangle", osc2_level=0.0, cutoff=9000, attack=0.003,
              decay=0.2, sustain=0.7, release=0.05, volume=0.8)


def render_plain(notes, grid, frames):
    audio = synth.render_notes(notes, PLAIN, grid.bpm, tail=0.2)
    return place(audio, grid, frames)


def place(audio, grid, frames):
    """Line rendered audio (which starts at beat 0) up with the song's own time."""
    out = np.zeros((frames, 2), dtype=np.float32)
    shift = int(round(grid.origin * SAMPLE_RATE))
    if shift >= 0:
        piece = audio[:max(0, frames - shift)]
        out[shift:shift + len(piece)] = piece
    else:
        piece = audio[-shift:-shift + frames]
        out[:len(piece)] = piece
    return out


def transcribe(audio, part, grid, key=None, scale=None, report=lambda text: None):
    """Notes for a melodic part, with how closely they match it and which method won."""
    low, high = RANGES.get(part, RANGES["other"])
    onsets, chroma = _onsets(audio), _chroma(audio)
    tries = {}
    report("Listening for notes (basic-pitch)…")
    events = basic_pitch_notes(audio, low, high, onset=0.45 if part in ONE_AT_A_TIME else 0.5)
    if part in ONE_AT_A_TIME:
        events = _one_at_a_time(events)
    tries["basic-pitch"] = to_part(fix_octaves(audio, events) if part in ONE_AT_A_TIME else events, grid, key, scale)
    if part in ONE_AT_A_TIME:
        report("Tracking the pitch (pYIN)…")
        tries["pyin"] = to_part(fix_octaves(audio, pyin_notes(audio, low, high)), grid, key, scale)
    scores = {name: resemblance(audio, notes, grid, onsets, chroma) for name, notes in tries.items() if notes}
    if not scores:
        return {"notes": [], "method": None, "match": None}
    best = max(scores, key=lambda name: scores[name]["score"])
    return {"notes": tries[best], "method": best, "match": scores[best],
            "others": {name: s for name, s in scores.items() if name != best}}


def _one_at_a_time(events):
    """Keep the loudest note where notes overlap, for parts that play one note at a time."""
    kept = []
    for event in sorted(events, key=lambda e: (e[0], -e[3])):
        if kept and event[0] < kept[-1][1] - 0.03:
            if event[3] > kept[-1][3] * 1.3:
                kept[-1] = (kept[-1][0], event[0], kept[-1][2], kept[-1][3])
                kept.append(event)
            continue
        kept.append(event)
    return [e for e in kept if e[1] - e[0] > 0.04]


# ---- drums ----

# General MIDI drum numbers, so the pattern also works in other music software.
DRUM_NOTES = {"kick": 36, "snare": 38, "toms": 45, "hh": 42, "ride": 51, "crash": 49}
DRUM_NAMES = {36: "Kick", 38: "Snare", 45: "Tom", 42: "Hi-hat", 51: "Ride", 49: "Crash"}
HIT_SECONDS = {"kick": 0.6, "snare": 0.5, "toms": 0.8, "hh": 0.3, "ride": 1.5, "crash": 2.5}


def drum_hits(audio, part):
    """Times (seconds) and loudness (0-1) of each hit in one drum part."""
    import librosa
    half = analysis.half_rate(audio)
    if analysis.silent(half):
        return np.array([]), np.array([])
    envelope = librosa.onset.onset_strength(y=half, sr=RATE, hop_length=256, aggregate=np.median if part in ("hh", "ride") else np.mean)
    times = librosa.onset.onset_detect(onset_envelope=envelope, sr=RATE, hop_length=256, units="time",
                                       backtrack=False, delta=0.1, wait=int(0.06 * RATE / 256))
    data = np.abs(analysis.mono(audio))
    peaks = np.array([data[int(t * SAMPLE_RATE):int((t + 0.05) * SAMPLE_RATE)].max(initial=0) for t in times])
    loudest = np.percentile(peaks, 95) + 1e-9 if len(peaks) else 1
    keep = peaks > 0.12 * loudest          # what's left is bleed from other drums
    return times[keep], np.clip(peaks[keep] / loudest, 0, 1)


def drum_part(stems, grid):
    """Drum hits from the split drum parts, as notes (General MIDI numbers) on the grid."""
    hits = {part: drum_hits(stems[part], part) for part in DRUM_NOTES if part in stems}
    notes = []
    for part, (times, levels) in hits.items():
        pitch = DRUM_NOTES[part]
        beats = grid.to_beats(times)
        step = choose_grid(beats[beats >= 0], grid.beat)   # hi-hat rolls need a finer grid than the kick
        for beat, level in zip(beats, levels):
            if beat >= -step / 2:
                notes.append(Note(max(0.0, snap(float(beat), step)), step, pitch, round(float(0.3 + 0.7 * level), 2)))
    unique = {}
    for note in notes:  # one hit per drum per grid step
        slot = (note.pitch, note.start)
        if slot not in unique or note.velocity > unique[slot].velocity:
            unique[slot] = note
    return sorted(unique.values(), key=lambda n: (n.start, n.pitch))


def cut_hit(audio, part):
    """The cleanest single hit of a drum: loud, with quiet just before it and no other hit
    soon after, faded out at the end."""
    times, levels = drum_hits(audio, part)
    if not len(times):
        return None
    length = int(HIT_SECONDS[part] * SAMPLE_RATE)
    data = np.asarray(audio, dtype=np.float32)
    best, best_score = None, -1
    for i, (time, level) in enumerate(zip(times, levels)):
        start = max(0, int((time - 0.005) * SAMPLE_RATE))
        gap = (times[i + 1] - time) if i + 1 < len(times) else 10
        before = data[max(0, start - 2205):start]
        pre = float(np.sqrt((before ** 2).mean())) if len(before) else 0
        hit = data[start:start + length]
        if len(hit) < length // 2:
            continue
        peak = float(np.abs(hit).max()) + 1e-9
        score = level * min(1.0, gap / HIT_SECONDS[part]) * (1 - min(1.0, 4 * pre / peak))
        if score > best_score:
            best, best_score = hit, score
    if best is None:
        return None
    best = best.copy()
    fade = min(len(best), int(0.05 * SAMPLE_RATE))
    best[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)[:, None]
    best[: int(0.001 * SAMPLE_RATE)] *= np.linspace(0, 1, int(0.001 * SAMPLE_RATE), dtype=np.float32)[:, None]
    return best / max(1e-6, float(np.abs(best).max())) * 0.9


def song_kit(stems):
    """A drum kit made of hits cut from the song's own drum parts."""
    kit = {}
    for part, pitch in DRUM_NOTES.items():
        if part in stems:
            hit = cut_hit(stems[part], part)
            if hit is not None:
                kit[pitch] = hit
    return kit


def _decay(seconds, rate):
    t = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return t, np.exp(-t * rate)


def built_in_kit(name):
    """Drum sounds made from scratch: '808', 'Acoustic-ish' or 'Electro'."""
    rng = np.random.default_rng(7)
    kit = {}
    deep = name == "808"
    t, env = _decay(1.2 if deep else 0.45, 3.5 if deep else 9)
    sweep = (45 if deep else 55) + (90 if deep else 120) * np.exp(-t * (20 if deep else 35))
    kick = np.sin(2 * np.pi * np.cumsum(sweep) / SAMPLE_RATE) * env
    if name == "Acoustic-ish":
        kick += 0.3 * rng.normal(0, 1, len(t)) * np.exp(-t * 60)
    kit[36] = kick
    t, env = _decay(0.35, 14)
    body = np.sin(2 * np.pi * 190 * t) * np.exp(-t * 25)
    noise = rng.normal(0, 1, len(t)) * env
    b, a = signal.butter(2, [1500, 9000] if name != "808" else [2000, 12000], "bandpass", fs=SAMPLE_RATE)
    kit[38] = 0.6 * body + 0.5 * signal.lfilter(b, a, noise) * (1.4 if name == "Electro" else 1)
    t, env = _decay(0.12 if name != "Acoustic-ish" else 0.2, 45 if name != "Acoustic-ish" else 30)
    b, a = signal.butter(2, 7000, "highpass", fs=SAMPLE_RATE)
    kit[42] = signal.lfilter(b, a, rng.normal(0, 1, len(t))) * env * 0.5
    t, env = _decay(0.6, 7)
    kit[45] = np.sin(2 * np.pi * (110 + 40 * np.exp(-t * 15)) * t) * env
    t, env = _decay(1.4, 2.5)
    metal = sum(np.sin(2 * np.pi * f * t) for f in (3150, 4250, 5370, 6620)) / 4
    kit[51] = (0.4 * metal + 0.15 * signal.lfilter(b, a, rng.normal(0, 1, len(t)))) * env
    t, env = _decay(2.2, 1.6)
    kit[49] = signal.lfilter(b, a, rng.normal(0, 1, len(t))) * env * 0.5
    return {pitch: np.repeat((sound / (np.abs(sound).max() + 1e-9) * 0.9).astype(np.float32)[:, None], 2, axis=1)
            for pitch, sound in kit.items()}


KITS = ("808", "Acoustic-ish", "Electro")


def render_drums(notes, kit, bpm, beats=None, tail=2.5):
    """Play drum notes with a kit, as stereo audio from beat 0."""
    beat = 60.0 / bpm
    end = max([n.start for n in notes] + [beats or 0]) * beat + tail
    out = np.zeros((int(end * SAMPLE_RATE) + 1, 2), dtype=np.float32)
    for note in notes:
        sound = kit.get(note.pitch)
        if sound is None:
            continue
        start = int(round(note.start * beat * SAMPLE_RATE))
        piece = sound[:len(out) - start]
        out[start:start + len(piece)] += piece * (note.velocity ** 1.5)
    peak = float(np.abs(out).max())
    return out / peak * 0.95 if peak > 0.95 else out


def drum_resemblance(stems, notes, grid):
    """Onset F-measure of the hits against each drum part's own hits (0-1)."""
    import mir_eval
    scores = {}
    for part, pitch in DRUM_NOTES.items():
        if part not in stems:
            continue
        reference, _ = drum_hits(stems[part], part)
        found = grid.to_seconds([n.start for n in notes if n.pitch == pitch])
        if len(reference) and len(found):
            scores[part] = round(float(mir_eval.onset.f_measure(reference, np.asarray(found), window=0.05)[0]), 3)
    return scores


# ---- finding a matching sound ----

def _envelope_features(audio):
    """The average spectrum shape (mel bands) and how notes swell and fade, to compare sounds."""
    import librosa
    half = analysis.half_rate(audio)
    mel = librosa.feature.melspectrogram(y=half, sr=RATE, n_fft=2048, hop_length=512, n_mels=40, fmax=11000)
    loud = mel.sum(axis=0)
    active = loud > 0.05 * (np.percentile(loud, 95) + 1e-12)
    shape = np.log(mel[:, active].mean(axis=1) + 1e-10) if active.any() else np.zeros(40)
    shape -= shape.max()
    level = librosa.amplitude_to_db(librosa.feature.rms(y=half, hop_length=512)[0], ref=np.max)
    spread = np.diff(level)
    return shape, np.array([np.percentile(spread, 90), np.percentile(spread, 10), np.mean(level > -20)])


def _distance(a, b):
    shape = np.mean((np.clip(a[0], -60, 0) - np.clip(b[0], -60, 0)) ** 2) / 100
    motion = np.sum(((a[1] - b[1]) / np.array([3.0, 3.0, 0.3])) ** 2) * 0.3
    return float(shape + motion)


def match_sound(audio, notes, grid, part, start_from=None, tries=48, report=lambda text: None):
    """Synth settings that sound close to the part, by trying presets and then nudging the
    oscillators, filter and envelope towards it. Uses up to 12 busy seconds of the part."""
    if not notes:
        return start_from or synth.PRESETS[0], None
    window = 12.0
    starts = np.array([n.start for n in notes])
    beats_window = window / grid.beat
    counts = [(starts >= s) & (starts < s + beats_window) for s in starts]
    first = starts[int(np.argmax([c.sum() for c in counts]))]
    chosen = [replace(n, start=n.start - first) for n in notes if first <= n.start < first + beats_window]
    begin = int(max(0, grid.to_seconds(first)) * SAMPLE_RATE)
    target_audio = audio[begin:begin + int(window * SAMPLE_RATE)]
    target = _envelope_features(target_audio)

    def sounds(patch):
        played = synth.render_notes(chosen, patch, grid.bpm, beats=beats_window, tail=0)[:len(target_audio)]
        return _distance(_envelope_features(played), target)

    candidates = [synth.preset(name) for name in synth.PRESET_NAMES if name not in ("Noise Riser",)]
    if part == "bass":
        candidates = [p for p in candidates if p.name in ("Fat Bass", "808 Sub", "Acid Line", "Pluck", "Square Lead")]
    report("Trying the preset sounds…")
    scored = sorted(((sounds(p), i, p) for i, p in enumerate(candidates)), key=lambda x: x[:2])
    best_score, _, best = scored[0]
    steps = [("osc1_wave", w) for w in ("saw", "square", "triangle", "sine")] + \
            [("cutoff", f) for f in (300, 700, 1500, 3000, 7000)] + \
            [("resonance", r) for r in (0.1, 0.4, 0.7)] + \
            [("attack", a) for a in (0.002, 0.02, 0.15)] + \
            [("decay", d) for d in (0.1, 0.4, 1.2)] + \
            [("sustain", s) for s in (0.1, 0.5, 0.9)] + \
            [("release", r) for r in (0.05, 0.3, 1.0)] + \
            [("filter_env", e) for e in (0.0, 1.5, 3.5)]
    report("Fine-tuning the sound…")
    used = 0
    for _ in range(2):
        for field, value in steps:
            if used >= tries:
                break
            if getattr(best, field) == value:
                continue
            trial = best.changed(**{field: value})
            score = sounds(trial)
            used += 1
            if score < best_score:
                best, best_score = trial, score
    baseline = sounds(PLAIN)
    closeness = round(float(np.clip(1 - best_score / max(baseline, 1e-9), 0, 1)), 2)
    return replace(best, name=f"Matched {part}"), {"closer_than_plain_tone": closeness,
                                                    "distance": round(best_score, 3)}
