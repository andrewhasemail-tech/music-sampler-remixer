"""Exporting chosen stems, and remembering the choice for each song.

Only the export toggles decide what is exported. Mute and solo are for
listening and have no effect here.
"""

import json
import re

import numpy as np

from app.engine import io


def safe_name(text):
    return re.sub(r'[<>:"/\\|?*]', "_", text)


def chosen(channels):
    return [name for name, channel in channels.items() if channel.export]


def export_mix(tracks, channels, path, format_name, quality):
    """Mix the chosen stems into one file. Returns {path: details}."""
    names = chosen(channels)
    if not names:
        raise io.AudioError("Choose at least one part to export.")
    mix = np.zeros((max(len(tracks[name]) for name in names), 2), dtype=np.float32)
    for name in names:
        mix[:len(tracks[name])] += tracks[name] * np.float32(channels[name].volume)
    return {path: io.export(mix, path, format_name, quality)}


def separate_paths(channels, folder, song_name, format_name):
    """Where each chosen stem would be saved."""
    extension = io.FORMATS[format_name][0]
    return {name: folder / f"{safe_name(song_name)}_{name}{extension}" for name in chosen(channels)}


def export_separate(tracks, channels, folder, song_name, format_name, quality):
    """Save each chosen stem as its own file. Returns {path: details}."""
    paths = separate_paths(channels, folder, song_name, format_name)
    if not paths:
        raise io.AudioError("Choose at least one part to export.")
    return {
        path: io.export(tracks[name] * np.float32(channels[name].volume), path, format_name, quality)
        for name, path in paths.items()
    }


def save_choice(folder, channels):
    """Keep the export choice next to the song's cached stems."""
    (folder / "project.json").write_text(
        json.dumps({"export": chosen(channels)}), encoding="utf-8")


def load_choice(folder, names):
    """Return the stems chosen last time, or all of them."""
    try:
        saved = json.loads((folder / "project.json").read_text(encoding="utf-8"))["export"]
        return [name for name in names if name in saved]
    except (OSError, ValueError, KeyError, TypeError):
        return list(names)
