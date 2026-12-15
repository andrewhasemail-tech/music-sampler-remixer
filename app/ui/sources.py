"""Where audio to analyse or reproduce comes from: the Stem Lab's song or one of its parts, a
Mixer track, the whole mix, or the Synth's part. Each gives an identity (to remember results by)
and a function that makes the audio, to run in the background."""

from dataclasses import replace

import numpy as np

from app.engine import analysis, io, separation
from app.engine.project import Master
from app.engine.timeline import make_plan, mix, needs, render_file, render_master

KINDS = ("song", "stem", "track", "mix", "synth")


class SourceError(Exception):
    """Says why that audio isn't available."""


def song_audio(stems):
    length = min(len(a) for a in stems.values())
    return sum(a[:length] for a in stems.values())


def harmonic_audio(stems):
    """The song without its drums: what the key, chords and melody are heard from."""
    melodic = {n: a for n, a in stems.items() if n != "drums" and n not in separation.DRUM_PARTS}
    return song_audio(melodic) if melodic else None


def _renders(session, project):
    have = dict(session._renders)
    for key, part in needs(project).items():
        if key not in have or not have[key].covers(*part):
            have[key] = render_file(*key, *part)
    return have


def track_audio(session, project, track_id):
    """One Mixer track on its own, with its effects, from the start of the mix."""
    track = project.track(track_id)
    alone = replace(project, tracks=(replace(track, muted=False, solo=False, volume=1.0, pan=0.0),),
                    loop_on=False)

    def work():
        have = _renders(session, alone)
        plan = make_plan(alone, lambda t, clip: have.get((clip.file, t.effects)))
        out = np.zeros((plan.length, 2), dtype=np.float32)
        mix(plan, 0, out, {})
        return out
    return work


def mix_audio(session, project):
    def work():
        have = _renders(session, project)
        return render_master(project, lambda track, clip: have[clip.file, track.effects])
    return work


def find(window, kind, name=None):
    """(identity, work) for one source. `work()` returns (audio, harmonic audio or None)."""
    if kind not in KINDS:
        raise SourceError(f"source must be one of: {', '.join(KINDS)}.")
    if kind in ("song", "stem"):
        if window.song is None:
            raise SourceError("No song is open in the Stem Lab.")
        if not window.stems:
            if kind == "stem":
                raise SourceError("The song isn't split into parts yet. Separate it first.")
            song = window.song
            return ["song", analysis.file_identity(song)], lambda: (io.decode(song), None)
        stems = dict(window.stems)
        folder = separation.cached(window.song)
        base = analysis.file_identity(window.song) + [folder.name if folder else "", sorted(stems)]
        if kind == "song":
            song = window.song   # the original file: the parts added up are close, not exact
            return ["song", base], lambda: (io.decode(song), harmonic_audio(stems))
        if name not in stems:
            raise SourceError(f"There is no part called {name}. The parts are: {', '.join(stems)}.")
        return ["stem", base, name], lambda: (stems[name], None)
    session = window.mixer
    project = session.project
    if kind == "track":
        try:
            track = project.track(name)
        except KeyError:
            raise SourceError(f"There is no Mixer track with id {name}.") from None
        if not track.clips:
            raise SourceError("That track is empty.")
        work = track_audio(session, project, name)
        return ["track", repr(track)], lambda: (work(), None)
    if kind == "mix":
        if not project.tracks:
            raise SourceError("The Mixer is empty.")
        work = mix_audio(session, project)
        return ["mix", repr(replace(project, loop_on=False, snap=False))], lambda: (work(), None)
    view = window.synth
    if not view.notes:
        raise SourceError("The Synth part has no notes.")
    render = view.renderer()
    return ["synth", repr(view.notes), repr(view.patch), view.instrument, view.bpm_box.value()], \
        lambda: (render(), None)


def cut(audio, start=None, end=None):
    if audio is None or (start is None and end is None):
        return audio
    first = int(max(0.0, start or 0.0) * io.SAMPLE_RATE)
    last = len(audio) if not end else int(end * io.SAMPLE_RATE)
    if last - first < io.SAMPLE_RATE // 2:
        raise SourceError("That time range is too short or outside the audio.")
    return audio[first:last]
