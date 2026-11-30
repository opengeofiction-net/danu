"""How the map's labels are written (#207): a font size and whether a box is
drawn behind the text, for each kind of label that has the choice - the
contours' elevations, the rings' distances, and the distance from the last
node while drawing. Set in File › Preferences › Labels.

Without a box each kind is written its own way: a contour's elevation
haloed in white and a ring's distance bare in the rings' ink, as they always
were, and the drawing distance haloed. A box is a pale
rounded rectangle under the text, for a label over busy tiles or a dark
surface, where a halo is not enough.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen

BOX = QColor(255, 255, 255, 215)
BOX_PAD = (3.0, 1.0)             # px either side, and above and below
PT_MIN, PT_MAX = 6, 24


@dataclass(frozen=True)
class LabelStyle:
    pt: int
    box: bool

    def font(self) -> QFont:
        f = QFont()
        f.setPointSize(self.pt)
        return f


# by the name settings keep them under: the default, and what Preferences calls it
KINDS: dict[str, tuple[LabelStyle, str]] = {
    'contours': (LabelStyle(9, False), 'Contour elevations'),
    'rings': (LabelStyle(8, False), 'Ring distances'),
    'distance': (LabelStyle(9, True), 'Distance while drawing'),
}


def default(kind: str) -> LabelStyle:
    return KINDS[kind][0]


def box_behind(painter: QPainter, rect: QRectF) -> None:
    """The box under a label's text, ``rect`` in the painter's units (pixels)."""
    painter.save()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(BOX)
    dx, dy = BOX_PAD
    painter.drawRoundedRect(rect.adjusted(-dx, -dy, dx, dy), 3.0, 3.0)
    painter.restore()


def metres(d: float) -> str:
    """A ground distance as M measure writes it: '430 m', '1.25 km'."""
    return f'{d:,.0f} m' if d < 1000 else f'{d / 1000:,.2f} km'


def text_size(text: str, style: LabelStyle) -> tuple[float, float]:
    """A label's text, in pixels: its width and height, box included."""
    fm = QFontMetricsF(style.font())
    dx, dy = BOX_PAD
    return fm.horizontalAdvance(text) + 2 * dx + 2, fm.height() + 2 * dy + 2


def write(painter: QPainter, top_left: QPointF, text: str, style: LabelStyle, colour: QColor) -> None:
    """``text`` with its top left at a point in pixels, the painter's
    transform aside: on a box, or haloed in white."""
    font = style.font()
    fm = QFontMetricsF(font)
    dx, dy = BOX_PAD
    rect = QRectF(top_left.x() + dx + 1, top_left.y() + dy + 1, fm.horizontalAdvance(text), fm.height())
    painter.save()
    painter.resetTransform()
    if style.box:
        box_behind(painter, rect)
        painter.setFont(font)
        painter.setPen(colour)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
    else:
        path = QPainterPath()
        path.addText(QPointF(rect.left(), rect.top() + fm.ascent()), font, text)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor(255, 255, 255, 220), 3.0))
        painter.drawPath(path)
        painter.fillPath(path, colour)
    painter.restore()
