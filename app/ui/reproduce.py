"""Copying a part of the Stem Lab's song: notes and a matching sound in the Synth tab, and the
copy on a Mixer track lined up under the original, to compare with A/B."""

from scipy import signal

from app.engine import analysis, separation, transcribe
from app.engine.io import SAMPLE_RATE
from app.ui import sources
from app.ui.synth_view import SONG_KIT, SYNTH

DRUMS = ("drums", *separation.DRUM_PARTS)


def song_facts(song, stems, report=lambda text: None):
    """The song's beat grid and key, remembered per split song."""
    folder = separation.cached(song)
    identity = analysis.file_identity(song) + [folder.name if folder else "", sorted(stems)]
    drums = stems.get("drums")
    if drums is None:
        drums = sources.song_audio({n: a for n, a in stems.items() if n in separation.DRUM_PARTS} or stems)
    report("Finding the beat…")
    beat = analysis.remembered(["tempo", identity], lambda: analysis.tempo(drums))
    if beat.get("bpm") and not beat.get("steady", True):
        # The drums alone can mislead (fills, breaks): ask the whole song too, and keep whichever is steadier.
        whole = analysis.remembered(["tempo-all", identity], lambda: analysis.tempo(sources.song_audio(stems)))
        if whole.get("bpm") and whole["beat_wobble_percent"] < beat["beat_wobble_percent"]:
            beat = whole
    if not beat.get("bpm"):
        beat = analysis.remembered(["tempo-all", identity], lambda: analysis.tempo(sources.song_audio(stems)))
    if not beat.get("bpm"):
        raise sources.SourceError("No steady beat was found in this song, so its notes can't be placed on a grid.")
    harmonic = sources.harmonic_audio(stems)
    report("Finding the key…")
    key = analysis.remembered(["key", identity], lambda: analysis.key_and_chords(
        harmonic if harmonic is not None else sources.song_audio(stems), beat["beats_seconds"]))
    return beat, key


def _drum_parts(stems):
    return {n: stems[n] for n in separation.DRUM_PARTS if n in stems}


def originals(stems, stem):
    """The Stem Lab parts that make up `stem`: the drum parts, once the drums are split."""
    return list(_drum_parts(stems)) if stem == "drums" and "drums" not in stems else [stem]


def _rough_drum_parts(drums):
    """Without Split drums: low, middle and high bands of the drums stand in for kick, snare
    and hi-hat. Rougher than the real split."""
    def band(kind, freq):
        b, a = signal.butter(4, freq, kind, fs=SAMPLE_RATE)
        return signal.filtfilt(b, a, drums, axis=0).astype("float32")
    return {"kick": band("lowpass", 120), "snare": band("bandpass", [200, 3500]), "hh": band("highpass", 7000)}


def copy_part(song, stems, stem, report=lambda text: None):
    """Everything needed to replay a part: notes, the sound, the grid and how close it is."""
    if stem not in stems and not (stem == "drums" and _drum_parts(stems)):
        raise sources.SourceError(f"There is no part called {stem}.")
    beat, key = song_facts(song, stems, report)
    grid = transcribe.Grid(beat["bpm"], beat["first_downbeat_seconds"],
                           int(beat.get("time_signature", "4/4").split("/")[0]))
    tonic, scale = None, None
    if key.get("key") and key.get("confidence", 0) >= 0.5:   # unsure: leave the notes as heard
        name, scale = key["key"].split()
        tonic = name
    result = {"stem": stem, "bpm": beat["bpm"], "origin": grid.origin, "key": key.get("key"),
              "steady_tempo": beat.get("steady", True)}
    if stem in DRUMS:
        if stem in separation.DRUM_PARTS:
            parts, rough = {stem: stems[stem]}, False
        elif _drum_parts(stems):
            parts, rough = _drum_parts(stems), False
        else:
            parts, rough = _rough_drum_parts(stems["drums"]), True
        report("Listening for drum hits…")
        notes = transcribe.drum_part(parts, grid)
        report("Cutting drum sounds from the song…")
        kit = transcribe.song_kit(parts)
        scores = transcribe.drum_resemblance(parts, notes, grid)
        result.update(notes=notes, kit=kit, instrument=f"Drums: {SONG_KIT}" if kit else "Drums: Acoustic-ish",
                      match={"hits_found_percent": {p: round(100 * s) for p, s in scores.items()}},
                      rough_drums=rough)
        return result
    kind = stem if stem in transcribe.RANGES else "other"
    found = transcribe.transcribe(stems[stem], kind, grid, tonic, scale, report)
    if not found["notes"]:
        raise sources.SourceError(f"No clear notes were heard in the {stem} part.")
    report("Finding a matching sound…")
    patch, closeness = transcribe.match_sound(stems[stem], found["notes"], grid, kind, report=report)
    result.update(notes=found["notes"], patch=patch, instrument=SYNTH, method=found["method"],
                  match={"pitch_percent": round(100 * found["match"]["pitch_match"]),
                         "timing_percent": round(100 * found["match"]["timing_match"]),
                         "sound_closeness_percent": round(100 * (closeness or {}).get("closer_than_plain_tone", 0))})
    return result


