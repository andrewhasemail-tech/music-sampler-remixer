"""The Analyze panel: tempo, key, chords, loudness, tone and sections of a song or the mix."""

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from app.engine.analysis import BANDS, TYPICAL

SECTION_COLORS = ("#60a5fa", "#f472b6", "#34d399", "#fbbf24", "#a78bfa", "#f87171", "#2dd4bf",
                  "#fb923c", "#c084fc", "#4ade80")
CHORD_COLORS = ("#3b4a6b", "#4b3b6b", "#3b6b5a", "#6b5a3b")


class Strip(QWidget):
    """Labelled blocks along the length of the song: chords or sections."""

    def __init__(self, height=26):
        super().__init__()
        self.blocks = []       # (start, end, text, colour, tooltip)
        self.length = 1.0
        self.setFixedHeight(height)
        self.setMouseTracking(True)

    def show_blocks(self, blocks, length):
        self.blocks, self.length = blocks, max(length, 1e-3)
        self.update()

    def _rect(self, start, end):
        scale = self.width() / self.length
        return QRectF(start * scale, 0, max(1.0, (end - start) * scale), self.height())

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#1b1e24"))
        for start, end, text, color, _tip in self.blocks:
            rect = self._rect(start, end)
            painter.fillRect(rect.adjusted(0, 0, -1, 0), QColor(color))
            if rect.width() > 8 + 6 * len(text):
                painter.setPen(QColor("#f1f5f9"))
                painter.drawText(rect.adjusted(3, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, text)

    def mouseMoveEvent(self, event):
        x = event.position().x() / max(1, self.width()) * self.length
        for start, end, _text, _color, tip in self.blocks:
            if start <= x < end:
                self.setToolTip(tip)
                return
        self.setToolTip("")


class Bars(QWidget):
    """How much of the sound is in each range, with a tick where a typical mix sits."""

    def __init__(self):
        super().__init__()
        self.values = {}
        self.setFixedHeight(96)

    def show_values(self, bands, judge):
        self.values = {name: (info["db"], judge) for name, info in (bands or {}).items()}
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        if not self.values:
            return
        count = len(BANDS)
        width = self.width() / count
        top, bottom = 4, self.height() - 18
        low, high = -45.0, 0.0

        def y(value):
            return bottom - (min(high, max(low, value)) - low) / (high - low) * (bottom - top)

        for i, (name, _lo, _hi) in enumerate(BANDS):
            value, judge = self.values.get(name, (low, False))
            x = i * width
            painter.fillRect(QRectF(x + 4, y(value), width - 8, bottom - y(value)), QColor("#3b82f6"))
            if judge:
                mean = TYPICAL[name][0]
                painter.setPen(QPen(QColor("#fbbf24"), 2))
                painter.drawLine(int(x + 2), int(y(mean)), int(x + width - 2), int(y(mean)))
            painter.setPen(QColor("#9aa4b2"))
            painter.drawText(QRectF(x, bottom + 2, width, 14), Qt.AlignmentFlag.AlignHCenter,
                             name.replace("_", "-").replace("high-mid", "hi-mid"))


class Meter(QWidget):
    """Loudness from -30 to 0 LUFS, with the -14 LUFS streaming level marked."""

    def __init__(self):
        super().__init__()
        self.value = None
        self.setFixedHeight(16)

    def show_value(self, value):
        self.value = value
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#262a33"))
        if self.value is None:
            return

        def x(lufs):
            return (min(0, max(-30, lufs)) + 30) / 30 * self.width()
        painter.fillRect(QRectF(0, 2, x(self.value), self.height() - 4),
                         QColor("#f87171" if self.value > -9 else "#34d399"))
        painter.setPen(QPen(QColor("#fbbf24"), 2))
        painter.drawLine(int(x(-14)), 0, int(x(-14)), self.height())


class AnalysisPanel(QFrame):
    closed = Signal()

    def __init__(self):
        super().__init__(objectName="card")
        self.result = None
        layout = QVBoxLayout(self)
        layout.setSpacing(6)
        top = QHBoxLayout()
        self.title = QLabel("Analysis", objectName="heading")
        close = QPushButton("✕", objectName="delete")
        close.setFixedWidth(28)
        close.setToolTip("Hide the analysis")
        close.clicked.connect(self.closed.emit)
        top.addWidget(self.title, 1)
        top.addWidget(close)
        layout.addLayout(top)
        self.status = QLabel("", objectName="hint", wordWrap=True)
        layout.addWidget(self.status)
        self.summary = QLabel("", wordWrap=True)
        self.summary.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self.summary)
        layout.addWidget(QLabel("Chords", objectName="subheading"))
        self.chords = Strip()
        layout.addWidget(self.chords)
        self.progression = QLabel("", objectName="hint", wordWrap=True)
        layout.addWidget(self.progression)
        layout.addWidget(QLabel("Sections", objectName="subheading"))
        self.sections = Strip()
        layout.addWidget(self.sections)
        layout.addWidget(QLabel("Loudness (yellow line: streaming level, -14 LUFS)", objectName="subheading"))
        self.meter = Meter()
        layout.addWidget(self.meter)
        self.loud_text = QLabel("", objectName="hint", wordWrap=True)
        layout.addWidget(self.loud_text)
        layout.addWidget(QLabel("Tone (yellow: a typical finished mix)", objectName="subheading"))
        self.bars = Bars()
        layout.addWidget(self.bars)
        self.notes = QLabel("", wordWrap=True)
        layout.addWidget(self.notes)

    def busy(self, what):
        self.title.setText(f"Analysis: {what}")
        self.status.setText("Listening… this takes up to a minute the first time.")
        self.result = None
        for strip in (self.chords, self.sections):
            strip.show_blocks([], 1)
        self.summary.setText("")
        self.progression.setText("")
        self.loud_text.setText("")
        self.notes.setText("")
        self.meter.show_value(None)
        self.bars.show_values(None, False)

    def show_result(self, what, result, judge=True):
        self.result = result
        self.title.setText(f"Analysis: {what}")
        self.status.setText("")
        tempo, key, loud = result["tempo"], result["key"], result["loudness"]
        tone, stereo, parts = result["tone"], result["stereo"], result["sections"]
        bpm = f"{tempo['bpm']:g} BPM" if tempo.get("bpm") else "no steady beat"
        keyname = key.get("key") or "unclear"
        sure = f" ({round(100 * key.get('confidence', 0))}% sure)" if key.get("key") else ""
        self.summary.setText(
            f"<b style='font-size:15px'>{bpm}</b> &nbsp; {tempo.get('time_signature', '')} &nbsp; "
            f"<b style='font-size:15px'>{keyname}</b>{sure}")
        length = result["length_seconds"]
        chords = [(c["start"], c["end"], c["chord"] if c["chord"] != "N" else "",
                   CHORD_COLORS[i % len(CHORD_COLORS)] if c["chord"] != "N" else "#22252c",
                   f"{c['chord']}  {c['start']:.1f}-{c['end']:.1f} s") for i, c in enumerate(key.get("chords") or [])]
        self.chords.show_blocks(chords, length)
        loop = key.get("progression")
        used = ", ".join(key.get("most_used_chords") or [])
        self.progression.setText((f"Repeating chords: {' → '.join(loop['chords'])}. " if loop else "")
                                 + (f"Most used: {used}." if used else ""))
        letters = sorted({s["label"] for s in parts.get("sections", [])})
        blocks = [(s["start"], s["end"], s["label"], SECTION_COLORS[letters.index(s["label"]) % len(SECTION_COLORS)],
                   f"{s['label']}: {s['guess']}, {s['start']:.0f}-{s['end']:.0f} s, {s['bars']:g} bars")
                  for s in parts.get("sections", [])]
        self.sections.show_blocks(blocks, length)
        self.meter.show_value(loud.get("integrated_lufs"))
        if loud.get("integrated_lufs") is not None:
            self.loud_text.setText(f"{loud['integrated_lufs']} LUFS, peaks {loud['true_peak_dbtp']} dBTP, "
                                   f"range {loud['loudness_range_lu']} LU")
        self.bars.show_values(tone.get("bands"), judge)
        notes = (tone.get("notes", []) if judge else []) + loud.get("notes", []) + stereo.get("notes", [])
        self.notes.setText("\n".join(f"• {n}" for n in notes))

    def failed(self, message):
        self.status.setText(message)
