"""Estimating a song's tempo."""

import numpy as np

from app.engine.io import SAMPLE_RATE

HOP, WINDOW = 512, 1024
RATE = SAMPLE_RATE / HOP
SLOWEST, FASTEST = 65, 190


def detect_beat(audio):
    """Return (beats per minute, time of a beat in seconds), or None if no beat stands out.

    Works on the first two minutes. Like most tempo detection it can land on
    half or double the tempo a person would tap.
    """
    mono = audio[:120 * SAMPLE_RATE].mean(axis=1)
    if len(mono) < 6 * SAMPLE_RATE or np.abs(mono).max() < 1e-3:
        return None
    frames = np.lib.stride_tricks.sliding_window_view(mono, WINDOW)[::HOP]
    levels = np.log1p(100 * np.abs(np.fft.rfft(frames * np.hanning(WINDOW).astype(np.float32))))
    # How much louder each moment is than the last: high where notes and drums start.
    onsets = np.maximum(np.diff(levels, axis=0), 0).sum(axis=1)
    around = np.convolve(onsets, np.ones(43) / 43, mode="same")
    onsets = np.maximum(onsets - around, 0)
    if onsets.sum() <= 0:
        return None

    # How well the onsets line up with themselves a beat later.
    size = 2 ** int(np.ceil(np.log2(2 * len(onsets))))
    centred = onsets - onsets.mean()
    match = np.fft.irfft(np.abs(np.fft.rfft(centred, size)) ** 2)[:len(onsets)]
    if match[0] <= 0:
        return None
    lags = np.arange(int(RATE * 60 / FASTEST), int(RATE * 60 / SLOWEST) + 2)
    preference = np.exp(-0.5 * (np.log2(60 * RATE / lags / 120) / 0.8) ** 2)
    scores = match[lags] / match[0] * preference
    best = int(np.argmax(scores))
    if scores[best] < 0.05:
        return None
    rough = 60 * RATE / lags[best]

    # Refine it by finding the steady pulse that fits the whole section best.
    times = (np.arange(len(onsets)) * HOP + WINDOW / 2 + HOP) / SAMPLE_RATE
    candidates = np.arange(rough * 0.96, rough * 1.04, 0.02)
    pulses = np.array([
        (onsets * np.exp(-2j * np.pi * bpm / 60 * times)).sum() for bpm in candidates])
    best = int(np.argmax(np.abs(pulses)))
    bpm = float(candidates[best])
    if abs(bpm - round(bpm)) < 0.06:
        bpm = float(round(bpm))
    beat = 60 / bpm
    phase = -np.angle((onsets * np.exp(-2j * np.pi / beat * times)).sum()) / (2 * np.pi) * beat
    return round(bpm, 2), round(float(phase % beat), 4)
