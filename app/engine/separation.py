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
    """The finished split of a song that was used last, or None."""
    done = [cache_folder(song, model) for model in (SIX, FOUR) if is_cached(cache_folder(song, model))]
    return max(done, key=lambda folder: (folder / "meta.json").stat().st_mtime_ns, default=None)


def use(folder):
    """Mark a split as the one shown now."""
    os.utime(folder / "meta.json")
    return folder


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
    """The stems to show. Ones left out are added into "other", so nothing is lost.

    When the drums are split, the drum parts are shown in place of "drums", and whatever
    of the drums the parts missed goes into "other"."""
    info = read_info(folder)
    show = info.get("show") or list(info["scales"])
    stems = {}
    for name, scale in info["scales"].items():
        audio, _ = sf.read(folder / f"{name}.flac", dtype="float32", always_2d=True)
        stems[name] = audio * np.float32(scale)
    parts = [name for name in DRUM_PARTS if name in stems]
    if "drums" in show:
        for name in parts:
            del stems[name]
    elif parts:
        drums = stems.pop("drums")
        stems["other"] = stems["other"] + drums - sum(stems[name] for name in parts)
    for name in [name for name in stems if name not in show]:
        stems["other"] = stems["other"] + stems.pop(name)
    return {name: stems[name] for name in show if name in stems}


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
        return use(six)
    four = cache_folder(song, FOUR)
    if mode != "6" and is_cached(four):
        if mode == "4":
            return use(four)
        if read_info(four).get("mode") == "auto" and not other_has_six(read_info(four)):
            return use(four)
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
            if not other_has_six(describe(four, audio)):
                return use(four)
            heard = None  # Other holds guitar or piano, so use 6 parts after all
    model = FOUR if mode == "4" or (mode == "auto" and not wants_six(heard)) else SIX
    stems = _split(audio, model, report, 0.01, 0.92 if model == SIX or mode != "auto" else 0.45)
    if model == FOUR and mode == "auto":
        # The whole song can hide a guitar or piano under loud drums. Other can't.
        save_stems(four, stems, model=FOUR, mode="auto")
        report(0.47, "Listening to Other")
        if not other_has_six(describe(four, audio)):
            return use(four)
        model, stems = SIX, _split(audio, SIX, report, 0.48, 0.45)
    folder = cache_folder(song, model)
    show = list(stems)
    if model == SIX and mode == "auto":
        report(0.94, "Checking the guitar and piano parts")
        for name in ("guitar", "piano"):
            if not plays(stems[name], name, audio):
                show.remove(name)
    report(0.95, "Saving stems")
    save_stems(folder, stems, model=model, mode=mode)
    write_info(folder, {**read_info(folder), "show": show})
    report(0.97, "Naming what's in Other")
    describe(folder, audio)
    return folder


# How sure the listener must be that a part's own instrument plays in it, to keep the part.
OWN = 0.3


def plays(part, name, song_audio):
    """Whether a guitar or piano part really holds that instrument, not just leakage."""
    from app.engine import instruments

    loudness = float(np.sqrt((song_audio ** 2).mean())) or 1.0
    if float(np.sqrt((part ** 2).mean())) < QUIETEST * loudness:
        return False
    return not instruments.is_ready() or instruments.listen(part)[name] >= OWN


def other_has_six(info):
    """Whether a 4-part split's Other part clearly holds guitar or piano."""
    heard = info.get("other_heard") or {}
    return max(heard.get("guitar", 0), heard.get("piano", 0)) >= 0.5


def _split(audio, model, report, start, span):
    """Runs a Demucs model, reporting progress from `start` to `start + span`."""
    if model_is_downloaded(model):
        os.environ["HF_HUB_OFFLINE"] = "1"  # must be set before Demucs is imported
        report(start, "Loading the model")
    else:
        report(start, "Downloading the model (first time only)")
    import torch
    from demucs.api import Separator

    total = len(audio) + SAMPLE_RATE // 2  # Demucs pads by up to half a second
    words = "Separating" if model == FOUR or start < 0.1 else "Splitting out guitar and piano"

    def on_chunk(info):
        if info["state"] == "end":
            done = min(1.0, (info["segment_offset"] + 1) / total)
            report(start + 0.02 + (span - 0.02) * done, words)

    separator = Separator(model, device="cpu", callback=on_chunk)
    report(start + 0.02, words)
    _, result = separator.separate_tensor(torch.from_numpy(audio.T.copy()), SAMPLE_RATE)
    names = STEMS if model == FOUR else STEMS_6
    return {name: result[name].numpy().T for name in names}


