"""Recording from the microphone. The sound stays in memory on this computer."""

import threading
import time

import numpy as np
import sounddevice as sd

from app.engine.io import SAMPLE_RATE, AudioError
from app.engine.mixer import Output

LONGEST = 90.0        # seconds
QUIET_AFTER = 1.8     # seconds of quiet that end a recording by itself


class Microphone:
    def __init__(self, rate=SAMPLE_RATE):
        self.rate = rate
        self._stream = None
        self._lock = threading.Lock()
        self._blocks, self._frames = [], 0
        self.level = 0.0             # 0 to 1, for a meter
        self.started = 0.0           # time.perf_counter() at the first recorded sample
        self._loud = 0               # blocks louder than the room
        self._last_sound = 0.0       # seconds into the recording
        self._voice = 0.0            # how loud the person is, roughly
        self._broken = False
        Output.restarting.append(self._sound_system)

    @property
    def recording(self):
        return self._stream is not None

    @property
    def seconds(self):
        return self._frames / self.rate

    def start(self):
        self.cancel()
        self._blocks, self._frames, self._loud, self._voice = [], 0, 0, 0.0
        self.level = self._last_sound = 0.0
        self._broken = False
        try:
            stream = sd.InputStream(samplerate=self.rate, channels=1, dtype="float32",
                                    blocksize=int(self.rate * 0.02), callback=self._callback)
            self._latency = float(stream.latency)
            self._stream = stream
            stream.start()
        except Exception as error:
            self.cancel()
            raise AudioError("No microphone could be opened. Plug one in, and check that Windows lets "
                             "desktop apps use it (Settings > Privacy & security > Microphone). "
                             f"({error})") from None

    def _callback(self, data, frames, _time, _status):
        self.add(data[:, 0].copy())

    def add(self, block):
        with self._lock:
            if not self._blocks:
                self.started = time.perf_counter() - len(block) / self.rate - getattr(self, "_latency", 0.0)
            self._blocks.append(block)
            self._frames += len(block)
        loud = float(np.sqrt((block ** 2).mean()))
        self.level = float(np.clip((20 * np.log10(loud + 1e-6) + 55) / 50, 0, 1))
        # Quiet is judged against the person's own loudness, so a fan in the room doesn't keep the
        # recording going, and someone who starts at once isn't taken for the room.
        if loud > max(0.006, 0.12 * self._voice):
            self._voice = max(loud, 0.995 * self._voice)
            self._loud += 1
            self._last_sound = self.seconds

    @property
    def heard_something(self):
        return self._loud >= 6

    def forget_sounds(self):
        """What it heard so far wasn't the person (it was the count-in)."""
        self._loud, self._voice = 0, 0.0

    @property
    def finished(self):
        """The person has made a sound and then gone quiet, or it has gone on for too long."""
        return (self._broken or self.seconds > LONGEST
                or (self.heard_something and self.seconds - self._last_sound > QUIET_AFTER))

    def _close(self):
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.close()

    def stop(self):
        """The recording so far, mono."""
        self._close()
        with self._lock:
            sound = np.concatenate(self._blocks) if self._blocks else np.zeros(0, dtype=np.float32)
            self._blocks, self._frames = [], 0
        self.level = 0.0
        return sound

    def cancel(self):
        self.stop()

    def _sound_system(self, closing):
        """Another player restarts the sound system: a recording can't survive that."""
        if closing and self._stream is not None:
            self._close()
            self._broken = True
