"""Draws the app icon: one waveform splitting into four coloured stems.

Run: .venv\\Scripts\\python assets\\make_icon.py
Writes assets/icon.ico and docs/icon-preview.png.
"""

import os
import struct
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush, QColor, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QPen)

from app.ui.style import STEM_COLORS

COLORS = [QColor(STEM_COLORS[name]) for name in ("drums", "bass", "vocals", "other")]
WHITE = QColor("#f4f6fa")


def stroke(painter, path, color, width):
    painter.strokePath(path, QPen(QBrush(color), width, Qt.PenStyle.SolidLine,
                                  Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))


def glow(painter, path, color, width):
    """Many faint strokes, each a little wider, that fade out smoothly."""
    faint = QColor(color)
    faint.setAlpha(6)
    for extra in range(4, 72, 3):
        stroke(painter, path, faint, width + extra)


def bar(x, half_height):
    path = QPainterPath(QPointF(x, 256 - half_height))
    path.lineTo(x, 256 + half_height)
    return path


def draw(size):
    """Everything is laid out on a 512 x 512 canvas and scaled down."""
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 512, size / 512)

    shape = QPainterPath()
    shape.addRoundedRect(QRectF(8, 8, 496, 496), 112, 112)
    background = QLinearGradient(0, 0, 512, 512)
    background.setColorAt(0, QColor("#2b3142"))
    background.setColorAt(1, QColor("#0c0e14"))
    painter.fillPath(shape, background)
    painter.setClipPath(shape)

    if size <= 32:  # too small for the split, so just four bold bars
        for index, (color, height) in enumerate(zip(COLORS, (80, 150, 110, 60))):
            painter.strokePath(bar(112 + index * 96, height),
                               QPen(color, 62, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    else:
        strands = []
        for color, end in zip(COLORS, (112, 208, 304, 400)):
            strand = QPainterPath(QPointF(216, 256 + (end - 256) * 0.22))
            strand.cubicTo(318, strand.currentPosition().y(), 300, end, 412, end)
            strands.append((strand, color, 36))
        bars = [(bar(x, height), WHITE, 34) for x, height in ((84, 34), (148, 100), (212, 62))]
        for shapes in (strands, bars):
            for shape_ in shapes:
                glow(painter, *shape_)
            for shape_ in shapes:
                stroke(painter, *shape_)
    painter.end()
    return image


def png_bytes(image):
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


def main():
    QGuiApplication([])
    sizes = (256, 128, 64, 48, 32, 16)
    pictures = [png_bytes(draw(size)) for size in sizes]
    header = struct.pack("<HHH", 0, 1, len(sizes))
    offset = len(header) + 16 * len(sizes)
    for size, picture in zip(sizes, pictures):
        header += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(picture), offset)
        offset += len(picture)
    (ROOT / "assets" / "icon.ico").write_bytes(header + b"".join(pictures))

    preview = QImage(900, 560, QImage.Format.Format_ARGB32)
    preview.fill(QColor("#8d97a8"))
    painter = QPainter(preview)
    painter.drawImage(24, 24, draw(512))
    y = 24
    for size in sizes[1:]:
        painter.drawImage(640, y, draw(size))
        y += size + 24
    painter.end()
    preview.save(str(ROOT / "docs" / "icon-preview.png"))


if __name__ == "__main__":
    main()
