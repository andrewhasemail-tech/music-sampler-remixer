"""A polyphonic subtractive synthesizer.

Each note is a voice: three oscillators (with unison), noise, a resonant filter with its own
envelope, an amp envelope and an LFO. The per-sample work is compiled by numba, so playing
live is cheap. The voices are summed and go through drive, chorus, delay and reverb from
pedalboard. The same code plays live from the keyboard and renders recorded notes to audio.
"""

import math
import threading
from dataclasses import asdict, dataclass, fields, replace

import numba
import numpy as np
import pedalboard

from app.engine.io import SAMPLE_RATE

WAVES = ("sine", "saw", "square", "triangle")
FILTERS = ("low-pass", "high-pass", "band-pass")
LFO_WAVES = ("sine", "triangle", "square", "saw")
MAX_UNISON = 7
MAX_VOICES = 16


@dataclass(frozen=True)
class Patch:
    """Every setting of the synth. Times are in seconds, levels from 0 to 1."""

    name: str = "Init"
    osc1_wave: str = "saw"
    osc1_octave: int = 0
    osc1_semi: int = 0
    osc1_detune: float = 0.0      # cents
    osc1_level: float = 0.8
    osc2_wave: str = "square"
    osc2_octave: int = 0
    osc2_semi: int = 0
    osc2_detune: float = 7.0
    osc2_level: float = 0.0
    osc3_wave: str = "sine"
    osc3_octave: int = -1
    osc3_semi: int = 0
    osc3_detune: float = 0.0
    osc3_level: float = 0.0
    noise: float = 0.0
    unison: int = 1               # voices per oscillator
    unison_detune: float = 15.0   # cents between the outermost voices
    width: float = 0.5            # how far unison voices spread left and right
    filter_type: str = "low-pass"
    cutoff: float = 4000.0        # Hz
    resonance: float = 0.2
    filter_env: float = 0.0       # octaves the filter envelope opens the filter
    key_track: float = 0.5        # how much the cutoff follows the note
    filter_attack: float = 0.01
    filter_decay: float = 0.3
    filter_sustain: float = 0.0
    filter_release: float = 0.3
    attack: float = 0.005
    decay: float = 0.3
    sustain: float = 0.8
    release: float = 0.25
    lfo_wave: str = "sine"
    lfo_rate: float = 5.0         # Hz
    lfo_pitch: float = 0.0        # cents
    lfo_filter: float = 0.0       # octaves
    lfo_amp: float = 0.0
    glide: float = 0.0
    mono: bool = False
    drive: float = 0.0
    chorus: float = 0.0
    phaser: float = 0.0
    delay: float = 0.0
    delay_beats: float = 0.75     # the delay's time, in beats
    delay_feedback: float = 0.35
    reverb: float = 0.0
    volume: float = 0.7

    def changed(self, **changes):
        """A copy with some settings changed, each kept within its range."""
        unknown = set(changes) - {f.name for f in fields(self)} - {"name"}
        if unknown:
            raise ValueError(f"Unknown synth settings: {', '.join(sorted(unknown))}")
        fixed = {}
        for name, value in changes.items():
            if name.endswith("_wave"):
                choices = LFO_WAVES if name == "lfo_wave" else WAVES
                if value not in choices:
                    raise ValueError(f"{name} must be one of: {', '.join(choices)}")
            elif name == "filter_type":
                if value not in FILTERS:
                    raise ValueError(f"filter_type must be one of: {', '.join(FILTERS)}")
            elif name == "mono":
                value = bool(value)
            elif name != "name":
                low, high = RANGES[name]
                value = min(high, max(low, float(value)))
                if isinstance(getattr(self, name), int) and not isinstance(getattr(self, name), bool):
                    value = int(round(value))
            fixed[name] = value
        return replace(self, **fixed)

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, data):
        known = {f.name for f in fields(cls)}
        return Patch().changed(**{key: value for key, value in data.items() if key in known})


