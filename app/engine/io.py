"""Reading and writing audio files with ffmpeg.

Inside the app, audio is always a float32 numpy array of shape (frames, 2)
at 44.1 kHz.
"""

import glob
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import numpy as np

SAMPLE_RATE = 44100
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

QUALITIES = ("High", "Standard", "Small file")

# name -> (file extension, {quality: ffmpeg arguments})
FORMATS = {
    "MP3": (".mp3", {
        "High": ["-c:a", "libmp3lame", "-b:a", "320k"],
        "Standard": ["-c:a", "libmp3lame", "-b:a", "192k"],
        "Small file": ["-c:a", "libmp3lame", "-b:a", "128k"],
    }),
    "WAV": (".wav", {
        "High": ["-c:a", "pcm_s24le"],
        "Standard": ["-c:a", "pcm_s16le"],
    }),
    "FLAC": (".flac", {
        "High": ["-c:a", "flac", "-sample_fmt", "s32", "-bits_per_raw_sample", "24"],
        "Standard": ["-c:a", "flac", "-sample_fmt", "s16"],
    }),
    "OGG Vorbis": (".ogg", {
        "High": ["-c:a", "libvorbis", "-q:a", "8"],
        "Standard": ["-c:a", "libvorbis", "-q:a", "5"],
        "Small file": ["-c:a", "libvorbis", "-q:a", "2"],
    }),
    "M4A (AAC)": (".m4a", {
        "High": ["-c:a", "aac", "-b:a", "256k"],
        "Standard": ["-c:a", "aac", "-b:a", "192k"],
        "Small file": ["-c:a", "aac", "-b:a", "128k"],
    }),
    "Opus": (".opus", {
        "High": ["-c:a", "libopus", "-b:a", "192k", "-ar", "48000"],
        "Standard": ["-c:a", "libopus", "-b:a", "128k", "-ar", "48000"],
        "Small file": ["-c:a", "libopus", "-b:a", "64k", "-ar", "48000"],
    }),
    "AIFF": (".aiff", {
        "High": ["-c:a", "pcm_s24be"],
        "Standard": ["-c:a", "pcm_s16be"],
    }),
    "WMA": (".wma", {
        "High": ["-c:a", "wmav2", "-b:a", "192k"],
        "Standard": ["-c:a", "wmav2", "-b:a", "128k"],
    }),
}


class AudioError(Exception):
    """A problem worth showing to the user in plain words."""


def find_tool(name):
    """Locate ffmpeg or ffprobe, including winget's folder if PATH is stale."""
    found = shutil.which(name)
    if found:
        return found
    pattern = os.path.join(
        os.environ.get("LOCALAPPDATA", ""),
        "Microsoft", "WinGet", "Packages", "Gyan.FFmpeg*", "**", name + ".exe",
    )
    matches = glob.glob(pattern, recursive=True)
    if matches:
        return matches[0]
    raise AudioError(f"{name} was not found. Please install FFmpeg.")


def _last_line(stderr):
    lines = stderr.decode("utf-8", "replace").strip().splitlines()
    return lines[-1] if lines else "unknown error"


def decode(path):
    """Read the first audio track of any audio or video file."""
    result = subprocess.run(
        [find_tool("ffmpeg"), "-v", "error", "-nostdin", "-i", str(path),
         "-map", "0:a:0", "-f", "f32le", "-ac", "2", "-ar", str(SAMPLE_RATE), "pipe:1"],
        capture_output=True, creationflags=NO_WINDOW,
    )
    audio = np.frombuffer(result.stdout, dtype=np.float32)
    if result.returncode != 0 or audio.size == 0:
        raise AudioError(f"Could not read any audio from this file.\n{_last_line(result.stderr)}")
    return audio.reshape(-1, 2).copy()


def file_hash(path):
    """Identify a song by its contents, so renaming it keeps its saved stems."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()[:24]


def probe(path):
    """Return codec and duration of a file, as read back by ffprobe."""
    result = subprocess.run(
        [find_tool("ffprobe"), "-v", "error", "-select_streams", "a:0", "-show_entries",
         "stream=codec_name,sample_rate,channels:format=duration", "-of", "json", str(path)],
        capture_output=True, creationflags=NO_WINDOW,
    )
    try:
        data = json.loads(result.stdout)
        stream = data["streams"][0]
        return {
            "codec": stream["codec_name"],
            "sample_rate": int(stream["sample_rate"]),
            "channels": int(stream["channels"]),
            "duration": float(data["format"]["duration"]),
        }
    except (ValueError, KeyError, IndexError):
        raise AudioError(f"The file could not be verified.\n{_last_line(result.stderr)}")


def export(audio, path, format_name, quality="High"):
    """Encode audio to `path`, verify the result, and return its details.

    The file is written under a temporary name and only moved into place once
    it has been checked, so a failed export never damages an existing file.
    """
    path = Path(path)
    if len(audio) == 0:
        raise AudioError("There is nothing to export.")
    extension, qualities = FORMATS[format_name]
    arguments = qualities[quality]

    peak = float(np.abs(audio).max())
    if peak > 1.0:  # turn the whole file down rather than let it distort
        audio = audio / peak * 0.99

    partial = path.with_name(f"{path.stem}.partial{extension}")
    try:
        result = subprocess.run(
            [find_tool("ffmpeg"), "-v", "error", "-y", "-f", "f32le", "-ac", "2",
             "-ar", str(SAMPLE_RATE), "-i", "pipe:0", *arguments, str(partial)],
            input=audio.astype(np.float32).tobytes(),
            capture_output=True, creationflags=NO_WINDOW,
        )
        if result.returncode != 0:
            raise AudioError(
                "Could not save the file there. If this is a Windows-protected folder "
                f"such as Documents or Music, try another one.\n{_last_line(result.stderr)}")
        info = probe(partial)
        expected = len(audio) / SAMPLE_RATE
        if abs(info["duration"] - expected) > 0.25:
            raise AudioError(
                f"The exported file is {info['duration']:.1f} s long but should be {expected:.1f} s.")
        os.replace(partial, path)
    except OSError as error:
        raise AudioError(f"Could not save the file there.\n{error}")
    finally:
        if partial.exists():
            partial.unlink()
    info["size"] = path.stat().st_size
    return info