DRUM_MODEL = "MDX23C-DrumSep-aufr33-jarredou.ckpt"
DRUM_PARTS = ("kick", "snare", "toms", "hh", "ride", "crash")
DRUM_MODELS = PROJECT / "models" / "separator"
# The lighter of the model's settings: twice as fast as its default; kick and snare come out
# almost the same (measured on a real song).
DRUM_OVERLAP = 2
# Seconds of work per second of drums on a laptop like this one, for the progress bar.
DRUM_PACE = 4.2


def drum_model_is_downloaded():
    return (DRUM_MODELS / DRUM_MODEL).exists()


def split_drums(song, report=lambda progress, message: None):
    """Split the drums of an already split song into kick, snare, toms, hi-hat, ride and crash.
    Parts that are nearly silent stay in Other. Returns the cache folder."""
    import logging
    import tempfile
    import threading
    import time

    folder = cached(song)
    if folder is None:
        raise RuntimeError("Split the song first, then split its drums.")
    info = read_info(folder)
    if all(name in info["scales"] for name in DRUM_PARTS):
        show = [part for name in info["show"] for part in
                (info.get("drum_show", DRUM_PARTS) if name == "drums" else [name])]
        write_info(folder, {**info, "show": show})
        return folder

    drums, _ = sf.read(folder / "drums.flac", dtype="float32", always_2d=True)
    drums *= np.float32(info["scales"]["drums"])
    report(0.0, "Loading the drum model" if drum_model_is_downloaded()
           else "Downloading the drum model (first time only)")
    from audio_separator.separator import Separator

    with tempfile.TemporaryDirectory(prefix="remixer-drums-") as work:
        work = Path(work)
        sf.write(work / "drums.wav", drums, SAMPLE_RATE, subtype="FLOAT")
        separator = Separator(
            log_level=logging.WARNING, model_file_dir=str(DRUM_MODELS), output_dir=str(work),
            output_format="WAV", mdxc_params={"segment_size": 256, "override_model_segment_size": False,
                                              "batch_size": 1, "overlap": DRUM_OVERLAP, "pitch_shift": 0})
        separator.load_model(model_filename=DRUM_MODEL)

        # The model doesn't say how far it is, so estimate from the time taken.
        expected, started, finished = DRUM_PACE * len(drums) / SAMPLE_RATE, time.time(), threading.Event()

        def tick():
            while not finished.wait(1.0):
                done = min(0.95, (time.time() - started) / expected)
                report(0.02 + 0.9 * done, "Splitting the drums")

        threading.Thread(target=tick, daemon=True).start()
        try:
            files = separator.separate(str(work / "drums.wav"))
        finally:
            finished.set()
        parts = {}
        for file in files:
            name = Path(file).name.split("_(")[1].split(")")[0].lower()
            parts[name], _ = sf.read(work / Path(file).name, dtype="float32", always_2d=True)

    report(0.94, "Saving the drum parts")
    loudness = float(np.sqrt((drums ** 2).mean())) or 1.0
    keep = [name for name in DRUM_PARTS if name in parts
            and float(np.sqrt((parts[name] ** 2).mean())) >= 0.05 * loudness]
    if not keep:
        raise RuntimeError("There is too little in the drums part to split.")
    scales = dict(info["scales"])
    for name in DRUM_PARTS:
        audio = parts.get(name, np.zeros_like(drums))[:len(drums)]
        audio = np.pad(audio, ((0, len(drums) - len(audio)), (0, 0)))
        scales[name] = max(1.0, float(np.abs(audio).max()))
        sf.write(folder / f"{name}.flac", audio / scales[name], SAMPLE_RATE, subtype="PCM_24")
    show = [part for name in info["show"] for part in (keep if name == "drums" else [name])]
    write_info(folder, {**info, "scales": scales, "show": show, "drum_show": keep})
    return folder


def main():
    def report(progress, message):
        print(json.dumps({"progress": round(progress, 4), "message": message}), flush=True)

    try:
        mode = sys.argv[2] if len(sys.argv) > 2 else "auto"
        if mode == "drums":
            folder = split_drums(Path(sys.argv[1]), report)
        else:
            folder = separate(Path(sys.argv[1]), mode, report)
        print(json.dumps({"folder": str(folder)}), flush=True)
    except Exception as error:
        print(json.dumps({"error": str(error) or type(error).__name__}), flush=True)
        raise


if __name__ == "__main__":
    main()