RANGES = {
    "osc1_octave": (-3, 3), "osc2_octave": (-3, 3), "osc3_octave": (-3, 3),
    "osc1_semi": (-12, 12), "osc2_semi": (-12, 12), "osc3_semi": (-12, 12),
    "osc1_detune": (-100, 100), "osc2_detune": (-100, 100), "osc3_detune": (-100, 100),
    "osc1_level": (0, 1), "osc2_level": (0, 1), "osc3_level": (0, 1), "noise": (0, 1),
    "unison": (1, MAX_UNISON), "unison_detune": (0, 100), "width": (0, 1),
    "cutoff": (20, 18000), "resonance": (0, 1), "filter_env": (-4, 6), "key_track": (0, 1),
    "filter_attack": (0.001, 5), "filter_decay": (0.005, 5), "filter_sustain": (0, 1),
    "filter_release": (0.005, 8), "attack": (0.001, 5), "decay": (0.005, 5), "sustain": (0, 1),
    "release": (0.005, 8), "lfo_rate": (0.05, 20), "lfo_pitch": (0, 1200), "lfo_filter": (0, 4),
    "lfo_amp": (0, 1), "glide": (0, 1), "drive": (0, 1), "chorus": (0, 1), "phaser": (0, 1), "delay": (0, 1),
    "delay_beats": (0.125, 2), "delay_feedback": (0, 0.9), "reverb": (0, 1), "volume": (0, 1),
}

