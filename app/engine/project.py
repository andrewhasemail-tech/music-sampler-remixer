"""A mixer project: tracks, clips and the master, and how they can be edited.

Everything here is plain, unchangeable data. Each edit returns a new Project,
so undo is simply going back to an older one.
"""

import hashlib
import json
import math
import os
import re
from dataclasses import asdict, dataclass, fields, replace
from functools import lru_cache
from pathlib import Path

import soundfile as sf

from app.engine.effects import StemSettings
from app.engine.io import SAMPLE_RATE, AudioError
from app.engine.separation import PROJECT

PROJECTS = Path(os.environ.get("REMIXER_PROJECTS", PROJECT / "projects"))
CLIPS = PROJECTS / "clips"
AUTOSAVE = PROJECTS / "autosave.msrproj"
EXTENSION = ".msrproj"
SHORTEST = 0.05  # seconds


CURVES = ("linear", "smooth", "exponential")


@dataclass(frozen=True)
class Fade:
    """A fade at one end of a clip or of the whole mix, measured from that end."""
    gap: float = 0.0      # silence between the end and the fade, in seconds
    length: float = 0.0   # 0 means no fade
    curve: str = "linear"

    def fitted(self, total):
        """The (gap, length) that fit in something `total` seconds long."""
        gap = min(self.gap, total)
        return gap, min(self.length, total - gap)


@dataclass(frozen=True)
class Clip:
    """A section of an audio file, placed on the timeline."""
    id: str
    file: str       # name in the clips folder
    start: float    # where it begins on the timeline, in seconds
    offset: float   # where it begins in the file
    length: float   # how much of the file it uses, before any tempo change
    fade_in: Fade = Fade()   # also before any tempo change
    fade_out: Fade = Fade()


@dataclass(frozen=True)
class Track:
    id: str
    name: str
    color: str = "#9aa4b2"
    clips: tuple = ()
    volume: float = 1.0
    pan: float = 0.0    # -1 is left, 1 is right
    muted: bool = False
    solo: bool = False
    effects: StemSettings = StemSettings()

    def clip_end(self, clip):
        return clip.start + clip.length / self.effects.tempo

    @property
    def end(self):
        return max((self.clip_end(clip) for clip in self.clips), default=0.0)


@dataclass(frozen=True)
class Master:
    volume: float = 1.0
    low_db: float = 0.0
    high_db: float = 0.0
    compressor: float = 0.0  # 0 to 1
    reverb: float = 0.0      # 0 to 1
    limiter: bool = True
    fade_in: Fade = Fade()   # from the start of the mix
    fade_out: Fade = Fade()  # from the end of the mix


@dataclass(frozen=True)
class Project:
    tracks: tuple = ()
    master: Master = Master()
    bpm: float = 0.0           # 0 means not set
    beat_offset: float = 0.0   # time of a beat, in seconds
    snap: bool = False
    loop_on: bool = False
    loop_start: float = 0.0
    loop_end: float = 0.0

    @property
    def end(self):
        return max((track.end for track in self.tracks), default=0.0)

    @property
    def loop(self):
        usable = self.loop_on and self.loop_end - self.loop_start >= SHORTEST
        return (self.loop_start, self.loop_end) if usable else None

    def track(self, track_id):
        for track in self.tracks:
            if track.id == track_id:
                return track
        raise KeyError(track_id)

    def find(self, clip_id):
        for track in self.tracks:
            for clip in track.clips:
                if clip.id == clip_id:
                    return track, clip
        raise KeyError(clip_id)


# ---- clip files ----

def store_audio(audio):
    """Save audio for use in clips. Returns its file name."""
    CLIPS.mkdir(parents=True, exist_ok=True)
    name = hashlib.sha256(audio.tobytes()).hexdigest()[:24] + ".wav"
    path = CLIPS / name
    if not path.exists():
        partial = path.with_suffix(".partial")
        sf.write(partial, audio, SAMPLE_RATE, subtype="FLOAT", format="WAV")
        os.replace(partial, path)
    return name


def load_audio(name, start=0.0, end=None):
    path = CLIPS / name
    if not path.exists():
        raise AudioError(f"A sound used in this project is missing: {name}")
    audio, _ = sf.read(path, dtype="float32", always_2d=True, start=round(start * SAMPLE_RATE),
                       stop=None if end is None else round(end * SAMPLE_RATE))
    return audio


@lru_cache(maxsize=None)
def audio_length(name):
    info = sf.info(CLIPS / name)
    return info.frames / info.samplerate


