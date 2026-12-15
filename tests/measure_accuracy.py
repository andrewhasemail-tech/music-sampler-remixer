"""Measures how accurate the analysis and part copying are. Not a pass/fail test.

1. Made-up music with known answers (tempo, key, chords, loudness, notes, drum hits).
2. Real songs that are already split (give their paths): there's no answer key, so it measures
   how closely each copied part, played back, matches the original part, and whether the
   tempo and key agree between different ways of finding them.

Run: .venv\\Scripts\\python tests\\measure_accuracy.py [song ...]
"""

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["REMIXER_PROJECTS"] = tempfile.mkdtemp(prefix="remixer-accuracy-")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np

from app.engine import analysis, beats, separation, synth, transcribe
from app.engine.io import SAMPLE_RATE, decode
from app.engine.synth import Note

SR = SAMPLE_RATE
RNG = np.random.default_rng(1)


def note_f1(truth, found, bpm, origin=0.0, octave_free=False):
    import mir_eval
    if not found:
        return 0.0
    beat = 60 / bpm

    def arrays(notes):
        spans = np.array([[origin + n.start * beat, origin + (n.start + n.length) * beat] for n in notes])
        pitches = np.array([440 * 2 ** ((((n.pitch % 12 + 60) if octave_free else n.pitch) - 69) / 12) for n in notes])
        return spans, pitches
    (a, b), (c, d) = arrays(truth), arrays(found)
    return mir_eval.transcription.precision_recall_f1_overlap(a, b, c, d, offset_ratio=None, onset_tolerance=0.05)[2]


def sounding(notes, patch):
    """The note heard: a patch whose oscillators sit an octave down sounds an octave down."""
    levels = [(getattr(patch, f"osc{i}_octave"), getattr(patch, f"osc{i}_level")) for i in (1, 2, 3)]
    lowest = min(octave for octave, level in levels if level > 0.2)
    return [Note(n.start, n.length, n.pitch + 12 * lowest, n.velocity) for n in notes]


def drum_loop(bpm, bars, kit, swing_hats=False):
    notes = []
    for bar in range(bars):
        base = bar * 4
        notes += [Note(base + b, 0.25, 36, 1.0) for b in (0, 2.5)]
        notes += [Note(base + b, 0.25, 38, 0.9) for b in (1, 3)]
        step = 1 / 3 if swing_hats else 0.5
        notes += [Note(round(base + i * step, 4), 0.25, 42, 0.6) for i in range(int(4 / step))]
    return notes, transcribe.render_drums(notes, kit, bpm, bars * 4)


def made_up():
    print("== Made-up music with known answers ==")
    kit = transcribe.built_in_kit("Acoustic-ish")
    rows = []
    for bpm in (78, 96, 120, 128, 150, 174):
        _, audio = drum_loop(bpm, 16, kit)
        keys = synth.render_notes(synth.make_pattern("chords", "E", "minor", 16), synth.preset("Electric Keys"), bpm, 64)
        n = min(len(audio), len(keys))
        found = analysis.tempo(audio[:n] * 0.6 + keys[:n])
        rows.append((bpm, found["bpm"]))
    right = sum(abs(f - b) < 1 for b, f in rows)
    octave = sum(abs(f - b) >= 1 and min(abs(f - 2 * b), abs(f - b / 2)) < 1 for b, f in rows)
    print(f"Tempo: {right}/{len(rows)} exact (within 1 BPM), {octave} at half or double:", rows)

    key_right, chord_time, chord_right, cases = 0, 0.0, 0.0, []
    for key, scale in (("C", "major"), ("A", "minor"), ("F#", "minor"), ("Bb", "major"), ("E", "minor"), ("D", "major"),
                       ("G", "minor"), ("Ab", "major")):
        bpm = 100
        chords = synth.make_pattern("chords", key, scale, 8)
        bass = synth.make_pattern("bassline", key, scale, 8)
        first = synth.render_notes(chords, synth.preset("Electric Keys"), bpm, 32)
        second = synth.render_notes(bass, synth.preset("Fat Bass"), bpm, 32)
        size = min(len(first), len(second))
        audio = first[:size] + second[:size]
        found = analysis.key_and_chords(audio, list(np.arange(0, 32) * 0.6))
        want = f"{synth.NOTE_NAMES[synth.key_root(key)]} {scale}"
        got = found["key"]
        same = analysis.key_name(synth.key_root(key), scale == "minor") == got
        key_right += same
        cases.append((want, got))
        # chords: every bar has one chord (the pattern's progression)
        degrees = synth.PROGRESSIONS[scale]
        steps = synth.SCALES[scale]
        tonic = synth.key_root(key)
        for bar in range(8):
            degree = degrees[bar % 4]
            root = (tonic + steps[degree]) % 12
            third = (steps[(degree + 2) % 7] - steps[degree]) % 12
            want_chord = (root, "m" if third == 3 else "")
            middle = bar * 2.4 + 1.2
            label = next((c["chord"] for c in found["chords"] if c["start"] <= middle < c["end"]), "N")
            got_root, got_kind = analysis._parse_chord(label) if label != "N" else (None, None)
            chord_time += 1
            chord_right += got_root == want_chord[0] and (got_kind or "").startswith(want_chord[1]) and \
                not (want_chord[1] == "" and (got_kind or "").startswith("m"))
    print(f"Key: {key_right}/8 right:", cases)
    print(f"Chords: {100 * chord_right / chord_time:.0f}% of bars named right")

    sine = (10 ** (-23 / 20) * np.sin(2 * np.pi * 997 * np.arange(20 * SR) / SR)).astype(np.float32)
    print("Loudness: 997 Hz tone at -23 dBFS reads", analysis.loudness(np.stack([sine, sine], 1))["integrated_lufs"], "LUFS (should be -23.0)")

    grid = transcribe.Grid(100, 0.0)
    for style, preset, part, octave in (("bassline", "Fat Bass", "bass", 2), ("bassline", "808 Sub", "bass", 2),
                                        ("melody", "Square Lead", "vocals", 5), ("melody", "Pluck", "vocals", 5),
                                        ("arpeggio", "Electric Keys", "piano", 4), ("chords", "Electric Keys", "piano", 4),
                                        ("chords", "Warm Pad", "other", 4)):
        scores, matches = [], []
        for key in ("C", "F#", "A"):
            truth = synth.make_pattern(style, key, "minor", 8, octave=octave)
            patch = synth.preset(preset)
            audio = synth.render_notes(truth, patch, 100, 32)
            got = transcribe.transcribe(audio, part, grid, key, "minor")
            scores.append(note_f1(sounding(truth, patch), got["notes"], 100))
            matches.append(got["match"]["score"])
        print(f"Notes, {style} on {preset}: note F1 {np.mean(scores):.2f} (1.0 = every note right); "
              f"played-back match {np.mean(matches):.2f}")

    for swing in (False, True):
        notes, _ = drum_loop(120, 8, kit, swing)
        stems = {}
        for part, pitch in transcribe.DRUM_NOTES.items():
            own = [n for n in notes if n.pitch == pitch]
            if own:
                stems[part] = transcribe.render_drums(own, kit, 120, 32)
        found = transcribe.drum_part(stems, transcribe.Grid(120, 0.0))
        per = {}
        for part, pitch in transcribe.DRUM_NOTES.items():
            truth = [n for n in notes if n.pitch == pitch]
            if truth:
                per[part] = round(note_f1(truth, [n for n in found if n.pitch == pitch], 120), 2)
        print(f"Drum hits ({'triplet' if swing else 'straight'} hi-hats): F1 per drum", per)


