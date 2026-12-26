"""The tools the assistant can use, offered over MCP.

Claude Code starts this as a separate process, and open_model.py uses it for other models. Each tool passes its call to the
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
def set_synth(preset: str | None = None, changes: dict | None = None,
              instrument: str | None = None) -> str:
    """Change the synth's sound: start from a preset (by name) and/or change settings, such as
    {"cutoff": 800, "resonance": 0.5, "reverb": 0.3}. Names and ranges are in get_synth. Times
    are seconds, levels 0 to 1, cutoff in Hz, detune in cents. instrument switches between
    "Synth", real instruments (piano, brass, sax, strings…), guitars and drum kits listed in get_synth (a drum part needs a drum kit)."""
    return call("set_synth", preset=preset, changes=changes or {}, instrument=instrument)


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
def send_synth_to_mixer(track: str | None = None, replace_copy: bool = False, fill_mix: bool = False,
                        play: bool = False) -> str:
    """Turn the Synth part into sound with the current synth sound and add it to the Mixer on a
    new track, or on the given track id. For a copy made by reproduce_part, replace_copy=true
    updates the copy's own track in place, still lined up with the original. fill_mix first
    repeats a short part, such as a 2-bar hum, until it is as long as the other synth parts.
    play loops the mix afterwards."""
    return call("send_synth_to_mixer", track=track, replace_copy=replace_copy, fill_mix=fill_mix, play=play)


@server.tool(structured_output=False)
def export_synth_midi(name: str = "Synth part") -> str:
    """Save the Synth part's notes as a MIDI file in the app's exports folder. Existing files
    are never replaced."""
    return call("export_synth_midi", name=name)


Source = Literal["song", "stem", "track", "mix", "synth"]
SOURCE_HELP = """
    source: "song" (the Stem Lab's song), "stem" (one of its parts: give name, such as bass),
    "track" (a Mixer track: give its id as name), "mix" (the whole Mixer mix as exported) or
    "synth" (the Synth part). start_seconds and end_seconds analyse only that stretch.
    The first time takes from a few seconds to a minute; results are remembered."""


def with_sources(function):
    function.__doc__ = function.__doc__.rstrip() + "\n" + SOURCE_HELP
    return function


def _listen(tool, source, name, start_seconds, end_seconds):
    return call(tool, source=source, name=name, start_seconds=start_seconds, end_seconds=end_seconds)


@server.tool(structured_output=False)
@with_sources
def analyze(source: Source = "song", name: str | None = None, start_seconds: float | None = None,
            end_seconds: float | None = None) -> str:
    """Everything at once: tempo, key and chords, loudness, tone, stereo and sections. The user
    sees it in the Analyze panel too."""
    return _listen("analyze", source, name, start_seconds, end_seconds)


@server.tool(structured_output=False)
@with_sources
def analyze_tempo(source: Source = "song", name: str | None = None, start_seconds: float | None = None,
                  end_seconds: float | None = None) -> str:
    """BPM, how sure, whether it's steady, time signature, and beat and bar times (first 16)."""
    return _listen("analyze_tempo", source, name, start_seconds, end_seconds)


@server.tool(structured_output=False)
@with_sources
def analyze_key(source: Source = "song", name: str | None = None, start_seconds: float | None = None,
                end_seconds: float | None = None) -> str:
    """Key and how sure, close alternatives, the chords over time, the most used chords and the
    repeating progression. For a song, drums are left out so the harmony is heard clearly."""
    return _listen("analyze_key", source, name, start_seconds, end_seconds)


@server.tool(structured_output=False)
@with_sources
def analyze_loudness(source: Source = "song", name: str | None = None, start_seconds: float | None = None,
                     end_seconds: float | None = None) -> str:
    """Integrated loudness (LUFS), loudest 3 seconds, loudness range, true peak, RMS, crest factor
    and clipping, with notes about streaming levels."""
    return _listen("analyze_loudness", source, name, start_seconds, end_seconds)


@server.tool(structured_output=False)
@with_sources
def analyze_spectrum(source: Source = "song", name: str | None = None, start_seconds: float | None = None,
                     end_seconds: float | None = None) -> str:
    """Tone: how much is in sub, bass, low-mid, mid, high-mid, presence and air, brightness and
    tilt. For a song or the mix, also compared with a typical finished mix, with notes such as
    muddy, harsh, thin or dull."""
    return _listen("analyze_spectrum", source, name, start_seconds, end_seconds)


@server.tool(structured_output=False)
@with_sources
def analyze_sections(source: Source = "song", name: str | None = None, start_seconds: float | None = None,
                     end_seconds: float | None = None) -> str:
    """The song's sections with times, bars, which ones repeat (same letter) and a guess at
    intro, verse, chorus, bridge or outro, with how loud each is."""
    return _listen("analyze_sections", source, name, start_seconds, end_seconds)


@server.tool(structured_output=False)
@with_sources
def analyze_stereo(source: Source = "song", name: str | None = None, start_seconds: float | None = None,
                   end_seconds: float | None = None) -> str:
    """Stereo width, left-right correlation, what's lost in mono, whether the bass is wide, and
    left-right balance."""
    return _listen("analyze_stereo", source, name, start_seconds, end_seconds)


@server.tool(structured_output=False)
@with_sources
def detect_instruments(source: Source = "song", name: str | None = None, start_seconds: float | None = None,
                       end_seconds: float | None = None) -> str:
    """Which instruments play, each 0 to 1."""
    return _listen("detect_instruments", source, name, start_seconds, end_seconds)


@server.tool(structured_output=False)
@with_sources
def analyze_melody(source: Source = "stem", name: str | None = "vocals", start_seconds: float | None = None,
                   end_seconds: float | None = None) -> str:
    """The notes of a melody or bassline (one note at a time): range, most used notes and the
    notes with times. Without a time range it listens to the first 90 seconds."""
    return _listen("analyze_melody", source, name, start_seconds, end_seconds)


@server.tool(structured_output=False)
def compare_parts(first_source: Source, first_name: str | None, second_source: Source,
                  second_name: str | None, start_seconds: float | None = None,
                  end_seconds: float | None = None) -> str:
    """Where two parts or tracks fight over the same frequencies at the same time (for example
    kick and bass), with which one to cut where."""
    return call("compare_parts", first_source=first_source, first_name=first_name,
                second_source=second_source, second_name=second_name,
                start_seconds=start_seconds, end_seconds=end_seconds)


@server.tool(structured_output=False)
def reproduce_part(stem: Stem) -> str:
    """Copy a part of the Stem Lab's song: its notes (or drum hits) go into the Synth tab on the
    song's beat grid, with a matching synth sound (or a drum kit cut from the song's drums), and
    the copy goes on a Mixer track lined up under the original, which is muted so the copy is
    heard. Says how closely the notes match. Takes one to three minutes. Then use ab_compare,
    the tweak tools, and send_synth_to_mixer with replace_copy to update the copy."""
    return call("reproduce_part", stem=stem)


@server.tool(structured_output=False)
def ab_compare(which: Literal["original", "copy", "both"]) -> str:
    """For a copied part: hear the original, the copy, or both, by muting their Mixer tracks."""
    return call("ab_compare", which=which)


@server.tool(structured_output=False)
def transpose_part(semitones: int, stay_in_key: bool = False, key: str | None = None,
                   scale: Literal["major", "minor"] = "major") -> str:
    """Move the Synth part's notes up or down. With stay_in_key, semitones counts steps of the
    given key's scale instead, so every note stays in key."""
    return call("transpose_part", semitones=semitones, stay_in_key=stay_in_key, key=key, scale=scale)


@server.tool(structured_output=False)
def change_part_key(from_key: str, to_key: str, from_scale: Literal["major", "minor"] = "major",
                    to_scale: Literal["major", "minor"] = "major") -> str:
    """Play the Synth part in another key or mode (for example A minor to C major): each note
    keeps its place in the scale."""
    return call("change_part_key", from_key=from_key, to_key=to_key, from_scale=from_scale, to_scale=to_scale)


@server.tool(structured_output=False)
def change_rhythm(action: Literal["half_time", "double_time", "shift", "humanize", "simplify", "straighten"],
                  amount: float | None = None) -> str:
    """Change the Synth part's rhythm. shift moves it by `amount` beats; humanize adds a little
    timing and loudness wobble (amount 0 to 1); simplify keeps only notes on every `amount`
    beats (default 1); straighten lines notes up on a grid of `amount` beats (default 0.25)."""
    return call("change_rhythm", action=action, amount=amount)


@server.tool(structured_output=False)
def reharmonize_part(chords: list[str], beats_per_chord: float = 4.0) -> str:
    """Fit the Synth part to new chords, repeating them, such as ["Am", "F", "C", "G"]. Each note
    moves to the nearest note of the chord playing then; bass notes go to the root."""
    return call("reharmonize_part", chords=chords, beats_per_chord=beats_per_chord)


@server.tool(structured_output=False)
def edit_synth_notes(add: list[dict] | None = None, remove_from_beat: float | None = None,
                     remove_to_beat: float | None = None, replace_all: bool = False) -> str:
    """Add notes to the Synth part, each {"start_beat": 0, "beats": 1, "note": "C3", "velocity":
    0.8}, and/or remove the notes starting between two beats. replace_all starts from empty.
    Beat 0 is the start of the part; 4 beats per bar. Drum kits use General MIDI notes:
    36 kick, 38 snare, 42 hi-hat, 45 tom, 49 crash, 51 ride."""
    return call("edit_synth_notes", add=add, remove_from_beat=remove_from_beat,
                remove_to_beat=remove_to_beat, replace_all=replace_all)


@server.tool(structured_output=False)
def listen_to_hum(sound: str = "Whatever fits", tempo: Literal["auto", "follow_me", "count_in"] = "auto",
                  with_mix: bool = False) -> str:
    """Turn on the microphone and listen to the user hum a tune, sing a riff or beatbox, until
    they go quiet. The notes go into the Synth, played by `sound`, and loop. The app tells the
    user when to start. tempo: auto counts them in when the Mixer has a beat to match and
    otherwise follows them. sound is "Whatever fits" or any sound write_part takes. with_mix plays the Mixer meanwhile (they need headphones)."""
    return call("listen_to_hum", sound=sound, tempo=tempo, with_mix=with_mix)


@server.tool(structured_output=False)
def play_hum_with(sound: str) -> str:
    """Play the last hum with another sound, without humming it again: any
    sound write_part takes."""
    return call("play_hum_with", sound=sound)


@server.tool(structured_output=False)
def write_part(
    name: str,
    sound: str,
    bars: int = 4,
    bpm: float | None = None,
    notes: str | None = None,
    step_beats: float = 0.25,
    chords: list[str] | None = None,
    chord_rhythm: Literal["hold", "halves", "quarters", "offbeats", "disco", "funk", "ballad", "arpeggio"] = "hold",
    beats_per_chord: float = 4.0,
    drums: dict[str, str] | None = None,
    replace_track: str | None = None,
    play: bool = True,
) -> str:
    """The quickest way to make music: write one whole part, put it on its own Mixer track and
    loop the mix. Call it once for each instrument. Give exactly one of:
    - drums: a sixteenth-note pattern per drum, repeated to fill the bars, x hit, X loud, o soft,
      . rest, such as {"kick": "x...x...x...x...", "snare": "....x.......x...", "hat": "..x...x...x...x."}.
      Drums: kick, snare, hat, tom, crash, ride.
    - chords: such as ["Am7", "Dm7", "G7", "Cmaj7"], played with chord_rhythm.
    - notes: steps of step_beats beats each, such as "A2 - . A3 C3 - E3 .": a note name starts a
      note, - holds it, . rests, + joins notes (C4+E4), ! accents. Repeats to fill the bars.
    sound: a preset (Fat Bass, 808 Sub, Acid Line, Warm Pad, Strings, Super Lead, Square Lead,
    Pluck, Electric Keys, Organ, Phaser Organ, Brass, Bell, Chiptune), a real
    instrument (Piano: Clean, Piano: Honky-tonk, Electric piano: Clean, Trumpet: Clean, Trumpet: Muted,
    Trombone: Clean, French horn: Clean, Tuba: Clean, Brass section: Clean, Alto sax: Clean, Tenor sax: Clean,
    Baritone sax: Clean, Flute: Clean, Clarinet: Clean, Oboe: Clean, Violin: Clean, Cello: Clean,
    String section: Clean, Double bass: Clean; prefer these when a real
    instrument is asked for), a guitar (Guitar: Clean, Guitar:
    Distorted, Guitar: Power chords, Guitar: Plucked bass) or, for drums, Drums: 808, Drums:
    Acoustic-ish or Drums: Electro. bpm is only for the first part: later parts use the mix's.
    replace_track rewrites the part on that track id instead of adding a track."""
    return call("write_part", name=name, sound=sound, bars=bars, bpm=bpm, notes=notes, step_beats=step_beats,
                chords=chords, chord_rhythm=chord_rhythm, beats_per_chord=beats_per_chord, drums=drums,
                replace_track=replace_track, play=play)


if __name__ == "__main__":
    server.run()