# ---- edits ----

def _new_id(project, letter):
    items = project.tracks if letter == "t" else [c for t in project.tracks for c in t.clips]
    return f"{letter}{1 + max((int(item.id[1:]) for item in items), default=0)}"


def change_track(project, track_id, **changes):
    project.track(track_id)
    return replace(project, tracks=tuple(
        replace(track, **changes) if track.id == track_id else track for track in project.tracks))


def _change_clip(project, clip_id, *new):
    """Replace a clip with any number of others."""
    track, _ = project.find(clip_id)
    clips = []
    for clip in track.clips:
        clips.extend(new if clip.id == clip_id else (clip,))
    return change_track(project, track.id, clips=tuple(sorted(clips, key=lambda c: c.start)))


def _is_free(track, start, end):
    return all(end <= clip.start + 1e-6 or start >= track.clip_end(clip) - 1e-6
               for clip in track.clips)


def add_clip(project, file, name, color, start, offset, length, track_id=None):
    """Add a clip on a new track or, if given, an existing one. Returns (project, clip id).

    On an existing track it goes after the other clips if its own place is taken.
    """
    if track_id is None:
        track_id = _new_id(project, "t")
        project = replace(project, tracks=(*project.tracks, Track(track_id, name, color)))
    track = project.track(track_id)
    if not _is_free(track, start, start + length / track.effects.tempo):
        start = track.end
    clip = Clip(_new_id(project, "c"), file, start, offset, length)
    clips = tuple(sorted((*track.clips, clip), key=lambda c: c.start))
    return change_track(project, track_id, clips=clips), clip.id


def delete_track(project, track_id):
    project.track(track_id)
    return replace(project, tracks=tuple(t for t in project.tracks if t.id != track_id))


def move_clip(project, clip_id, start):
    _, clip = project.find(clip_id)
    return _change_clip(project, clip_id, replace(clip, start=max(0.0, start)))


def trim_clip_start(project, clip_id, time):
    """Drag a clip's left edge to `time`. The rest of it stays where it is."""
    track, clip = project.find(clip_id)
    tempo = track.effects.tempo
    change = (max(0.0, time) - clip.start) * tempo
    change = max(-clip.offset, min(change, clip.length - SHORTEST))
    return _change_clip(project, clip_id, replace(
        clip, start=max(0.0, clip.start + change / tempo), offset=clip.offset + change,
        length=clip.length - change))


def trim_clip_end(project, clip_id, time):
    track, clip = project.find(clip_id)
    length = (time - clip.start) * track.effects.tempo
    length = max(SHORTEST, min(length, audio_length(clip.file) - clip.offset))
    return _change_clip(project, clip_id, replace(clip, length=length))


def split_clip(project, clip_id, time):
    """Cut a clip in two at `time`. Returns the project unchanged if it isn't inside the clip."""
    track, clip = project.find(clip_id)
    cut = (time - clip.start) * track.effects.tempo
    if cut < SHORTEST or cut > clip.length - SHORTEST:
        return project
    return _change_clip(
        project, clip_id, replace(clip, length=cut, fade_out=Fade()),
        replace(clip, id=_new_id(project, "c"), start=time, offset=clip.offset + cut,
                length=clip.length - cut, fade_in=Fade()))


def duplicate_clip(project, clip_id):
    """Copy a clip to just after itself, or to the end of the track if that place is taken.
    Returns (project, new clip id)."""
    track, clip = project.find(clip_id)
    start, end = track.clip_end(clip), 2 * track.clip_end(clip) - clip.start
    if not _is_free(track, start, end):
        start = track.end
    copy = replace(clip, id=_new_id(project, "c"), start=start)
    return _change_clip(project, clip_id, clip, copy), copy.id


def delete_clip(project, clip_id):
    return _change_clip(project, clip_id)


def set_effects(project, track_id, effects):
    """Change a track's effects. With a new tempo, its clips keep their order and spacing."""
    track = project.track(track_id)
    ratio = track.effects.tempo / effects.tempo
    first = min((clip.start for clip in track.clips), default=0.0)
    clips = track.clips if ratio == 1 else tuple(
        replace(clip, start=first + (clip.start - first) * ratio) for clip in track.clips)
    return change_track(project, track_id, effects=effects, clips=clips)


# Fades, given as times on the timeline. A clip id of None means the whole mix.

def fade_limits(project, clip_id):
    if clip_id is None:
        return 0.0, project.end
    track, clip = project.find(clip_id)
    return clip.start, track.clip_end(clip)


