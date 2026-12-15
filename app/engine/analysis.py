"""Listening to audio and describing it: tempo and beats, key and chords, loudness, tone,
sections, stereo, and where two parts get in each other's way.

Every function takes stereo float audio at 44.1 kHz and returns plain numbers and lists,
ready to show or to hand to the assistant.
"""

import hashlib
import json
import math
import os
from pathlib import Path

import numpy as np
from scipy import signal

from app.engine.beats import detect_beat
from app.engine.io import SAMPLE_RATE

RATE = 22050      # most of the listening happens at half rate: nothing needed is above 11 kHz
HOP = 512
NAMES_SHARP = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
NAMES_FLAT = ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B")
FLAT_KEYS = {"F", "Bb", "Eb", "Ab", "Db", "Gb", "Dm", "Gm", "Cm", "Fm", "Bbm", "Ebm"}


# ---- helpers ----

def mono(audio):
    audio = np.asarray(audio, dtype=np.float32)
    return audio.mean(axis=1) if audio.ndim == 2 else audio


def half_rate(audio):
    import librosa
    return librosa.resample(mono(audio), orig_sr=SAMPLE_RATE, target_sr=RATE, res_type="soxr_hq")


def db(value, floor=-120.0):
    return round(max(floor, 10 * math.log10(value)) if value > 0 else floor, 1)


def silent(audio):
    return len(audio) == 0 or float(np.abs(audio).max()) < 1e-4


def note_name(pitch_class, key=None):
    names = NAMES_FLAT if key in FLAT_KEYS else NAMES_SHARP
    return names[int(pitch_class) % 12]


def midi_name(pitch, key=None):
    return f"{note_name(pitch % 12, key)}{int(pitch) // 12 - 1}"


# ---- tempo and beats ----

def onset_strength(audio_half):
    import librosa
    return librosa.onset.onset_strength(y=audio_half, sr=RATE, hop_length=HOP)


def tempo(audio):
    """BPM, how sure, the beat and bar times, and a guess at the time signature."""
    import librosa
    if silent(audio) or len(audio) < 6 * SAMPLE_RATE:
        return {"bpm": None, "note": "Too short or too quiet to find a beat."}
    found = detect_beat(audio)
    half = half_rate(audio)
    envelope = onset_strength(half)
    start = _best_relative(envelope, found[0]) if found else 120.0
    _, beats = librosa.beat.beat_track(onset_envelope=envelope, sr=RATE, hop_length=HOP,
                                       start_bpm=start, tightness=400, trim=False)
    times = librosa.frames_to_time(beats, sr=RATE, hop_length=HOP)
    if len(times) < 8:
        return {"bpm": None, "note": "No steady beat was found."}
    gaps = np.diff(times)
    index = np.arange(len(times))
    steady = float(np.polyfit(index, times, 1)[0])   # the beat length that fits all the beats best
    measured = 60 / steady
    if found and abs(measured - found[0]) / found[0] < 0.03:
        bpm = found[0]
    elif abs(measured - start) / start < 0.03:
        bpm = round(float(round(measured)) if abs(measured - round(measured)) < 0.15 else measured, 2)
    else:
        bpm = round(measured, 2)

    # How strongly the onsets repeat once a beat: 0 is no pulse, 1 is a metronome.
    lag = int(round(60 / bpm * RATE / HOP))
    centred = envelope - envelope.mean()
    pulse = float(np.dot(centred[:-lag], centred[lag:]) / max(1e-9, np.dot(centred, centred)))
    confidence = round(float(np.clip(pulse * 2.5, 0, 1)), 2)
    # How far the beats stray from a perfectly even grid (a drummer without a click drifts;
    # a programmed beat doesn't), as a share of a beat.
    line = np.polyval(np.polyfit(index, times, 1), index)
    wobble = float(np.std(times - line) / steady)

    # The first beat of each bar: where the low end hits and the harmony changes.
    low = _band_onsets(half, 30, 160)
    chroma = librosa.feature.chroma_stft(y=half, sr=RATE, hop_length=HOP)
    change = np.r_[0, np.linalg.norm(np.diff(chroma, axis=1), axis=0)]
    frames = np.clip(beats, 0, len(low) - 1)
    accent = low[frames] / (low[frames].mean() + 1e-9) + change[np.clip(beats, 0, len(change) - 1)] / (change.mean() + 1e-9)

    def contrast(size):
        means = [accent[phase::size].mean() for phase in range(size)]
        return max(means) / (np.mean(means) + 1e-9), int(np.argmax(means))

    four, phase = contrast(4)
    three, phase3 = contrast(3)
    meter = 3 if three > four * 1.12 else 4
    if meter == 3:
        phase = phase3
    bars = times[phase::meter]
    return {
        "bpm": round(float(bpm), 2), "confidence": confidence,
        "steady": wobble < 0.08, "beat_wobble_percent": round(100 * wobble, 1),
        "time_signature": f"{meter}/4",
        "first_beat_seconds": round(float(times[0]), 3),
        "first_downbeat_seconds": round(float(bars[0]), 3),
        "beat_count": int(len(times)),
        "beats_seconds": [round(float(t), 3) for t in times],
        "downbeats_seconds": [round(float(t), 3) for t in bars],
        "note": "Tempo can land on half or double what you'd tap; ask if it feels wrong.",
    }


