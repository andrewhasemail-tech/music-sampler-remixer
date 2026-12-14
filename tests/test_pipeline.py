"""End-to-end test without a window. Run: .venv\\Scripts\\python tests\\test_pipeline.py [SONG]

Uses SONG, or else the first song in test-audio, or else a generated tune.
Only the first 12 seconds are used, to keep the split short.
"""

import shutil
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.engine import exporting, io, separation
from app.engine.effects import StemSettings, render
from app.engine.mixer import Channel, channel_gains

SR = io.SAMPLE_RATE
SECONDS = 12


def make_tune(seconds=SECONDS):
    """A simple loop: kick, hi-hat, bass line and a chord."""
    rng = np.random.default_rng(0)
    t = np.arange(seconds * SR) / SR
    beat, eighth = t % 0.5, t % 0.25
    kick = 0.5 * np.sin(2 * np.pi * (50 * beat + 6 * (1 - np.exp(-beat * 30)))) * np.exp(-beat * 9)
    hat = 0.12 * rng.standard_normal(len(t)) * np.exp(-eighth * 60)
    notes = np.array([55.0, 65.41, 73.42, 49.0])[(t // 2).astype(int) % 4]
    phase = 2 * np.pi * np.cumsum(notes) / SR
    bass = 0.22 * (np.sin(phase) + 0.5 * np.sin(2 * phase) + 0.25 * np.sin(3 * phase))
    chord = sum(0.04 * np.sin(2 * np.pi * f * t) for f in (440.0, 523.25, 659.25))
    mix = (kick + hat + bass + chord).astype(np.float32)
    return np.stack([mix, mix], axis=1)


def peak_frequency(audio):
    spectrum = np.abs(np.fft.rfft(audio[:, 0] * np.hanning(len(audio))))
    return np.argmax(spectrum) * SR / len(audio)


def check(label, passed, detail=""):
    print(f"{'PASS' if passed else 'FAIL'}  {label}  {detail}")
    if not passed:
        check.failed += 1


check.failed = 0


def main():
    work = Path(tempfile.mkdtemp(prefix="remixer-test-"))
    if len(sys.argv) > 1:
        source = Path(sys.argv[1])
    else:
        songs = [p for p in sorted((ROOT / "test-audio").glob("*"))
                 if p.suffix.lower() in {".mp3", ".flac", ".m4a", ".ogg", ".wav"}
                 and not p.name.startswith("synthetic")]
        source = songs[0] if songs else None
    audio = io.decode(source)[:SECONDS * SR] if source else make_tune()
    print(f"Source: {source.name if source else 'generated tune'}")

    song = work / "song.flac"
    io.export(audio, song, "FLAC", "Standard")
    loaded = io.decode(song)
    check("decode keeps the length", len(loaded) == len(audio), f"{len(loaded) / SR:.2f} s")

    # Forget the split of this test clip from an earlier run.
    shutil.rmtree(separation.cache_folder(song), ignore_errors=True)
    steps = []
    started = time.time()
    folder = separation.separate(song, lambda p, m: steps.append(p))
    took = time.time() - started
    stems = separation.load_stems(folder)
    check("separation gives four stems of the right length",
          set(stems) == set(separation.STEMS) and all(len(s) == len(audio) for s in stems.values()),
          f"{took:.1f} s")
    check("progress rises steadily", steps == sorted(steps) and len(steps) > 3, f"{len(steps)} updates")
    started = time.time()
    separation.separate(song)
    check("second run uses the cache", time.time() - started < 1)

    rest = sum(stems.values()) - loaded
    ratio = 20 * np.log10(np.sqrt((rest ** 2).mean()) / np.sqrt((loaded ** 2).mean()))
    check("stems add back up to the song", ratio < -10, f"difference {ratio:.1f} dB")

    tone = np.sin(2 * np.pi * 110 * np.arange(4 * SR) / SR).astype(np.float32)
    tone = np.stack([tone, tone], axis=1) * 0.5
    down = peak_frequency(render(tone, StemSettings(pitch=-2)))
    check("pitch -2 semitones: 110 Hz becomes 98 Hz", abs(down - 98.0) < 0.6, f"{down:.2f} Hz")
    fast = render(tone, StemSettings(tempo=1.25))
    check("tempo changes length, not pitch",
          len(fast) == round(len(tone) / 1.25) and abs(peak_frequency(fast) - 110) < 0.6)
    louder = render(tone, StemSettings(gain_db=-6.0206))
    check("gain -6 dB halves the level", abs(np.abs(louder).max() - 0.25) < 0.005)
    treble = np.sin(2 * np.pi * 10000 * np.arange(SR) / SR).astype(np.float32)
    treble = np.stack([treble, treble], axis=1) * 0.2
    check("low EQ acts on lows only",
          np.abs(render(tone * 0.3, StemSettings(low_db=-12))[SR:]).max() < 0.3 * 0.5 * 0.45
          and abs(np.abs(render(treble, StemSettings(low_db=-12))[SR // 2:]).max() - 0.2) < 0.01)
    trimmed = render(tone, StemSettings(trim_start=1, trim_end=2))
    looped = render(tone, StemSettings(trim_start=1, trim_end=2, loop=True))
    check("trim silences outside, loop fills the song",
          not trimmed[:SR].any() and not trimmed[2 * SR:].any() and trimmed[SR:2 * SR].any()
          and np.array_equal(looped[SR:2 * SR], looped[3 * SR:]) and len(looped) == len(tone))
    click = np.zeros((4 * SR, 2), dtype=np.float32)
    click[2 * SR:2 * SR + 200] = 0.8
    shift = abs(int(np.abs(render(click, StemSettings(pitch=-2))).max(axis=1).argmax()) - 2 * SR)
    check("pitch shift stays in time", shift < 0.03 * SR, f"{1000 * shift / SR:.1f} ms")

    gains = channel_gains({"a": Channel(), "b": Channel(solo=True, volume=0.5), "c": Channel(solo=True, muted=True)})
    check("mute and solo", gains == {"a": 0.0, "b": 0.5, "c": 0.0})

    stems["bass"] = render(stems["bass"], StemSettings(pitch=-2))
    mix = sum(stems.values())

    # Drums and bass only. Mute and solo must make no difference to the export.
    channels = {"drums": Channel(muted=True), "bass": Channel(volume=0.5),
                "vocals": Channel(export=False), "other": Channel(export=False, solo=True)}
    path = work / "drums and bass.wav"
    info = exporting.export_mix(stems, channels, path, "WAV", "High")[path]
    expected = stems["drums"] + 0.5 * stems["bass"]
    expected /= max(1.0, np.abs(expected).max() / 0.99)
    check("mix of drums and bass only",
          abs(info["duration"] - SECONDS) < 0.01 and np.allclose(io.decode(path), expected, atol=1e-3),
          f"{info['codec']}, {info['duration']:.2f} s")

    folder = work / "separate"
    folder.mkdir()
    files = exporting.export_separate(stems, channels, folder, "My: song", "MP3", "High")
    check("separate files, one per chosen stem",
          sorted(p.name for p in folder.iterdir()) == ["My_ song_bass.mp3", "My_ song_drums.mp3"]
          and len(files) == 2
          and all(abs(io.probe(p)["duration"] - SECONDS) < 0.1 for p in files))
    back = io.decode(folder / "My_ song_bass.mp3")[:len(audio)]
    level = np.sqrt((back ** 2).mean()) / np.sqrt((stems["bass"] ** 2).mean())
    check("separate bass file has the bass at its volume", abs(level - 0.5) < 0.03, f"{level:.2f}")

    exporting.save_choice(folder, channels)
    check("export choice is remembered, and is everything by default",
          exporting.load_choice(folder, stems) == ["drums", "bass"]
          and exporting.load_choice(work, stems) == list(stems))
    try:
        exporting.export_mix(stems, {n: Channel(export=False) for n in stems}, path, "WAV", "High")
        check("choosing nothing gives a clear error", False)
    except io.AudioError:
        check("choosing nothing gives a clear error", True)
    for name, (extension, qualities) in io.FORMATS.items():
        for quality in qualities:
            path = work / f"mix {quality}{extension}"
            info = io.export(mix, path, name, quality)
            back = io.decode(path)
            check(f"export {name} / {quality}",
                  abs(info["duration"] - SECONDS) < 0.15 and np.abs(back).max() > 0.05,
                  f"{info['codec']}, {info['duration']:.2f} s, {info['size'] // 1024} KB")

    bad = work / "not-audio.mp3"
    bad.write_text("hello")
    try:
        io.decode(bad)
        check("bad file gives a clear error", False)
    except io.AudioError:
        check("bad file gives a clear error", True)

    shutil.rmtree(work)
    print(f"\n{'ALL PASSED' if not check.failed else f'{check.failed} FAILED'}")
    sys.exit(bool(check.failed))


if __name__ == "__main__":
    main()
