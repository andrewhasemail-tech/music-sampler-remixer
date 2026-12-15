"""Checks splitting into 4 or 6 parts and hearing instruments.
Run: .venv\\Scripts\\python tests\\test_parts.py"""

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

WORK = Path(tempfile.mkdtemp(prefix="remixer-parts-"))
os.environ["REMIXER_PROJECTS"] = str(WORK / "projects")  # never touch the real ones
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.engine import instruments, io, separation

SONG = ROOT / "test-audio" / "synthetic-demo-tune.wav"


def passed(text):
    print("PASS ", text)


def main():
    separation.CACHE = WORK / "cache"  # a fresh cache, so every split really runs
    assert instruments.is_ready(), "the instrument model is missing from models/"

    heard = instruments.listen(io.decode(SONG))
    assert set(heard) == set(instruments.GROUPS)
    assert heard["drums"] > 0.5 and heard["guitar"] < 0.2 and heard["piano"] < 0.2, heard
    assert instruments.listen(io.decode(SONG)[:SAMPLE(3)])  # shorter than it hears at once
    passed("hears drums in the demo tune, and no guitar or piano")

    assert separation.other_label({"synth": 0.5, "strings": 0.3, "guitar": 0.9, "brass": 0.1},
                                  ["guitar"]) == ["synth", "strings"]
    passed("Other is named after what is heard in it, but not parts shown on their own")

    steps = []
    folder = separation.separate(SONG, "auto", lambda p, m: steps.append(m))
    assert folder.name.endswith("-htdemucs") and "Listening for instruments" in steps, steps
    info = separation.read_info(folder)
    assert info["model"] == "htdemucs" and "heard" in info and "other" in info
    assert list(separation.load_stems(folder)) == list(separation.STEMS)
    passed("Auto splits a song without guitar or piano into 4 parts and notes what it heard")

    folder = separation.separate(SONG, "6")
    stems = separation.load_stems(folder)
    assert list(stems) == list(separation.STEMS_6), list(stems)
    length = len(io.decode(SONG))
    assert all(len(audio) == length for audio in stems.values())
    passed("6 parts: drums, bass, vocals, guitar, piano, other")

    start = time.time()
    again = separation.separate(SONG, "4")
    assert time.time() - start < 5 and again.name.endswith("-htdemucs")
    shutil.rmtree(again)  # without a 4-part split, the 6-part one is reused
    start = time.time()
    folder = separation.separate(SONG, "4")
    assert time.time() - start < 5 and folder.name.endswith("-htdemucs_6s")
    four = separation.load_stems(folder)
    assert list(four) == list(separation.STEMS)
    mixed = stems["other"] + stems["guitar"] + stems["piano"]
    assert abs(four["other"] - mixed).max() < 1e-3  # nothing is lost
    assert separation.cached(SONG) == folder
    assert list(separation.load_stems(separation.separate(SONG, "6"))) == list(separation.STEMS_6)
    passed("switching between 4 and 6 parts reuses earlier splits instead of splitting again")

    assert separation.other_has_six({"other_heard": {"guitar": 0.76, "piano": 0.0}})
    assert not separation.other_has_six({"other_heard": {"guitar": 0.2, "piano": 0.1}})
    assert not separation.other_has_six({})
    passed("Auto goes on to 6 parts only when Other clearly holds guitar or piano")

    folder = separation.separate(SONG, "4")
    before = separation.load_stems(folder)
    separation.split_drums(SONG)
    stems = separation.load_stems(folder)
    shown = list(stems)
    assert "drums" not in shown and shown[0] == "kick" and "bass" in shown, shown
    assert set(shown) - {"bass", "vocals", "other"} <= set(separation.DRUM_PARTS)
    whole = sum(before.values())
    assert abs(sum(stems.values()) - whole).max() < 2e-3  # nothing is lost
    start = time.time()
    separation.split_drums(SONG)  # done before, so instant
    assert time.time() - start < 5
    separation.separate(SONG, "6")
    assert list(separation.load_stems(separation.cached(SONG))) == list(separation.STEMS_6)
    passed(f"Split drums: {', '.join(shown[:shown.index('bass')])}, and the rest adds back up")

    from PySide6.QtWidgets import QApplication
    from app.ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    window = MainWindow()
    window.info = {"other": ["synth", "strings"], "heard": {"drums": 0.8, "synth": 0.3,
                                                             "piano": 0.01}}
    assert window.stem_title("other") == "Other (synth, strings)"
    assert window.stem_title("guitar") == "Guitar" and window.stem_title("hh") == "Hi-hat"
    assert window.heard_instruments() == ["drums", "synth"]
    window._show_heard()
    assert "synth" in window._heard.text() and not window._heard.isHidden()
    window.close()
    app.processEvents()
    passed("the window names Other and lists the instruments it heard")

    shutil.rmtree(WORK, ignore_errors=True)
    print("\nALL PASSED")


def SAMPLE(seconds):
    return int(seconds * io.SAMPLE_RATE)


if __name__ == "__main__":
    main()