def _best_relative(envelope, bpm):
    """A tempo guess can be off by a simple ratio (half, double, two-thirds...). Keep the related
    tempo whose beats, and the bars made of them, line up best with the hits."""
    centred = envelope - envelope.mean()
    size = 2 ** int(np.ceil(np.log2(2 * len(centred))))
    match = np.fft.irfft(np.abs(np.fft.rfft(centred, size)) ** 2)[:len(centred)]
    match /= match[0] + 1e-12
    frames_per_second = RATE / HOP

    def score(tempo):
        lag = 60 / tempo * frames_per_second
        values = [np.interp(lag * k, np.arange(len(match)), match) for k in (1, 2, 4)]
        liking = np.exp(-0.5 * (np.log2(tempo / 115) / 1.0) ** 2)   # a gentle pull towards common tempos
        return np.mean(values) * (0.75 + 0.25 * liking)

    options = [bpm * r for r in (1, 1.5, 2 / 3) if 60 <= bpm * r <= 200]   # half and double are left to detect_beat
    best = max(options, key=score)
    return round(best, 2) if score(best) > 1.15 * score(bpm) else bpm


def _band_onsets(audio_half, low_hz, high_hz):
    spectrum = np.abs(np.fft.rfft(
        np.lib.stride_tricks.sliding_window_view(np.r_[np.zeros(1024), audio_half, np.zeros(1024)], 2048)[::HOP]
        * np.hanning(2048).astype(np.float32), axis=1))
    freqs = np.fft.rfftfreq(2048, 1 / RATE)
    band = np.log1p(100 * spectrum[:, (freqs >= low_hz) & (freqs < high_hz)]).sum(axis=1)
    return np.maximum(np.diff(band, prepend=band[0]), 0)


# ---- key and chords ----

# Krumhansl-Kessler key profiles: how well each note fits a key, from listening tests.
MAJOR_PROFILE = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR_PROFILE = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
CHORD_SHAPES = {"": (0, 4, 7), "m": (0, 3, 7), "7": (0, 4, 7, 10), "dim": (0, 3, 6)}
MAJOR_STEPS = (0, 2, 4, 5, 7, 9, 11)
MINOR_STEPS = (0, 2, 3, 5, 7, 8, 10)


def _chroma(audio_half):
    import librosa
    return librosa.feature.chroma_cqt(y=audio_half, sr=RATE, hop_length=HOP, bins_per_octave=36,
                                      n_octaves=6, fmin=librosa.note_to_hz("C1"))


def _bass_profile(audio_half):
    """How much each note is played in the bass (C1 to C3)."""
    import librosa
    low = np.abs(librosa.cqt(audio_half, sr=RATE, hop_length=2048, fmin=librosa.note_to_hz("C1"),
                             n_bins=24, bins_per_octave=12)) ** 2
    return low.sum(axis=1).reshape(2, 12).sum(axis=0)


def _key_scores(profile):
    """Correlation of a 12-note profile with every key: rows major then minor, by tonic."""
    scores = np.zeros((2, 12))
    for tonic in range(12):
        for row, template in enumerate((MAJOR_PROFILE, MINOR_PROFILE)):
            scores[row, tonic] = np.corrcoef(profile, np.roll(template, tonic))[0, 1]
    return scores


def key_name(tonic, minor):
    flat = NAMES_FLAT[tonic] + ("m" if minor else "")
    names = NAMES_FLAT if flat in FLAT_KEYS else NAMES_SHARP
    return f"{names[tonic]} {'minor' if minor else 'major'}"


def _chord_templates():
    names, templates = [], []
    for root in range(12):
        for kind, steps in CHORD_SHAPES.items():
            template = np.zeros(12)
            for number, step in enumerate(steps):
                template[(root + step) % 12] = 1.0 if number < 3 else 0.6
            names.append((root, kind))
            templates.append(template / np.linalg.norm(template))
    return names, np.array(templates)


def _viterbi(likelihood, stay):
    """The most likely chord at each beat, preferring to keep a chord for a while."""
    states, steps = likelihood.shape
    log_stay, log_move = math.log(stay), math.log((1 - stay) / (states - 1))
    score = np.log(likelihood[:, 0] + 1e-12)
    back = np.zeros((states, steps), dtype=np.int32)
    for step in range(1, steps):
        best = int(np.argmax(score))
        moved = score[best] + log_move
        kept = score + log_stay
        back[:, step] = np.where(kept >= moved, np.arange(states), best)
        score = np.maximum(kept, moved) + np.log(likelihood[:, step] + 1e-12)
    path = [int(np.argmax(score))]
    for step in range(steps - 1, 0, -1):
        path.append(int(back[path[-1], step]))
    return path[::-1]


