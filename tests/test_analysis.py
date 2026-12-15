"""Checks the analysis (tempo, key, chords, loudness, tone, sections, stereo, clashes, melody),
turning parts into notes, drum copying, changing notes, the Analyze panel, Copy a part with A/B,
and the assistant's analysis tools. Uses made-up music with known answers; plays nothing.
Run: .venv\\Scripts\\python tests\\test_analysis.py"""

import asyncio
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

WORK = Path(tempfile.mkdtemp(prefix="remixer-analysis-"))
os.environ["REMIXER_PROJECTS"] = str(WORK / "projects")
os.environ["REMIXER_SILENT"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np
import soundfile as sf

from app.engine import analysis, part_edits, separation, synth, transcribe
from app.engine.synth import Note

SR = 44100
BPM = 120
KIT = transcribe.built_in_kit("Acoustic-ish")


def passed(text):
    print("PASS ", text)


def drums(bars, bpm=BPM):
    notes = []
    for bar in range(bars):
        notes += [Note(bar * 4 + b, 0.25, 36, 1.0) for b in (0, 2)]
        notes += [Note(bar * 4 + b, 0.25, 38, 0.9) for b in (1, 3)]
        notes += [Note(bar * 4 + i / 2, 0.25, 42, 0.6) for i in range(8)]
    return notes


def make_song(bars=24):
    """A song in A minor at 120 BPM: drums, bass, keys and a lead, as separate parts."""
    beats = bars * 4
    pattern = drums(bars)
    parts = {name: transcribe.render_drums([n for n in pattern if n.pitch == pitch], KIT, BPM, beats)
             for name, pitch in (("kick", 36), ("snare", 38), ("hh", 42))}
    keys = synth.make_pattern("chords", "A", "minor", bars)
    bass = synth.make_pattern("bassline", "A", "minor", bars, octave=2)
    lead = synth.make_pattern("melody", "A", "minor", bars, octave=5)
    plain = synth.Patch(osc1_wave="saw", cutoff=900, resonance=0.1, key_track=0.3, attack=0.003, decay=0.2,
                        sustain=0.8, release=0.05)
    parts["bass"] = synth.render_notes(bass, plain, BPM, beats) * 1.2
    parts["other"] = synth.render_notes(keys, synth.preset("Electric Keys"), BPM, beats) * 0.7
    parts["vocals"] = synth.render_notes(lead, synth.Patch(osc1_wave="triangle", cutoff=6000, release=0.05), BPM, beats) * 0.6
    length = min(len(a) for a in parts.values())
    parts = {name: a[:length] for name, a in parts.items()}
    return parts, {"bass": bass, "keys": keys, "lead": lead, "drums": pattern}


def check_engine(parts, truth):
    song = sum(parts.values())
    harmonic = parts["bass"] + parts["other"] + parts["vocals"]

    beat = analysis.tempo(song)
    assert abs(beat["bpm"] - BPM) < 0.5 and beat["steady"] and beat["time_signature"] == "4/4", beat
    assert abs(beat["first_downbeat_seconds"]) < 0.05, beat["first_downbeat_seconds"]
    passed(f"tempo {beat['bpm']} BPM, steady, 4/4, first bar at {beat['first_downbeat_seconds']} s")

    keys = analysis.key_and_chords(harmonic, beat["beats_seconds"])
    assert keys["key"] == "A minor", keys["key"]
    assert keys["progression"]["chords"] == ["Am", "F", "C", "G"], keys["progression"]
    first = [c["chord"] for c in keys["chords"][:8]]
    assert first == ["Am", "F", "C", "G"] * 2, first
    passed(f"key A minor and chords {' '.join(first[:4])} found")

    tone = np.sin(2 * np.pi * 997 * np.arange(10 * SR) / SR) * 10 ** (-23 / 20)
    level = analysis.loudness(np.stack([tone, tone], 1).astype(np.float32))
    assert abs(level["integrated_lufs"] + 23) < 0.1, level
    loud = analysis.loudness(np.clip(song * 4, -1, 1))
    assert loud["clipped_spots"] > 0 and any("clipped" in n for n in loud["notes"])
    passed("loudness: the standard test tone reads -23.0 LUFS, and clipping is found")

    spectrum = analysis.spectrum(song)
    shares = sum(band["percent"] for band in spectrum["bands"].values())
    assert 95 < shares <= 100.5, shares
    dark = analysis.spectrum(parts["bass"])
    assert dark["brightness_hz"] < spectrum["brightness_hz"]
    passed("tone bands add up, and the bass alone is darker than the song")

    wide = analysis.stereo(np.stack([parts["other"][:, 0], -parts["other"][:, 0]], 1))
    centre = analysis.stereo(song)
    assert wide["correlation"] < -0.9 and wide["mono_change_db"] < -30 and centre["correlation"] > 0.95
    passed("stereo: out-of-phase sound is caught; mono sound is called mono")

    low_bass = synth.render_notes(synth.make_pattern("bassline", "A", "minor", 8, octave=1),
                                  synth.preset("808 Sub"), BPM, 32)
    size = min(len(low_bass), len(parts["kick"]))
    clash = analysis.clash(parts["kick"][:size], low_bass[:size], "kick", "bass")
    apart = analysis.clash(parts["hh"][:size], low_bass[:size], "hi-hat", "bass")
    assert clash["clashes"] and clash["clashes"][0]["hz"] < 250, clash
    assert not apart["clashes"] or apart["clashes"][0]["severity"] < clash["clashes"][0]["severity"]
    passed(f"kick and bass clash around {clash['clashes'][0]['hz']} Hz; hi-hat and bass don't")

    # sections: 8 bars quiet, 8 loud with a new part, 8 quiet again
    mixed = sum(a for n, a in parts.items() if n != "vocals").copy()
    edge = int(8 * 4 * 60 / BPM * SR)
    mixed[edge:2 * edge] += parts["vocals"][edge:2 * edge] * 2
    mixed[edge:2 * edge] *= 1.6
    found = analysis.sections(mixed, beat["beats_seconds"], beat["downbeats_seconds"])
    starts = [s["start"] for s in found["sections"]]
    assert any(abs(s - 16) < 1.5 for s in starts) and any(abs(s - 32) < 1.5 for s in starts), starts
    assert found["pattern"][0] == found["pattern"][-1], found["pattern"]
    passed(f"sections found at {', '.join(f'{s:.0f}' for s in starts)} s, pattern {found['pattern']}")

    tune = analysis.melody(parts["vocals"][:int(16 * SR)], bpm=BPM)
    want = [(n.start * 60 / BPM, n.pitch % 12) for n in truth["lead"] if n.start * 60 / BPM < 15.5]
    got = [(n["start"], synth.key_root(n["note"].rstrip("-0123456789"))) for n in tune["notes"]]
    heard = sum(any(abs(s - ws) < 0.08 and p == wp for s, p in got) for ws, wp in want)
    assert heard >= 0.85 * len(want) and len(got) <= 1.25 * len(want), (heard, len(want), len(got))
    passed(f"the melody's notes are heard: {heard} of {len(want)}")


def check_copying(parts, truth):
    grid = transcribe.Grid(BPM, 0.0)
    got = transcribe.transcribe(parts["bass"], "bass", grid, "A", "minor")
    right = sum(1 for n in got["notes"] if any(abs(n.start - t.start) < 0.13 and n.pitch == t.pitch for t in truth["bass"]))
    assert right >= 0.75 * len(truth["bass"]) and len(got["notes"]) <= 1.35 * len(truth["bass"]), (right, len(got["notes"]), len(truth["bass"]))
    assert got["match"]["score"] > 0.8, got["match"]
    passed(f"bass copied: {right} of {len(truth['bass'])} notes right ({got['method']}), match {got['match']['score']}")

    chords = transcribe.transcribe(parts["other"], "other", grid, "A", "minor")
    assert chords["match"]["pitch_match"] > 0.85, chords["match"]
    passed(f"chords copied, pitch match {chords['match']['pitch_match']}")

    stems = {n: parts[n] for n in ("kick", "snare", "hh")}
    hits = transcribe.drum_part(stems, grid)
    for name, pitch in (("kick", 36), ("snare", 38), ("hh", 42)):
        want = {n.start for n in truth["drums"] if n.pitch == pitch}
        found = {n.start for n in hits if n.pitch == pitch}
        assert len(want & found) >= 0.95 * len(want) and len(found - want) <= 0.05 * len(want), (name, len(want), len(found), len(want & found))
    kit = transcribe.song_kit(stems)
    assert set(kit) == {36, 38, 42} and all(s.ndim == 2 and len(s) > 1000 for s in kit.values())
    passed(f"drums copied: {len(hits)} hits on the right beats, and a kit of 3 sounds cut from them")

    patch, closeness = transcribe.match_sound(parts["bass"], got["notes"], grid, "bass", tries=20)
    assert patch.osc1_wave == "saw" and 200 <= patch.cutoff <= 3000, (patch.osc1_wave, patch.cutoff)   # sound matching is rough
    assert closeness["closer_than_plain_tone"] > 0.3, closeness
    passed(f"matched sound: {patch.osc1_wave} wave, filter {patch.cutoff:.0f} Hz (the part: saw, 900 Hz)")


def check_edits():
    notes = [Note(0, 1, 57), Note(1, 1, 60), Note(2, 0.5, 64), Note(2.5, 0.5, 65)]
    assert [n.pitch for n in part_edits.transpose(notes, 2)] == [59, 62, 66, 67]
    assert [n.pitch for n in part_edits.transpose(notes, 1, "A", "minor")] == [59, 62, 65, 67]
    assert [n.pitch for n in part_edits.change_key(notes, "A", "minor", "C", "major")] == [60, 64, 67, 69]
    assert [n.start for n in part_edits.change_rhythm(notes, "half_time")] == [0, 2, 4, 5]
    assert [n.start for n in part_edits.change_rhythm(notes, "simplify")] == [0, 1, 2]
    fitted = part_edits.reharmonize([Note(0, 4, 45), Note(4, 4, 45)], ["Am", "F"])
    assert [n.pitch for n in fitted] == [45, 41], fitted
    added = part_edits.edit(notes, [{"start_beat": 3, "beats": 1, "note": "C4"}], remove_from=2, remove_to=3)
    assert [(n.start, n.pitch) for n in added] == [(0, 57), (1, 60), (3, 60)]
    passed("transpose, change key, rhythm, new chords and note edits change the notes as asked")


def fake_split(parts):
    """A split song in the cache, as if Separate had run."""
    song = WORK / "made-up song.wav"
    sf.write(song, sum(parts.values()), SR)
    separation.CACHE = WORK / "cache"
    folder = separation.cache_folder(song, separation.SIX)
    stems = {name: audio for name, audio in parts.items()}
    stems["drums"] = parts["kick"] + parts["snare"] + parts["hh"]   # a drum split keeps the whole drums too
    separation.save_stems(folder, stems, model=separation.SIX, mode="auto")
    info = separation.read_info(folder)
    info["show"] = list(parts)
    separation.write_info(folder, info)
    return song


def check_window(song):
    from PySide6.QtWidgets import QApplication, QMessageBox

    from app.ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    errors = []
    QMessageBox.warning = lambda _p, _t, text: errors.append(text)

    def wait(condition, limit=600):
        end = time.time() + limit
        while not condition():
            assert time.time() < end, "timed out"
            assert not errors, errors
            app.processEvents()
            time.sleep(0.01)

    window = MainWindow()
    window._show_error = errors.append
    window.resize(1400, 900)
    window.show()
    window.open_song(song)
    wait(lambda: bool(window.stems))

    box = {}
    window._analyze_button.click()
    wait(lambda: window.analysis_panel.result is not None)
    shown = window.analysis_panel.result
    assert window.analysis_panel.isVisible() and shown["tempo"]["bpm"] == 120 and shown["key"]["key"] == "A minor"
    window.show_page("mixer")
    assert not window.analysis_panel.isVisible()
    window.show_page("lab")
    assert window.analysis_panel.isVisible()
    passed("Analyze shows tempo, key and chords in the panel, on the Stem Lab only")

    window.reproduce("bass", on_done=lambda r: box.setdefault("bass", r))
    wait(lambda: "bass" in box)
    view = window.synth
    tracks = window.mixer.project.tracks
    assert window.page == "synth" and len(view.notes) >= 40 and view.instrument == "Synth"
    assert [t.muted for t in tracks] == [True, False] and box["bass"]["match"]["pitch_percent"] > 80, box["bass"]
    copy = tracks[1].clips[0]
    assert abs(copy.start - 0) < 0.01
    view.ab("original")
    assert [t.muted for t in window.mixer.project.tracks] == [False, True]
    passed(f"Copy a part: bass copied (pitch {box['bass']['match']['pitch_percent']}%), "
           f"lined up under the original, and A/B switches between them")

    window.reproduce("drums", on_done=lambda r: box.setdefault("drums", r))
    wait(lambda: "drums" in box)
    assert view.instrument.startswith("Drums") and view.player.kit is not None
    originals = view.linked["original"]
    assert len(originals) == 3 and len(window.mixer.project.tracks) == 6
    passed("Copy the drums: every split drum part is the original, the copy plays the song's own drum sounds")
    window.close()
    app.processEvents()
    return app


def check_assistant(app, song):
    from mcp import Client, StdioServerParameters
    from mcp.client.stdio import stdio_client

    from app.ui.main_window import MainWindow

    window = MainWindow()
    window.open_song(song)

    def wait(condition, limit=600):
        end = time.time() + limit
        while not condition():
            assert time.time() < end, "timed out"
            app.processEvents()
            time.sleep(0.01)

    wait(lambda: bool(window.stems))
    bridge = window.assistant.bridge
    calls = [("analyze_tempo", {}), ("analyze_key", {}), ("analyze_loudness", {"source": "stem", "name": "bass"}),
             ("analyze_spectrum", {}), ("analyze_sections", {}), ("analyze_stereo", {}),
             ("compare_parts", {"first_source": "stem", "first_name": "kick", "second_source": "stem", "second_name": "bass"}),
             ("analyze", {"source": "stem", "name": "nope"}),
             ("reproduce_part", {"stem": "bass"}),
             ("transpose_part", {"semitones": 12}),
             ("reharmonize_part", {"chords": ["Am", "Dm"]}),
             ("ab_compare", {"which": "both"}),
             ("send_synth_to_mixer", {"replace_copy": True}),
             ("get_synth", {})]
    outcome = {}
    server = StdioServerParameters(
        command=sys.executable, args=["-P", str(ROOT / "app/assistant/mcp_server.py")],
        env={**os.environ, "REMIXER_PORT": str(bridge.port), "REMIXER_TOKEN": bridge.token})

    async def run():
        async with Client(stdio_client(server)) as client:
            outcome["results"] = []
            for name, arguments in calls:
                result = await client.call_tool(name, arguments)
                text = result.content[0].text
                outcome["results"].append(text if result.is_error else json.loads(text))

    def target():
        try:
            asyncio.run(run())
        except BaseException as error:
            outcome["failure"] = error

    thread = threading.Thread(target=target)
    thread.start()
    wait(lambda: not thread.is_alive())
    if "failure" in outcome:
        raise outcome["failure"]
    (tempo, key, loud, tone, parts, stereo, clash, bad, copied, moved, chords, ab, resent, state) = outcome["results"]
    assert tempo["bpm"] == 120 and len(tempo["beats_seconds"]) == 16 and key["key"] == "A minor"
    assert loud["integrated_lufs"] < 0 and "bands" in tone and "notes" in tone and parts["sections"]
    assert "correlation" in stereo and "clashes" in clash and "nope" in bad.get("error", ""), (stereo, clash, bad)
    assert copied["match"]["pitch_percent"] > 80 and copied["copy_track"], copied
    assert moved["note_count"] > 0 and "replace_copy" in moved["note"] and chords["note_count"] > 0
    tracks = {t["id"]: t for t in resent["tracks"]}
    copy, original = copied["copy_track"], copied["original_tracks"][0]
    assert ab["hearing"] == "both" and not tracks[copy]["muted"] and not tracks[original]["muted"], resent
    assert len(tracks[copy]["clips"]) == 1 and state["copy_of_part"] == "bass"   # updated in place
    passed("the assistant's analysis tools answer, it copies a part, changes it and updates the copy in place")
    window.close()
    app.processEvents()


def main():
    parts, truth = make_song()
    check_engine(parts, truth)
    check_copying(parts, truth)
    check_edits()
    song = fake_split(parts)
    app = check_window(song)
    check_assistant(app, song)
    shutil.rmtree(WORK, ignore_errors=True)
    print("\nALL PASSED")


if __name__ == "__main__":
    main()