PRESETS = [
    Patch(name="Fat Bass", osc1_wave="saw", osc1_level=0.8, osc2_wave="square", osc2_octave=-1,
          osc2_level=0.6, osc2_detune=5, cutoff=350, resonance=0.35, filter_env=2.5,
          filter_decay=0.25, filter_sustain=0.1, attack=0.002, decay=0.4, sustain=0.7,
          release=0.12, drive=0.25, mono=True, glide=0.03, volume=0.42),
    Patch(name="808 Sub", osc1_wave="sine", osc1_level=1.0, osc1_octave=-1, osc2_level=0,
          cutoff=1200, resonance=0, key_track=0, attack=0.002, decay=1.2, sustain=0.0,
          release=0.4, drive=0.3, glide=0.06, mono=True, volume=0.85),
    Patch(name="Acid Line", osc1_wave="saw", osc1_level=0.9, cutoff=250, resonance=0.8,
          filter_env=3.5, filter_decay=0.18, filter_sustain=0.0, attack=0.002, decay=0.3,
          sustain=0.6, release=0.08, drive=0.4, mono=True, glide=0.08, delay=0.15,
          volume=0.8),
    Patch(name="Warm Pad", osc1_wave="saw", osc1_level=0.6, osc2_wave="saw", osc2_level=0.6,
          osc2_detune=-9, unison=5, unison_detune=25, width=0.9, cutoff=1400, resonance=0.15,
          filter_env=0.8, filter_attack=1.2, filter_decay=2.0, filter_sustain=0.6,
          attack=0.9, decay=1.5, sustain=0.85, release=1.8, lfo_rate=0.3, lfo_filter=0.3,
          chorus=0.4, reverb=0.45, volume=0.55),
    Patch(name="Strings", osc1_wave="saw", osc1_level=0.7, unison=7, unison_detune=18,
          width=1.0, cutoff=3200, resonance=0.05, attack=0.35, decay=0.6, sustain=0.9,
          release=0.9, lfo_rate=5.5, lfo_pitch=8, chorus=0.3, reverb=0.4, volume=0.5),
    Patch(name="Super Lead", osc1_wave="saw", osc1_level=0.7, osc2_wave="saw",
          osc2_octave=1, osc2_level=0.35, unison=5, unison_detune=30, width=0.8,
          cutoff=6000, resonance=0.25, filter_env=1.0, filter_decay=0.4,
          filter_sustain=0.5, attack=0.005, sustain=0.85, release=0.3, glide=0.05,
          delay=0.25, reverb=0.25, volume=0.45),
    Patch(name="Square Lead", osc1_wave="square", osc1_level=0.8, cutoff=2500,
          resonance=0.3, attack=0.004, sustain=0.9, release=0.15, lfo_rate=6,
          lfo_pitch=12, mono=True, glide=0.07, delay=0.3, volume=0.6),
    Patch(name="Pluck", osc1_wave="saw", osc1_level=0.7, osc2_wave="square",
          osc2_level=0.4, osc2_octave=1, cutoff=600, resonance=0.3, filter_env=4.0,
          filter_decay=0.18, filter_sustain=0.0, attack=0.001, decay=0.35, sustain=0.0,
          release=0.3, delay=0.3, reverb=0.3, volume=0.7),
    Patch(name="Electric Keys", osc1_wave="sine", osc1_level=0.8, osc2_wave="triangle",
          osc2_octave=1, osc2_level=0.25, osc3_wave="sine", osc3_octave=2, osc3_level=0.1,
          cutoff=5000, attack=0.002, decay=1.4, sustain=0.25, release=0.5,
          lfo_rate=4.5, lfo_amp=0.15, chorus=0.35, reverb=0.25, volume=0.6),
    Patch(name="Organ", osc1_wave="sine", osc1_level=0.7, osc2_wave="sine", osc2_octave=1,
          osc2_level=0.5, osc3_wave="sine", osc3_octave=-1, osc3_level=0.5,
          cutoff=8000, attack=0.005, decay=0.1, sustain=1.0, release=0.08,
          lfo_rate=6.5, lfo_amp=0.1, chorus=0.5, reverb=0.2, volume=0.25),
    Patch(name="Phaser Organ", osc1_wave="triangle", osc1_level=0.7, osc2_wave="saw", osc2_octave=1,
          osc2_level=0.25, osc3_wave="sine", osc3_octave=-1, osc3_level=0.5,
          cutoff=7000, attack=0.005, decay=0.1, sustain=1.0, release=0.08,
          phaser=1.0, drive=0.1, reverb=0.15, volume=0.3),
    Patch(name="Brass", osc1_wave="saw", osc1_level=0.8, osc2_wave="saw", osc2_detune=6,
          osc2_level=0.6, cutoff=700, resonance=0.1, filter_env=2.2, filter_attack=0.08,
          filter_decay=0.5, filter_sustain=0.5, attack=0.04, decay=0.3, sustain=0.8,
          release=0.2, lfo_rate=5, lfo_pitch=6, reverb=0.25, volume=0.32),
    Patch(name="Bell", osc1_wave="sine", osc1_level=0.7, osc2_wave="sine", osc2_octave=2,
          osc2_semi=7, osc2_level=0.3, osc3_wave="triangle", osc3_octave=3,
          osc3_level=0.15, cutoff=9000, attack=0.001, decay=2.5, sustain=0.0,
          release=2.0, delay=0.25, reverb=0.5, volume=0.65),
    Patch(name="Noise Riser", osc1_level=0.0, noise=0.9, filter_type="band-pass",
          cutoff=300, resonance=0.6, filter_env=5.0, filter_attack=4.0, filter_decay=1.0,
          filter_sustain=1.0, attack=2.0, sustain=1.0, release=1.0, reverb=0.5,
          volume=0.8),
    Patch(name="Chiptune", osc1_wave="square", osc1_level=0.7, cutoff=12000,
          attack=0.001, decay=0.1, sustain=0.6, release=0.05, lfo_rate=12, lfo_pitch=0,
          mono=True, volume=0.7),
]
PRESET_NAMES = [patch.name for patch in PRESETS]


def preset(name):
    for patch in PRESETS:
        if patch.name.lower() == name.lower():
            return patch
    raise ValueError(f"No preset called {name}. Choose from: {', '.join(PRESET_NAMES)}")


def note_frequency(note):
    """MIDI note number to Hz: note 69 is A4, 440 Hz."""
    return 440.0 * 2.0 ** ((note - 69) / 12)


