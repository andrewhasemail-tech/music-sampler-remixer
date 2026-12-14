"""The mixer's timeline: a ruler and the clips, drawn by hand so it stays quick."""

import math

import numpy as np
from PySide6.QtCore import QLineF, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from app.engine import project as edits
from app.engine.io import SAMPLE_RATE
from app.engine.timeline import fade_level
from app.ui.controls import SectionDrag

ROW = 92        # height of a track
LANE = 18       # height of the loop lane, above the times
RULER = LANE + 30
EDGE = 8        # how close to a clip's end counts as grabbing its edge
TITLE = 18      # height of a clip's name
BACKGROUND, LINE = QColor("#171a20"), QColor("#262b35")
BEAT, BAR = QColor("#222731"), QColor("#323947")
HANDLE = 5      # radius of a fade handle
LOOP, LOOP_OFF = QColor("#e0b03c"), QColor("#6b7486")


class View:
    """Which part of the timeline is showing. Shared by the ruler and the clips."""

    def __init__(self):
        self.scale = 8.0   # pixels per second
        self.scroll = 0.0  # seconds at the left edge
        self.loop = None   # the section being dragged out, if any

    def x(self, seconds):
        return (seconds - self.scroll) * self.scale

    def seconds(self, x):
        return self.scroll + x / self.scale


def beat_lines(project, view, width):
    """Yield (x, starts a bar) for the beats on show, leaving out ones too close to tell apart."""
    if project.bpm <= 0:
        return
    beat = 60 / project.bpm
    step = 1
    while beat * step * view.scale < 9:
        step *= 4
    first = project.beat_offset % beat
    index = max(0, math.ceil((view.scroll - first) / beat / step)) * step
    while (x := view.x(first + index * beat)) <= width:
        yield x, index % (4 * step) == 0
        index += step


class LoopArea(QWidget):
    """Where a section to loop can be dragged out, and a click moves the playhead."""

    seek = Signal(float)
    loop_chosen = Signal(float, float)
    loop_dragged = Signal()

    def __init__(self, session, view):
        super().__init__()
        self._session, self._view = session, view
        self._section = SectionDrag(
            lambda x: edits.snap_time(session.project, view.seconds(x)))
        self.setMouseTracking(True)

    def _loop_edge(self, x):
        project = self._session.project
        return self._section.edge_at(
            x, self._view.x(project.loop_start), self._view.x(project.loop_end))

    def _press_section(self, x, edge=None):
        project = self._session.project
        self._section.press(x, (project.loop_start, project.loop_end), edge)

    def _move_section(self, x):
        if self._section.move(x):
            self._view.loop = self._section.section
            self.loop_dragged.emit()

    def _release_section(self, x):
        section, self._view.loop = self._section.release(x), None
        if section is None:
            self.seek.emit(max(0.0, self._view.seconds(x)))
        elif section[1] - section[0] >= edits.SHORTEST:
            self.loop_chosen.emit(*section)
        self.loop_dragged.emit()


