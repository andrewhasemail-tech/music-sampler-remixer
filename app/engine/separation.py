"""Splitting a song into stems with Demucs, and caching the result.

The app runs this file as a separate process (`python -m app.engine.separation
SONG`), so the window stays responsive and a split can be cancelled. Progress
is printed as one JSON object per line.
"""

import json
import os
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

from app.engine.io import SAMPLE_RATE, decode, file_hash

MODEL = "htdemucs"
STEMS = ("drums", "bass", "vocals", "other")
PROJECT = Path(__file__).resolve().parents[2]
CACHE = PROJECT / "cache"


def cache_folder(song):
    return CACHE / f"{file_hash(song)}-{MODEL}"


def is_cached(folder):
    # meta.json is written last, so its presence means the split finished.
    return (folder / "meta.json").exists()


def save_stems(folder, stems):
    folder.mkdir(parents=True, exist_ok=True)
    scales = {}
    for name, audio in stems.items():
        # Stems can peak above 1.0, which FLAC can't hold, so store a scale.
        scales[name] = max(1.0, float(np.abs(audio).max()))
        sf.write(folder / f"{name}.flac", audio / scales[name], SAMPLE_RATE, subtype="PCM_24")
    (folder / "meta.json").write_text(json.dumps({"scales": scales}), encoding="utf-8")


def load_stems(folder):
    scales = json.loads((folder / "meta.json").read_text(encoding="utf-8"))["scales"]
    stems = {}
    for name in STEMS:
        audio, _ = sf.read(folder / f"{name}.flac", dtype="float32", always_2d=True)
        stems[name] = audio * np.float32(scales[name])
    return stems


def model_is_downloaded():
    home = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface"))
    return any(home.glob("hub/models--adefossez--HTDemucs/snapshots/*/*.safetensors"))


def separate(song, report=lambda progress, message: None):
    """Split `song` unless that was done before. Returns the cache folder."""
    folder = cache_folder(song)
    if is_cached(folder):
        return folder

    if model_is_downloaded():
        os.environ["HF_HUB_OFFLINE"] = "1"  # must be set before Demucs is imported
        report(0.0, "Loading the model")
    else:
        report(0.0, "Downloading the model (first time only)")
    import torch
    from demucs.api import Separator

    audio = decode(song)
    total = len(audio) + SAMPLE_RATE // 2  # Demucs pads by up to half a second

    def on_chunk(info):
        if info["state"] == "end":
            done = min(1.0, (info["segment_offset"] + 1) / total)
            report(0.02 + 0.95 * done, "Separating")

    separator = Separator(MODEL, device="cpu", callback=on_chunk)
    report(0.02, "Separating")
    _, result = separator.separate_tensor(torch.from_numpy(audio.T.copy()), SAMPLE_RATE)
    report(0.98, "Saving stems")
    save_stems(folder, {name: result[name].numpy().T for name in STEMS})
    return folder


def main():
    def report(progress, message):
        print(json.dumps({"progress": round(progress, 4), "message": message}), flush=True)

    try:
        folder = separate(Path(sys.argv[1]), report)
        print(json.dumps({"folder": str(folder)}), flush=True)
    except Exception as error:
        print(json.dumps({"error": str(error) or type(error).__name__}), flush=True)
        raise


if __name__ == "__main__":
    main()