def get_fade(project, clip_id, which):
    owner = project.master if clip_id is None else project.find(clip_id)[1]
    return owner.fade_in if which == "in" else owner.fade_out


def fade_times(project, clip_id, which):
    """When a fade starts and ends. Both are at the clip's edge if there is none."""
    low, high = fade_limits(project, clip_id)
    tempo = 1.0 if clip_id is None else project.find(clip_id)[0].effects.tempo
    gap, length = (part / tempo for part in
                   get_fade(project, clip_id, which).fitted((high - low) * tempo))
    return (low + gap, low + gap + length) if which == "in" else (high - gap - length, high - gap)


def set_fade(project, clip_id, which, start, end, curve="linear"):
    """Fade from `start` to `end`. Outside a fade in or out there is silence up to the edge.
    The same time twice removes the fade."""
    low, high = fade_limits(project, clip_id)
    start, end = max(low, min(start, high)), max(low, min(end, high))
    tempo = 1.0 if clip_id is None else project.find(clip_id)[0].effects.tempo
    if end - start < 0.005:
        fade = Fade()
    else:
        gap = start - low if which == "in" else high - end
        fade = Fade(gap * tempo, (end - start) * tempo, curve)
    change = {"fade_in" if which == "in" else "fade_out": fade}
    if clip_id is None:
        return replace(project, master=replace(project.master, **change))
    return _change_clip(project, clip_id, replace(project.find(clip_id)[1], **change))


def snap_time(project, time):
    """Move a time to the nearest beat, if snapping is on."""
    if not project.snap or project.bpm <= 0:
        return max(0.0, time)
    beat = 60 / project.bpm
    first = project.beat_offset % beat
    return max(0.0, first + round((time - first) / beat) * beat)


# ---- files ----

def to_json(project):
    return {"format": 1, "project": asdict(project)}


def _build(kind, data, **extra):
    """Make a dataclass from saved values, insisting on the right type for each."""
    values = {}
    for field in fields(kind):
        if field.name in extra or field.name not in data:
            continue
        value, default = data[field.name], field.default
        wanted = type(default) if isinstance(default, (bool, float, str)) else None
        if field.name in ("start", "offset", "length"):
            wanted = float
        if wanted is float:
            value = float(value)
            if not math.isfinite(value):
                raise ValueError(field.name)
        elif wanted is bool and not isinstance(value, bool):
            raise ValueError(field.name)
        elif wanted is None or wanted is str:
            value = str(value)
        values[field.name] = value
    return kind(**values, **extra)


def _fades(data):
    fades = {name: _build(Fade, data.get(name, {})) for name in ("fade_in", "fade_out")}
    if any(f.curve not in CURVES or f.gap < 0 or f.length < 0 for f in fades.values()):
        raise ValueError("fade")
    return fades


def from_json(data):
    try:
        if data["format"] != 1:
            raise ValueError("format")
        data = data["project"]
        tracks = []
        for item in data["tracks"]:
            clips = tuple(_build(Clip, clip, **_fades(clip)) for clip in item["clips"])
            effects = _build(StemSettings, item["effects"])
            track = _build(Track, item, clips=clips, effects=effects)
            if not re.fullmatch(r"#[0-9a-fA-F]{6}", track.color) or not 0.5 <= effects.tempo <= 2:
                raise ValueError("track")
            for clip in clips:
                # Only ever a plain name in the clips folder, never a path.
                if not re.fullmatch(r"[0-9a-f]{24}\.wav", clip.file) or clip.length <= 0 \
                        or clip.start < 0 or clip.offset < 0:
                    raise ValueError("clip")
            tracks.append(track)
        project = _build(Project, data, tracks=tuple(tracks),
                         master=_build(Master, data["master"], **_fades(data["master"])))
        ids = [t.id for t in tracks] + [c.id for t in tracks for c in t.clips]
        if len(set(ids)) != len(ids) or not all(re.fullmatch(r"[tc]\d+", i) for i in ids):
            raise ValueError("ids")
        return project
    except (KeyError, TypeError, ValueError, AttributeError):
        raise AudioError("This isn't a mixer project, or it is damaged.")


def write_file(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    partial.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(partial, path)


def read_file(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise AudioError(f"Could not read {Path(path).name}.")


def missing_files(project):
    return sorted({clip.file for track in project.tracks for clip in track.clips
                   if not (CLIPS / clip.file).exists()})
