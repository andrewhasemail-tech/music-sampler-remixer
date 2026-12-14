"""Turning a mixer project into sound, live and for export."""

import math
from dataclasses import dataclass, field

import numpy as np
from pedalboard import (
    Clipping, Compressor, Gain, HighShelfFilter, LowShelfFilter, Pedalboard, Reverb)

from app.engine.effects import HIGH_HZ, LOW_HZ, reverb_levels, stretch, tone
from app.engine.io import SAMPLE_RATE
from app.engine.mixer import Output
from app.engine.project import Master, audio_length, fade_times, get_fade, load_audio

FADE = 128  # frames, to avoid clicks where a clip was cut
BIN = 256   # frames per waveform point


@dataclass
class Rendered:
    """Part of an audio file with a track's effects applied."""
    audio: np.ndarray
    start: float             # the part of the file it covers, in seconds
    end: float
    shaped: np.ndarray       # after pitch and tempo only, to reuse
    peaks: np.ndarray = field(init=False)

    def __post_init__(self):
        levels = np.abs(self.audio).max(axis=1)
        count = max(1, math.ceil(len(levels) / BIN))
        self.peaks = np.zeros(count, dtype=np.float32)
        whole = len(levels) // BIN
        self.peaks[:whole] = levels[:whole * BIN].reshape(whole, BIN).max(axis=1)
        if whole < count:
            self.peaks[-1] = levels[whole * BIN:].max(initial=0)

    def covers(self, start, end):
        return self.start <= start + 1e-6 and self.end >= end - 1e-6


def needed_part(file, effects, start, end):
    """Pitch and tempo are slow, so only do the part in use, rounded out to 5 seconds."""
    length = audio_length(file)
    if not effects.stretched:
        return 0.0, length
    return max(0.0, math.floor((start - 1) / 5) * 5.0), min(length, math.ceil((end + 1) / 5) * 5.0)


def render_file(file, effects, start, end, shaped=None):
    start, end = needed_part(file, effects, start, end)
    if shaped is None:
        shaped = stretch(load_audio(file, start, end), effects)
    return Rendered(tone(shaped, effects), start, end, shaped)


def needs(project):
    """What has to be rendered: {(file, effects): (start, end)}."""
    result = {}
    for track in project.tracks:
        for clip in track.clips:
            key = (clip.file, track.effects)
            start, end = result.get(key, (clip.offset, clip.offset))
            result[key] = (min(start, clip.offset), max(end, clip.offset + clip.length))
    return result


# ---- mixing ----

def fade_level(curve, x):
    """How loud a fade is when it is a share `x` (0 to 1) of the way up."""
    if curve == "smooth":
        return x * x * (3 - 2 * x)
    if curve == "exponential":
        return (100 ** x - 1) / 99
    return x


@dataclass(frozen=True)
class Ramp:
    """A fade between two frames."""
    which: str   # "in" or "out"
    start: int
    end: int
    curve: str

    def apply(self, audio, first):
        """Fade `audio`, whose first frame is frame number `first`."""
        last = first + len(audio)
        if first >= self.end if self.which == "in" else last <= self.start:
            return
        x = ((np.arange(first, last) - self.start) / (self.end - self.start)).clip(0, 1)
        level = fade_level(self.curve, x if self.which == "in" else 1 - x)
        audio *= level.astype(np.float32)[:, None]


def make_ramps(project, clip_id=None, origin=0):
    ramps = []
    for which in ("in", "out"):
        fade = get_fade(project, clip_id, which)
        start, end = (round(t * SAMPLE_RATE) - origin
                      for t in fade_times(project, clip_id, which))
        if fade.length and end > start:
            ramps.append(Ramp(which, start, end, fade.curve))
    return tuple(ramps)


@dataclass(frozen=True)
class Piece:
    track: str
    audio: np.ndarray
    start: int      # frames on the timeline
    offset: int     # frames in the audio
    frames: int
    fade_in: bool   # very short ones that stop clicks
    fade_out: bool
    ramps: tuple = ()  # the ones the user made


@dataclass(frozen=True)
class Plan:
    """Everything the player needs, worked out in advance."""
    pieces: tuple = ()
    gains: dict = field(default_factory=dict)  # track id -> (left, right)
    length: int = 0
    loop: tuple | None = None
    ramps: tuple = ()  # fades of the whole mix


def track_gains(project):
    any_solo = any(track.solo for track in project.tracks)
    return {
        track.id: (0.0, 0.0) if track.muted or (any_solo and not track.solo) else (
            track.volume * min(1.0, 1.0 - track.pan), track.volume * min(1.0, 1.0 + track.pan))
        for track in project.tracks}


