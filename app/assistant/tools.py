"""Carrying out the assistant's tool calls in the app.

`Bridge` receives calls from mcp_server.py and `Tools` applies them to the
window. Both live on the window's own thread, so they can safely use controls.
"""

import hmac
import json
import logging
import secrets
from dataclasses import asdict, replace

from PySide6.QtCore import QObject
from PySide6.QtNetwork import QHostAddress, QTcpServer

from app.engine import exporting, io, project as edits, separation, synth
from app.assistant.analysis_tools import CHANGING, LISTENING, AnalysisTools
from app.assistant.making_tools import HUMMING, MakingTools
from app.ui import synth_view
from app.engine.effects import StemSettings
from app.engine.mixer import channel_gains
from app.engine.separation import PROJECT
from app.ui.effects_panel import MASTER_SLIDERS, SLIDERS


def _ranges(specs):
    return {field: (low / scale, high / scale, scale) for field, _, low, high, scale, _ in specs}


RANGES = _ranges(SLIDERS)
MASTER_RANGES = {**_ranges(MASTER_SLIDERS), "volume": (0, 1.5, 100)}
TRACK_RANGES = {"volume": (0, 1.5, 100), "pan": (-1, 1, 100)}

INSTANT = ("get_state", "set_volume", "set_mute", "set_solo", "set_effect", "reset_effects",
           "set_export_selection", "playback", "separate", "split_drums", "get_mixer", "set_track",
           "set_track_effects", "delete_track", "edit_clip", "set_master", "mixer_playback", "set_mixer_loop", "set_fade",
           "undo_mixer", "get_synth", "set_synth", "make_synth_pattern", "synth_playback",
           "export_synth_midi", *CHANGING)
SLOW = ("export", "send_to_mixer", "export_mix", "send_synth_to_mixer", *LISTENING, *HUMMING)  # these answer later


class ToolError(Exception):
    """Explains to Claude why something could not be done."""


def _checked(changes, ranges):
    """Round values to what the sliders can show, refusing any outside their range."""
    result = dict(changes)
    for field, value in changes.items():
        if field in ranges:
            low, high, scale = ranges[field]
            if not low <= value <= high:
                raise ToolError(f"{field} must be from {low:g} to {high:g}.")
            result[field] = round(value * scale) / scale
    return result


def _free_path(name, extension):
    """A path in the exports folder that replaces nothing."""
    folder = PROJECT / "exports"
    folder.mkdir(exist_ok=True)
    path, number = folder / f"{name}{extension}", 1
    while path.exists():
        number += 1
        path = folder / f"{name} ({number}){extension}"
    return path


def _check_format(format, quality):
    if format not in io.FORMATS:
        raise ToolError(f"Unknown format {format}.")
    extension, qualities = io.FORMATS[format]
    if quality not in qualities:
        raise ToolError(f"{format} quality must be one of: {', '.join(qualities)}.")
    return extension


def _saved(reply):
    return lambda files: reply({
        "saved_in": str(PROJECT / "exports"),
        "files": [{"name": path.name, "seconds": round(info["duration"], 1),
                   "megabytes": round(info["size"] / 1048576, 1)}
                  for path, info in files.items()]})


def _play(player, action, seconds):
    if action == "play":
        try:
            player.play()
        except Exception as error:
            raise ToolError(f"Could not play sound: {error}")
    elif action == "pause":
        player.pause()
    elif action == "stop":
        player.stop()
    elif action == "seek":
        player.seek(seconds * io.SAMPLE_RATE)
    else:
        raise ToolError(f"Unknown action {action}.")
    return {"playing": player.playing,
            "position_seconds": round(player.position / io.SAMPLE_RATE, 1)}


