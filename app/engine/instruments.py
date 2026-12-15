"""Hearing which instruments play in a song, offline.

Uses CNN14 from PANNs (Kong et al., 2020), trained on Google's AudioSet to
recognise 527 kinds of sound. The network is written out here, so that only
its published weights are needed (models/Cnn14_mAP=0.431.pth, CC BY 4.0,
https://zenodo.org/records/3987831).
"""

import csv
from functools import lru_cache

import numpy as np
import torch
import torch.nn.functional as F
import torchaudio
from torch import nn

from app.engine.io import SAMPLE_RATE
from app.engine.separation import PROJECT

WEIGHTS = PROJECT / "models" / "Cnn14_mAP=0.431.pth"
LABELS = PROJECT / "app" / "engine" / "audioset_labels.csv"
RATE = 32000           # what the network was trained on
WINDOW = 10            # seconds it hears at a time

# What the app calls an instrument, and the AudioSet sounds that count as it.
GROUPS = {
    "vocals": ("Singing", "Speech", "Choir", "Rapping", "Male singing", "Female singing"),
    "drums": ("Drum kit", "Drum", "Snare drum", "Drum machine", "Percussion", "Hi-hat"),
    "bass": ("Bass guitar", "Double bass"),
    "guitar": ("Guitar", "Electric guitar", "Acoustic guitar", "Steel guitar, slide guitar",
               "Strum", "Banjo", "Ukulele", "Mandolin"),
    "piano": ("Piano", "Electric piano", "Keyboard (musical)", "Harpsichord"),
    "organ": ("Organ", "Electronic organ", "Hammond organ"),
    "synth": ("Synthesizer", "Sampler"),
    "strings": ("Bowed string instrument", "String section", "Violin, fiddle", "Cello",
                "Orchestra", "Harp"),
    "brass": ("Brass instrument", "Trumpet", "Trombone", "French horn"),
    "woodwind": ("Wind instrument, woodwind instrument", "Flute", "Saxophone", "Clarinet",
                 "Harmonica", "Accordion"),
}


class Block(nn.Module):
    def __init__(self, inputs, outputs):
        super().__init__()
        self.conv1 = nn.Conv2d(inputs, outputs, 3, padding=1, bias=False)
        self.conv2 = nn.Conv2d(outputs, outputs, 3, padding=1, bias=False)
        self.bn1, self.bn2 = nn.BatchNorm2d(outputs), nn.BatchNorm2d(outputs)

    def forward(self, x, pool):
        x = F.relu_(self.bn1(self.conv1(x)))
        x = F.relu_(self.bn2(self.conv2(x)))
        return F.avg_pool2d(x, pool)


class Cnn14(nn.Module):
    def __init__(self):
        super().__init__()
        # The spectrogram is made with the trained model's own stored filters.
        self.real = nn.Parameter(torch.zeros(513, 1, 1024), requires_grad=False)
        self.imag = nn.Parameter(torch.zeros(513, 1, 1024), requires_grad=False)
        self.mel = nn.Parameter(torch.zeros(513, 64), requires_grad=False)
        self.bn0 = nn.BatchNorm2d(64)
        sizes = (1, 64, 128, 256, 512, 1024, 2048)
        for number in range(1, 7):
            setattr(self, f"conv_block{number}", Block(sizes[number - 1], sizes[number]))
        self.fc1 = nn.Linear(2048, 2048)
        self.fc_audioset = nn.Linear(2048, 527)

    def load(self, state):
        state = dict(state)
        state["real"] = state.pop("spectrogram_extractor.stft.conv_real.weight")
        state["imag"] = state.pop("spectrogram_extractor.stft.conv_imag.weight")
        state["mel"] = state.pop("logmel_extractor.melW")
        self.load_state_dict(state)

    def forward(self, wave):                              # (batch, samples)
        x = F.pad(wave[:, None], (512, 512), mode="reflect")
        power = F.conv1d(x, self.real, stride=320) ** 2 + F.conv1d(x, self.imag, stride=320) ** 2
        mel = torch.matmul(power.transpose(1, 2), self.mel)  # (batch, time, 64)
        x = 10 * torch.log10(mel.clamp(min=1e-10))[:, None]
        x = self.bn0(x.transpose(1, 3)).transpose(1, 3)
        for number in range(1, 7):
            x = getattr(self, f"conv_block{number}")(x, (2, 2) if number < 6 else (1, 1))
        x = x.mean(dim=3)
        x = F.max_pool1d(x, 3, 1, 1) + F.avg_pool1d(x, 3, 1, 1)
        x = x.max(dim=2).values + x.mean(dim=2)
        return torch.sigmoid(self.fc_audioset(F.relu_(self.fc1(x))))


def is_ready():
    return WEIGHTS.exists() and LABELS.exists()


@lru_cache(maxsize=1)
def _model():
    with LABELS.open(encoding="utf-8") as file:
        names = [row["display_name"] for row in csv.DictReader(file)]
    columns = {}
    for group, sounds in GROUPS.items():
        missing = [sound for sound in sounds if sound not in names]
        assert not missing, missing
        columns[group] = [names.index(sound) for sound in sounds]
    model = Cnn14()
    model.load(torch.load(WEIGHTS, map_location="cpu", weights_only=True)["model"])
    return model.eval(), columns


def listen(audio):
    """How sure it is that each instrument plays, from 0 to 1, for stereo audio at 44.1 kHz.

    It hears the song ten seconds at a time. An instrument scores what it got in the
    stretches where it was heard best, so one that plays only part of the time still counts.
    """
    model, columns = _model()
    mono = torch.from_numpy(np.ascontiguousarray(audio.mean(axis=1)))
    wave = torchaudio.functional.resample(mono, SAMPLE_RATE, RATE)
    size = WINDOW * RATE
    count = max(1, len(wave) // size)
    wave = F.pad(wave, (0, max(0, size - len(wave))))[:count * size].reshape(count, size)
    with torch.inference_mode():
        heard = torch.cat([model(part) for part in wave.split(8)]).numpy()
    best = max(1, count // 4)  # the best quarter of the song for each sound
    result = {}
    for group, indexes in columns.items():
        per_window = heard[:, indexes].max(axis=1)
        result[group] = round(float(np.sort(per_window)[-best:].mean()), 3)
    return result