def key_and_chords(audio, beats=None):
    """The key, how sure, other close keys, and the chords beat by beat."""
    import librosa
    if silent(audio):
        return {"key": None, "note": "The audio is silent."}
    half = half_rate(audio)
    chroma = _chroma(half)
    energy = librosa.feature.rms(y=half, hop_length=HOP)[0][:chroma.shape[1]]
    weights = energy / (energy.sum() + 1e-12)
    profile = (chroma[:, :len(weights)] * weights).sum(axis=1)
    scores = _key_scores(profile)

    if beats is None:
        beats = tempo(audio).get("beats_seconds") or []
    frames = librosa.time_to_frames(np.asarray(beats), sr=RATE, hop_length=HOP) if len(beats) else None
    if frames is None or len(frames) < 4:
        frames = np.arange(0, chroma.shape[1], int(0.5 * RATE / HOP))
    frames = np.unique(np.clip(frames, 0, chroma.shape[1] - 1))
    synced = librosa.util.sync(chroma, frames, aggregate=np.median)
    loud = librosa.util.sync(energy[None, :], frames, aggregate=np.mean)[0]
    edges = librosa.frames_to_time(np.r_[0, frames, chroma.shape[1]], sr=RATE, hop_length=HOP)

    names, templates = _chord_templates()
    norms = np.linalg.norm(synced, axis=0) + 1e-9
    match = templates @ (synced / norms)                        # cosine similarity, chords x beats
    quiet = loud < 0.05 * (np.percentile(loud, 95) + 1e-12)

    # The key gently favours chords that belong to it, and the chords then settle major vs minor.
    best = np.unravel_index(np.argmax(scores), scores.shape)
    tonic, minor = int(best[1]), bool(best[0])
    steps = MINOR_STEPS if minor else MAJOR_STEPS
    belongs = np.array([((root - tonic) % 12) in steps for root, _ in names])
    likelihood = np.exp(12 * (match + 0.04 * belongs[:, None]))
    likelihood = np.vstack([likelihood, np.full(likelihood.shape[1], math.exp(12 * 0.55))])
    likelihood[:-1, quiet] *= 1e-3
    likelihood /= likelihood.sum(axis=0, keepdims=True)
    path = _viterbi(likelihood, stay=0.85)

    seconds_on = np.zeros(len(names))
    for step, state in enumerate(path):
        if state < len(names):
            seconds_on[state] += edges[step + 1] - edges[step]
    # Relative major and minor share their notes (C major and A minor). What decides is which
    # one feels like home: the chord heard most, the bass note heard most, and the first and
    # last chords.
    relative = (tonic + (3 if minor else 9)) % 12
    home_chord = "m" if minor else ""
    other_chord = "" if minor else "m"

    def time_on(root, kind):
        return sum(seconds_on[i] for i, (r, k) in enumerate(names) if r == root and k in (kind, "7"))

    played = [names[s] for s in path if s < len(names)]
    bass = _bass_profile(half)
    votes = 0.0
    votes += np.clip((time_on(relative, other_chord) - time_on(tonic, home_chord)) / (seconds_on.sum() + 1e-9) * 4, -1, 1)
    votes += np.clip((bass[relative] - bass[tonic]) / (bass.max() + 1e-9) * 2, -1, 1)
    if played:
        votes += 0.5 * ((played[0][0] == relative) - (played[0][0] == tonic))
        votes += 0.5 * ((played[-1][0] == relative) - (played[-1][0] == tonic))
    if votes > 0.5 and scores[int(not minor), relative] > scores.max() - 0.2:
        tonic, minor = relative, not minor
    key = key_name(tonic, minor)
    short = NAMES_FLAT[tonic] + ("m" if minor else "")

    order = np.argsort(scores.ravel())[::-1]
    flat = scores.ravel()
    others = [{"key": key_name(int(i % 12), bool(i // 12)), "fit": round(float(flat[i]), 2)} for i in order[:4]]
    margin = float(flat[order[0]] - flat[order[1]])
    confidence = round(float(np.clip(0.3 + 3.5 * margin, 0, 1) * np.clip(flat[order[0]] / 0.75, 0, 1)), 2)

    chords = []
    for step, state in enumerate(path):
        name = "N" if state == len(names) else note_name(names[state][0], short) + names[state][1]
        start, end = float(edges[step]), float(edges[step + 1])
        if chords and chords[-1]["chord"] == name:
            chords[-1]["end"] = round(end, 2)
        else:
            chords.append({"chord": name, "start": round(start, 2), "end": round(end, 2)})
    chords = [c for c in chords if c["end"] - c["start"] > 0.15 or c["chord"] == "N"]
    in_key = sum(c["end"] - c["start"] for c in chords if c["chord"] != "N" and _in_key(c["chord"], tonic, minor))
    played = sum(c["end"] - c["start"] for c in chords if c["chord"] != "N") or 1
    return {
        "key": key, "confidence": confidence, "close_keys": others[1:],
        "chords": chords,
        "most_used_chords": _most_used(chords),
        "progression": _progression(chords),
        "chords_in_key_percent": round(100 * in_key / played),
        "note": "Chords are named from the strongest notes; extended chords (9ths, sus) show as their nearest triad or 7th.",
    }


def _parse_chord(name):
    for size in (2, 1):
        root = name[:size]
        if root in NAMES_SHARP or root in NAMES_FLAT:
            pc = (NAMES_SHARP.index(root) if root in NAMES_SHARP else NAMES_FLAT.index(root))
            return pc, name[size:]
    return None, None


def _in_key(name, tonic, minor):
    root, kind = _parse_chord(name)
    if root is None:
        return False
    steps = MINOR_STEPS if minor else MAJOR_STEPS
    notes = {(root + s) % 12 for s in CHORD_SHAPES.get(kind, (0, 4, 7))[:3]}
    return notes <= {(tonic + s) % 12 for s in steps} | ({(tonic + 11) % 12} if minor else set())


def _most_used(chords):
    totals = {}
    for chord in chords:
        if chord["chord"] != "N":
            totals[chord["chord"]] = totals.get(chord["chord"], 0) + chord["end"] - chord["start"]
    return [name for name, _ in sorted(totals.items(), key=lambda item: -item[1])[:6]]


def _progression(chords):
    """The four-chord loop that comes round most often, if there is one."""
    names = [c["chord"] for c in chords if c["chord"] != "N"]
    counts = {}
    for size in (4, 3, 2):
        for i in range(len(names) - size + 1):
            loop = tuple(names[i:i + size])
            if len(set(loop)) == size:
                counts[loop] = counts.get(loop, 0) + 1
        if counts and max(counts.values()) >= 3:
            loop = max(counts, key=counts.get)
            return {"chords": list(loop), "times_heard": counts[loop]}
    return None


# ---- loudness ----

def _biquad_shelf(rate, gain_db, q, freq):
    a = 10 ** (gain_db / 40)
    w = 2 * math.pi * freq / rate
    alpha = math.sin(w) / (2 * q)
    cos = math.cos(w)
    b = [a * ((a + 1) + (a - 1) * cos + 2 * math.sqrt(a) * alpha), -2 * a * ((a - 1) + (a + 1) * cos),
         a * ((a + 1) + (a - 1) * cos - 2 * math.sqrt(a) * alpha)]
    den = [(a + 1) - (a - 1) * cos + 2 * math.sqrt(a) * alpha, 2 * ((a - 1) - (a + 1) * cos),
           (a + 1) - (a - 1) * cos - 2 * math.sqrt(a) * alpha]
    return np.array(b) / den[0], np.array(den) / den[0]


def _biquad_highpass(rate, q, freq):
    w = 2 * math.pi * freq / rate
    alpha = math.sin(w) / (2 * q)
    cos = math.cos(w)
    b = [(1 + cos) / 2, -(1 + cos), (1 + cos) / 2]
    den = [1 + alpha, -2 * cos, 1 - alpha]
    return np.array(b) / den[0], np.array(den) / den[0]


def k_weighted(audio, rate=SAMPLE_RATE):
    """The ITU-R BS.1770 'K' filter: roughly how loud each pitch range sounds to us."""
    stereo = np.atleast_2d(np.asarray(audio, dtype=np.float64).T).T
    b1, a1 = _biquad_shelf(rate, 4.0, 1 / math.sqrt(2), 1500.0)
    b2, a2 = _biquad_highpass(rate, 0.5, 38.0)
    return signal.lfilter(b2, a2, signal.lfilter(b1, a1, stereo, axis=0), axis=0)


def _block_loudness(weighted, seconds, step):
    size, hop = int(seconds * SAMPLE_RATE), int(step * SAMPLE_RATE)
    if len(weighted) < size:
        return np.array([])
    power = (weighted ** 2).sum(axis=1)       # left and right count equally
    total = np.r_[0, np.cumsum(power)]
    starts = np.arange(0, len(weighted) - size + 1, hop)
    return (total[starts + size] - total[starts]) / size


def lufs(blocks):
    """Integrated loudness from 400 ms block powers, with the absolute and relative gates."""
    blocks = blocks[blocks > 10 ** ((-70 + 0.691) / 10)]
    if not len(blocks):
        return None
    relative = blocks.mean() * 10 ** (-10 / 10)
    blocks = blocks[blocks > relative]
    return -0.691 + 10 * math.log10(blocks.mean())


def loudness(audio):
    """Integrated loudness (LUFS), the loudest moments, true peak, dynamics and clipping."""
    audio = np.atleast_2d(np.asarray(audio, dtype=np.float32).T).T
    if silent(audio):
        return {"integrated_lufs": None, "note": "The audio is silent."}
    weighted = k_weighted(audio)
    momentary = _block_loudness(weighted, 0.4, 0.1)
    integrated = lufs(momentary)
    short = _block_loudness(weighted, 3.0, 0.5)
    short_lufs = -0.691 + 10 * np.log10(np.maximum(short, 1e-12))
    gated = short_lufs[short_lufs > -70]
    if integrated is not None and len(gated):
        gated = gated[gated > integrated - 20]
    loudness_range = float(np.percentile(gated, 95) - np.percentile(gated, 10)) if len(gated) > 2 else 0.0

    oversampled = signal.resample_poly(audio, 4, 1, axis=0)
    true_peak = float(np.abs(oversampled).max())
    sample_peak = float(np.abs(audio).max())
    rms = float(np.sqrt((audio.astype(np.float64) ** 2).mean()))

    hot = np.abs(audio).max(axis=1) >= 0.999
    starts = np.flatnonzero(np.diff(np.r_[0, hot.astype(np.int8)]) == 1)
    ends = np.flatnonzero(np.diff(np.r_[hot.astype(np.int8), 0]) == -1)
    runs = [(s, e) for s, e in zip(starts, ends) if e - s >= 2]
    result = {
        "integrated_lufs": round(integrated, 1) if integrated is not None else None,
        "loudest_3s_lufs": round(float(short_lufs.max()), 1) if len(short) else None,
        "loudness_range_lu": round(loudness_range, 1),
        "true_peak_dbtp": round(20 * math.log10(max(true_peak, 1e-9)), 1),
        "sample_peak_dbfs": round(20 * math.log10(max(sample_peak, 1e-9)), 1),
        "rms_dbfs": round(20 * math.log10(max(rms, 1e-9)), 1),
        "crest_factor_db": round(20 * math.log10(max(sample_peak, 1e-9) / max(rms, 1e-9)), 1),
        "clipped_spots": len(runs),
        "clipped_at_seconds": [round(s / SAMPLE_RATE, 2) for s, _ in runs[:10]],
    }
    notes = []
    if integrated is not None:
        notes.append(f"Spotify and YouTube play songs at about -14 LUFS, so this would be turned "
                     f"{'down' if integrated > -14 else 'up'} by about {abs(integrated + 14):.0f} dB there.")
    if true_peak > 10 ** (-1 / 20):
        notes.append("The true peak is above -1 dBTP, which can distort after MP3 or streaming conversion.")
    if runs:
        notes.append(f"{len(runs)} spot{'s' if len(runs) != 1 else ''} hit full scale and may be clipped.")
    if result["crest_factor_db"] < 8:
        notes.append("Very squashed: little difference between the peaks and the average level.")
    result["notes"] = notes
    return result


# ---- tone (the spectrum) ----

BANDS = (("sub", 20, 60), ("bass", 60, 250), ("low_mid", 250, 500), ("mid", 500, 2000),
         ("high_mid", 2000, 4000), ("presence", 4000, 6000), ("air", 6000, 20000))

# Each band's level against the whole song (dB) in a typical finished mix, as mean and spread.
# A rough reference: a gently falling (pinkish) balance, checked against four released songs.
# Styles differ a lot, so only clear departures are pointed out.
TYPICAL = {"sub": (-15.0, 8.0), "bass": (-4.0, 2.5), "low_mid": (-9.5, 3.0), "mid": (-8.5, 3.0),
           "high_mid": (-18.0, 4.0), "presence": (-26.0, 5.0), "air": (-28.0, 6.0)}


def average_spectrum(audio, size=8192):
    data = mono(audio)
    if len(data) < size:
        data = np.pad(data, (0, size - len(data)))
    freqs, power = signal.welch(data, SAMPLE_RATE, nperseg=size, noverlap=size // 2, window="hann")
    return freqs, power


def spectrum(audio, judge=True):
    """How much of the sound is in each range, from sub-bass to air, and what that suggests."""
    if silent(audio):
        return {"bands": None, "note": "The audio is silent."}
    freqs, power = average_spectrum(audio)
    total = power[(freqs >= 20) & (freqs < 20000)].sum()
    bands = {}
    for name, low, high in BANDS:
        share = power[(freqs >= low) & (freqs < high)].sum() / total
        bands[name] = {"hz": f"{low}-{high}", "db": db(share), "percent": round(100 * share, 1)}
    audible = (freqs >= 20) & (freqs < 20000)
    centroid = float((freqs[audible] * power[audible]).sum() / power[audible].sum())

    # The overall slope, in dB per octave, from 1/3-octave levels between 60 Hz and 10 kHz.
    centres = 1000 * 2 ** (np.arange(-14, 11) / 3)
    levels = [10 * np.log10(power[(freqs >= c / 2 ** (1 / 6)) & (freqs < c * 2 ** (1 / 6))].sum() + 1e-20)
              for c in centres]
    slope = float(np.polyfit(np.log2(centres), levels, 1)[0])
    result = {"bands": bands, "brightness_hz": round(centroid), "tilt_db_per_octave": round(slope, 1)}
    if judge:
        result["compared_to_typical_mix"] = {
            name: round(bands[name]["db"] - TYPICAL[name][0], 1) for name in TYPICAL}
        result["notes"] = _tone_notes(bands)
    return result


def _tone_notes(bands):
    def off(name):
        mean, spread = TYPICAL[name]
        return (bands[name]["db"] - mean) / spread

    notes = []
    if off("low_mid") > 1.0:
        notes.append("Muddy: a lot of 250-500 Hz. A small cut there often clears it up.")
    if off("bass") + off("sub") > 2.0:
        notes.append("Bass-heavy or boomy compared with most finished songs.")
    if off("bass") + off("sub") < -2.0:
        notes.append("Thin: less bass than most finished songs.")
    if off("high_mid") + off("presence") > 2.0:
        notes.append("Harsh or edgy: strong 2-6 kHz. It can tire the ears when loud.")
    if off("air") < -1.0 and off("presence") < -0.5:
        notes.append("Dull or dark: not much above 6 kHz. A high shelf boost adds air.")
    if off("air") > 1.2:
        notes.append("Very bright on top; watch for hiss or sharp 's' sounds.")
    if not notes:
        notes.append("The tonal balance is within the usual range of finished songs.")
    return notes


# ---- sections ----

def sections(audio, beats=None, downbeats=None):
    """Where the song changes, which parts repeat, and a guess at what each part is."""
    import librosa
    if silent(audio) or len(audio) < 20 * SAMPLE_RATE:
        return {"sections": [], "pattern": "", "note": "Too short to find sections."}
    half = half_rate(audio)
    if beats is None:
        found = tempo(audio)
        beats, downbeats = found.get("beats_seconds") or [], found.get("downbeats_seconds") or []
    if len(beats) < 32:
        beats = list(np.arange(0, len(half) / RATE, 0.5))
        downbeats = beats[::4]
    frames = np.unique(librosa.time_to_frames(np.asarray(beats), sr=RATE, hop_length=HOP))
    chroma = librosa.feature.chroma_stft(y=half, sr=RATE, hop_length=HOP)
    timbre = librosa.feature.mfcc(y=half, sr=RATE, hop_length=HOP, n_mfcc=13)[1:]
    energy = librosa.feature.rms(y=half, hop_length=HOP)
    count = min(chroma.shape[1], timbre.shape[1], energy.shape[1])
    frames = frames[frames < count]
    chroma = librosa.util.sync(chroma[:, :count], frames, aggregate=np.median)
    timbre = librosa.util.sync(timbre[:, :count], frames)
    loud = librosa.util.sync(energy[:, :count], frames)[0]
    def standard(rows):  # every feature measured against its own usual value, so changes stand out
        return (rows - rows.mean(axis=1, keepdims=True)) / (rows.std(axis=1, keepdims=True) + 1e-9)

    chroma_n = chroma / (np.linalg.norm(chroma, axis=0) + 1e-9)
    features = np.vstack([standard(chroma_n) / math.sqrt(12), standard(timbre) / math.sqrt(12),
                          1.5 * standard(np.log(loud + 1e-6)[None, :])])
    features = features / (np.linalg.norm(features, axis=0) + 1e-9)
    similar = features.T @ features

    # A change shows as a checkerboard in the similarity matrix: alike before, alike after.
    size = 16
    taper = signal.windows.gaussian(2 * size, size / 2)
    kernel = np.outer(taper, taper) * np.sign(np.outer(np.r_[-np.ones(size), np.ones(size)],
                                                       np.r_[-np.ones(size), np.ones(size)]))
    padded = np.pad(similar, size, mode="constant")
    novelty = np.array([(padded[i:i + 2 * size, i:i + 2 * size] * kernel).sum() for i in range(len(similar))])
    novelty = np.ascontiguousarray(np.maximum(novelty, 0), dtype=np.float64)
    peaks = librosa.util.peak_pick(novelty, pre_max=8, post_max=8, pre_avg=16, post_avg=16,
                                   delta=float(0.05 * (novelty.max() + 1e-9)), wait=16)
    edges = sorted({0, *[int(p) for p in peaks if 8 <= p <= len(similar) - 8], len(similar)})

    times = librosa.frames_to_time(np.r_[0, frames, count], sr=RATE, hop_length=HOP)
    bar_times = np.asarray(downbeats if downbeats else beats[::4])

    def snap(beat_index):
        moment = times[min(beat_index, len(times) - 1)]
        if len(bar_times) and beat_index not in (0, len(similar)):
            nearest = bar_times[np.argmin(np.abs(bar_times - moment))]
            if abs(nearest - moment) < 1.2:
                return float(nearest)
        return float(moment)

    parts = []
    for first, last in zip(edges[:-1], edges[1:]):
        mean = features[:, first:last].mean(axis=1)
        parts.append({"start": snap(first), "end": snap(last), "vector": mean / (np.linalg.norm(mean) + 1e-9),
                      "energy": float(loud[first:last].mean())})
    parts[-1]["end"] = float(len(half) / RATE)

    letters = _group(parts, similar, edges)

    loudest = max(p["energy"] for p in parts)
    counts = {letter: letters.count(letter) for letter in letters}
    energy_of = {letter: np.mean([p["energy"] for p, l in zip(parts, letters) if l == letter]) for letter in counts}
    repeated = [l for l in counts if counts[l] > 1]
    chorus = max(repeated, key=lambda l: energy_of[l]) if repeated else None
    result = []
    for number, (part, letter) in enumerate(zip(parts, letters)):
        if letter == chorus:
            guess = "chorus-like (loud, comes back)"
        elif letter in repeated:
            guess = "verse-like (comes back)"
        elif number == 0 and part["energy"] < 0.7 * loudest:
            guess = "intro"
        elif number == len(parts) - 1 and part["energy"] < 0.7 * loudest:
            guess = "outro"
        else:
            guess = "bridge or one-off part"
        bars = (part["end"] - part["start"]) / (4 * 60 / _bpm_from(beats))
        result.append({"start": round(part["start"], 2), "end": round(part["end"], 2),
                       "bars": round(bars, 1), "label": letter, "guess": guess,
                       "energy_db": round(20 * math.log10(part["energy"] / loudest + 1e-9), 1)})
    return {"sections": result, "pattern": "".join(letters),
            "note": "Sections are found from changes in sound and harmony; names are guesses."}


def _group(parts, similar, edges):
    """Give parts that sound alike the same letter. Two parts are alike when their beats
    resemble each other much more than the song's beats resemble each other in general."""
    from scipy.cluster.hierarchy import fcluster, linkage
    count = len(parts)
    if count < 3:
        return list("AB"[:count])
    typical, high = np.percentile(similar, 50), np.percentile(similar, 95)
    distance = np.zeros((count, count))
    for i in range(count):
        for j in range(i + 1, count):
            block = similar[edges[i]:edges[i + 1], edges[j]:edges[j + 1]]
            # the best-lined-up diagonal: a repeat plays the same thing beat for beat
            size = min(block.shape)
            along = max(np.mean(np.diagonal(block, offset)) for offset in range(-2, 3) if abs(offset) < size) \
                if size > 2 else block.mean()
            alike = np.clip((along - typical) / (high - typical + 1e-9), 0, 1)
            distance[i, j] = distance[j, i] = 1 - alike
    tree = linkage(distance[np.triu_indices(count, 1)], method="average")
    groups = fcluster(tree, t=0.55, criterion="distance")
    letters, names = [], {}
    for group in groups:
        if group not in names:
            names[group] = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"[min(25, len(names))]
        letters.append(names[group])
    return letters


def _bpm_from(beats):
    gaps = np.diff(beats)
    return 60 / float(np.median(gaps)) if len(gaps) else 120.0


# ---- stereo ----

def stereo(audio):
    """How wide the sound is, whether left and right agree, and what mono playback loses."""
    audio = np.asarray(audio, dtype=np.float64)
    if audio.ndim != 2 or silent(audio):
        return {"note": "The audio is mono or silent."}
    left, right = audio[:, 0], audio[:, 1]
    mid, side = (left + right) / 2, (left - right) / 2
    corr = float((left * right).sum() / math.sqrt((left ** 2).sum() * (right ** 2).sum() + 1e-20))
    width = float((side ** 2).sum() / ((mid ** 2).sum() + (side ** 2).sum() + 1e-20))
    stereo_power = ((left ** 2 + right ** 2) / 2).mean()
    mono_power = (mid ** 2).mean()
    b, a = signal.butter(4, 150, "low", fs=SAMPLE_RATE)
    low = signal.lfilter(b, a, audio, axis=0)
    low_corr = float((low[:, 0] * low[:, 1]).sum() / math.sqrt((low[:, 0] ** 2).sum() * (low[:, 1] ** 2).sum() + 1e-20))
    balance = 10 * math.log10(((left ** 2).mean() + 1e-20) / ((right ** 2).mean() + 1e-20))
    notes = []
    if corr > 0.97:
        notes.append("Nearly mono: left and right are almost the same.")
    elif width > 0.35:
        notes.append("Very wide.")
    if corr < 0.2:
        notes.append("Left and right partly cancel; it may sound hollow or thin in mono.")
    if low_corr < 0.6:
        notes.append("The bass is spread wide; on phones and club systems (mono) it can lose punch.")
    if abs(balance) > 1.5:
        notes.append(f"Leans to the {'left' if balance > 0 else 'right'} by {abs(balance):.1f} dB.")
    return {"correlation": round(corr, 2), "width_percent": round(100 * width),
            "mono_change_db": db(mono_power / stereo_power) if stereo_power > 0 else None,
            "bass_correlation": round(low_corr, 2), "balance_db_left_minus_right": round(balance, 1),
            "notes": notes or ["Healthy stereo: wide enough, and safe in mono."]}


# ---- two parts against each other ----

def third_octaves(low=31.5, high=16000):
    centres = 1000 * 2 ** (np.arange(-15, 15) / 3)
    return centres[(centres >= low) & (centres <= high)]


def _band_levels(audio, centres, size=4096):
    data = mono(audio)
    frames = np.lib.stride_tricks.sliding_window_view(np.r_[data, np.zeros(size)], size)[::size // 2]
    power = np.abs(np.fft.rfft(frames * np.hanning(size).astype(np.float32), axis=1)) ** 2
    freqs = np.fft.rfftfreq(size, 1 / SAMPLE_RATE)
    rows = [power[:, (freqs >= c / 2 ** (1 / 6)) & (freqs < c * 2 ** (1 / 6))].sum(axis=1) for c in centres]
    return 10 * np.log10(np.array(rows) + 1e-12)              # bands x frames


def clash(first, second, first_name="first", second_name="second"):
    """Where two parts play the same frequencies at the same time, and which to cut."""
    length = min(len(first), len(second))
    if silent(first[:length]) or silent(second[:length]):
        return {"clashes": [], "note": "One of them is silent here."}
    centres = third_octaves()
    a, b = _band_levels(first[:length], centres), _band_levels(second[:length], centres)
    peak_a, peak_b = a.max(), b.max()
    results = []
    for band, centre in enumerate(centres):
        on_a = a[band] > max(peak_a - 40, np.percentile(a[band], 90) - 12)
        on_b = b[band] > max(peak_b - 40, np.percentile(b[band], 90) - 12)
        shorter = min(on_a.sum(), on_b.sum())
        if not shorter:
            continue
        together = (on_a & on_b).sum() / shorter     # of the moments the briefer one plays, how many overlap
        # the louder one covers the quieter one, so a level gap only softens the clash
        close = np.clip(1 - np.abs(a[band][on_a & on_b] - b[band][on_a & on_b]).mean() / 30, 0.2, 1) if (on_a & on_b).any() else 0
        weight_a = np.percentile(a[band], 90) - peak_a      # how much this band matters to each
        weight_b = np.percentile(b[band], 90) - peak_b
        severity = float(together * close * np.clip(1 + min(weight_a, weight_b) / 24, 0, 1))
        results.append((severity, centre, weight_a, weight_b))
    results.sort(reverse=True)
    clashes, used = [], []
    for severity, centre, weight_a, weight_b in results:
        if severity < 0.12 or any(abs(math.log2(centre / u)) < 0.7 for u in used):
            continue
        used.append(centre)
        cut = first_name if weight_a < weight_b else second_name
        keep = second_name if cut == first_name else first_name
        clashes.append({"hz": round(float(centre)), "severity": round(severity, 2),
                        "suggestion": f"Cut {cut} by 2-4 dB around {centre:.0f} Hz; that range matters more to {keep}."})
        if len(clashes) == 4:
            break
    note = "No strong clash: they mostly use different frequencies or play at different times."
    if clashes:
        note = "They compete in these ranges. Cutting one of them there lets both be heard."
        if clashes[0]["hz"] < 150:
            note += " Low-end clashes (kick and bass) are often fixed by turning the bass down a little on each kick."
    return {"clashes": clashes, "note": note}


# ---- what plays ----

def instruments(audio):
    from app.engine import instruments as detector
    if not detector.is_ready():
        return {"error": "The instrument detector's model isn't downloaded (see the README)."}
    heard = detector.listen(audio)
    return {"heard": {name: round(float(score), 2) for name, score in sorted(heard.items(), key=lambda i: -i[1])},
            "note": "0 to 1: how sure it is that each instrument plays somewhere in this audio."}


# ---- melody ----

def melody(audio, low="C2", high="C7", bpm=None, key=None):
    """The main pitch over time, as notes: for a voice, a lead or a bassline (one note at a time)."""
    import librosa
    half = half_rate(audio)
    if silent(audio):
        return {"notes": [], "note": "The audio is silent."}
    hop = 256
    f0, voiced, _ = librosa.pyin(half, fmin=librosa.note_to_hz(low), fmax=librosa.note_to_hz(high),
                                 sr=RATE, hop_length=hop, frame_length=2048)
    attacks = librosa.onset.onset_detect(y=half, sr=RATE, hop_length=hop, units="time", backtrack=True)
    notes = split_at(contour_notes(f0, voiced, hop / RATE), attacks)
    if not notes:
        return {"notes": [], "note": "No clear melody was found."}
    pitches = [n["pitch"] for n in notes]
    counts = np.bincount(np.array(pitches) % 12, minlength=12)
    beat = 60 / bpm if bpm else None
    shown = [{"start": round(n["start"], 2), "seconds": round(n["length"], 2), "note": midi_name(n["pitch"], key),
              **({"beat": round(n["start"] / beat, 2)} if beat else {})} for n in notes[:80]]
    return {"note_count": len(notes), "lowest": midi_name(min(pitches), key), "highest": midi_name(max(pitches), key),
            "most_used_notes": [note_name(i, key) for i in np.argsort(counts)[::-1][:5] if counts[i]],
            "notes": shown, "shown": len(shown)}


def split_at(notes, attacks, gap=0.06):
    """A pitch line can't hear the same note played twice in a row: split where a new attack is."""
    result = []
    for note in notes:
        inside = [a for a in attacks if note["start"] + gap < a < note["end"] - gap]
        edges = [note["start"], *inside, note["end"]]
        for start, end in zip(edges[:-1], edges[1:]):
            result.append({**note, "start": start, "end": end, "length": end - start})
    return result


def contour_notes(f0, voiced, step, shortest=0.07):
    """Turn a pitch line into notes: steady stretches of one semitone become one note."""
    midi = np.where(voiced & np.isfinite(f0), 69 + 12 * np.log2(np.where(np.isfinite(f0), f0, 440) / 440), np.nan)
    if np.isfinite(midi).sum() == 0:
        return []
    filled = np.copy(midi)
    smooth = signal.medfilt(np.nan_to_num(filled, nan=0.0), 5)
    rounded = np.where(np.isfinite(midi), np.round(smooth), -1).astype(int)
    notes, start = [], None
    for i in range(len(rounded) + 1):
        value = rounded[i] if i < len(rounded) else -1
        if start is not None and value != rounded[start]:
            length = (i - start) * step
            if length >= shortest and rounded[start] > 0:
                if notes and notes[-1]["pitch"] == rounded[start] and start * step - notes[-1]["end"] < 0.05:
                    notes[-1]["end"] = i * step
                    notes[-1]["length"] = notes[-1]["end"] - notes[-1]["start"]
                else:
                    notes.append({"start": start * step, "end": i * step, "length": length, "pitch": int(rounded[start])})
            start = None
        if start is None and value > 0:
            start = i
    return notes


# ---- remembering results ----

def cache_folder():
    from app.engine.project import PROJECTS
    return PROJECTS / "analysis"


def remembered(identity, work):
    """Run `work` once for this identity (any JSON-able description of the audio and the
    question), keeping the answer on disk so the next time is instant."""
    text = json.dumps(identity, sort_keys=True, default=str)
    name = hashlib.sha1(text.encode()).hexdigest()[:24]
    path = cache_folder() / f"{name}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    saved = json.dumps(work(), default=_plain)
    result = json.loads(saved)       # the same plain form as when read back later
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(".partial")
        partial.write_text(saved, encoding="utf-8")
        os.replace(partial, path)
    except OSError:
        pass
    return result


def _plain(value):
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    raise TypeError(f"{type(value).__name__} can't be saved")


def file_identity(path):
    path = Path(path)
    stat = path.stat()
    return [str(path.resolve()), stat.st_size, int(stat.st_mtime)]


def overview(audio, harmonic=None):
    """Everything at a glance, for the Analyze panel: tempo, key and chords, loudness, tone,
    stereo and sections."""
    beat = tempo(audio)
    keys = key_and_chords(harmonic if harmonic is not None else audio, beat.get("beats_seconds"))
    parts = sections(audio, beat.get("beats_seconds"), beat.get("downbeats_seconds")) \
        if beat.get("bpm") else sections(audio)
    return {"length_seconds": round(len(audio) / SAMPLE_RATE, 2), "tempo": beat, "key": keys,
            "loudness": loudness(audio), "tone": spectrum(audio), "stereo": stereo(audio),
            "sections": parts}
