"""Checks the mixer engine. Run: .venv\\Scripts\\python tests\\test_mixer.py"""

import os
import shutil
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

WORK = Path(tempfile.mkdtemp(prefix="remixer-mixer-"))
os.environ["REMIXER_PROJECTS"] = str(WORK / "projects")  # never touch the real ones
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np

from app.engine import io, project as edit
from app.engine.beats import detect_beat
from app.engine.effects import StemSettings, render
from app.engine.project import Master, Project
from app.engine.timeline import (
    MasterChain, TimelinePlayer, fade_level, make_plan, needs, render_file, render_master)
from test_pipeline import make_tune, peak_frequency

SR = io.SAMPLE_RATE
CLEAN = Master(limiter=False)


def tone(frequency, seconds, level=0.2):
    wave = level * np.sin(2 * np.pi * frequency * np.arange(int(seconds * SR)) / SR)
    return np.stack([wave, wave], axis=1).astype(np.float32)


def finder(project):
    made = {key: render_file(*key, *part) for key, part in needs(project).items()}
    return lambda track, clip: made[clip.file, track.effects]


def sound(project):
    return render_master(project, finder(project))


def rms(audio):
    return float(np.sqrt((audio ** 2).mean()))


def passed(text):
    print("PASS ", text)


def check_fades():
    flat = np.full((10 * SR, 2), 0.2, dtype=np.float32)
    file = edit.store_audio(flat)
    song, a = edit.add_clip(Project(master=CLEAN), file, "Flat", "#ffffff", 5, 0, 10)
    level = lambda audio, time: float(audio[min(round(time * SR), len(audio) - 1), 0]) / 0.2
    for curve, middle in (("linear", 0.5), ("smooth", 0.5), ("exponential", 1 / 11)):
        faded = edit.set_fade(song, a, "in", 5, 9, curve)
        audio = sound(edit.set_fade(faded, a, "out", 12, 15, curve))
        assert level(audio, 5) < 0.001 and abs(level(audio, 7) - middle) < 0.01, curve
        assert abs(level(audio, 9) - 1) < 0.001 and abs(level(audio, 12) - 1) < 0.001
        assert abs(level(audio, 13.5) - middle) < 0.01 and level(audio, 15) < 0.001
        assert fade_level(curve, 0.0) == 0 and fade_level(curve, 1.0) == 1

    # A fade needn't begin at the edge: before it, the clip is silent.
    late = edit.set_fade(song, a, "in", 7, 9)
    audio = sound(late)
    assert level(audio, 6.9) == 0 and abs(level(audio, 8) - 0.5) < 0.01
    assert edit.fade_times(late, a, "in") == (7, 9)

    both = edit.set_fade(edit.set_fade(song, a, "in", 5, 6), a, "out", 13, 15)
    moved = edit.move_clip(both, a, 1)
    assert edit.fade_times(moved, a, "in") == (1, 2) and edit.fade_times(moved, a, "out") == (9, 11)
    cut = edit.split_clip(both, a, 10).tracks[0].clips
    assert (cut[0].fade_in.length, cut[0].fade_out.length) == (1, 0)
    assert (cut[1].fade_in.length, cut[1].fade_out.length) == (0, 2)
    fast = edit.set_effects(both, "t1", StemSettings(tempo=2))
    assert edit.fade_times(fast, a, "out") == (9, 10)
    short = edit.trim_clip_end(both, a, 6.5)
    assert edit.fade_times(short, a, "out") == (5, 6.5)  # it can't be longer than the clip
    assert edit.set_fade(both, a, "in", 5, 5).find(a)[1].fade_in == edit.Fade()

    # The whole mix, heard live as well as exported.
    mix = edit.set_fade(edit.set_fade(both, None, "out", 11, 13, "smooth"), None, "in", 4, 8)
    mix = replace(mix, master=replace(mix.master, compressor=0.5))
    audio = sound(mix)
    assert not audio[13 * SR:].any() and abs(level(audio, 12) / level(audio, 11) - 0.5) < 0.01
    player = TimelinePlayer()
    player.plan = make_plan(mix, finder(mix))
    player.master.apply(mix.master)
    heard = np.empty((15 * SR // 1024 * 1024, 2), dtype=np.float32)
    for at in range(0, len(heard), 1024):
        player._callback(heard[at:at + 1024], 1024, None, None)
    assert np.allclose(heard, audio[:len(heard)], atol=1e-4)
    io.export(audio, WORK / "fade.wav", "WAV", "High")
    saved = io.decode(WORK / "fade.wav")
    assert np.abs(saved[13 * SR:]).max() < 1e-4 and level(saved, 11) > 0.5

    edit.write_file(WORK / "fade.msrproj", edit.to_json(mix))
    assert edit.from_json(edit.read_file(WORK / "fade.msrproj")) == mix
    older = edit.to_json(song)  # saved before there were fades
    for item in (older["project"]["master"], older["project"]["tracks"][0]["clips"][0]):
        del item["fade_in"], item["fade_out"]
    assert edit.from_json(older) == song
    broken = edit.to_json(mix)
    broken["project"]["master"]["fade_in"]["curve"] = "wavy"
    try:
        edit.from_json(broken)
    except io.AudioError:
        pass
    else:
        raise AssertionError("a damaged fade was accepted")
    passed("fades on clips and the whole mix: shape, editing, live, export and saving")


def main():
    check_fades()
    low, high = tone(220, 10), tone(880, 4)
    low_file, high_file = edit.store_audio(low), edit.store_audio(high)
    assert edit.store_audio(low) == low_file
    start = Project(master=CLEAN)
    one, a = edit.add_clip(start, low_file, "Low", "#ffffff", 0, 0, 10)
    two, b = edit.add_clip(one, high_file, "High", "#ffffff", 2, 0, 4)
    assert (a, b) == ("c1", "c2") and [t.id for t in two.tracks] == ["t1", "t2"]

    assert np.allclose(sound(one), low, atol=1e-4)
    both = sound(two)
    expected = low.copy()
    expected[2 * SR:6 * SR] += high
    assert len(both) == 10 * SR and np.allclose(both, expected, atol=1e-4)
    passed("two songs' parts mix together, each at its own place")

    moved = edit.move_clip(two, b, 8)
    assert moved.end == 12 and abs(rms(sound(moved)[int(10.5 * SR):]) - rms(high)) < 0.002
    assert edit.move_clip(two, b, -5).find(b)[1].start == 0

    cut = edit.split_clip(one, a, 4)
    assert [(c.start, c.offset, c.length) for c in cut.tracks[0].clips] == [(0, 0, 4), (4, 4, 6)]
    assert np.allclose(sound(cut), sound(one), atol=1e-4), "a split must not be audible"
    assert edit.split_clip(one, a, 0.01) is one and edit.split_clip(one, a, 99) is one

    copied, c = edit.duplicate_clip(two, b)
    assert copied.find(c)[1].start == 6 and copied.find(c)[0].id == "t2"
    crowded, d = edit.duplicate_clip(copied, b)
    assert crowded.find(d)[1].start == 10, "goes to the end when there is no room"

    trimmed = edit.trim_clip_start(one, a, 3)
    clip = trimmed.find(a)[1]
    assert (clip.start, clip.offset, clip.length) == (3, 3, 7)
    assert not sound(trimmed)[:3 * SR].any()
    back = edit.trim_clip_start(trimmed, a, -2).find(a)[1]
    assert (back.start, back.offset, back.length) == (0, 0, 10)
    assert edit.trim_clip_end(one, a, 6).end == 6 and edit.trim_clip_end(one, a, 99).end == 10
    assert len(edit.delete_clip(cut, a).tracks[0].clips) == 1
    assert len(edit.delete_track(two, "t1").tracks) == 1
    passed("move, split, duplicate, trim and delete")

    fast = edit.set_effects(cut, "t1", StemSettings(tempo=1.25))
    assert fast.end == 8 and fast.tracks[0].clips[1].start == 3.2
    audio = sound(fast)
    assert len(audio) == 8 * SR and abs(peak_frequency(audio) - 220) < 1
    assert rms(audio[int(3.1 * SR):int(3.3 * SR)]) > 0.9 * rms(audio), "no gap where it was split"
    audio = sound(edit.set_effects(one, "t1", StemSettings(pitch=-2)))
    assert abs(peak_frequency(audio) - 196) < 0.6
    long_file = edit.store_audio(tone(220, 60))
    short, _ = edit.add_clip(start, long_file, "Part", "#ffffff", 0, 31, 4)
    short = edit.set_effects(short, "t1", StemSettings(pitch=-2))
    (key, part), = needs(short).items()
    made = render_file(*key, *part)
    assert (made.start, made.end) == (30, 40) and len(made.audio) == 10 * SR
    assert abs(peak_frequency(sound(short)) - 196) < 0.6
    passed("track pitch and tempo, rendering only the part in use")

    dry, wet = rms(low), rms(render(low, StemSettings(reverb=0.01))[SR:])
    assert abs(wet / dry - 1) < 0.1, "a touch of reverb must not change the volume"
    passed("reverb no longer makes a part louder")

    def levels(project):
        audio = sound(project)
        return rms(audio[:, 0]) / rms(low), rms(audio[:, 1]) / rms(low)

    assert np.allclose(levels(edit.change_track(one, "t1", volume=0.5, pan=1.0)), (0, 0.5), atol=.01)
    assert np.allclose(levels(edit.change_track(one, "t1", pan=-0.5)), (1, 0.5), atol=.01)
    solo = edit.change_track(two, "t1", solo=True)
    assert np.allclose(sound(solo), low, atol=1e-4)
    assert not sound(edit.change_track(one, "t1", muted=True)).any()
    passed("volume, pan, mute and solo")

    quiet = sound(replace(one, master=Master(volume=0.5, limiter=False)))
    assert abs(rms(quiet) / rms(low) - 0.5) < 0.01
    loud = edit.change_track(one, "t1", effects=StemSettings(gain_db=20))
    assert np.abs(sound(replace(loud, master=Master()))[SR:]).max() <= 1.0
    assert np.abs(sound(replace(one, master=Master()))).max() < 0.21, "limiter leaves quiet sound alone"
    squeezed = sound(replace(one, master=Master(compressor=1.0, limiter=False)))
    assert not np.allclose(squeezed, low, atol=0.01)
    passed("master volume, limiter and compressor")

    for name in ("MP3", "WAV"):
        path = WORK / f"master{io.FORMATS[name][0]}"
        info = io.export(sound(moved), path, name, "High")
        assert abs(info["duration"] - 12) < 0.06, info
        back = io.decode(path)
        assert rms(back[int(10.5 * SR):int(11.5 * SR)]) > 0.1 and rms(back[:SR]) > 0.1
    passed("master export to MP3 and WAV has the right length and sound")

    player = TimelinePlayer()
    player.plan = make_plan(two, finder(two))
    player.master.apply(CLEAN)
    played = []
    block = np.empty((1000, 2), dtype=np.float32)
    for _ in range(441):
        player._callback(block, 1000, None, None)
        played.append(block.copy())
    assert np.allclose(np.concatenate(played), both, atol=1e-3)
    looped = replace(one, loop_on=True, loop_start=1.0, loop_end=1.5)
    player.plan = make_plan(looped, finder(looped))
    player.seek(SR)
    for _ in range(100):
        player._callback(block, 1000, None, None)
        assert SR <= player.position < 1.5 * SR
    passed("live playback matches the export, and loops")

    many = start
    song = edit.store_audio(make_tune(30))
    for index in range(8):
        many, _ = edit.add_clip(many, song, f"Track {index}", "#ffffff", 0, 0, 30)
    many = replace(many, master=Master(low_db=3, high_db=2, compressor=0.5, reverb=0.3))
    player.plan = make_plan(many, finder(many))
    player.master.apply(many.master)
    player.seek(0)
    began = time.perf_counter()
    for _ in range(1000):
        player._callback(block, 1000, None, None)
    share = (time.perf_counter() - began) / (1000 * 1000 / SR)
    assert share < 0.25, share
    passed(f"8 tracks with master effects use {share:.1%} of the time available")

    snapped = replace(two, snap=True, bpm=120, beat_offset=0.1)
    assert abs(edit.snap_time(snapped, 2.2) - 2.1) < 1e-9 and edit.snap_time(two, 2.2) == 2.2
    for bpm in (92, 120, 128.5, 174):
        beats = np.arange(0.3, 30, 60 / bpm)
        clicks = np.zeros((30 * SR, 2), dtype=np.float32)
        for index, at in enumerate(beats):
            place = int(at * SR)
            hit = np.exp(-np.arange(4000) / 600) * np.random.default_rng(index).standard_normal(4000)
            clicks[place:place + 4000] += (0.3 * hit[:len(clicks) - place, None]).astype(np.float32)
        found = detect_beat(clicks)
        error = abs((found[1] - 0.3 + 30 / bpm) % (60 / bpm) - 30 / bpm)
        assert abs(found[0] - bpm) < 0.3 and error < 0.03, (bpm, found, error)
    assert detect_beat(np.zeros((10 * SR, 2), dtype=np.float32)) is None
    passed("tempo detection and snapping")

    full = replace(edit.set_effects(copied, "t1", StemSettings(pitch=3, reverb=0.2)), bpm=99.5,
                   snap=True, loop_on=True, loop_start=1, loop_end=3, master=Master(volume=0.7))
    path = WORK / "my mix.msrproj"
    edit.write_file(path, edit.to_json(full))
    assert edit.from_json(edit.read_file(path)) == full
    good = edit.to_json(full)
    for spoil in (lambda p: p["tracks"][0]["clips"][0].update(file="../../secret.wav"),
                  lambda p: p["tracks"][0]["clips"][0].update(start=float("nan")),
                  lambda p: p["tracks"][0]["effects"].update(tempo=0),
                  lambda p: p.pop("tracks")):
        bad = __import__("copy").deepcopy(good)
        spoil(bad["project"])
        try:
            edit.from_json(bad)
            raise AssertionError("accepted a damaged project")
        except io.AudioError:
            pass
    (edit.CLIPS / high_file).unlink()
    assert edit.missing_files(full) == [high_file]
    passed("projects save and open again, and damaged ones are refused")

    shutil.rmtree(WORK)
    print("\nALL PASSED")


if __name__ == "__main__":
    main()