class Ruler(LoopArea):
    loop_cleared = Signal()

    def __init__(self, session, view):
        super().__init__(session, view)
        self.setFixedHeight(RULER)
        self.setToolTip("Drag to choose a section to loop, or drag its edges to change it.\n"
                        "Double-click to clear it. Click to move the playhead.")

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), BACKGROUND)
        view, project = self._view, self._session.project
        painter.fillRect(QRectF(0, 0, self.width(), LANE - 2), QColor("#20242d"))
        loop = view.loop or (project.loop_start, project.loop_end)
        if loop[1] > loop[0]:
            color = QColor(LOOP if project.loop_on or view.loop else LOOP_OFF)
            box = QRectF(view.x(loop[0]), 0, (loop[1] - loop[0]) * view.scale, LANE - 2)
            painter.fillRect(box, color)
            painter.setPen(QColor("#14161b"))
            if box.width() > 60:
                shown = box.intersected(QRectF(self.rect()))
                painter.drawText(shown, Qt.AlignmentFlag.AlignCenter,
                                 "Loop" if project.loop_on or view.loop else "Loop is off")
            for x in (box.left(), box.right()):  # the edges to drag
                painter.fillRect(QRectF(x - 2, 0, 4, RULER), color)
        else:
            painter.setPen(QColor("#8b93a1"))
            painter.drawText(QRectF(6, 0, self.width() - 12, LANE - 2),
                             Qt.AlignmentFlag.AlignVCenter, "Drag here to choose a section to loop")
        step = next((s for s in (0.1, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300)
                     if s * view.scale >= 62), 600)
        time = math.floor(view.scroll / step) * step
        while (x := view.x(time)) <= self.width():
            painter.setPen(QColor("#4a5160"))
            painter.drawLine(QLineF(x, RULER - 10, x, RULER))
            painter.setPen(QColor("#8b93a1"))
            label = f"{int(time) // 60}:{time % 60:04.1f}" if step < 1 else \
                f"{int(time) // 60}:{int(time) % 60:02d}"
            painter.drawText(QRectF(x + 4, LANE + 4, 70, 18), label)
            time = round(time + step, 3)
        x = view.x(self._session.player.position / SAMPLE_RATE)
        marker = QPainterPath()
        marker.moveTo(x - 6, RULER - 12)
        marker.lineTo(x + 6, RULER - 12)
        marker.lineTo(x, RULER)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillPath(marker, QColor("#ffffff"))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            x = event.position().x()
            self._press_section(x, self._loop_edge(x))

    def mouseMoveEvent(self, event):
        x = event.position().x()
        self._move_section(x)
        if not self._section.active:
            self.setCursor(Qt.CursorShape.SizeHorCursor if self._loop_edge(x)
                           else Qt.CursorShape.ArrowCursor)

    def mouseReleaseEvent(self, event):
        if self._section.active:
            self._release_section(event.position().x())

    def mouseDoubleClickEvent(self, _event):
        self.loop_cleared.emit()


