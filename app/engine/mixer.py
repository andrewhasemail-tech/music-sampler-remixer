"""Playing audio, and the live mix of one song's stems."""

import threading
from dataclasses import dataclass

import numpy as np
import sounddevice as sd

from app.engine.io import SAMPLE_RATE


@dataclass
class Channel:
    volume: float = 1.0
    muted: bool = False
    solo: bool = False
    export: bool = True


def channel_gains(channels):
    """Work out how loud each channel is, given volume, mute and solo."""
    any_solo = any(channel.solo for channel in channels.values())
    return {
        name: 0.0 if channel.muted or (any_solo and not channel.solo) else channel.volume
        for name, channel in channels.items()
    }


class Output:
    """Something that plays. Subclasses provide `length` and `_fill`."""

    _active = None  # only one thing plays at a time
    # Called with True before the sound system restarts, and False after: other streams
    # (the synth's) must let go of the device meanwhile.
    restarting = []

    def __init__(self):
        self.position = 0  # in frames
        self._stream = None
        self._lock = threading.RLock()

    @property
    def playing(self):
        return self._stream is not None and self._stream.active

    def play(self):
        if self.playing or not self.length:
            return
        if Output._active is not None:
            Output._active._close()
        self._close()
        if self.position >= self.length:
            self.position = 0
        restart_sound_system()      # so newly connected headphones work
        self._stream = sd.OutputStream(
            samplerate=SAMPLE_RATE, channels=2, dtype="float32",
            latency="high", callback=self._callback)
        self._stream.start()
        Output._active = self

    def pause(self):
        self._close()

    def stop(self):
        self._close()
        self.position = 0

    def seek(self, frame):
        with self._lock:
            self.position = max(0, min(int(frame), self.length))

    def _close(self):
        if self._stream is not None:
            self._stream.close()
            self._stream = None

    def _callback(self, out, _frames, _time, _status):
        out.fill(0)
        with self._lock:
            more = self._fill(out)
        if not more:
            raise sd.CallbackStop

    def _fill(self, out):
        """Write sound to `out` and move on. Returns False at the end."""
        raise NotImplementedError


def restart_sound_system():
    """Read the list of sound devices again. Nothing from an Output may be playing."""
    for listener in Output.restarting:
        listener(True)
    sd._terminate()
    sd._initialize()
    for listener in Output.restarting:
        listener(False)


def follow_device():
    """Move whatever is playing to the device Windows plays to now, from where it was."""
    active = Output._active
    if active is not None and active.playing:
        active.pause()
        active.play()
    else:
        if active is not None:
            active._close()
        restart_sound_system()


class Player(Output):
    """Plays a song's stems together. Channel changes are heard immediately."""

    def __init__(self):
        super().__init__()
        self.tracks = {}
        self.channels = {}
        self._last_gains = {}

    @property
    def length(self):
        return max((len(audio) for audio in self.tracks.values()), default=0)

    def load(self, tracks, channels):
        self.stop()
        self.tracks, self.channels, self._last_gains = dict(tracks), channels, {}

    def replace_tracks(self, changed, position_scale=1.0):
        """Swap in re-rendered tracks without interrupting playback."""
        with self._lock:
            self.tracks = {**self.tracks, **changed}
            self.position = min(int(self.position * position_scale), self.length)

    def _fill(self, out):
        start = self.position
        if start >= self.length:
            return False
        self.position = min(start + len(out), self.length)
        for name, gain in channel_gains(self.channels).items():
            previous = self._last_gains.get(name, gain)
            self._last_gains[name] = gain
            chunk = self.tracks[name][start:start + len(out)]
            if len(chunk) and (gain or previous):
                # Ramp between levels so moving a slider doesn't crackle.
                ramp = np.linspace(previous, gain, len(chunk), dtype=np.float32)[:, None]
                out[:len(chunk)] += chunk * ramp
        np.clip(out, -1.0, 1.0, out=out)
        return True
