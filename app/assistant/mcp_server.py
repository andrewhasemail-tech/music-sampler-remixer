"""The tools Claude can use, offered over MCP.

Claude Code starts this as a separate process. Each tool passes its call to the
running app through a local connection protected by a random token, and the app
does the work. This file stands alone and can't touch files or run commands.
"""

import json
import os
import socket
from typing import Literal

from mcp.server.mcpserver import MCPServer

Stem = Literal["drums", "bass", "vocals", "other"]
Format = Literal["MP3", "WAV", "FLAC", "OGG Vorbis", "M4A (AAC)", "Opus", "AIFF", "WMA"]

server = MCPServer("remixer")


def call(tool, **arguments):
    request = {"token": os.environ["REMIXER_TOKEN"], "tool": tool, "arguments": arguments}
    try:
        # Exporting a long song can take a few minutes.
        with socket.create_connection(
                ("127.0.0.1", int(os.environ["REMIXER_PORT"])), timeout=600) as connection:
            connection.sendall(json.dumps(request).encode() + b"\n")
            with connection.makefile("rb") as reply:
                return reply.readline().decode() or '{"error": "The app did not answer."}'
    except OSError as error:
        return json.dumps({"error": f"Could not reach the app: {error}"})


@server.tool(structured_output=False)
def get_state() -> str:
    """Get the open song, its length, playback position, and every stem's volume, mute, solo,
    effects and export choice. The user can change controls at any time, so check first."""
    return call("get_state")


@server.tool(structured_output=False)
def set_volume(stem: Stem, percent: int) -> str:
    """Set a stem's volume, from 0 to 150 percent. 100 is the original level."""
    return call("set_volume", stem=stem, percent=percent)


@server.tool(structured_output=False)
def set_mute(stem: Stem, muted: bool) -> str:
    """Mute or unmute a stem. This affects playback only, not exports."""
    return call("set_mute", stem=stem, muted=muted)


@server.tool(structured_output=False)
def set_solo(stem: Stem, solo: bool) -> str:
    """Solo or unsolo a stem. This affects playback only, not exports."""
    return call("set_solo", stem=stem, solo=solo)


@server.tool(structured_output=False)
def set_effect(
    stem: Stem,
    gain_db: int | None = None,
    pitch_semitones: int | None = None,
    tempo: float | None = None,
    tempo_all_stems: bool = True,
    low_eq_db: int | None = None,
    high_eq_db: int | None = None,
    reverb_percent: int | None = None,
    trim_start_seconds: float | None = None,
    trim_end_seconds: float | None = None,
    loop: bool | None = None,
) -> str:
    """Change a stem's effects. Anything left out stays as it is.

    gain_db -24 to 24; pitch_semitones -12 to 12; tempo 0.5 to 2.0, where 1.0 is the original
    speed; low_eq_db and high_eq_db -18 to 18; reverb_percent 0 to 100. Tempo applies to every
    stem unless tempo_all_stems is false, which makes the stems drift out of time.

    The trim times keep only that section, in seconds of the original song, with silence around
    it. Trim end 0 means the end of the song. With loop on, the section repeats through the song.
    The sound updates a few seconds after the change.
    """
    values = {
        "gain_db": gain_db, "pitch": pitch_semitones, "tempo": tempo, "low_db": low_eq_db,
        "high_db": high_eq_db, "reverb": None if reverb_percent is None else reverb_percent / 100,
        "trim_start": trim_start_seconds, "trim_end": trim_end_seconds, "loop": loop}
    return call("set_effect", stem=stem, tempo_all_stems=tempo_all_stems,
                changes={name: value for name, value in values.items() if value is not None})


@server.tool(structured_output=False)
def reset_effects(stem: Stem) -> str:
    """Remove every effect, trim and loop from a stem. Its tempo stays as it is, so the stems
    stay in time with each other."""
    return call("reset_effects", stem=stem)


@server.tool(structured_output=False)
def set_export_selection(stems: list[Stem]) -> str:
    """Choose which stems are exported. The ones not listed are left out."""
    return call("set_export_selection", stems=stems)


@server.tool(structured_output=False)
def playback(action: Literal["play", "pause", "stop", "seek"], seconds: float = 0) -> str:
    """Control playback. `seconds` is where to go when the action is seek."""
    return call("playback", action=action, seconds=seconds)


@server.tool(structured_output=False)
def separate() -> str:
    """Start splitting the open song into stems. It runs in the background and takes a bit over
    twice the song's length. Only needed when get_state says the song is not split yet."""
    return call("separate")


@server.tool(structured_output=False)
def export(
    format: Format = "MP3",
    quality: Literal["High", "Standard", "Small file"] = "High",
    separate_files: bool = False,
) -> str:
    """Save the stems chosen for export, as one mix or as separate files, in the app's exports
    folder. Existing files are never replaced. Effects and volume are included; mute and solo are
    not. Only call this after the user has agreed to what will be exported."""
    return call("export", format=format, quality=quality, separate_files=separate_files)


if __name__ == "__main__":
    server.run()