def start(window, stem, on_done=None, on_failed=None):
    """Copy `stem` in the background, then show it in the Synth tab and put the original and
    the copy in the Mixer, hearing the copy."""
    if not window.stems:
        (on_failed or window._show_error)("Open a song and split it in the Stem Lab first.")
        return
    song, stems = window.song, dict(window.stems)
    say = window._toast.say
    title = window.stem_title(stem) if stem in stems else stem.capitalize()
    say(f"Copying the {title.lower()} part. This takes a minute or two…")

    def failed(message):
        (on_failed or window._show_error)(message)

    def done(result):
        view = window.synth
        view.stop()
        view.unlink()
        view.bpm_box.setValue(result["bpm"])
        view.set_notes(result["notes"])
        if result.get("kit"):
            view.set_song_kit(result["kit"])
        if result["instrument"] == SYNTH:
            view.set_instrument(SYNTH)
            view.set_patch(result["patch"])
        else:
            view.set_instrument(result["instrument"])
        view.fit_bars()
        view.origin = result["origin"]
        view.part_name = f"copy of {title.lower()}"
        view.linked = {"stem": stem, "song": str(song)}
        view.show_notes()
        window.show_page("synth")

        def add_copy(original_ids):
            view.linked["original"] = original_ids

            def copied():
                view.ab("copy")
                summary = _summary(result, title)
                say(summary)
                if on_done:
                    on_done({**_public(result), "summary": summary, "original_tracks": original_ids,
                             "copy_track": view.linked.get("copy")})
            view.send_to_mixer(on_done=copied, on_failed=failed)

        names = originals(stems, stem)
        existing = {name: _track_for(window, name, song) for name in names}
        missing = [name for name, track in existing.items() if not track]
        if not missing:
            add_copy(list(existing.values()))
        else:
            before = {t.id for t in window.mixer.project.tracks}

            def sent():
                made = [t.id for t in window.mixer.project.tracks if t.id not in before]
                add_copy([track for track in existing.values() if track] + made)
            window.send_to_mixer(missing, on_done=sent, on_failed=failed)

    window._run(lambda: copy_part(song, stems, stem), done, failed)


def _track_for(window, stem, song):
    name = f"{window.stem_title(stem)} – {song.stem[:80]}"
    for track in window.mixer.project.tracks:
        if track.name == name and track.clips:
            return track.id
    return None


def _public(result):
    keep = ("stem", "bpm", "key", "instrument", "method", "match", "rough_drums", "steady_tempo")
    out = {k: result[k] for k in keep if k in result}
    out["note_count"] = len(result["notes"])
    if "patch" in result:
        out["sound"] = result["patch"].to_dict()
    return out


def _summary(result, title):
    match = result["match"]
    if "pitch_percent" in match:
        text = (f"Copied the {title.lower()}: {len(result['notes'])} notes, pitch {match['pitch_percent']}% "
                f"and timing {match['timing_percent']}% like the original.")
    else:
        hits = match["hits_found_percent"]
        text = f"Copied the {title.lower()}: " + ", ".join(f"{p} {v}%" for p, v in hits.items()) + " of hits matched."
    if not result.get("steady_tempo", True):
        text += " The song's tempo drifts, so the copy can slip out of time in places."
    return text + " Use A/B in the Synth tab to compare."