# ---- the voice, compiled ----

# Positions in the parameter array.
P_FIELDS = ("osc1_wave", "osc1_ratio", "osc1_level", "osc2_wave", "osc2_ratio", "osc2_level",
            "osc3_wave", "osc3_ratio", "osc3_level", "noise", "unison", "unison_detune", "width",
            "filter_type", "cutoff", "resonance", "filter_env", "key_track",
            "filter_attack", "filter_decay", "filter_sustain", "filter_release",
            "attack", "decay", "sustain", "release",
            "lfo_wave", "lfo_rate", "lfo_pitch", "lfo_filter", "lfo_amp", "glide")
P = {name: index for index, name in enumerate(P_FIELDS)}

# Positions in a voice's state array.
S_PHASES = 0                                 # 3 oscillators x MAX_UNISON
S_FILTER = S_PHASES + 3 * MAX_UNISON         # 2 channels x 2 integrators
S_AMP, S_AMP_STAGE, S_FENV, S_FENV_STAGE = S_FILTER + 4, S_FILTER + 5, S_FILTER + 6, S_FILTER + 7
S_LFO, S_FREQ, S_TARGET, S_NOISE, S_NOTE, S_VELOCITY, S_GATE = range(S_FILTER + 8, S_FILTER + 15)
STATE_SIZE = S_FILTER + 15
DONE = 4  # envelope stage after release


def parameters(patch):
    def ratio(number):
        cents = (getattr(patch, f"osc{number}_octave") * 12 + getattr(patch, f"osc{number}_semi")) * 100
        return 2.0 ** ((cents + getattr(patch, f"osc{number}_detune")) / 1200)

    values = {
        "osc1_wave": WAVES.index(patch.osc1_wave), "osc1_ratio": ratio(1), "osc1_level": patch.osc1_level,
        "osc2_wave": WAVES.index(patch.osc2_wave), "osc2_ratio": ratio(2), "osc2_level": patch.osc2_level,
        "osc3_wave": WAVES.index(patch.osc3_wave), "osc3_ratio": ratio(3), "osc3_level": patch.osc3_level,
        "filter_type": FILTERS.index(patch.filter_type), "lfo_wave": LFO_WAVES.index(patch.lfo_wave),
    }
    return np.array([values[name] if name in values else float(getattr(patch, name))
                     for name in P_FIELDS], dtype=np.float64)


@numba.njit(cache=True, fastmath=True)
def _blep(t, dt):
    """PolyBLEP: rounds off the jump in a saw or square, so it doesn't alias."""
    if t < dt:
        t /= dt
        return t + t - t * t - 1.0
    if t > 1.0 - dt:
        t = (t - 1.0) / dt
        return t * t + t + t + 1.0
    return 0.0


@numba.njit(cache=True, fastmath=True)
def _osc(wave, phase, dt):
    if wave == 0:
        return math.sin(2.0 * math.pi * phase)
    if wave == 1:
        return 2.0 * phase - 1.0 - _blep(phase, dt)
    if wave == 2:
        value = 1.0 if phase < 0.5 else -1.0
        half = phase + 0.5
        if half >= 1.0:
            half -= 1.0
        return value + _blep(phase, dt) - _blep(half, dt)
    return 4.0 * abs(phase - 0.5) - 1.0


@numba.njit(cache=True, fastmath=True)
def _envelope(level, stage, attack, decay, sustain, release, rate):
    if stage == 0.0:
        level += 1.0 / (attack * rate)
        if level >= 1.0:
            level, stage = 1.0, 1.0
    elif stage == 1.0:
        level += (sustain - level) * (1.0 - math.exp(-4.6 / (decay * rate)))
        if abs(level - sustain) < 1e-4:
            level, stage = sustain, 2.0
    elif stage == 3.0:
        level -= level * (1.0 - math.exp(-4.6 / (release * rate)))
        if level < 1e-4:
            level, stage = 0.0, 4.0
    return level, stage


