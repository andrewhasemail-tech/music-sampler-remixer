"""Splitting a song into stems with Demucs, and caching the result.

The app runs this file as a separate process (`python -m app.engine.separation
SONG [MODE]`), so the window stays responsive and a split can be cancelled.
Progress is printed as one JSON object per line.

MODE is "4" (drums, bass, vocals, other), "6" (adds guitar and piano) or
"auto", which listens first and uses 6 parts only if guitar or piano plays.
"""

import json
import os
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

from app.engine.io import SAMPLE_RATE, decode, file_hash

FOUR, SIX = "htdemucs", "htdemucs_6s"
STEMS = ("drums", "bass", "vocals", "other")
STEMS_6 = ("drums", "bass", "vocals", "guitar", "piano", "other")
MODES = ("auto", "4", "6")
PROJECT = Path(__file__).resolve().parents[2]
CACHE = PROJECT / "cache"

# How sure the listener must be (0 to 1) before an instrument counts as playing.
HEARD = 0.2
# Instruments that may be named in the "other" stem's label.
EXTRAS = ("guitar", "piano", "organ", "synth", "strings", "brass", "woodwind")
# A guitar or piano stem quieter than this share of the song is mostly leakage.
QUIETEST = 0.06


def cache_folder(song, model=FOUR):
    return CACHE / f"{file_hash(song)}-{model}"


def is_cached(folder):
    # meta.json is written last, so its presence means the split finished.
    return (folder / "meta.json").exists()


def cached(song):
    """The best finished split of a song, or None."""
    for model in (SIX, FOUR):
        if is_cached(cache_folder(song, model)):
            return cache_folder(song, model)
    return None


def read_info(folder):
    """What is known about a split: model, shown stems, instruments heard and so on."""
    return json.loads((folder / "meta.json").read_text(encoding="utf-8"))


def write_info(folder, info):
    path = folder / "meta.json"
    partial = path.with_suffix(".partial")
    partial.write_text(json.dumps(info), encoding="utf-8")
    os.replace(partial, path)


def save_stems(folder, stems, **info):
    folder.mkdir(parents=True, exist_ok=True)
    scales = {}
    for name, audio in stems.items():
        # Stems can peak above 1.0, which FLAC can't hold, so store a scale.
        scales[name] = max(1.0, float(np.abs(audio).max()))
        sf.write(folder / f"{name}.flac", audio / scales[name], SAMPLE_RATE, subtype="PCM_24")
    write_info(folder, {"scales": scales, "show": list(stems), **info})


def load_stems(folder):
    """The stems to show. Ones left out are added into "other"."""
    info = read_info(folder)
    show = info.get("show") or list(info["scales"])
    stems = {}
    for name, scale in info["scales"].items():
        audio, _ = sf.read(folder / f"{name}.flac", dtype="float32", always_2d=True)
        stems[name] = audio * np.float32(scale)
    for name in [name for name in stems if name not in show]:
        stems["other"] = stems["other"] + stems.pop(name)
    order = [name for name in STEMS_6 if name in stems]
    return {name: stems[name] for name in order}


def other_label(heard, shown):
    """The instruments that are probably in the "other" stem, loudest first."""
    found = [(heard[name], name) for name in EXTRAS
             if name not in shown and heard.get(name, 0) >= HEARD]
    return [name for _, name in sorted(found, reverse=True)][:3]


def describe(folder, song_audio=None):
    """Listen to a split song and note what plays, unless that was done before.
    Returns the information saved with it."""
    from app.engine import instruments

    info = read_info(folder)
    if "heard" in info or not instruments.is_ready():
        return info
    stems = load_stems(folder)
    if song_audio is None:
        song_audio = sum(stems.values())
    info["heard"] = instruments.listen(song_audio)
    info["other_heard"] = instruments.listen(stems["other"])
    info["other"] = other_label(info["other_heard"], stems)
    write_info(folder, info)
    return info


def model_is_downloaded(model):
    from demucs.hf import hf_repo_name

    home = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface"))
    return any(home.glob(f"hub/models--adefossez--{hf_repo_name(model)}/snapshots/*/*.safetensors"))


def wants_six(heard):
    return heard is None or max(heard["guitar"], heard["piano"]) >= HEARD


def separate(song, mode="auto", report=lambda progress, message: None):
    """Split `song` unless that was done before. Returns the cache folder."""
    six = cache_folder(song, SIX)
    if mode != "4" and is_cached(six):
        if mode == "6":  # show every part, even ones that Auto left in "other"
            write_info(six, {**read_info(six), "show": list(STEMS_6)})
        return six
    four = cache_folder(song, FOUR)
    if mode != "6" and is_cached(four):
        if mode == "4" or read_info(four).get("mode") == "auto":
            return four
    if mode == "4" and is_cached(six):
        # No need to split again: guitar and piano go back into "other".
        write_info(six, {**read_info(six), "show": list(STEMS)})
        return six

    report(0.0, "Opening the song")
    audio = decode(song)
    heard = None
    if mode == "auto":
        from app.engine import instruments
        if instruments.is_ready():
            report(0.0, "Listening for instruments")
            heard = instruments.listen(audio)
        if not wants_six(heard) and is_cached(four):
            return four
    model = FOUR if mode == "4" or (mode == "auto" and not wants_six(heard)) else SIX
    folder = cache_folder(song, model)

    if model_is_downloaded(model):
        os.environ["HF_HUB_OFFLINE"] = "1"  # must be set before Demucs is imported
        report(0.01, "Loading the model")
    else:
        report(0.01, "Downloading the model (first time only)")
    import torch
    from demucs.api import Separator

    total = len(audio) + SAMPLE_RATE // 2  # Demucs pads by up to half a second

    def on_chunk(info):
        if info["state"] == "end":
            done = min(1.0, (info["segment_offset"] + 1) / total)
            report(0.03 + 0.9 * done, "Separating")

    separator = Separator(model, device="cpu", callback=on_chunk)
    report(0.03, "Separating")
    _, result = separator.separate_tensor(torch.from_numpy(audio.T.copy()), SAMPLE_RATE)
    names = STEMS if model == FOUR else STEMS_6
    stems = {name: result[name].numpy().T for name in names}
    show = list(names)
    if model == SIX and mode == "auto":
        # A stem that is nearly silent is only what leaked from other instruments.
        loudness = float(np.sqrt((audio ** 2).mean())) or 1.0
        for name in ("guitar", "piano"):
            quiet = float(np.sqrt((stems[name] ** 2).mean())) < QUIETEST * loudness
            if quiet or (heard is not None and heard[name] < HEARD):
                show.remove(name)
    report(0.95, "Saving stems")
    save_stems(folder, stems, model=model, mode=mode)
    write_info(folder, {**read_info(folder), "show": show})
    report(0.97, "Naming what's in Other")
    describe(folder, audio)
    return folder


def main():
    def report(progress, message):
        print(json.dumps({"progress": round(progress, 4), "message": message}), flush=True)

    try:
        mode = sys.argv[2] if len(sys.argv) > 2 else "auto"
        folder = separate(Path(sys.argv[1]), mode, report)
        print(json.dumps({"folder": str(folder)}), flush=True)
    except Exception as error:
        print(json.dumps({"error": str(error) or type(error).__name__}), flush=True)
        raise


if __name__ == "__main__":
    main()
