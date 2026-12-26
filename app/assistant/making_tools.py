"""The assistant's tools for making music quickly: listening to a hum, and writing a whole part
straight onto a Mixer track."""

import math
from dataclasses import replace

from app.engine import synth, writing
from app.engine.guitar import GUITARS
from app.engine.recorded import RECORDED
from app.ui import hum_bar, synth_view

HUMMING = ("listen_to_hum", "play_hum_with", "write_part")   # these answer later


class MakingTools:
    """Mixed into Tools."""

    def _heard(self, heard):
        view = self._window.synth
        return {"heard": heard.kind, "bpm": round(heard.bpm, 1), "key": heard.key, "bars": view.bars_box.value(),
                "instrument": view.instrument, "sound": view.patch.name if view.instrument == synth_view.SYNTH else None,
                "notes": [{"start_beat": n.start, "beats": n.length, "note": synth_view.note_name(n.pitch)}
                          for n in view.notes[:48]],
                "note": "It is in the Synth and playing on a loop. Use send_synth_to_mixer to keep it."}

    def _hum_sound(self, sound):
        try:
            hum_bar.sound_for(sound)
        except ValueError as error:
            raise self._error(error) from None
        return sound

    def listen_to_hum(self, reply, sound="Whatever fits", tempo="auto", with_mix=False):
        tempos = {"auto": hum_bar.AUTO, "follow_me": hum_bar.FREE, "count_in": hum_bar.CLICK}
        if tempo not in tempos:
            raise self._error("tempo must be auto, follow_me or count_in.")
        self._hum_sound(sound)
        self._window.show_page("synth")
        self._window.synth.hum.start(
            sound, tempos[tempo], with_mix, on_done=lambda heard: reply(self._heard(heard)),
            on_failed=lambda message: reply({"error": message}))

    def play_hum_with(self, reply, sound):
        self._hum_sound(sound)
        self._window.show_page("synth")
        self._window.synth.hum.again(sound, on_done=lambda heard: reply(self._heard(heard)),
                                     on_failed=lambda message: reply({"error": message}))

    def write_part(self, reply, name, sound, bars=4, bpm=None, notes=None, step_beats=0.25, chords=None,
                   chord_rhythm="hold", beats_per_chord=4.0, drums=None, replace_track=None, play=True):
        window, view = self._window, self._window.synth
        if view.hum.busy:
            raise self._error("It's still listening to a hum.")
        if sum(bool(way) for way in (notes, chords, drums)) != 1:
            raise self._error("Give exactly one of notes, chords or drums.")
        if not 1 <= bars <= 64 or not 1 / 24 <= step_beats <= 4:
            raise self._error("bars must be from 1 to 64, and step_beats from 1/24 to 4.")
        project = window.mixer.project
        own = project.bpm if project.bpm > 0 and project.end else None
        if own and bpm and abs(own - bpm) > 0.5:
            raise self._error(f"The mix is at {own:g} BPM, so parts must be too. Leave bpm out.")
        tempo = own or bpm or view.bpm_box.value()
        if not 40 <= tempo <= 240:
            raise self._error("bpm must be from 40 to 240.")
        if replace_track is not None:
            self._track(replace_track)
        beats = bars * 4.0
        try:
            if drums:
                made = writing.drum_steps(drums, beats)
            elif chords:
                made = writing.chord_part(chords, beats, chord_rhythm, beats_per_chord)
            else:
                made = writing.note_steps(notes, beats, step_beats)
        except ValueError as error:
            raise self._error(error) from None
        if not made:
            raise self._error("That part has no notes.")
        is_kit = sound.startswith("Drums")
        if bool(drums) != is_kit:
            raise self._error("Drums need a drum kit as their sound, such as Drums: 808, and other parts mustn't use one.")
        if sound not in synth.PRESET_NAMES and sound not in synth_view.INSTRUMENTS:
            raise self._error(f"There is no sound called {sound}. Use a preset ({', '.join(synth.PRESET_NAMES)}), "
                              f"{', '.join((*RECORDED, *GUITARS))} or a drum kit.")
        view.stop()
        view.unlink()
        if sound in synth.PRESET_NAMES:
            view.set_instrument(synth_view.SYNTH)
            view.choose_preset(sound)
        else:
            try:
                view.set_instrument(sound)
            except ValueError as error:
                raise self._error(error) from None
        view.bpm_box.setValue(tempo)
        view.part_name = str(name).strip()[:60] or "part"
        view.set_notes(made)
        view.bars_box.setValue(bars)
        view.show_notes()
        before = {t.id for t in project.tracks}

        def sent():
            mixer = window.mixer
            made_tracks = [t.id for t in mixer.project.tracks if t.id not in before]
            track = made_tracks[0] if made_tracks else replace_track
            window.show_page("mixer")
            if play:
                self._loop_mix()
            reply({"track": track, "name": self._track(track).name if track else None, "bpm": tempo, "bars": bars,
                   "note_count": len(made), "playing": mixer.player.playing,
                   "tracks": [{"id": t.id, "name": t.name} for t in mixer.project.tracks]})

        if replace_track is not None:
            from app.engine import project as edits
            cleared = project
            for clip in self._track(replace_track).clips:
                cleared = edits.delete_clip(cleared, clip.id)
            window.mixer.edit(cleared)
        view.send_to_mixer(replace_track, on_done=sent, on_failed=lambda message: reply({"error": message}))

    def _fill_mix(self):
        """Repeat the Synth part until it is as long as the longest synth part in the mix."""
        view = self._window.synth
        here = {t.id for t in self._window.mixer.project.tracks if t.clips}
        most = max((round(bars) for track, bars in view.sent_bars.items() if track in here), default=0)
        bars = view.bars_box.value()
        if not view.notes or most <= bars:
            return
        notes = [replace(n, start=n.start + turn * bars * 4) for turn in range(math.ceil(most / bars)) for n in view.notes]
        view.set_notes([n for n in notes if n.start < most * 4])
        view.bars_box.setValue(most)

    def _loop_mix(self):
        """Play the mix round and round, over whole bars."""
        mixer = self._window.mixer
        project = mixer.project
        bar = 4 * 60 / project.bpm
        # Synth parts last longer than their bars, while the sound dies away: use the bars.
        known = self._window.synth.sent_bars
        ends = [known[t.id] if t.id in known and len(t.clips) == 1 else
                (max(t.clip_end(c) for c in t.clips) - project.beat_offset) / bar for t in project.tracks if t.clips]
        length = max(1, math.ceil(max(ends) - 0.05)) * bar
        mixer.edit(replace(project, loop_on=True, loop_start=project.beat_offset,
                           loop_end=min(project.end, project.beat_offset + length)))
        try:
            if not mixer.player.playing:
                mixer.player.seek(0)
                mixer.player.play()
        except Exception:
            pass          # no speakers: the part is still in the Mixer