class Tools(AnalysisTools, MakingTools):
    def __init__(self, window):
        self._window = window

    def call(self, name, arguments, reply):
        """Run a tool. `reply` is called with the result, possibly later."""
        try:
            if name in SLOW:
                getattr(self, name)(reply, **arguments)
            elif name in INSTANT:
                reply(getattr(self, name)(**arguments))
            else:
                raise ToolError(f"There is no tool called {name}.")
        except ToolError as error:
            reply({"error": str(error)})
        except Exception as error:
            logging.exception("Assistant tool %s failed", name)
            reply({"error": f"Unexpected problem: {error}"})

    def _row(self, stem):
        if not self._window.stems:
            raise ToolError("No split song is open, so there are no stems yet. "
                            "Open a song and separate it first.")
        if stem not in self._window.stems:
            raise ToolError(f"There is no stem called {stem}.")
        self._window.show_page("lab")  # so the user sees the controls move
        return self._window.rows[stem]

    def get_state(self):
        window = self._window
        shown = {"view_on_screen": {"mixer": "Mixer", "lab": "Stem Lab", "synth": "Synth"}[window.page],
                 "mixer_tracks": len(window.mixer.project.tracks)}
        if window.song is None:
            return {**shown, "song": None, "note": "No song is open in the Stem Lab. The user can "
                                                   "open one there with Open song."}
        state = {
            **shown,
            "song": window.song.stem,
            "split_into_stems": bool(window.stems),
            "separating_now": window.separating,
            "duration_seconds": round(window.player.length / io.SAMPLE_RATE, 1),
            "position_seconds": round(window.player.position / io.SAMPLE_RATE, 1),
            "playing": window.player.playing,
        }
        if window.stems:
            gains = channel_gains(window.channels)
            state["stems"] = {name: self._describe(name, gains[name] > 0) for name in window.stems}
        heard = window.heard_instruments()
        if heard:
            state["instruments_heard"] = heard
        if window.info.get("other"):
            state["probably_in_other_stem"] = window.info["other"]
        return state

    def _describe(self, name, audible):
        channel = self._window.channels[name]
        return {
            "volume_percent": round(channel.volume * 100), "muted": channel.muted,
            "solo": channel.solo, "audible": audible, "export": channel.export,
            "effects": asdict(self._window.settings[name]),
        }

    def set_volume(self, stem, percent):
        row = self._row(stem)
        if not 0 <= percent <= 150:
            raise ToolError("Volume must be from 0 to 150 percent.")
        row.set_volume(percent)
        return {"stem": stem, "volume_percent": percent}

    def set_mute(self, stem, muted):
        self._row(stem).set_mute(muted)
        return {"stem": stem, "muted": muted}

    def set_solo(self, stem, solo):
        self._row(stem).set_solo(solo)
        return {"stem": stem, "solo": solo}

    def set_effect(self, stem, changes, tempo_all_stems=True):
        self._row(stem)
        changes = _checked(changes, RANGES)
        settings = replace(self._window.settings[stem], **changes)
        duration = len(self._window.stems[stem]) / io.SAMPLE_RATE
        end = settings.trim_end or duration
        if not 0 <= settings.trim_start < end <= duration + 0.01:
            raise ToolError(f"The trim must start before it ends, within 0 to {duration:.2f} s.")
        self._window.change_effects(
            stem, settings, tempo_all_stems if "tempo" in changes else None)
        return {"stem": stem, "effects": asdict(settings)}

    def reset_effects(self, stem):
        self._row(stem)
        settings = StemSettings(tempo=self._window.settings[stem].tempo)
        self._window.change_effects(stem, settings)
        return {"stem": stem, "effects": asdict(settings)}

    def set_export_selection(self, stems):
        for stem in stems:
            self._row(stem)
        for name in self._window.stems:
            self._window.channels[name].export = name in stems
        return {"export": exporting.chosen(self._window.channels)}

    def playback(self, action, seconds=0):
        player = self._window.player
        if not player.tracks:
            raise ToolError("No song is open.")
        return _play(player, action, seconds)

    def separate(self, mode="auto"):
        window = self._window
        if window.song is None:
            raise ToolError("No song is open.")
        if not window.idle:
            raise ToolError("The app is busy. Separation may already be running.")
        if window.stems and (mode == "auto" or {"4": 4, "6": 6}[mode] == len(window.stems)):
            raise ToolError(f"This song is already split into {len(window.stems)} stems.")
        window.start_separation(mode)
        minutes = 2.3 * window.player.length / io.SAMPLE_RATE / 60
        return {"started": True, "estimated_minutes": round(minutes, 1)}

    def split_drums(self):
        window = self._window
        if "drums" not in window.stems:
            raise ToolError("There is no drums stem to split. Split the song first. If you see "
                            "kick, snare and so on, the drums are already split.")
        if not window.idle:
            raise ToolError("The app is busy. Wait for it to finish first.")
        window.split_drums()
        minutes = separation.DRUM_PACE * window.player.length / io.SAMPLE_RATE / 60
        return {"started": True, "estimated_minutes": round(minutes, 1),
                "note": "Every Stem Lab control goes back to its default when it finishes."}

    def export(self, reply, format="MP3", quality="High", separate_files=False):
        window = self._window
        if not window.stems:
            raise ToolError("No split song is open.")
        if not window.idle:
            raise ToolError("The app is busy. Try again in a moment.")
        if not exporting.chosen(window.channels):
            raise ToolError("No stems are chosen for export.")
        extension = _check_format(format, quality)
        folder = PROJECT / "exports"
        folder.mkdir(exist_ok=True)
        name, number = window.song.stem, 1
        while True:  # find a name that replaces nothing
            if separate_files:
                paths = list(exporting.separate_paths(
                    window.channels, folder, name, format).values())
            else:
                paths = [folder / f"{exporting.safe_name(name)}_remix{extension}"]
            if not any(path.exists() for path in paths):
                break
            number += 1
            name = f"{window.song.stem} ({number})"

        window.export_to(
            folder if separate_files else paths[0], format, quality, separate_files, song_name=name,
            on_done=_saved(reply), on_failed=lambda message: reply({"error": message}))

    # ---- the mixer ----

    def _edit(self, project, track=None, clip=None):
        mixer = self._window.mixer
        mixer.edit(project)
        mixer.select(track, clip)
        self._window.show_page("mixer")

    def _track(self, track):
        for item in self._window.mixer.project.tracks:
            if item.id == track:
                return item
        raise ToolError(f"There is no mixer track {track}. Call get_mixer for the track ids.")

    def _fades(self, clip=None):
        project, result = self._window.mixer.project, {}
        for which in ("in", "out"):
            fade = edits.get_fade(project, clip, which)
            start, end = edits.fade_times(project, clip, which)
            result[f"fade_{which}"] = {
                "start_seconds": round(start, 2), "end_seconds": round(end, 2),
                "curve": fade.curve} if fade.length else None
        return result

    def _describe_track(self, track):
        return {
            "id": track.id, "name": track.name, "volume_percent": round(track.volume * 100),
            "pan": round(track.pan * 100), "muted": track.muted, "solo": track.solo,
            "effects": {name: getattr(track.effects, name) for name in RANGES},
            "clips": [{"id": clip.id, "start_seconds": round(clip.start, 2),
                       "end_seconds": round(track.clip_end(clip), 2), **self._fades(clip.id)}
                      for clip in track.clips]}

    def get_mixer(self):
        mixer = self._window.mixer
        project = mixer.project
        return {
            "mix_name": mixer.name, "unsaved_changes": mixer.unsaved,
            "length_seconds": round(project.end, 1),
            "position_seconds": round(mixer.player.position / io.SAMPLE_RATE, 1),
            "playing": mixer.player.playing, "still_preparing_sound": mixer.rendering,
            "selected_track": mixer.selected_track, "selected_clip": mixer.selected_clip,
            "bpm": round(project.bpm, 2) or None, "loop_seconds": project.loop,
            "tracks": [self._describe_track(track) for track in project.tracks],
            "master": {**asdict(project.master), **self._fades()}}

    def send_to_mixer(self, reply, stems, track=None):
        if not stems:
            raise ToolError("Say which stems to send.")
        for stem in stems:
            self._row(stem)
        if track is not None:
            self._track(track)
        self._window.send_to_mixer(
            list(dict.fromkeys(stems)), track, on_done=lambda: reply(self.get_mixer()),
            on_failed=lambda message: reply({"error": message}))

    def set_track(self, track, changes):
        self._track(track)
        changes = _checked(changes, TRACK_RANGES)
        if "name" in changes:
            changes["name"] = changes["name"].strip()[:120]
            if not changes["name"]:
                raise ToolError("The name can't be empty.")
        self._edit(edits.change_track(self._window.mixer.project, track, **changes), track)
        return self._describe_track(self._track(track))

    def set_track_effects(self, track, changes):
        effects = replace(self._track(track).effects, **_checked(changes, RANGES))
        self._edit(edits.set_effects(self._window.mixer.project, track, effects), track)
        return self._describe_track(self._track(track))

    def delete_track(self, track):
        name = self._track(track).name
        self._edit(edits.delete_track(self._window.mixer.project, track))
        return {"deleted": name, "note": "undo_mixer brings it back."}

    def edit_clip(self, clip, action, seconds=None):
        project = self._window.mixer.project
        try:
            track, _ = project.find(clip)
        except KeyError:
            raise ToolError(f"There is no clip {clip}. Call get_mixer for the clip ids.")
        timed = {"move": edits.move_clip, "trim_start": edits.trim_clip_start,
                 "trim_end": edits.trim_clip_end, "split": edits.split_clip}
        selected = clip
        if action in timed:
            if seconds is None or seconds < 0:
                raise ToolError("Give the time on the timeline in seconds, 0 or later.")
            result = timed[action](project, clip, seconds)
            if action == "split" and result is project:
                raise ToolError("That time is not inside the clip.")
        elif action == "duplicate":
            result, selected = edits.duplicate_clip(project, clip)
        elif action == "delete":
            result, selected = edits.delete_clip(project, clip), None
        else:
            raise ToolError(f"Unknown action {action}.")
        self._edit(result, track.id, selected)
        return self._describe_track(self._track(track.id))

    def set_master(self, changes):
        project = self._window.mixer.project
        master = replace(project.master, **_checked(changes, MASTER_RANGES))
        self._edit(replace(project, master=master))
        return {**asdict(master), **self._fades()}

    def set_fade(self, which, start_seconds, end_seconds, clip=None, curve="smooth"):
        project = self._window.mixer.project
        if not project.end:
            raise ToolError("The mix is empty.")
        try:
            low, high = edits.fade_limits(project, clip)
        except KeyError:
            raise ToolError(f"There is no clip {clip}. Call get_mixer for the clip ids.")
        if which not in ("in", "out") or curve not in edits.CURVES:
            raise ToolError("A fade is in or out, with a linear, smooth or exponential curve.")
        if not low - 0.02 <= start_seconds <= end_seconds <= high + 0.02:
            raise ToolError(f"The fade must lie within {low:.2f} to {high:.2f} seconds, "
                            "with its end after its start.")
        self._edit(edits.set_fade(project, clip, which, start_seconds, end_seconds, curve),
                   None if clip is None else project.find(clip)[0].id, clip)
        self._window.mixer_view.fade.setChecked(True)
        return self._fades(clip)

    def mixer_playback(self, action, seconds=0):
        if not self._window.mixer.project.end:
            raise ToolError("The mix is empty.")
        return _play(self._window.mixer.player, action, seconds)

    def set_mixer_loop(self, on, start_seconds=None, end_seconds=None):
        project = self._window.mixer.project
        start = project.loop_start if start_seconds is None else start_seconds
        end = project.loop_end if end_seconds is None else end_seconds
        if on and not 0 <= start <= end - edits.SHORTEST:
            raise ToolError("Give a start and an end in seconds, with the end after the start.")
        self._window.show_page("mixer")
        if on:
            self._window.mixer_view.set_loop(start, end)
        else:
            self._window.mixer.edit(replace(project, loop_on=False))
        return {"loop_seconds": self._window.mixer.project.loop}

    def undo_mixer(self, action="undo"):
        mixer = self._window.mixer
        if not (mixer.can_undo if action == "undo" else mixer.can_redo):
            raise ToolError(f"There is nothing to {action}.")
        mixer.undo() if action == "undo" else mixer.redo()
        self._window.show_page("mixer")
        return self.get_mixer()

    def export_mix(self, reply, format="MP3", quality="High"):
        mixer = self._window.mixer
        if not mixer.project.end:
            raise ToolError("The mix is empty.")
        if mixer.exporting:
            raise ToolError("The mix is already being exported.")
        path = _free_path(exporting.safe_name(mixer.name), _check_format(format, quality))
        mixer.export(path, format, quality, _saved(reply),
                     lambda message: reply({"error": message}))

    # ---- the synth ----

    def get_synth(self):
        view = self._window.synth
        notes = view.notes
        return {
            "presets": list(synth.PRESET_NAMES), "sound": view.patch.to_dict(),
            "instrument": view.instrument, "instruments": list(synth_view.INSTRUMENTS),
            "copy_of_part": view.linked.get("stem"),
            "mixer_tracks_for_ab": {k: view.linked.get(k) for k in ("original", "copy")} if view.linked else None,
            "bpm": view.bpm_box.value(), "bars": view.bars_box.value(),
            "playing": view.player.playing, "recording": view.player.recording,
            "note_count": len(notes),
            "notes": [{"start_beat": n.start, "beats": n.length, "note": synth_view.note_name(n.pitch),
                       "velocity": round(n.velocity, 2)} for n in notes[:64]],
            "settings_ranges": {name: list(limits) for name, limits in synth.RANGES.items()},
            "waves": list(synth.WAVES), "filter_types": list(synth.FILTERS),
            "lfo_waves": list(synth.LFO_WAVES)}

    def set_synth(self, preset=None, changes=None, instrument=None):
        view = self._window.synth
        if instrument is not None:
            try:
                view.set_instrument(instrument)
            except ValueError as error:
                raise ToolError(str(error)) from None
            if instrument != synth_view.SYNTH and not preset and not changes:
                self._window.show_page("synth")
                return {"instrument": instrument}
        elif preset or changes:
            view.set_instrument(synth_view.SYNTH)
        try:
            patch = synth.preset(preset) if preset else view.patch
            if changes:
                patch = patch.changed(**changes)
        except ValueError as error:
            raise ToolError(str(error)) from None
        view.set_patch(patch)
        self._window.show_page("synth")
        return {"sound": patch.to_dict()}

    def make_synth_pattern(self, style, key="C", scale="minor", bars=4, bpm=None):
        view = self._window.synth
        if not 1 <= bars <= 64:
            raise ToolError("bars must be from 1 to 64.")
        if bpm is not None:
            if not 40 <= bpm <= 240:
                raise ToolError("bpm must be from 40 to 240.")
            view.bpm_box.setValue(bpm)
        try:
            view.make_pattern(style, key, scale, bars)
        except ValueError as error:
            raise ToolError(str(error)) from None
        self._window.show_page("synth")
        return {"note_count": len(view.notes), "bars": bars, "bpm": view.bpm_box.value(),
                "note": "This replaced the part. The user can undo it with Undo in the Synth view."}

    def synth_playback(self, action):
        view = self._window.synth
        self._window.show_page("synth")
        if action == "play":
            if not view.notes:
                raise ToolError("The part has no notes yet.")
            if not view.player.playing:
                view.toggle_play()
        elif action == "stop":
            view.stop()
        else:
            raise ToolError("action must be play or stop.")
        return {"playing": view.player.playing}

    def send_synth_to_mixer(self, reply, track=None, replace_copy=False, fill_mix=False, play=False):
        if track is not None:
            self._track(track)
        if replace_copy and not self._window.synth.linked.get("copy"):
            raise ToolError("The Synth part isn't a copy that's already in the Mixer.")
        if fill_mix:
            self._fill_mix()

        def sent():
            if play:
                self._window.synth.stop()
                self._window.show_page("mixer")
                self._loop_mix()
            reply(self.get_mixer())
        self._window.synth.send_to_mixer(
            track, replace_copy=replace_copy, on_done=sent,
            on_failed=lambda message: reply({"error": message}))

    def export_synth_midi(self, name="Synth part"):
        view = self._window.synth
        if not view.notes:
            raise ToolError("The part has no notes yet.")
        path = _free_path(exporting.safe_name(name) or "Synth part", ".mid")
        view.export_midi(path)
        return {"saved_in": str(path.parent), "file": path.name, "note_count": len(view.notes)}


