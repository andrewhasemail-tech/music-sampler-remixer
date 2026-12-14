"""Effects for a single stem or mixer track."""

from dataclasses import dataclass

import numpy as np
from pedalboard import Gain, HighShelfFilter, LowShelfFilter, Pedalboard, Reverb, time_stretch

from app.engine.io import SAMPLE_RATE

FADE = int(0.005 * SAMPLE_RATE)  # short fades stop clicks at trim and loop edges
LOW_HZ, HIGH_HZ = 200, 4000      # where the low and high EQ shelves start


@dataclass(frozen=True)
class StemSettings:
    gain_db: float = 0.0
    pitch: float = 0.0        # semitones
    tempo: float = 1.0        # 1.5 is 50% faster
    low_db: float = 0.0
    high_db: float = 0.0
    reverb: float = 0.0       # 0 to 1
    trim_start: float = 0.0   # seconds in the original song
    trim_end: float = 0.0     # 0 means the end of the song
    loop: bool = False

    @property
    def stretched(self):
        return self.pitch != 0 or self.tempo != 1.0


def reverb_levels(amount):
    """Reverb's own dry level doubles the signal, so half of it is unchanged."""
    return {"wet_level": 0.4 * amount, "dry_level": 0.5 * (1.0 - 0.4 * amount)}


def trim_and_loop(audio, settings):
    """Keep only the chosen section.

    It stays at its place in the song with silence around it. With loop on, it
    repeats through the whole song, still lined up with where it came from.
    """
    total = len(audio)
    start = min(int(settings.trim_start * SAMPLE_RATE), total)
    end = min(int(settings.trim_end * SAMPLE_RATE), total) if settings.trim_end > 0 else total
    if (start == 0 and end == total) or end - start < 2 * FADE:
        return audio

    section = audio[start:end].copy()
    ramp = np.linspace(0, 1, FADE, dtype=np.float32)[:, None]
    section[:FADE] *= ramp
    section[-FADE:] *= ramp[::-1]
    if settings.loop:
        return section[(np.arange(total) - start) % len(section)]
    result = np.zeros_like(audio)
    result[start:end] = section
    return result


def stretch(audio, settings):
    """Change pitch and tempo. This is slow: about a sixth of the audio's length."""
    if not settings.stretched:
        return audio
    length = round(len(audio) / settings.tempo)
    stretched = time_stretch(
        audio.T, SAMPLE_RATE, stretch_factor=settings.tempo,
        pitch_shift_in_semitones=settings.pitch).T[:length]
    result = np.zeros((length, 2), dtype=np.float32)  # exact length keeps stems in sync
    result[:len(stretched)] = stretched
    return result


def tone(audio, settings):
    """Apply EQ, reverb and gain. This is quick."""
    board = Pedalboard()
    if settings.low_db:
        board.append(LowShelfFilter(cutoff_frequency_hz=LOW_HZ, gain_db=settings.low_db))
    if settings.high_db:
        board.append(HighShelfFilter(cutoff_frequency_hz=HIGH_HZ, gain_db=settings.high_db))
    if settings.reverb:
        board.append(Reverb(room_size=0.6, **reverb_levels(settings.reverb)))
    if settings.gain_db:
        board.append(Gain(settings.gain_db))
    if not len(board):
        return audio
    return np.ascontiguousarray(board(audio.T, SAMPLE_RATE).T, dtype=np.float32)


def render(audio, settings, memory=None):
    """Apply all effects to one stem and return new audio.

    `memory` is a dict that keeps the slow part between calls for the same stem.
    """
    if settings == StemSettings():
        return audio
    if not settings.stretched:
        return tone(trim_and_loop(audio, settings), settings)
    key = (settings.pitch, settings.tempo, settings.trim_start, settings.trim_end, settings.loop)
    if memory is None or memory.get("key") != key:
        shaped = stretch(trim_and_loop(audio, settings), settings)
        if memory is not None:
            memory.update(key=key, audio=shaped)
    else:
        shaped = memory["audio"]
    return tone(shaped, settings)
