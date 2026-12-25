"""Hearing speech, on this computer, with two models.

A spoken message can have a hum in the middle ("play this on a guitar: da da dum"). Parakeet TDT
0.6B v2 (NVIDIA, CC BY 4.0, through sherpa-onnx) is quick and says when each word was, so
`understand` can separate the two and each hum is cut out to be turned into notes. Then
transcriber.py, which gets more words right but gives no times, writes down the spoken parts. Without
it, Parakeet's own words are used.
"""

import re
import threading
from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np

from app.engine.io import SAMPLE_RATE, AudioError
from app.engine.separation import PROJECT
from app.engine.transcriber import installed, transcriber

FOLDER = PROJECT / "models" / "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"
FILES = {"encoder": "encoder.int8.onnx", "decoder": "decoder.int8.onnx", "joiner": "joiner.int8.onnx",
         "tokens": "tokens.txt"}
RATE = 16000
_loading = threading.Lock()
HUM = "[hum]"
LEAST_HUM = 1.0             # seconds
# What a recognizer writes when someone sings "da da dum" or beatboxes.
SUNG = re.compile(r"^(?:h*m+|m+-?h*m+|uh+|ah+|oh+|ooh+|(?:d[aou]+[mnhb]*|l[ao]+h?|n[ao]+h?|b[ao]+[mh]*|do+|dee+|dun+|t[ae]+h?|"
                  r"ts+|tss*|pss*h*|boo+[mp]*|bom+|ka+h?|pa+h?|ba+[dp]*|bu[mh]|ch+|tch|doo+[mbp]*|wa+h?|ya+h?|yeah)-?)+$", re.I)


@dataclass
class Word:
    text: str
    start: float
    end: float


@dataclass
class Message:
    text: str = ""                              # with [hum] where a hum was
    hums: list = field(default_factory=list)    # (start, end) in seconds


def missing():
    """What has to be installed before speech can be heard, or None."""
    if not all((FOLDER / name).exists() for name in FILES.values()):
        return "The speech model isn't installed yet. See \"Talking to the assistant\" in the README."
    try:
        import sherpa_onnx  # noqa: F401
    except ImportError:
        return "The speech program (sherpa-onnx) isn't installed yet. See \"Talking to the assistant\" in the README."
    return None


def _recognizer():
    with _loading:              # `warm_up` may be loading it already
        return _load()


@lru_cache(maxsize=1)
def _load():
    import sherpa_onnx
    paths = {name: str(FOLDER / file) for name, file in FILES.items()}
    return sherpa_onnx.OfflineRecognizer.from_transducer(**paths, num_threads=4, model_type="nemo_transducer")


def _prepared(audio, rate):
    """At the models' rate, and loud enough for them."""
    import librosa
    data = librosa.resample(np.asarray(audio, dtype=np.float32), orig_sr=rate, target_sr=RATE, res_type="soxr_hq")
    peak = float(np.abs(data).max(initial=0))
    if peak > 0:
        data = data * min(20.0, 0.7 / peak)
    return data


def warm_up():
    """Load the models while the person is still talking."""
    if installed():
        try:
            transcriber.start()
        except OSError:
            pass
    _recognizer()


def words(audio, rate=SAMPLE_RATE):
    """[Word] with times, from mono audio."""
    problem = missing()
    if problem:
        raise AudioError(problem)
    data = _prepared(audio, rate)
    recognizer = _recognizer()
    stream = recognizer.create_stream()
    stream.accept_waveform(RATE, data)
    recognizer.decode_stream(stream)
    return join_tokens(stream.result.tokens, stream.result.timestamps, len(data) / RATE)


def join_tokens(tokens, times, length):
    """The recognizer's pieces of words, as words. A piece that starts a word starts with a space."""
    found = []
    for token, time in zip(tokens, times):
        token = token.replace("▁", " ")
        if token.startswith(" ") or not found:
            found.append(Word(token.strip(), float(time), float(time)))
        else:
            found[-1].text += token
        found[-1].end = float(time) + 0.2           # a piece's time is when it starts
    for word, after in zip(found, found[1:]):
        word.end = min(word.end, after.start)
    if found:
        found[-1].end = min(found[-1].end, length)
    return [w for w in found if w.text]