@numba.njit(cache=True, fastmath=True)
def render_voice(out, p, s, rate):
    """Adds one voice's sound to `out` (frames x 2). Returns False once it has finished."""
    n = out.shape[0]
    unison = int(p[10])
    level_scale = 1.0 / math.sqrt(unison)
    nyquist = 0.45 * rate
    k_res = 2.0 - 1.96 * p[15]
    glide_coef = 1.0 if p[31] <= 0.0 else 1.0 - math.exp(-4.6 / (p[31] * rate))
    seed = int(s[S_NOISE])
    for i in range(n):
        if s[S_GATE] == 0.0 and s[S_AMP_STAGE] < 3:
            s[S_AMP_STAGE] = 3
            s[S_FENV_STAGE] = 3
        s[S_AMP], s[S_AMP_STAGE] = _envelope(s[S_AMP], s[S_AMP_STAGE], p[22], p[23], p[24], p[25], rate)
        s[S_FENV], s[S_FENV_STAGE] = _envelope(s[S_FENV], s[S_FENV_STAGE], p[18], p[19], p[20], p[21], rate)
        if s[S_AMP_STAGE] == 4:
            s[S_NOISE] = seed
            return False

        # LFO
        phase = s[S_LFO]
        wave = int(p[26])
        if wave == 0:
            lfo = math.sin(2.0 * math.pi * phase)
        elif wave == 1:
            lfo = 4.0 * abs(phase - 0.5) - 1.0
        elif wave == 2:
            lfo = 1.0 if phase < 0.5 else -1.0
        else:
            lfo = 2.0 * phase - 1.0
        phase += p[27] / rate
        s[S_LFO] = phase - math.floor(phase)

        s[S_FREQ] += (s[S_TARGET] - s[S_FREQ]) * glide_coef
        base = s[S_FREQ] * 2.0 ** (lfo * p[28] / 1200.0)

        left = 0.0
        right = 0.0
        for o in range(3):
            level = p[o * 3 + 2]
            if level <= 0.0:
                continue
            wave = int(p[o * 3])
            ratio = p[o * 3 + 1]
            for u in range(unison):
                spread = 0.0 if unison == 1 else u / (unison - 1) * 2.0 - 1.0
                freq = base * ratio * 2.0 ** (spread * p[11] / 2400.0)
                dt = freq / rate
                index = S_PHASES + o * 7 + u
                value = _osc(wave, s[index], dt) * level * level_scale
                phase = s[index] + dt
                s[index] = phase - math.floor(phase)
                pan = spread * p[12]
                left += value * (1.0 - max(0.0, pan))
                right += value * (1.0 + min(0.0, pan))
        if p[9] > 0.0:
            seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
            noise = (seed / 1073741823.5 - 1.0) * p[9]
            left += noise
            right += noise

        # Filter: a state-variable filter, in its topology-preserving form.
        octaves = p[16] * s[S_FENV] + p[29] * lfo + p[17] * (s[S_NOTE] - 60.0) / 12.0
        cutoff = min(nyquist, max(20.0, p[14] * 2.0 ** octaves))
        g = math.tan(math.pi * cutoff / rate)
        a1 = 1.0 / (1.0 + g * (g + k_res))
        a2 = g * a1
        a3 = g * a2
        kind = int(p[13])
        for channel in range(2):
            x = left if channel == 0 else right
            ic1 = s[S_FILTER + channel * 2]
            ic2 = s[S_FILTER + channel * 2 + 1]
            v3 = x - ic2
            v1 = a1 * ic1 + a2 * v3
            v2 = ic2 + a2 * ic1 + a3 * v3
            s[S_FILTER + channel * 2] = 2.0 * v1 - ic1
            s[S_FILTER + channel * 2 + 1] = 2.0 * v2 - ic2
            if kind == 0:
                y = v2
            elif kind == 1:
                y = x - k_res * v1 - v2
            else:
                y = v1
            amp = s[S_AMP] * s[S_VELOCITY] * (1.0 - p[30] * 0.5 * (1.0 + lfo))
            out[i, channel] += y * amp
    s[S_NOISE] = seed
    return True


