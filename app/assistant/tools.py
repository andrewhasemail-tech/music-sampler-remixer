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

from app.engine import exporting, io
from app.engine.effects import StemSettings
from app.engine.mixer import channel_gains
from app.engine.separation import PROJECT
from app.ui.effects_panel import SLIDERS

RANGES = {field: (low / scale, high / scale, scale) for field, _, low, high, scale, _ in SLIDERS}


class ToolError(Exception):
    """Explains to Claude why something could not be done."""


class Tools:
    def __init__(self, window):
        self._window = window

    def call(self, name, arguments, reply):
        """Run a tool. `reply` is called with the result, possibly later."""
        try:
            if name == "export":
                self._export(reply, **arguments)
            elif name in ("get_state", "set_volume", "set_mute", "set_solo", "set_effect",
                          "reset_effects", "set_export_selection", "playback", "separate"):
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
        return self._window.rows[stem]

    def get_state(self):
        window = self._window
        if window.song is None:
            return {"song": None, "note": "No song is open. The user can open one with Open song."}
        state = {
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
        for field, value in changes.items():
            if field in RANGES:
                low, high, scale = RANGES[field]
                if not low <= value <= high:
                    raise ToolError(f"{field} must be from {low:g} to {high:g}.")
                changes[field] = round(value * scale) / scale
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
            self._window.rows[name].set_export(name in stems)
        return {"export": exporting.chosen(self._window.channels)}

    def playback(self, action, seconds=0):
        player = self._window.player
        if not player.tracks:
            raise ToolError("No song is open.")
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

    def separate(self):
        window = self._window
        if window.song is None:
            raise ToolError("No song is open.")
        if window.stems:
            raise ToolError("This song is already split into stems.")
        if not window.idle:
            raise ToolError("The app is busy. Separation may already be running.")
        window.start_separation()
        minutes = 2.3 * window.player.length / io.SAMPLE_RATE / 60
        return {"started": True, "estimated_minutes": round(minutes, 1)}

    def _export(self, reply, format="MP3", quality="High", separate_files=False):
        window = self._window
        if not window.stems:
            raise ToolError("No split song is open.")
        if not window.idle:
            raise ToolError("The app is busy. Try again in a moment.")
        if not exporting.chosen(window.channels):
            raise ToolError("No stems are chosen for export.")
        if format not in io.FORMATS:
            raise ToolError(f"Unknown format {format}.")
        extension, qualities = io.FORMATS[format]
        if quality not in qualities:
            raise ToolError(f"{format} quality must be one of: {', '.join(qualities)}.")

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
            on_done=lambda files: reply({
                "saved_in": str(folder),
                "files": [{"name": path.name, "seconds": round(info["duration"], 1),
                           "megabytes": round(info["size"] / 1048576, 1)}
                          for path, info in files.items()]}),
            on_failed=lambda message: reply({"error": message}))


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