def _sounding(audio, rate):
    """[(start, end)] of the stretches with sound, joined across short rests, and whether each
    20 ms has sound."""
    block = int(rate * 0.02)
    count = len(audio) // block
    if not count:
        return [], np.zeros(0, dtype=bool)
    level = np.sqrt((audio[:count * block].reshape(count, block) ** 2).mean(axis=1))
    loud = level > max(0.004, 3 * np.percentile(level, 10), 0.06 * level.max())
    stretches = []
    for i in np.flatnonzero(loud):
        if stretches and (i - stretches[-1][1]) * 0.02 < 0.7:
            stretches[-1][1] = i + 1
        else:
            stretches.append([i, i + 1])
    return [(a * 0.02, b * 0.02) for a, b in stretches], loud


def understand(audio, found, rate=SAMPLE_RATE):
    """Words and hums, in order. A hum is a second or more of sound that isn't words, or that was
    heard only as syllables such as "da da dum"."""
    audio = np.asarray(audio, dtype=np.float32)
    real = [w for w in found if not SUNG.match(re.sub(r"[^\w-]", "", w.text) or "x")]
    stretches, loud = _sounding(audio, rate)
    pieces = []                                     # sound that no real word covers
    for start, end in stretches:
        at = start
        for word in real:
            if word.end <= at or word.start >= end:
                continue
            if word.start - at > 0:
                pieces.append((at, word.start))
            at = max(at, word.end)
        if at < end:
            pieces.append((at, end))
    joined = []
    for start, end in pieces:
        split = any(joined and joined[-1][1] - 0.01 <= w.start < start + 0.01 for w in real)
        if joined and not split and start - joined[-1][1] < 1.5:
            joined[-1] = (joined[-1][0], end)
        else:
            joined.append((start, end))
    hums = []
    for start, end in joined:
        # Leave out the rest between a word and the hum, and the very end of the word.
        first = int(start / 0.02) + (4 if any(abs(w.end - start) < 0.03 for w in real) else 0)
        sounding = np.flatnonzero(loud[first:int(round(end / 0.02))])
        if len(sounding) and (sounding[-1] + 1 - sounding[0]) * 0.02 >= LEAST_HUM:
            hums.append((float(first + sounding[0]) * 0.02, float(first + sounding[-1] + 1) * 0.02))
    kept = [w for w in found if not any(a - 0.05 <= (w.start + w.end) / 2 <= b + 0.05 for a, b in hums)]
    marks = [(w.start, w.text) for w in kept] + [(a, HUM) for a, _ in hums]
    text = " ".join(t for _, t in sorted(marks, key=lambda m: m[0]))
    return Message(text, hums)


def reread(audio, message, found, rate=SAMPLE_RATE):
    """The same message, with its words from the more accurate model."""
    audio = np.asarray(audio, dtype=np.float32)
    stretches, _ = _sounding(audio, rate)
    if not stretches or not installed():
        return message
    edges = [max(0.0, stretches[0][0] - 0.3)]
    for start, end in message.hums:
        edges += [start, end]
    edges.append(min(len(audio) / rate, stretches[-1][1] + 0.4))
    text = []
    for i, (start, end) in enumerate(zip(edges[::2], edges[1::2])):
        if i:
            text.append(HUM)
        # Without a word in it, the model would make one up.
        if any(start - 0.1 <= (w.start + w.end) / 2 <= end + 0.1 for w in found):
            piece = _prepared(audio[int(start * rate):int(end * rate)], rate)
            try:
                text.append(transcriber.text(np.concatenate([piece, np.zeros(RATE // 5, dtype=np.float32)])))
            except OSError:
                return message
    return Message(" ".join(t for t in text if t), message.hums)


def listen(audio, rate=SAMPLE_RATE):
    found = words(audio, rate)
    return reread(audio, understand(audio, found, rate), found, rate)