# ---- playing ----

class Voice:
    __slots__ = ("note", "state", "started")

    def __init__(self, note, velocity, frequency, started, start_frequency=None):
        self.note = note
        self.started = started
        self.state = np.zeros(STATE_SIZE)
        self.state[S_PHASES:S_PHASES + 3 * MAX_UNISON] = np.random.default_rng(note).random(3 * MAX_UNISON)
        self.state[S_TARGET] = frequency
        self.state[S_FREQ] = start_frequency or frequency
        self.state[S_NOTE] = note
        self.state[S_VELOCITY] = 0.3 + 0.7 * velocity
        self.state[S_GATE] = 1.0
        self.state[S_NOISE] = 12345 + note


class Synth:
    """Plays notes with a patch. Safe to call from the window while the sound device renders."""

    def __init__(self, patch=None, bpm=120.0, rate=SAMPLE_RATE):
        self.rate = rate
        self.voices = []
        self._lock = threading.RLock()
        self._clock = 0
        self._last_note = None
        self.bpm = bpm
        # The effects are kept between patch changes, so their tails carry on.
        self._effects = (pedalboard.Distortion(0), pedalboard.Chorus(mix=0), pedalboard.Phaser(mix=0),
                         pedalboard.Delay(mix=0), pedalboard.Reverb(wet_level=0, dry_level=1))
        self._limiter = pedalboard.Limiter(threshold_db=-1.0, release_ms=80)
        self._board = pedalboard.Pedalboard([])
        self.set_patch(patch or Patch())

    def set_patch(self, patch, bpm=None):
        with self._lock:
            self.patch = patch
            self.bpm = bpm or self.bpm
            self._params = parameters(patch)
            drive, chorus, phaser, delay, reverb = self._effects
            drive.drive_db = 30 * patch.drive
            chorus.mix = 0.6 * patch.chorus
            chorus.rate_hz, chorus.depth, chorus.centre_delay_ms = 0.8, 0.3, 8.0
            phaser.mix = 0.5 * patch.phaser      # half and half is where the notches are deepest
            phaser.rate_hz, phaser.depth = 0.5, 0.6
            phaser.centre_frequency_hz, phaser.feedback = 1100, 0.5 * patch.phaser
            delay.delay_seconds = min(2.0, patch.delay_beats * 60 / self.bpm)
            delay.feedback = patch.delay_feedback
            delay.mix = 0.5 * patch.delay
            reverb.room_size, reverb.damping = 0.8, 0.5
            reverb.wet_level = 0.45 * patch.reverb
            reverb.dry_level = 1.0 - 0.3 * patch.reverb
            reverb.width = 1.0
            used = (patch.drive, patch.chorus, patch.phaser, patch.delay, patch.reverb)
            self._board = pedalboard.Pedalboard(
                [effect for effect, amount in zip(self._effects, used) if amount > 0] + [self._limiter])

    def note_on(self, note, velocity=0.8):
        with self._lock:
            frequency = note_frequency(note)
            if self.patch.mono:
                held = [voice for voice in self.voices if voice.state[S_GATE] > 0]
                if held:  # legato: slide to the new note without restarting
                    voice = held[-1]
                    voice.note = note
                    voice.state[S_TARGET] = frequency
                    voice.state[S_NOTE] = note
                    return
                start = note_frequency(self._last_note) if self._last_note is not None and self.patch.glide else None
                for voice in self.voices:
                    voice.state[S_GATE] = 0.0
                self.voices.append(Voice(note, velocity, frequency, self._clock, start))
            else:
                for voice in self.voices:
                    if voice.note == note:
                        voice.state[S_GATE] = 0.0
                self.voices.append(Voice(note, velocity, frequency, self._clock))
                if len(self.voices) > MAX_VOICES:
                    self.voices.pop(0)  # the oldest voice makes way
            self._last_note = note

    def note_off(self, note):
        with self._lock:
            for voice in self.voices:
                if voice.note == note:
                    voice.state[S_GATE] = 0.0

    def all_off(self):
        with self._lock:
            for voice in self.voices:
                voice.state[S_GATE] = 0.0

    @property
    def sounding(self):
        return bool(self.voices)

    def render(self, frames):
        """The next `frames` of sound, as (frames, 2) float32."""
        out = np.zeros((frames, 2), dtype=np.float64)
        with self._lock:
            self.voices = [voice for voice in self.voices
                           if render_voice(out, self._params, voice.state, float(self.rate))]
            self._clock += frames
            out *= self.patch.volume * 0.5
            sound = self._board(out.T.astype(np.float32), self.rate, reset=False).T
        return np.ascontiguousarray(sound)