class Bridge(QObject):
    """Listens on this computer only, and ignores anyone without the token."""

    def __init__(self, parent, tools):
        super().__init__(parent)
        self._tools = tools
        self.token = secrets.token_hex(32)
        self._server = QTcpServer(self)
        self._server.newConnection.connect(self._accept)
        if not self._server.listen(QHostAddress(QHostAddress.SpecialAddress.LocalHost), 0):
            logging.error("Assistant bridge: %s", self._server.errorString())
        self.port = self._server.serverPort()

    def _accept(self):
        while connection := self._server.nextPendingConnection():
            connection.readyRead.connect(lambda c=connection: self._read(c))
            connection.disconnected.connect(connection.deleteLater)

    def _read(self, connection):
        if not connection.canReadLine():
            if connection.bytesAvailable() > 100_000:
                connection.abort()
            return
        open_ = [True]
        connection.disconnected.connect(lambda: open_.__setitem__(0, False))

        def reply(result):
            if open_[0]:  # the user may have pressed Stop in the meantime
                connection.write(json.dumps(result).encode() + b"\n")
                connection.disconnectFromHost()

        try:
            request = json.loads(connection.readLine().data())
            token, name, arguments = request["token"], request["tool"], request["arguments"]
            allowed = hmac.compare_digest(str(token).encode(), self.token.encode())
        except (ValueError, KeyError, TypeError):
            allowed = False
        if not allowed:
            connection.abort()
            return
        logging.info("assistant: %s %s", name, arguments)
        self._tools.call(name, arguments, reply)