def real(path):
    print(f"\n== {Path(path).name[:40]} ==")
    folder = separation.cached(path)
    if folder is None:
        print("Not split yet: skipped.")
        return
    stems = separation.load_stems(folder)
    song = decode(path)
    begin = time.time()
    found = analysis.tempo(song)
    other = beats.detect_beat(song)
    print(f"Tempo {found['bpm']} BPM (sure {found['confidence']}, wobble {found['beat_wobble_percent']}%); "
          f"the Mixer's older method says {other[0] if other else None}")
    harmonic = sum(a[:min(len(x) for x in stems.values())] for n, a in stems.items()
                   if n not in ("drums", *separation.DRUM_PARTS))
    key = analysis.key_and_chords(harmonic, found["beats_seconds"])
    print(f"Key {key['key']} (sure {key['confidence']}), chords in that key {key['chords_in_key_percent']}% of the time, "
          f"most used {key['most_used_chords'][:4]}")
    if "vocals" in stems:
        tune = analysis.melody(stems["vocals"][:60 * SR])
        if tune.get("most_used_notes"):
            tonic = key["key"].split()[0]
            print(f"Vocal notes most used {tune['most_used_notes']}; key's tonic {tonic} is "
                  f"{'among' if any(analysis.NAMES_SHARP.index(n) == synth.key_root(tonic) if n in analysis.NAMES_SHARP else analysis.NAMES_FLAT.index(n) == synth.key_root(tonic) for n in tune['most_used_notes'][:3]) else 'not among'} the top 3")
    grid = transcribe.Grid(found["bpm"], found["first_downbeat_seconds"])
    start, length = int(30 * SR), int(60 * SR)       # a minute from 0:30
    for part in ("bass", "vocals", "guitar", "piano", "other"):
        if part not in stems or analysis.silent(stems[part][start:start + length]):
            continue
        piece = stems[part][start:start + length]
        part_grid = transcribe.Grid(found["bpm"], found["first_downbeat_seconds"] - 30)
        got = transcribe.transcribe(piece, part if part in transcribe.RANGES else "other", part_grid)
        match = got["match"] or {}
        print(f"Copy of {part}: {len(got['notes'])} notes by {got['method']}, pitch match {match.get('pitch_match')}, "
              f"timing match {match.get('timing_match')}")
    drum_parts = {n: stems[n] for n in separation.DRUM_PARTS if n in stems}
    if drum_parts:
        notes = transcribe.drum_part(drum_parts, grid)
        print("Drum copy, hits kept on the grid:", transcribe.drum_resemblance(drum_parts, notes, grid))
    print(f"({time.time() - begin:.0f} s)")


if __name__ == "__main__":
    made_up()
    for song in sys.argv[1:]:
        real(song)
