"""Made-up humming and beatboxing with known answers, for the tests: a voice-like sound that
slides into notes, wobbles, sings off pitch, drifts flat and keeps imperfect time."""

import numpy as np
from scipy import signal

SR = 44100


def _formants(buzz):
    out = 0.35 * buzz
    for hz, width, gain in ((320, 90, 1.0), (900, 150, 0.35), (2400, 250, 0.12)):
        b, a = signal.iirpeak(hz, hz / width, fs=SR)
        out = out + gain * signal.lfilter(b, a, buzz)
    return out


def hum(notes, bpm, seed=0, cents=0, drift=0.0, vibrato=0.25, jitter=0.02, wander=0.0, slide=0.07,
        gap=0.05, noise=0.002, legato=False):
    """notes: [(start beat, beats, midi)]. drift: semitones over the whole hum. jitter: seconds.
    wander: how much the tempo moves (0.05 = 5%). Returns audio."""
    rng = np.random.default_rng(seed)
    beat = 60 / bpm
    end_beat = max(s + l for s, l, _ in notes)

    def when(b):
        return 0.4 + beat * (b + wander * end_beat / (2 * np.pi) * np.sin(2 * np.pi * b / end_beat))

    size = int((when(end_beat) + 0.6) * SR)
    pitch, level = np.full(size, np.nan), np.zeros(size)
    starts = [when(s) + (rng.normal(0, jitter) if i else 0) for i, (s, _, _) in enumerate(notes)]
    for i, (s, l, p) in enumerate(notes):
        stop = when(s + l) - (0 if legato else gap)
        if i + 1 < len(notes):
            stop = min(stop, starts[i + 1] - (0 if legato else gap))
        a, b = int(starts[i] * SR), int(max(stop, starts[i] + 0.08) * SR)
        t = np.arange(b - a) / SR
        previous = notes[i - 1][2] if legato and i else p - 1.5
        sung = p + rng.normal(0, 0.12) + cents / 100 + drift * (a / size)
        line = sung + (previous - p) * np.exp(-t / (slide / 3))
        line += vibrato * np.sin(2 * np.pi * 5.5 * t) * np.clip((t - 0.15) / 0.2, 0, 1)
        pitch[a:b] = line
        shape = np.minimum(1, t / 0.03) * np.minimum(1, (t[-1] - t) / 0.04)
        level[a:b] = np.maximum(shape, 0.8 if legato else 0) * rng.uniform(0.6, 1)
    held = np.interp(np.arange(size), np.flatnonzero(np.isfinite(pitch)), pitch[np.isfinite(pitch)])
    phase = np.cumsum(440 * 2 ** ((held - 69) / 12) / SR)
    buzz = 2 * (phase % 1) - 1
    buzz = signal.lfilter(*signal.butter(1, 700, fs=SR), buzz)
    level = signal.filtfilt(*signal.butter(1, 40, fs=SR), level)
    breath = rng.normal(0, 1, size)
    sound = _formants(buzz) * np.maximum(level, 0) + 0.01 * breath * level
    sound = 0.4 * sound / np.abs(sound).max() + noise * breath
    return sound.astype(np.float32)


def beatbox(hits, bpm, seed=0, jitter=0.012, noise=0.002):
    """hits: [(beat, "kick" | "snare" | "hat")]."""
    rng = np.random.default_rng(seed)
    beat = 60 / bpm
    out = np.zeros(int((max(b for b, _ in hits) * beat + 1.2) * SR))
    for i, (b, drum) in enumerate(hits):
        start = int((0.4 + b * beat + (rng.normal(0, jitter) if i else 0)) * SR)
        if drum == "kick":     # "boom": a lip pop, then a falling low voice
            t = np.arange(int(0.16 * SR)) / SR
            hz = rng.uniform(75, 110) + 90 * np.exp(-t * 40)
            sound = np.sin(2 * np.pi * np.cumsum(hz) / SR) * np.exp(-t * 18)
            sound += 0.25 * rng.normal(0, 1, len(t)) * np.exp(-t * 250)
        elif drum == "snare":  # "kah" / "psh": a burst in the middle of the spectrum
            t = np.arange(int(0.15 * SR)) / SR
            sos = signal.butter(2, [rng.uniform(700, 1000), rng.uniform(4000, 5500)], "bandpass", fs=SR, output="sos")
            sound = 1.3 * signal.sosfilt(sos, rng.normal(0, 1, len(t))) * np.exp(-t * 24)
        else:                  # "ts": hiss only
            t = np.arange(int(0.07 * SR)) / SR
            sos = signal.butter(4, rng.uniform(5000, 6500), "highpass", fs=SR, output="sos")
            sound = 0.5 * signal.sosfilt(sos, rng.normal(0, 1, len(t))) * np.exp(-t * 50)
        sound *= rng.uniform(0.6, 1)
        out[start:start + len(sound)] += sound
    return (0.5 * out / np.abs(out).max() + noise * rng.normal(0, 1, len(out))).astype(np.float32)
