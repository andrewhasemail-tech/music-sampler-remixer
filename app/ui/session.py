"""The open mixer project: editing, undo, rendering, playing and saving."""

import logging
import time
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from app.engine import io, project as edits
from app.engine.beats import detect_beat
from app.engine.project import Project
from app.engine.timeline import TimelinePlayer, make_plan, needs, render_file, render_master
from app.ui.workers import Task

UNDO_STEPS = 200
AT_ONCE = 3        # clips rendered side by side
SPARE_RENDERS = 6  # unused ones kept, so undo is quick


class MixerSession(QObject):
    changed = Signal()            # the project, its name or undo state
    selection_changed = Signal()
    rendered = Signal()           # new sound and waveforms are ready
    problem = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.project = Project()
        self.path = None
        self.player = TimelinePlayer()
        self.selected_track = None
        self.selected_clip = None
        self.exporting = False
        self._saved = self.project
        self._undo, self._redo = [], []
        self._merge, self._merged_at = None, 0.0
        self._renders = {}     # (file, effects) -> Rendered
        self._running = set()
        self._failed = set()
        self.missing = set()   # files that can't be found
        self._heard = {}       # track id -> effects it was last ready to play with
        self._autosave = QTimer(self, singleShot=True, interval=1500)
        self._autosave.timeout.connect(self.autosave)
        # Wait until a slider settles, as a full pitch change takes many seconds.
        self._settle = QTimer(self, singleShot=True, interval=300)
        self._settle.timeout.connect(self._start_renders)

    # ---- editing ----

    def edit(self, project, merge=None):
        """Make `project` current. Edits with the same `merge` key in quick succession, such as
        moving a slider, are undone together."""
        if project == self.project:
            return
        now = time.monotonic()
        if merge is None or merge != self._merge or now - self._merged_at > 1.0:
            self._undo = [*self._undo[-UNDO_STEPS:], self.project]
        self._merge, self._merged_at = merge, now
        self._redo = []
        self._use(project)

    def undo(self):
        self._step(self._undo, self._redo)

    def redo(self):
        self._step(self._redo, self._undo)

    def _step(self, source, target):
        if source:
            target.append(self.project)
            self._merge = None
            self._use(source.pop())

    @property
    def can_undo(self):
        return bool(self._undo)

    @property
    def can_redo(self):
        return bool(self._redo)

    def _use(self, project):
        self.project = project
        self.player.master.apply(project.master)
        self._update_plan()
        self._settle.start()
        self._autosave.start()
        self.select(self.selected_track, self.selected_clip)
        self.changed.emit()

    def select(self, track=None, clip=None):
        """Select a track, and perhaps a clip on it. No track means the master."""
        ids = {t.id: {c.id for c in t.clips} for t in self.project.tracks}
        if track not in ids:
            track = clip = None
        elif clip not in ids[track]:
            clip = None
        if (track, clip) != (self.selected_track, self.selected_clip):
            self._merge = None
            self.selected_track, self.selected_clip = track, clip
            self.selection_changed.emit()

    # ---- rendering ----

    def _render_for(self, effects, clip):
        made = self._renders.get((clip.file, effects))
        return made if made and made.covers(clip.offset, clip.offset + clip.length) else None

    def rendered_clip(self, track, clip):
        """The clip's sound, or None while it is being prepared."""
        return self._render_for(track.effects, clip)

    def _missing_renders(self):
        result = {}
        for key, (start, end) in needs(self.project).items():
            made = self._renders.get(key)
            if not (made and made.covers(start, end)) and key not in self._failed \
                    and key[0] not in self.missing:
                result[key] = (start, end)
        return result

    @property
    def rendering(self):
        return bool(self._missing_renders())

    def _start_renders(self):
        wanted = self._missing_renders()
        busy = len(self._running & wanted.keys())
        for key, part in wanted.items():
            if key not in self._running and busy < AT_ONCE:
                self._start_render(key, *part)
                busy += 1

    def _update_plan(self):
        # Until a track's new sound is ready, keep playing its last one.
        playing = []
        for track in self.project.tracks:
            if all(self._render_for(track.effects, clip) for clip in track.clips):
                self._heard[track.id] = track.effects
            playing.append(replace(track, effects=self._heard.get(track.id, track.effects)))
        self.player.plan = make_plan(
            replace(self.project, tracks=tuple(playing)), self.rendered_clip)

        used = set(needs(self.project)) | {(c.file, t.effects) for t in playing for c in t.clips}
        spare = [key for key in self._renders if key not in used]
        for key in spare[:-SPARE_RENDERS]:
            del self._renders[key]

    def _start_render(self, key, start, end):
        file, effects = key
        shaped = None
        for (other_file, other), made in self._renders.items():
            if (other_file, other.pitch, other.tempo) == (file, effects.pitch, effects.tempo) \
                    and made.covers(start, end):
                shaped = made  # only the quick effects differ, so reuse the slow part
                break
        self._running.add(key)

        def work():
            if shaped:
                return render_file(file, effects, shaped.start + 1 if shaped.start else 0,
                                   shaped.end - 1, shaped.shaped)
            return render_file(file, effects, start, end)

        def next_one():
            self._update_plan()
            if not self._settle.isActive():
                self._start_renders()
            self.rendered.emit()

        def done(made):
            self._running.discard(key)
            self._renders.pop(key, None)  # so that it counts as the newest
            self._renders[key] = made
            next_one()

        def failed(message):
            self._running.discard(key)
            self._failed.add(key)  # don't keep trying
            next_one()
            self.problem.emit(message)

        task = Task(self, work)
        task.succeeded.connect(done)
        task.failed.connect(failed)
        task.start()

    # ---- adding sound ----

    def add_parts(self, parts, find_beat, track_id=None, on_done=None, on_failed=None):
        """Add sound to the mixer. Both functions run in the background: `parts()` returns a list
        of (audio, name, color, start, offset, length), and `find_beat()` a (BPM, time of a beat)
        or None. It is only used when the mix has no tempo yet."""
        wanted = self.project.bpm == 0

        def work():
            ready = [(edits.store_audio(audio), *rest) for audio, *rest in parts()]
            return ready, find_beat() if wanted else None

        def done(result):
            stored, beat = result
            project, clip = self.project, None
            for file, name, color, start, offset, length in stored:
                project, clip = edits.add_clip(
                    project, file, name, color, start, offset, length,
                    track_id if track_id in {t.id for t in project.tracks} else None)
            if beat and project.bpm == 0:
                project = replace(project, bpm=beat[0], beat_offset=beat[1])
            self.edit(project)
            self.select(project.find(clip)[0].id, clip)
            if on_done:
                on_done()

        task = Task(self, work)
        task.succeeded.connect(done)
        task.failed.connect(on_failed or self.problem.emit)
        task.start()

    def find_beat(self, track_id, on_done):
        """Set the tempo from a track's first clip. `on_done` gets the beat, or None."""
        track = self.project.track(track_id)
        if not track.clips:
            on_done(None)
            return
        clip = track.clips[0]

        def done(beat):
            if beat and any(t.id == track_id for t in self.project.tracks):
                tempo = track.effects.tempo
                self.edit(replace(self.project, bpm=round(beat[0] * tempo, 2),
                                  beat_offset=clip.start + beat[1] / tempo))
            on_done(beat)

        task = Task(self, lambda: detect_beat(
            edits.load_audio(clip.file, clip.offset, clip.offset + clip.length)))
        task.succeeded.connect(done)
        task.failed.connect(self.problem.emit)
        task.start()

    # ---- exporting ----

    def export(self, path, format_name, quality, on_done, on_failed):
        """Save the whole mix as it plays, including mute and solo."""
        project, have = self.project, dict(self._renders)
        self.exporting = True
        self.changed.emit()

        def work():
            if edits.missing_files(project):
                raise io.AudioError("Some sounds in this mix can't be found. Delete the silent "
                                    "clips first, then export again.")
            for key, part in needs(project).items():
                if key not in have or not have[key].covers(*part):
                    have[key] = render_file(*key, *part)
            audio = render_master(project, lambda track, clip: have[clip.file, track.effects])
            return {path: io.export(audio, path, format_name, quality)}

        def finish(report, result):
            self.exporting = False
            self.changed.emit()
            report(result)

        task = Task(self, work)
        task.succeeded.connect(lambda files: finish(on_done, files))
        task.failed.connect(lambda message: finish(on_failed, message))
        task.start()

    # ---- files ----

    @property
    def name(self):
        return self.path.stem if self.path else "Untitled mix"

    @property
    def unsaved(self):
        return self.project != self._saved

    def save(self, path):
        edits.write_file(path, edits.to_json(self.project))
        self.path, self._saved = Path(path), self.project
        self.autosave()
        self.changed.emit()

    def open(self, path):
        project = edits.from_json(edits.read_file(path))
        self._start(project, Path(path), project)

    def new(self):
        self._start(Project(), None, Project())

    def _start(self, project, path, saved):
        self.player.stop()
        self._undo, self._redo, self._merge = [], [], None
        self._heard, self._failed = {}, set()
        self.path, self._saved = path, saved
        self.missing = set(edits.missing_files(project))
        self._use(project)
        if self.missing:
            self.problem.emit(f"{len(self.missing)} of the sounds in this mix can't be found, "
                              "so those clips will be silent.")

    def autosave(self):
        self._autosave.stop()
        data = edits.to_json(self.project)
        data.update(path=str(self.path) if self.path else None, unsaved=self.unsaved)
        try:
            edits.write_file(edits.AUTOSAVE, data)
        except OSError:
            logging.exception("Autosave failed")

    def restore(self):
        """Go back to where the mixer was when the app last closed."""
        if not edits.AUTOSAVE.exists():
            return
        try:
            data = edits.read_file(edits.AUTOSAVE)
            project = edits.from_json(data)
        except io.AudioError:
            # Keep the damaged file, in case something in it can be rescued.
            try:
                edits.AUTOSAVE.replace(edits.AUTOSAVE.with_suffix(".damaged"))
            except OSError:
                logging.exception("Could not set the damaged autosave aside")
            self.problem.emit("The last mix could not be restored.")
            return
        path = Path(data["path"]) if data.get("path") else None
        self._start(project, path, Project() if data.get("unsaved", True) else project)

    def shutdown(self):
        self.player.stop()
        self.autosave()
