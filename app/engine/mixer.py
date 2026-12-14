"""Mixing stems, live for playback and offline for export."""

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


def channel_gains(channels):
    """Work out how loud each channel is, given volume, mute and solo."""
    any_solo = any(channel.solo for channel in channels.values())
    return {
        name: 0.0 if channel.muted or (any_solo and not channel.solo) else channel.volume
        for name, channel in channels.items()
    }


def mixdown(tracks, channels):
    gains = channel_gains(channels)
    result = np.zeros((max(len(audio) for audio in tracks.values()), 2), dtype=np.float32)
    for name, audio in tracks.items():
        if gains[name]:
            result[:len(audio)] += audio * np.float32(gains[name])
    return result


class Player:
    """Plays several tracks together. Channel changes are heard immediately."""

    def __init__(self):
        self.tracks = {}
        self.channels = {}
        self.position = 0  # in frames
        self._last_gains = {}
        self._stream = None
        self._lock = threading.Lock()

    @property
    def length(self):
        return max((len(audio) for audio in self.tracks.values()), default=0)

    @property
    def playing(self):
        return self._stream is not None and self._stream.active

    def load(self, tracks, channels):
        self.stop()
        self.tracks, self.channels, self._last_gains = dict(tracks), channels, {}

    def replace_tracks(self, changed, position_scale=1.0):
        """Swap in re-rendered tracks without interrupting playback."""
        with self._lock:
            self.tracks = {**self.tracks, **changed}
            self.position = min(int(self.position * position_scale), self.length)

    def play(self):
        if self.playing or not self.tracks:
            return
        self._close()
        if self.position >= self.length:
            self.position = 0
        # Re-reading the device list lets newly connected headphones work.
        sd._terminate()
        sd._initialize()
        self._stream = sd.OutputStream(
            samplerate=SAMPLE_RATE, channels=2, dtype="float32",
            latency="high", callback=self._callback)
        self._stream.start()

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

    def _callback(self, out, frames, _time, _status):
        out.fill(0)
        with self._lock:
            tracks, start, length = self.tracks, self.position, self.length
            self.position = min(start + frames, length)
        if start >= length:
            raise sd.CallbackStop
        for name, gain in channel_gains(self.channels).items():
            previous = self._last_gains.get(name, gain)
            self._last_gains[name] = gain
            chunk = tracks[name][start:start + frames]
            if len(chunk) and (gain or previous):
                # Ramp between levels so moving a slider doesn't crackle.
                ramp = np.linspace(previous, gain, len(chunk), dtype=np.float32)[:, None]
                out[:len(chunk)] += chunk * ramp
        np.clip(out, -1.0, 1.0, out=out)
