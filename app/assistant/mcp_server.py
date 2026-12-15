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

# Guitar and piano exist only when the song was split into 6 parts, and kick to crash only when
# the drums were split (hh is the hi-hat). get_state lists the stems there are.
Stem = Literal["drums", "bass", "vocals", "guitar", "piano", "other",
               "kick", "snare", "toms", "hh", "ride", "crash"]
Format = Literal["MP3", "WAV", "FLAC", "OGG Vorbis", "M4A (AAC)", "Opus", "AIFF", "WMA"]

server = MCPServer("remixer")


def given(**values):
    return {name: value for name, value in values.items() if value is not None}


def percent(value):
    return None if value is None else value / 100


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
    """Get the Stem Lab: the open song, its length, playback position, and every stem's volume,
    mute, solo, effects and export choice. Also says which view the user is looking at. The user can change controls at any time, so check first."""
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
    return call("set_effect", stem=stem, tempo_all_stems=tempo_all_stems, changes=given(
        gain_db=gain_db, pitch=pitch_semitones, tempo=tempo, low_db=low_eq_db, high_db=high_eq_db,
        reverb=percent(reverb_percent), trim_start=trim_start_seconds, trim_end=trim_end_seconds,
        loop=loop))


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
    """Control playback of the song in the Stem Lab. `seconds` is where to go when the action is seek."""
    return call("playback", action=action, seconds=seconds)


@server.tool(structured_output=False)
def separate(mode: Literal["auto", "4", "6"] = "auto") -> str:
    """Start splitting the open song into stems. It runs in the background and takes a bit over
    twice the song's length. Mode "4" gives drums, bass, vocals and other. Mode "6" also gives
    guitar and piano. "auto" listens first and adds guitar and piano only if it hears them. Can
    also re-split a song that is already split, to get 4 or 6 parts instead."""
    return call("separate", mode=mode)


@server.tool(structured_output=False)
def split_drums() -> str:
    """Split the drums stem into kick, snare, toms, hh (hi-hat), ride and crash. Ones that are
    nearly silent stay in other. Runs in the background and takes about 4 times the song's
    length. Every Stem Lab control goes back to its default afterwards, so ask first if the user
    has changed things."""
    return call("split_drums")


@server.tool(structured_output=False)
def export(
    format: Format = "MP3",
    quality: Literal["High", "Standard", "Small file"] = "High",
    separate_files: bool = False,
) -> str:
    """Save the Stem Lab's stems chosen for export, as one mix or as separate files, in the app's exports
    folder. Existing files are never replaced. Effects and volume are included; mute and solo are
    not. Only call this after the user has agreed to what will be exported."""
    return call("export", format=format, quality=quality, separate_files=separate_files)


@server.tool(structured_output=False)
def get_mixer() -> str:
    """Get the Mixer: every track with its id, name, volume, pan, mute, solo, effects and clips,
    the master settings, tempo in BPM, length, playback, and which track and clip the user has
    selected ("this track" usually means that one). Check it before changing the mix."""
    return call("get_mixer")


@server.tool(structured_output=False)
def send_to_mixer(stems: list[Stem], track: str | None = None) -> str:
    """Add stems from the Stem Lab to the Mixer as they sound now, each on a new track. Give a
    track id to put them on that track instead, after its other clips if they would overlap."""
    return call("send_to_mixer", stems=stems, track=track)


@server.tool(structured_output=False)
def set_track(
    track: str,
    name: str | None = None,
    volume_percent: int | None = None,
    pan: int | None = None,
    muted: bool | None = None,
    solo: bool | None = None,
) -> str:
    """Change a mixer track, given its id such as "t1". volume_percent 0 to 150; pan -100 (left)
    to 100 (right). Here, unlike in the Stem Lab, mute and solo do affect the exported mix."""
    return call("set_track", track=track, changes=given(
        name=name, volume=percent(volume_percent), pan=percent(pan), muted=muted, solo=solo))


@server.tool(structured_output=False)
def set_track_effects(
    track: str,
    gain_db: int | None = None,
    pitch_semitones: int | None = None,
    tempo: float | None = None,
    low_eq_db: int | None = None,
    high_eq_db: int | None = None,
    reverb_percent: int | None = None,
) -> str:
    """Change the effects on one mixer track. The ranges are the same as for set_effect. Tempo
    applies to this track only, so use it to match tracks from songs with different speeds.
    A pitch or tempo change on a long track can take half a minute to be heard."""
    return call("set_track_effects", track=track, changes=given(
        gain_db=gain_db, pitch=pitch_semitones, tempo=tempo, low_db=low_eq_db, high_db=high_eq_db,
        reverb=percent(reverb_percent)))


@server.tool(structured_output=False)
def delete_track(track: str) -> str:
    """Delete a mixer track and its clips. It can be undone."""
    return call("delete_track", track=track)