# ---- notes ----

@dataclass(frozen=True)
class Note:
    start: float      # beats from the start of the part
    length: float     # beats
    pitch: int        # MIDI note number, 60 is middle C
    velocity: float = 0.8


def note_events(notes, bpm, rate=SAMPLE_RATE, offset=0):
    """(frame, is_on, pitch, velocity) for each note's start and end, in order."""
    frames_per_beat = rate * 60 / bpm
    events = []
    for note in notes:
        start = offset + round(note.start * frames_per_beat)
        end = offset + round((note.start + note.length) * frames_per_beat)
        events.append((start, 1, note.pitch, note.velocity))
        events.append((max(start + 1, end), 0, note.pitch, 0.0))
    events.sort(key=lambda event: (event[0], event[1]))  # an end before a start at the same time
    return events


def render_notes(notes, patch, bpm, beats=None, tail=None):
    """Turn notes into sound with a patch. `beats` is the part's length; the sound goes on
    for `tail` seconds after it, so releases, delay and reverb can die away."""
    synth = Synth(patch, bpm)
    beats = beats if beats is not None else max((n.start + n.length for n in notes), default=0)
    if tail is None:
        tail = patch.release + (2.5 if patch.reverb or patch.delay else 0.3)
    total = round((beats * 60 / bpm + tail) * synth.rate)
    out = np.zeros((total, 2), dtype=np.float32)
    position = 0
    for frame, is_on, pitch, velocity in note_events(notes, bpm, synth.rate) + [(total, -1, 0, 0)]:
        frame = min(frame, total)
        while position < frame:
            size = min(512, frame - position)
            out[position:position + size] = synth.render(size)
            position += size
        if is_on == 1:
            synth.note_on(pitch, velocity)
        elif is_on == 0:
            synth.note_off(pitch)
    return out


def quantize(notes, grid):
    """Snap each note's start and length to `grid` beats (such as 0.25 for 16th notes)."""
    snapped = []
    for note in notes:
        start = round(note.start / grid) * grid
        length = max(grid, round(note.length / grid) * grid)
        snapped.append(replace(note, start=start, length=length))
    return snapped


# ---- patterns, for the assistant ----

NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
SCALES = {"major": (0, 2, 4, 5, 7, 9, 11), "minor": (0, 2, 3, 5, 7, 8, 10)}
PROGRESSIONS = {"major": (0, 4, 5, 3), "minor": (0, 5, 2, 6)}  # I-V-vi-IV and i-VI-III-VII
STYLES = ("bassline", "chords", "arpeggio", "melody")


def key_root(key):
    name = key.strip().replace("b", "#").upper()
    flats = {"DB": "C#", "EB": "D#", "GB": "F#", "AB": "G#", "BB": "A#"}
    name = flats.get(key.strip().upper(), name)
    if name not in NOTE_NAMES:
        raise ValueError(f"Unknown key {key}. Use a note name such as C, F# or Bb.")
    return NOTE_NAMES.index(name)


