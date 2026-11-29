"""How big things are on the ground (#207): a scale bar on the map, and a
grid in kilometres under the contours.

Drawing contours from nothing, a mapper had no sense of size on the map. The
degree graticule is a square's edges, measure takes a line drawn on purpose,
and slope mode needs a built surface. The bar is always there; the grid is
View › Grid.

The bar is measured on the ground at the middle of the view, at 1, 2 or 5
times a power of ten metres, whichever comes nearest a hundred pixels. The
grid's lines are the bar's length apart, so it follows the zoom with nothing
to set. It is laid from the south-west corner of the square under the middle
of the view and is true at that square's middle latitude: Mercator stretches
the map north and south, and a square's top and bottom read a couple of
percent from its middle at most, and further off it drifts - some six
percent two degrees away at 60 north. Zoomed out to more than a few degrees
across the grid goes, which the bar's tooltip says.

Ground distance is measured as the profile measures it, by
``core.profile.M_PER_DEG``, so the grid and a measured line agree.

The bar is a child of the view, not its viewport, for the legend's reason: a
child of the viewport is carried along by a pan's blit.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QGraphicsItem, QWidget

from ..core.ladder import format_ele
from ..core.profile import M_PER_DEG
from . import mercator as m
from .mapview import visible_rect

TARGET_PX = 100            # the bar is the nice length nearest this
MARGIN = 8                 # from the viewport's bottom-left corner
HEIGHT = 30                # the bar's widget, label and all; the map buttons keep clear of it
GRID_MAX_DEG = 4.0         # the grid goes once the view is wider than this, in longitude
MULTIPLES = (1, 2, 5)


def metres_per_scene_unit(lat: float) -> float:
    """Ground metres in one scene unit at a latitude, either way: Mercator is
    conformal, so one number serves east and north alike."""
    lat = max(-m.MAX_LAT, min(m.MAX_LAT, lat))
    return M_PER_DEG * math.cos(math.radians(lat)) * 360.0 / m.WORLD


def nice_metres(metres_per_px: float, target_px: float = TARGET_PX) -> int:
    """1, 2 or 5 times a power of ten metres, the one whose length on screen
    is nearest ``target_px`` - by ratio, so 100 px sits between 50 and 200
    as 1 km between 500 m and 2 km. A metre at least."""
    want = max(metres_per_px * target_px, 1.0)
    power = 10 ** math.floor(math.log10(want))
    choices = [k * power for k in MULTIPLES] + [10 * power]
    best = min(choices, key=lambda d: abs(math.log(d / want)))
    return max(1, int(round(best)))


def label(metres: int) -> str:
    return f'{metres:,} m' if metres < 1000 else f'{metres / 1000:,g} km'


# ------------------------------------------------- contour spacing (#207, 2)
SPACING_MAX_M = 5000       # a contour further than this from the cursor is not looked for


def slope_degrees(rise: float, run: float) -> float:
    return math.degrees(math.atan2(rise, run))


def apart_m(step: float, degrees: float) -> float:
    """How far apart contours ``step`` metres apart in height lie on ground
    of this slope."""
    return step / math.tan(math.radians(degrees))


def spacing_part(arrow: str, level: float, metres: float | None, step: float) -> str:
    """'↓ 430 m: 62 m (9.2°)' - a rung of the ladder, how far the nearest
    contour at it is, and the slope that makes at ``step`` metres between."""
    head = f'{arrow} {format_ele(level)} m'
    if metres is None:
        return f'{head}: none within {label(SPACING_MAX_M)}'
    if metres < 1:
        return f'{head}: on it'              # not '0 m (90.0°)': the cursor is on that contour
    return f'{head}: {metres:,.0f} m ({slope_degrees(step, max(metres, 1e-9)):.1f}°)'


class KmGrid(QGraphicsItem):
    """Lines ``spacing`` metres apart from the corner of the square the view
    is centred in, true at its middle. Told where by ``ScaleBar.follow``,
    never from the view while painting: a partial repaint mid-pan would draw
    from wherever the pan had got to, and the lines would tear."""

    def __init__(self):
        super().__init__()
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemUsesExtendedStyleOption)
        self.setZValue(98)       # over the surface and its overlays, under the contours and squares
        self.setVisible(False)
        self.wanted = False      # View › Grid; shown only while the view is narrow enough too
        self.spacing_m = 0
        self.origin = (0.0, 0.0)     # scene point of the square's south-west corner
        self.step = 0.0              # spacing, in scene units
        # opaque, so it is one colour over the tiles, a surface and the bare map alike
        pen = QPen(QColor(120, 160, 215))
        pen.setCosmetic(True)
        self._pen = pen

    def boundingRect(self) -> QRectF:
        return QRectF(0, 0, m.WORLD, m.WORLD)

    def set_wanted(self, on: bool) -> None:
        self.wanted = on

    def place(self, spacing_m: int, lon: float, lat: float, wide: bool) -> bool:
        """For the view centred at ``lon``, ``lat``: lines ``spacing_m``
        apart, shown if wanted and not ``wide``. True if anything changed."""
        lon0, lat0 = math.floor(lon), math.floor(lat)
        origin = m.lonlat_to_scene(lon0, lat0)
        step = spacing_m / metres_per_scene_unit(lat0 + 0.5)
        show = self.wanted and not wide
        changed = show != self.isVisible()
        self.setVisible(show)                # whether or not the lines moved: zoomed in past 4° they did not
        if (spacing_m, origin, step) != (self.spacing_m, self.origin, self.step):
            self.spacing_m, self.origin, self.step = spacing_m, origin, step
            self.update()
            changed = True
        return changed

    def lines(self, rect: QRectF) -> tuple[list[float], list[float]]:
        """The scene x of each line down and y of each line across in ``rect``."""
        if self.step <= 0:
            return [], []
        x0, y0 = self.origin
        xs = [x0 + k * self.step for k in range(math.ceil((rect.left() - x0) / self.step),
                                                math.floor((rect.right() - x0) / self.step) + 1)]
        ys = [y0 + k * self.step for k in range(math.ceil((rect.top() - y0) / self.step),
                                                math.floor((rect.bottom() - y0) / self.step) + 1)]
        return xs, ys

    def paint(self, painter: QPainter, option, widget=None):
        rect = visible_rect(painter, option, self.boundingRect())
        if rect.isEmpty():
            return
        xs, ys = self.lines(rect)
        # a backstop, not reached: the lines are the bar's length apart, 50 to 200
        # pixels, so a view holds a few dozen. Drawing nothing beats hanging
        if len(xs) + len(ys) > 2000:
            return
        painter.setPen(self._pen)
        for x in xs:
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        for y in ys:
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))


class ScaleBar(QWidget):
    """Bottom-left of the map: the bar, and its length - 'grid 1 km' while the
    grid is shown at it. Clicks go through to the map."""

    measured = Signal(int)       # the bar's length in metres, when it changes - the rings' spacing

    def __init__(self, view, grid: KmGrid | None = None):
        super().__init__(view)
        self.view = view
        self.grid = grid
        self.metres = 0
        self.px = 0.0
        self.text = ''               # what the bar says
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._viewport = view.viewport()        # by name: see the legend's filter
        self._viewport.installEventFilter(self)
        view.zoomChanged.connect(lambda _: self.follow())
        view.horizontalScrollBar().valueChanged.connect(lambda _: self.follow())
        view.verticalScrollBar().valueChanged.connect(lambda _: self.follow())
        self.follow()
        self.show()              # made after the view may have been shown
        self.raise_()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if obj is self._viewport and event.type() == QEvent.Type.Resize:
            self.follow()
            self.place()             # the corner moved, if nothing else did
        return False

    def wide(self) -> bool:
        """More of the world in view than a grid laid at one latitude is true for."""
        scale = self.view.transform().m11()
        return self._viewport.width() / scale * 360.0 / m.WORLD > GRID_MAX_DEG

    def follow(self) -> None:
        """The view moved, zoomed or was resized: measure again, and lay the grid."""
        scale = self.view.transform().m11()
        if scale <= 0:
            return
        # the middle of the view, held to the world: the scene has a world of
        # margin round it, and a view zoomed out past a pole has its middle there
        c = self.view.mapToScene(self._viewport.rect().center())
        lon, lat = m.scene_to_lonlat(c.x(), min(max(c.y(), 0.0), float(m.WORLD)))
        per_px = metres_per_scene_unit(lat) / scale
        metres = nice_metres(per_px)
        px = metres / per_px
        wide = self.wide()
        if self.grid is not None:
            self.grid.place(metres, lon, lat, wide)
            if not self.grid.wanted:
                tip = 'measured on the ground at the middle of the map; View › Grid draws lines this far apart'
            elif wide:
                tip = f'the grid is shown when the map is under {GRID_MAX_DEG:g}° across'
            else:
                tip = ('the grid\'s spacing, measured at the middle of the square in the middle of the map, '
                       'from whose south-west corner the lines start')
            self.setToolTip(tip)
        # what was meant, not what was realised: the grid is shown, or not, at it
        shown = self.grid is not None and self.grid.wanted and not wide
        text = f'grid {label(metres)}' if shown else label(metres)
        if (metres, round(px, 1), text) != (self.metres, round(self.px, 1), self.text):
            changed = metres != self.metres
            self.metres, self.px, self.text = metres, px, text
            self.place()
            self.update()
            if changed:
                self.measured.emit(metres)

    def place(self) -> None:
        vp = self._viewport.geometry()
        fm = QFontMetrics(self._font())
        w = int(max(self.px, fm.horizontalAdvance(self.text)) + 12)
        self.setGeometry(vp.left() + MARGIN, vp.bottom() - HEIGHT - MARGIN + 1, w, HEIGHT)

    @staticmethod
    def _font() -> QFont:
        f = QFont()
        f.setPointSize(8)
        return f

    def paintEvent(self, event):
        if not self.metres:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 170))
        p.drawRoundedRect(QRectF(self.rect()), 3, 3)
        ink = QColor(20, 20, 20)
        p.setFont(self._font())
        p.setPen(ink)
        p.drawText(QRectF(6, 2, self.width() - 6, 14), Qt.AlignmentFlag.AlignLeft, self.text)
        x0, x1, y = 6.0, 6.0 + self.px, HEIGHT - 8.0
        p.setPen(QPen(ink, 2))
        p.drawLine(QPointF(x0, y), QPointF(x1, y))
        p.setPen(QPen(ink, 1))
        p.drawLine(QPointF(x0, y - 5), QPointF(x0, y + 2))
        p.drawLine(QPointF(x1, y - 5), QPointF(x1, y + 2))
        p.end()
