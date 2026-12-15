"""Changing a part's notes: transpose, change key, change rhythm, new chords. Notes are
synth.Note (start and length in beats)."""

from dataclasses import replace

import numpy as np

from app.engine.synth import SCALES, Note, key_root

CHORD_STEPS = {"": (0, 4, 7), "m": (0, 3, 7), "7": (0, 4, 7, 10), "maj7": (0, 4, 7, 11),
               "m7": (0, 3, 7, 10), "dim": (0, 3, 6), "sus2": (0, 2, 7), "sus4": (0, 5, 7)}


def note_number(name):
    import librosa
    try:
        return int(librosa.note_to_midi(name.replace("♯", "#").replace("♭", "b")))
    except Exception:
        raise ValueError(f"Unknown note {name}. Use names such as C4, F#3 or Bb2.") from None


def parse_chord(name):
    """'Am7' -> (root pitch class, set of pitch classes)."""
    text = name.strip()
    root = text[:2] if len(text) > 1 and text[1] in "#b" else text[:1]
    kind = text[len(root):]
    if kind not in CHORD_STEPS:
        raise ValueError(f"Unknown chord {name}. Use names such as C, Am, G7, Fmaj7, Bdim or Dsus4.")
    tonic = key_root(root)
    return tonic, {(tonic + step) % 12 for step in CHORD_STEPS[kind]}


def transpose(notes, semitones, key=None, scale="major"):
    """Move every note. With a key, move by steps of that scale instead, so it stays in key
    (semitones then means scale steps)."""
    if key is None:
        return [replace(n, pitch=int(np.clip(n.pitch + semitones, 0, 127))) for n in notes]
    tonic, steps = key_root(key), SCALES[scale]
    result = []
    for note in notes:
        degree, octave, off = _degree(note.pitch, tonic, steps)
        degree += semitones
        octave += degree // 7
        pitch = tonic + 12 * octave + steps[degree % 7] + off
        result.append(replace(note, pitch=int(np.clip(pitch, 0, 127))))
    return result


def _degree(pitch, tonic, steps):
    """A pitch as (scale degree, octave above the tonic's C-octave, semitones off the scale)."""
    rel = pitch - tonic
    octave, within = divmod(rel, 12)
    best = min(range(7), key=lambda i: (abs(steps[i] - within), steps[i] > within))
    return best, octave, within - steps[best]


def change_key(notes, from_key, from_scale, to_key, to_scale):
    """Play the same tune in another key: each note keeps its place in the scale."""
    old, new = key_root(from_key), key_root(to_key)
    shift = (new - old + 6) % 12 - 6          # the nearest way up or down
    old_steps, new_steps = SCALES[from_scale], SCALES[to_scale]
    result = []
    for note in notes:
        degree, octave, off = _degree(note.pitch, old, old_steps)
        pitch = old + shift + 12 * octave + new_steps[degree] + off
        result.append(replace(note, pitch=int(np.clip(pitch, 0, 127))))
    return result


def change_rhythm(notes, action, amount=None, grid=0.25):
    """half_time, double_time, shift (by `amount` beats), humanize (timing and loudness
    wobble, `amount` 0-1), simplify (keep notes on strong beats only), straighten (quantize)."""
    if action == "half_time":
        return [replace(n, start=n.start * 2, length=n.length * 2) for n in notes]
    if action == "double_time":
        return [replace(n, start=n.start / 2, length=max(0.0625, n.length / 2)) for n in notes]
    if action == "shift":
        amount = float(amount or 0)
        return [replace(n, start=round(n.start + amount, 4)) for n in notes if n.start + amount >= 0]
    if action == "humanize":
        rng = np.random.default_rng(len(notes))
        size = float(amount if amount is not None else 0.3)
        return [replace(n, start=round(max(0.0, n.start + rng.normal(0, 0.02 * size)), 4),
                        velocity=round(float(np.clip(n.velocity + rng.normal(0, 0.12 * size), 0.1, 1)), 2))
                for n in notes]
    if action == "simplify":
        step = float(amount or 1.0)
        kept = [n for n in notes if abs(n.start / step - round(n.start / step)) < 1e-3]
        return [replace(n, length=max(n.length, min(step, 2.0))) for n in kept]
    if action == "straighten":
        size = float(amount or grid)
        return [replace(n, start=round(round(n.start / size) * size, 4),
                        length=round(max(size, round(n.length / size) * size), 4)) for n in notes]
    raise ValueError("action must be half_time, double_time, shift, humanize, simplify or straighten.")


def reharmonize(notes, chords, beats_per_chord=4.0):
    """Fit the notes to a new chord progression (repeating it): each note moves to the nearest
    note of the chord playing at that moment, and the lowest note of each moment to its root."""
    shapes = [parse_chord(name) for name in chords]
    if not shapes:
        raise ValueError("Give at least one chord.")
    moments = {}
    for index, note in enumerate(notes):
        moments.setdefault(round(note.start, 3), []).append(index)
    lowest = {min(group, key=lambda i: notes[i].pitch) for group in moments.values() if len(group) > 1}
    result = []
    for index, note in enumerate(notes):
        root, tones = shapes[int(note.start // beats_per_chord) % len(shapes)]
        wanted = {root} if index in lowest or _alone_and_low(note, notes) else tones
        options = [p for p in range(note.pitch - 6, note.pitch + 7) if p % 12 in wanted]
        pitch = min(options, key=lambda p: (abs(p - note.pitch), p))
        result.append(replace(note, pitch=pitch))
    return result


def _alone_and_low(note, notes):
    """A bassline: one note at a time, low down. Its notes go to the chord's root."""
    return note.pitch < 52 and all(n.pitch < 60 for n in notes)


def edit(notes, add=(), remove_from=None, remove_to=None, replace_all=False):
    """Add notes ({start_beat, beats, note, velocity}) and/or remove those starting in a range."""
    kept = [] if replace_all else list(notes)
    if remove_from is not None or remove_to is not None:
        low = remove_from if remove_from is not None else -1
        high = remove_to if remove_to is not None else float("inf")
        kept = [n for n in kept if not (low <= n.start < high)]
    for item in add:
        start, length = float(item["start_beat"]), float(item.get("beats", 1.0))
        if start < 0 or length <= 0:
            raise ValueError("start_beat must be 0 or more and beats more than 0.")
        pitch = item["note"]
        pitch = note_number(pitch) if isinstance(pitch, str) else int(pitch)
        kept.append(Note(round(start, 4), round(length, 4), pitch, float(np.clip(item.get("velocity", 0.8), 0.05, 1))))
    return sorted(kept, key=lambda n: (n.start, n.pitch))