def make_pattern(style, key="C", scale="minor", bars=4, octave=None):
    """A simple part in a key, four beats to the bar, over a common chord progression."""
    if style not in STYLES:
        raise ValueError(f"style must be one of: {', '.join(STYLES)}")
    if scale not in SCALES:
        raise ValueError("scale must be major or minor")
    steps = SCALES[scale]
    octave = octave if octave is not None else {"bassline": 2, "chords": 4, "arpeggio": 4, "melody": 5}[style]
    root = 12 * (octave + 1) + key_root(key)

    def degree(number):
        return root + 12 * (number // 7) + steps[number % 7]

    notes = []
    rng = np.random.default_rng(bars * 31 + key_root(key))
    for bar in range(int(bars)):
        chord = PROGRESSIONS[scale][bar % 4]
        at = bar * 4.0
        triad = [degree(chord), degree(chord + 2), degree(chord + 4)]
        if style == "chords":
            notes += [Note(at, 4.0, pitch, 0.7) for pitch in triad]
        elif style == "bassline":
            for step, (offset, length, up) in enumerate(
                    [(0, 0.75, 0), (0.75, 0.25, 0), (1.5, 0.5, 12), (2, 0.75, 0),
                     (3, 0.5, 0), (3.5, 0.5, 7)]):
                pitch = degree(chord) + (up if up != 7 else steps[4])
                notes.append(Note(at + offset, length, pitch, 0.9 if step == 0 else 0.75))
        elif style == "arpeggio":
            order = triad + [triad[0] + 12]
            for step in range(16):
                notes.append(Note(at + step * 0.25, 0.25, order[step % 4 if step % 8 < 4 else 3 - step % 4], 0.75))
        else:
            position = 0.0
            while position < 4.0:
                length = float(rng.choice([0.5, 0.5, 1.0, 0.25, 1.5]))
                length = min(length, 4.0 - position)
                pitch = degree(chord + int(rng.choice([0, 2, 4, 1, 3, 7])))
                if rng.random() > 0.15:
                    notes.append(Note(at + position, length, pitch, 0.8))
                position += length
    return notes


# ---- MIDI files ----

def write_midi(path, notes, bpm, name="Synth"):
    """Save notes as a standard MIDI file."""
    import mido

    ticks = 480
    track = mido.MidiTrack()
    track.append(mido.MetaMessage("track_name", name=name, time=0))
    track.append(mido.MetaMessage("set_tempo", tempo=mido.bpm2tempo(bpm), time=0))
    events = []
    for note in notes:
        velocity = max(1, min(127, round(note.velocity * 127)))
        events.append((round(note.start * ticks), 1, note.pitch, velocity))
        events.append((round((note.start + note.length) * ticks), 0, note.pitch, 0))
    events.sort(key=lambda event: (event[0], event[1]))
    now = 0
    for tick, is_on, pitch, velocity in events:
        kind = "note_on" if is_on else "note_off"
        track.append(mido.Message(kind, note=pitch, velocity=velocity, time=tick - now))
        now = tick
    track.append(mido.MetaMessage("end_of_track", time=0))
    file = mido.MidiFile(ticks_per_beat=ticks)
    file.tracks.append(track)
    file.save(str(path))


def read_midi(path):
    """Notes and BPM from a MIDI file (all channels together)."""
    import mido

    file = mido.MidiFile(str(path))
    bpm, ticks = 120.0, file.ticks_per_beat
    held, notes = {}, []
    for track in file.tracks:
        now = 0
        for message in track:
            now += message.time
            if message.type == "set_tempo":
                bpm = mido.tempo2bpm(message.tempo)
            elif message.type == "note_on" and message.velocity > 0:
                held[message.note] = (now, message.velocity)
            elif message.type in ("note_off", "note_on") and message.note in held:
                start, velocity = held.pop(message.note)
                notes.append(Note(start / ticks, max(1, now - start) / ticks, message.note, velocity / 127))
    return sorted(notes, key=lambda note: note.start), round(bpm, 2)