def make_plan(project, rendered):
    """`rendered(track, clip)` gives the clip's Rendered audio, or None if it isn't ready."""
    pieces = []
    for track in project.tracks:
        tempo = track.effects.tempo
        for clip in track.clips:
            source = rendered(track, clip)
            if source is None:
                continue
            start = round(clip.start * SAMPLE_RATE)
            offset = max(0, round((clip.offset - source.start) / tempo * SAMPLE_RATE))
            frames = min(round(track.clip_end(clip) * SAMPLE_RATE) - start,
                         len(source.audio) - offset)
            if frames <= 0:
                continue

            def joined(first, second):  # the two halves of a split play on without a fade
                return (first.file == second.file
                        and abs(track.clip_end(first) - second.start) < 1e-4
                        and abs(first.offset + first.length - second.offset) < 1e-4)

            fade_in = clip.offset > 0 and not any(joined(c, clip) for c in track.clips)
            at_end = clip.offset + clip.length >= audio_length(clip.file) - 1e-4
            fade_out = not at_end and not any(joined(clip, c) for c in track.clips)
            pieces.append(Piece(track.id, source.audio, start, offset, frames,
                                fade_in and frames > 2 * FADE, fade_out and frames > 2 * FADE,
                                make_ramps(project, clip.id, start)))
    loop = project.loop
    return Plan(tuple(pieces), track_gains(project), round(project.end * SAMPLE_RATE),
                loop and (round(loop[0] * SAMPLE_RATE), round(loop[1] * SAMPLE_RATE)),
                make_ramps(project))


def mix(plan, start, out, previous):
    """Add the tracks to `out`, beginning at frame `start`. `previous` holds the last gains,
    so that moving a volume or pan slider doesn't crackle."""
    frames = len(out)
    ramps = {}
    for track, gain in plan.gains.items():
        old = previous.get(track, gain)
        ramps[track] = np.float32(gain) if old == gain else np.linspace(
            old, gain, frames, dtype=np.float32)
        previous[track] = gain
    for piece in plan.pieces:
        first, last = max(start, piece.start), min(start + frames, piece.start + piece.frames)
        ramp = ramps[piece.track]
        if first >= last or (ramp.ndim == 1 and not ramp.any()):
            continue
        place = first - piece.start
        chunk = piece.audio[piece.offset + place:piece.offset + place + last - first]
        chunk = chunk * (ramp if ramp.ndim == 1 else ramp[first - start:last - start])
        if piece.fade_in and place < FADE:
            level = (np.arange(place, place + len(chunk), dtype=np.float32) / FADE).clip(0, 1)
            chunk *= level[:, None]
        left = piece.frames - place
        if piece.fade_out and left - len(chunk) < FADE:
            level = (np.arange(left, left - len(chunk), -1, dtype=np.float32) / FADE).clip(0, 1)
            chunk *= level[:, None]
        for fade in piece.ramps:
            fade.apply(chunk, place)
        out[first - start:last - start] += chunk


class MasterChain:
    """The effects on the master track. Settings can change while it runs."""

    def __init__(self, settings=Master()):
        self._volume = Gain()
        self._low = LowShelfFilter(cutoff_frequency_hz=LOW_HZ)
        self._high = HighShelfFilter(cutoff_frequency_hz=HIGH_HZ)
        self._compressor = Compressor(attack_ms=10, release_ms=150)
        self._makeup = Gain()
        self._reverb = Reverb(room_size=0.6)
        self._limiter = Compressor(attack_ms=0.5, release_ms=80)
        self._board = Pedalboard([
            self._volume, self._low, self._high, self._compressor, self._makeup, self._reverb,
            self._limiter, Clipping(threshold_db=0)])
        self.apply(settings)

    def apply(self, settings):
        self._volume.gain_db = 20 * math.log10(max(settings.volume, 1e-5))
        self._low.gain_db, self._high.gain_db = settings.low_db, settings.high_db
        amount = settings.compressor
        self._compressor.threshold_db = -24 * amount
        self._compressor.ratio = 1 + 3 * amount
        self._makeup.gain_db = 5 * amount
        for name, value in reverb_levels(settings.reverb).items():
            setattr(self._reverb, name, value)
        self._limiter.threshold_db = -1.5 if settings.limiter else 0
        self._limiter.ratio = 50 if settings.limiter else 1

    def reset(self):
        self._board.reset()

    def process(self, audio):
        return self._board(audio.T, SAMPLE_RATE, reset=False).T


def render_master(project, rendered):
    """The whole mix as audio, exactly as it plays."""
    plan = make_plan(project, rendered)
    audio = np.zeros((plan.length, 2), dtype=np.float32)
    mix(plan, 0, audio, {})
    audio = np.array(MasterChain(project.master).process(audio), order="C")
    for fade in plan.ramps:  # after the compressor, which would work against them
        fade.apply(audio, 0)
    return audio


class TimelinePlayer(Output):
    def __init__(self):
        super().__init__()
        self.plan = Plan()
        self.master = MasterChain()
        self._gains = {}

    @property
    def length(self):
        return self.plan.length

    def play(self):
        if not self.playing:
            self._gains = {}
            self.master.reset()
            loop = self.plan.loop
            if loop and not loop[0] <= self.position < loop[1]:
                self.seek(loop[0])
        super().play()

    def _fill(self, out):
        plan = self.plan
        done, parts = 0, []
        while done < len(out):
            start = self.position
            stop = plan.loop[1] if plan.loop and start < plan.loop[1] else plan.length
            frames = min(len(out) - done, stop - start)
            if frames <= 0:
                break
            mix(plan, start, out[done:done + frames], self._gains)
            parts.append((done, frames, start))
            done += frames
            self.position = start + frames
            if plan.loop and self.position == plan.loop[1]:
                self.position = plan.loop[0]
        out[:] = self.master.process(out)
        for place, frames, start in parts:
            for fade in plan.ramps:
                fade.apply(out[place:place + frames], start)
        return done > 0