class Timeline(LoopArea):
    zoom = Signal(float, float)  # factor, x to stay put
    scrolled = Signal(float)     # pixels

    def __init__(self, session, view):
        super().__init__(session, view)
        self._drag = None      # (what, clip id, seconds between the clip's start and the mouse)
        self._preview = None   # the project as it would be if the drag ended now
        self._moved = False
        self._playhead = 0.0
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)  # clicking here ends typing elsewhere

    # ---- drawing ----

    @property
    def _project(self):
        return self._preview or self._session.project

    def move_playhead(self):
        """Redraw only the strips where the playhead was and now is."""
        for moment in (self._playhead, self._session.player.position / SAMPLE_RATE):
            self.update(int(self._view.x(moment)) - 2, 0, 5, self.height())
            self._playhead = moment

    def paintEvent(self, event):
        painter = QPainter(self)
        area = event.rect()
        painter.fillRect(area, BACKGROUND)
        project = self._project
        for x, bar in beat_lines(project, self._view, area.right() + 1):
            if x >= area.left() - 1:
                painter.setPen(BAR if bar else BEAT)
                painter.drawLine(QLineF(x, area.top(), x, area.bottom() + 1))
        for index, track in enumerate(project.tracks):
            top = index * ROW
            if top > area.bottom() or top + ROW < area.top():
                continue
            if track.id == self._session.selected_track:
                painter.fillRect(QRectF(area.left(), top, area.width(), ROW), QColor(255, 255, 255, 10))
            for clip in track.clips:
                self._draw_clip(painter, area, track, clip, top)
            painter.setPen(LINE)
            painter.drawLine(QLineF(area.left(), top + ROW - 0.5, area.right() + 1, top + ROW - 0.5))
        self._draw_fades(painter, None, QRectF(
            self._view.x(0), 0, project.end * self._view.scale, len(project.tracks) * ROW))
        loop = self._view.loop or project.loop
        if loop:
            painter.fillRect(QRectF(self._view.x(loop[0]), 0, (loop[1] - loop[0]) * self._view.scale,
                                    self.height()), QColor(224, 176, 60, 22))
            painter.setPen(LOOP)
            for x in (self._view.x(loop[0]), self._view.x(loop[1])):
                painter.drawLine(QLineF(x, area.top(), x, area.bottom() + 1))
        painter.setPen(QPen(QColor("#ffffff"), 1))
        x = round(self._view.x(self._session.player.position / SAMPLE_RATE)) + 0.5
        painter.drawLine(QLineF(x, area.top(), x, area.bottom() + 1))

    def _draw_clip(self, painter, area, track, clip, top):
        view = self._view
        box = QRectF(view.x(clip.start), top + 4,
                     max(2.0, (track.clip_end(clip) - clip.start) * view.scale), ROW - 9)
        if not box.intersects(QRectF(area)):
            return
        selected = clip.id == self._session.selected_clip
        color = QColor(track.color)
        body = QColor(color)
        body.setAlpha(75 if selected else 45)
        shape = QPainterPath()
        shape.addRoundedRect(box, 5, 5)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillPath(shape, body)
        painter.setPen(QPen(QColor("#ffffff") if selected else color, 1.6 if selected else 1))
        painter.drawPath(shape)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setClipRect(box.intersected(QRectF(area)), Qt.ClipOperation.IntersectClip)

        shown = QRectF(box.left(), box.top(), box.width(), TITLE)
        shown.setLeft(max(box.left() + 14, 7))  # keep the name in view when scrolled
        made = self._session.rendered_clip(track, clip)
        note = "" if made else "  (sound not found)" if clip.file in self._session.missing \
            else "  (preparing…)"
        painter.setPen(QColor("#e6e8ec"))
        painter.drawText(shown, Qt.AlignmentFlag.AlignVCenter, track.name + note)
        if made:
            painter.setPen(color)
            painter.drawLines(self._wave(made, track, clip, box, area))
        self._draw_fades(painter, clip.id, box)
        if box.width() > 6 * HANDLE:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor("#14161b"), 1))
            painter.setBrush(QColor("#ffffff" if selected else "#aab1bd"))
            for which in ("in", "out"):
                painter.drawEllipse(self._handle(clip.id, which, box), HANDLE, HANDLE)
        painter.restore()

    def _draw_fades(self, painter, clip_id, box):
        """Darken what a fade takes away, with a line along its shape."""
        for which in ("in", "out"):
            fade = edits.get_fade(self._project, clip_id, which)
            if not fade.length:
                continue
            start, end = (self._view.x(t)
                          for t in edits.fade_times(self._project, clip_id, which))
            steps = [step / 24 for step in range(25)]
            line = [QPointF(start + (end - start) * x, box.bottom() - box.height() * fade_level(
                fade.curve, x if which == "in" else 1 - x)) for x in steps]
            edge = box.left() if which == "in" else box.right()
            corners = [QPointF(edge, box.bottom()), QPointF(edge, box.top())]
            # Round the outside: along the silent gap, up its edge and back over the top.
            shape = [*corners, line[-1], *reversed(line[:-1])] if which == "in" else \
                [*corners, *line]
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(10, 12, 16, 150 if clip_id else 110))
            painter.drawPolygon(QPolygonF(shape))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#ffffff"), 1.4))
            painter.drawPolyline(QPolygonF(line))
            painter.restore()

    def _handle(self, clip_id, which, box):
        """Where a clip's fade handle is: at the loud end of the fade."""
        x = self._view.x(edits.fade_times(self._project, clip_id, which)[1 if which == "in" else 0])
        return QPointF(min(max(x, box.left() + HANDLE + 1), box.right() - HANDLE - 1),
                       box.top() + HANDLE + 2)

    def _wave(self, made, track, clip, box, area):
        left = max(int(box.left()), area.left())
        right = min(int(box.right()), area.right() + 1)
        if right <= left:
            return []
        edges = np.arange(left, right + 1)
        times = (self._view.scroll + edges / self._view.scale - clip.start
                 + (clip.offset - made.start) / track.effects.tempo)
        bins = (times * SAMPLE_RATE / 256).astype(int).clip(0, len(made.peaks) - 1)
        levels = np.maximum.reduceat(made.peaks, bins)[:-1]
        middle, half = box.top() + TITLE + (ROW - 9 - TITLE) / 2, (ROW - 15 - TITLE) / 2
        heights = levels / max(float(made.peaks.max()), 0.02) * half
        return [QLineF(x + 0.5, middle - height, x + 0.5, middle + height)
                for x, height in zip(edges[:-1].tolist(), heights.tolist())]

    # ---- mouse ----

    def _hit(self, position):
        """Return (track, clip, what), where what is "start", "end", "move", "in" or "out"."""
        index = int(position.y() // ROW)
        tracks = self._project.tracks
        if not 0 <= index < len(tracks):
            return None, None, None
        track, x = tracks[index], position.x()
        for clip in reversed(track.clips):
            left, right = self._view.x(clip.start), self._view.x(track.clip_end(clip))
            if left - 3 <= x <= right + 3:
                edge = min(EDGE, (right - left) / 4)
                what = "start" if x < left + edge else "end" if x > right - edge else "move"
                if clip.file in self._session.missing:
                    what = "move"
                box = QRectF(left, index * ROW + 4, right - left, ROW - 9)
                if box.width() > 6 * HANDLE:
                    for which in ("in", "out"):
                        away = position - self._handle(clip.id, which, box)
                        if max(abs(away.x()), abs(away.y())) <= HANDLE + 3:
                            what = which
                return track, clip, what
        return track, None, None

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        track, clip, what = self._hit(event.position())
        if track is not None:
            self._session.select(track.id, clip.id if clip else None)
        if clip is None:
            self._press_section(event.position().x())
            return
        self._drag = (what, clip.id, self._view.seconds(event.position().x()) - clip.start)
        self._pressed, self._moved = event.position().x(), False

    def mouseMoveEvent(self, event):
        if self._section.active:
            self._move_section(event.position().x())
            return
        if self._drag is None:
            what = self._hit(event.position())[2]
            self.setCursor({"start": Qt.CursorShape.SizeHorCursor, "end": Qt.CursorShape.SizeHorCursor,
                            "in": Qt.CursorShape.PointingHandCursor,
                            "out": Qt.CursorShape.PointingHandCursor,
                            "move": Qt.CursorShape.OpenHandCursor}.get(what, Qt.CursorShape.ArrowCursor))
            return
        if not self._moved and abs(event.position().x() - self._pressed) < 4:
            return  # a click, not a drag
        self._moved = True
        self._preview = self._dragged(event.position().x())
        self.update()

    def _dragged(self, x):
        project = self._session.project
        what, clip_id, grab = self._drag
        time = self._view.seconds(x)
        if not any(clip.id == clip_id for track in project.tracks for clip in track.clips):
            return project  # the assistant deleted it during the drag
        if what == "move":
            return edits.move_clip(project, clip_id, edits.snap_time(project, time - grab))
        if what in ("in", "out"):
            start, end = edits.fade_times(project, clip_id, what)
            time = edits.snap_time(project, time)
            start, end = (start, max(start, time)) if what == "in" else (min(end, time), end)
            return edits.set_fade(project, clip_id, what, start, end,
                                  edits.get_fade(project, clip_id, what).curve)
        change = edits.trim_clip_start if what == "start" else edits.trim_clip_end
        return change(project, clip_id, edits.snap_time(project, time))

    def mouseReleaseEvent(self, event):
        if self._section.active:
            self._release_section(event.position().x())
            return
        if self._drag is None:
            return
        result = self._dragged(event.position().x()) if self._moved else None
        self._drag = self._preview = None
        if result:
            self._session.edit(result)
        self.update()

    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120 or event.angleDelta().x() / 120
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom.emit(1.25 ** steps, event.position().x())
        elif event.modifiers() & Qt.KeyboardModifier.ShiftModifier or event.angleDelta().x():
            self.scrolled.emit(-steps * 80)
        else:
            event.ignore()  # scroll the list of tracks
