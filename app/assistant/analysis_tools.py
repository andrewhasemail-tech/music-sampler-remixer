"""The assistant's listening tools (tempo, key, loudness, tone, sections, clashes, melody,
instruments, stereo) and its tools for copying a part and changing the copy."""

from app.engine import analysis, part_edits
from app.ui import sources

LISTENING = ("analyze", "analyze_tempo", "analyze_key", "analyze_loudness", "analyze_spectrum",
             "analyze_sections", "analyze_stereo", "analyze_melody", "detect_instruments",
             "compare_parts", "reproduce_part")
CHANGING = ("ab_compare", "transpose_part", "change_part_key", "change_rhythm", "reharmonize_part",
            "edit_synth_notes")
SHOWN = 16  # beats and bar times listed, to keep answers short


def _short(result):
    """Long lists cut down, so the answer stays small."""
    result = dict(result)
    for name in ("beats_seconds", "downbeats_seconds"):
        if name in result:
            result[name] = result[name][:SHOWN]
    if "chords" in result and isinstance(result["chords"], list) and len(result["chords"]) > 48:
        result["chords_shown"] = 48
        result["chords"] = result["chords"][:48]
    return result


class AnalysisTools:
    """Mixed into Tools. Listening runs in the background, then answers."""

    def _error(self, error):
        from app.assistant.tools import ToolError
        return ToolError(str(error))

    def _listen(self, reply, source, name, start, end, question, work):
        try:
            identity, make = sources.find(self._window, source, name)
        except sources.SourceError as error:
            raise self._error(error) from None

        def job():
            audio, harmonic = make()
            audio, harmonic = sources.cut(audio, start, end), sources.cut(harmonic, start, end)
            return analysis.remembered([question, identity, start, end], lambda: work(audio, harmonic))

        self._window._run(job, lambda result: reply(_short(result) if isinstance(result, dict) else result),
                          lambda message: reply({"error": message}))

    def analyze(self, reply, source="song", name=None, start_seconds=None, end_seconds=None):
        def overview(audio, harmonic):
            result = analysis.overview(audio, harmonic)
            result["tempo"] = _short(result["tempo"])
            result["key"] = _short(result["key"])
            if source not in ("song", "mix"):
                result["tone"].pop("notes", None)
                result["tone"].pop("compared_to_typical_mix", None)
            return result
        self._listen(reply, source, name, start_seconds, end_seconds, "overview-tool", overview)

    def analyze_tempo(self, reply, source="song", name=None, start_seconds=None, end_seconds=None):
        self._listen(reply, source, name, start_seconds, end_seconds, "tempo",
                     lambda audio, _h: analysis.tempo(audio))

    def analyze_key(self, reply, source="song", name=None, start_seconds=None, end_seconds=None):
        self._listen(reply, source, name, start_seconds, end_seconds, "key",
                     lambda audio, harmonic: analysis.key_and_chords(
                         harmonic if harmonic is not None else audio, analysis.tempo(audio).get("beats_seconds")))

    def analyze_loudness(self, reply, source="song", name=None, start_seconds=None, end_seconds=None):
        self._listen(reply, source, name, start_seconds, end_seconds, "loudness",
                     lambda audio, _h: analysis.loudness(audio))

    def analyze_spectrum(self, reply, source="song", name=None, start_seconds=None, end_seconds=None):
        self._listen(reply, source, name, start_seconds, end_seconds, "spectrum",
                     lambda audio, _h: analysis.spectrum(audio, judge=source in ("song", "mix")))

    def analyze_sections(self, reply, source="song", name=None, start_seconds=None, end_seconds=None):
        def work(audio, _h):
            beat = analysis.tempo(audio)
            return analysis.sections(audio, beat.get("beats_seconds"), beat.get("downbeats_seconds"))
        self._listen(reply, source, name, start_seconds, end_seconds, "sections", work)

    def analyze_stereo(self, reply, source="song", name=None, start_seconds=None, end_seconds=None):
        self._listen(reply, source, name, start_seconds, end_seconds, "stereo",
                     lambda audio, _h: analysis.stereo(audio))

    def detect_instruments(self, reply, source="song", name=None, start_seconds=None, end_seconds=None):
        self._listen(reply, source, name, start_seconds, end_seconds, "instruments",
                     lambda audio, _h: analysis.instruments(audio))

    def analyze_melody(self, reply, source="stem", name="vocals", start_seconds=None, end_seconds=None):
        if start_seconds is None and end_seconds is None:
            start_seconds, end_seconds = 0.0, 90.0     # pitch tracking is slow: a minute and a half
        low, high = {"bass": ("E1", "G3")}.get(name, ("C2", "C7"))   # pYIN can't go below E1 at this rate
        self._listen(reply, source, name, start_seconds, end_seconds, "melody",
                     lambda audio, _h: analysis.melody(audio, low, high))

    def compare_parts(self, reply, first_source, first_name, second_source, second_name,
                      start_seconds=None, end_seconds=None):
        try:
            first_id, first = sources.find(self._window, first_source, first_name)
            second_id, second = sources.find(self._window, second_source, second_name)
        except sources.SourceError as error:
            raise self._error(error) from None
        label_a, label_b = first_name or first_source, second_name or second_source

        def job():
            a = sources.cut(first()[0], start_seconds, end_seconds)
            b = sources.cut(second()[0], start_seconds, end_seconds)
            return analysis.remembered(["clash", first_id, second_id, start_seconds, end_seconds],
                                       lambda: analysis.clash(a, b, label_a, label_b))
        self._window._run(job, reply, lambda message: reply({"error": message}))

    # ---- copying a part ----

    def reproduce_part(self, reply, stem):
        if not self._window.stems:
            raise self._error("Open and split a song in the Stem Lab first.")
        from app.ui.reproduce import originals
        if not all(name in self._window.stems for name in originals(self._window.stems, stem)):
            raise self._error(f"There is no part called {stem}. The parts are: {', '.join(self._window.stems)}.")
        self._window.reproduce(stem, on_done=reply, on_failed=lambda message: reply({"error": message}))

    def ab_compare(self, which):
        if which not in ("original", "copy", "both"):
            raise self._error("which must be original, copy or both.")
        try:
            self._window.synth.ab(which)
        except ValueError as error:
            raise self._error(error) from None
        return {"hearing": which}

    def _change_notes(self, change):
        view = self._window.synth
        if not view.notes:
            raise self._error("The Synth part has no notes.")
        try:
            notes = change(view.notes)
        except ValueError as error:
            raise self._error(error) from None
        view.set_notes(notes)
        view.fit_bars()
        self._window.show_page("synth")
        result = {"note_count": len(notes), "bars": view.bars_box.value()}
        if view.linked.get("copy"):
            result["note"] = "Only the Synth tab changed. Call send_synth_to_mixer with replace_copy to update the Mixer."
        return result

    def transpose_part(self, semitones, stay_in_key=False, key=None, scale="major"):
        if stay_in_key and not key:
            raise self._error("Give the key (and scale) to stay in it.")
        return self._change_notes(lambda notes: part_edits.transpose(
            notes, semitones, key if stay_in_key else None, scale))

    def change_part_key(self, from_key, to_key, from_scale="major", to_scale="major"):
        return self._change_notes(lambda notes: part_edits.change_key(notes, from_key, from_scale, to_key, to_scale))

    def change_rhythm(self, action, amount=None):
        return self._change_notes(lambda notes: part_edits.change_rhythm(notes, action, amount))

    def reharmonize_part(self, chords, beats_per_chord=4.0):
        return self._change_notes(lambda notes: part_edits.reharmonize(notes, chords, beats_per_chord))

    def edit_synth_notes(self, add=None, remove_from_beat=None, remove_to_beat=None, replace_all=False):
        view = self._window.synth
        try:
            notes = part_edits.edit(view.notes, add or [], remove_from_beat, remove_to_beat, replace_all)
        except (ValueError, KeyError, TypeError) as error:
            raise self._error(f"Couldn't change the notes: {error}") from None
        view.set_notes(notes)
        view.fit_bars()
        self._window.show_page("synth")
        return {"note_count": len(notes), "bars": view.bars_box.value()}