@server.tool(structured_output=False)
def edit_clip(
    clip: str,
    action: Literal["move", "trim_start", "trim_end", "split", "duplicate", "delete"],
    seconds: float | None = None,
) -> str:
    """Edit a clip in the Mixer, given its id such as "c1". `seconds` is a time on the mixer's
    timeline: where the clip should begin (move), where its left or right edge should be
    (trim_start, trim_end) or where to cut it (split). A duplicate goes right after the clip."""
    return call("edit_clip", clip=clip, action=action, seconds=seconds)


@server.tool(structured_output=False)
def set_fade(
    which: Literal["in", "out"],
    start_seconds: float,
    end_seconds: float,
    clip: str | None = None,
    curve: Literal["linear", "smooth", "exponential"] = "smooth",
) -> str:
    """Fade a clip in or out, or the whole mix if no clip is given. Both are times on the mixer's
    timeline, within the clip. A fade in normally starts where the clip starts, and a fade out ends
    where it ends; there is silence beyond them. The same time twice removes the fade."""
    return call("set_fade", which=which, start_seconds=start_seconds, end_seconds=end_seconds,
                clip=clip, curve=curve)


@server.tool(structured_output=False)
def set_master(
    volume_percent: int | None = None,
    low_eq_db: int | None = None,
    high_eq_db: int | None = None,
    compressor_percent: int | None = None,
    reverb_percent: int | None = None,
    limiter: bool | None = None,
) -> str:
    """Change the master, which affects the whole mix. Volume 0 to 150, EQ -18 to 18, compressor
    and reverb 0 to 100. The limiter prevents distortion and is normally on."""
    return call("set_master", changes=given(
        volume=percent(volume_percent), low_db=low_eq_db, high_db=high_eq_db,
        compressor=percent(compressor_percent), reverb=percent(reverb_percent), limiter=limiter))


@server.tool(structured_output=False)
def mixer_playback(action: Literal["play", "pause", "stop", "seek"], seconds: float = 0) -> str:
    """Control playback of the mix. `seconds` is where to go when the action is seek."""
    return call("mixer_playback", action=action, seconds=seconds)


@server.tool(structured_output=False)
def set_mixer_loop(
    on: bool, start_seconds: float | None = None, end_seconds: float | None = None
) -> str:
    """Make playback of the mix repeat a section, given its times on the timeline, or turn that
    off. It affects playback only, not exports."""
    return call("set_mixer_loop", on=on, start_seconds=start_seconds, end_seconds=end_seconds)


@server.tool(structured_output=False)
def undo_mixer(action: Literal["undo", "redo"] = "undo") -> str:
    """Undo or redo the last change in the Mixer, including changes the user made."""
    return call("undo_mixer", action=action)


@server.tool(structured_output=False)
def export_mix(
    format: Format = "MP3",
    quality: Literal["High", "Standard", "Small file"] = "High",
) -> str:
    """Save the whole mix, with master effects, in the app's exports folder. Muted tracks are left
    out. Existing files are never replaced. Only call this after the user has agreed to it."""
    return call("export_mix", format=format, quality=quality)


@server.tool(structured_output=False)
def get_synth() -> str:
    """Get the Synth view: the presets, every setting of the current sound with its range, the
    tempo, the part's length in bars (4 beats each) and its notes."""
    return call("get_synth")


@server.tool(structured_output=False)
def set_synth(preset: str | None = None, changes: dict | None = None) -> str:
    """Change the synth's sound: start from a preset (by name) and/or change settings, such as
    {"cutoff": 800, "resonance": 0.5, "reverb": 0.3}. Names and ranges are in get_synth. Times
    are seconds, levels 0 to 1, cutoff in Hz, detune in cents."""
    return call("set_synth", preset=preset, changes=changes or {})


@server.tool(structured_output=False)
def make_synth_pattern(
    style: Literal["bassline", "chords", "arpeggio", "melody"],
    key: str = "C",
    scale: Literal["major", "minor"] = "minor",
    bars: int = 4,
    bpm: float | None = None,
) -> str:
    """Write a simple part into the Synth's piano roll over a common chord progression
    (I-V-vi-IV in major, i-VI-III-VII in minor), replacing the notes there. key is a note name
    such as A, F# or Bb. Pick a fitting preset with set_synth too."""
    return call("make_synth_pattern", style=style, key=key, scale=scale, bars=bars, bpm=bpm)


@server.tool(structured_output=False)
def synth_playback(action: Literal["play", "stop"]) -> str:
    """Play the Synth part on a loop, or stop it."""
    return call("synth_playback", action=action)


@server.tool(structured_output=False)
def send_synth_to_mixer(track: str | None = None) -> str:
    """Turn the Synth part into sound with the current synth sound and add it to the Mixer on a
    new track, or on the given track id."""
    return call("send_synth_to_mixer", track=track)


@server.tool(structured_output=False)
def export_synth_midi(name: str = "Synth part") -> str:
    """Save the Synth part's notes as a MIDI file in the app's exports folder. Existing files
    are never replaced."""
    return call("export_synth_midi", name=name)


if __name__ == "__main__":
    server.run()
