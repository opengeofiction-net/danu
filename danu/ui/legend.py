"""The colour scale on the map: the legend, and the control for pinch - R11.

A bar down the right of the view shows the ramp as the surface is coloured
now: over the land's range, through the scaling in force, so a pinched ramp
reads as a band of colour between saturated ends, exactly as the map does.
Ticks name the ends and the pinch centre, on the map side of the bar.

It is the control too. Drag on it to set the pinch centre to the elevation
under the pointer, wheel over it to widen or narrow the window, right click -
or the key - to centre it on the active elevation. Any of those switches the
scaling to pinch; the panel's spin boxes follow, since the panel is the one
place a Style is made.

A widget over the map, and a child of the **view** rather than of its
viewport. It was painted into the view's foreground first, in viewport
coordinates, and tore across the map as the map was panned. A scroll blits
the pixels the viewport already has and repaints only what the move exposed,
which drags anything drawn in those coordinates along with it; giving up the
blit for the whole viewport would cure that and costs a repaint of 28 ms at
zoom 15 and 104 ms at zoom 11 on a three by three Gobras set, paid on every
step of a pan.

So the bar is a widget, and the parent matters: a child of the *viewport* is
moved by the scroll with everything else in it - QWidget::scroll takes a
widget's children along, measured at -33866, -30325 after one pan - while a
child of the *view*, raised over the viewport, neither moves with the scroll
nor is repainted by the scene, and the scene is not repainted for it.

None of the tearing reproduces under the offscreen platform, which does not
blit: a panned view and a clean repaint of it come out identical, before this
change and after. The choice rests on the measurements above rather than on a
test that can show the artefact.
"""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..core.ladder import format_ele
from ..surface import difference as surface_difference
from ..surface import shade
from . import scale
from .surface import RAMPS, SurfaceLayer, SurfacePanel

WIDTH = 22                 # the bar
GUTTER = 64                # room for the labels, on the map side of the bar
MARGIN = 2                 # from the viewport's right edge
WHEEL_FACTOR = 1.25        # a notch of the wheel: the window a quarter wider or narrower
MIN_WIDTH = 1.0
CAPTION = 14               # slope's caption under the bar: what its second scale is at
SPACING_TICKS = (2.0, 5.0, 10.0, 20.0, 30.0)     # degrees marked with contour spacing in slope (#207)


class Legend(QWidget):
    """Reads the layer and the panel; writes the panel."""

    pinched = Signal(float, float)        # centre, width - after any change from here
    changed = Signal()                    # the colours may be others now: the profile's fill (H3b)

    def __init__(self, view, layer: SurfaceLayer, panel: SurfacePanel, elevation=None):
        super().__init__(view)
        self.view, self.layer, self.panel, self.elevation = view, layer, panel, elevation
        self.land: tuple[float, float] | None = None        # what the bar spans
        self.setCursor(Qt.CursorShape.SizeVerCursor)
        # the viewport's resize, not the view's: the view is told first and
        # lays its viewport out afterwards, so a filter on the view reads the
        # size the viewport is about to stop having - measured, 398 while the
        # view was already 900 - and the scale was left marooned against an
        # edge the map no longer had. Held by name, because the filter must
        # not ask the view for anything: Qt resizes children as it takes a
        # window down, and by then the view's C++ object can be gone
        self._viewport = view.viewport()
        self._viewport.installEventFilter(self)
        self.panel.styleChanged.connect(self.refresh)
        if elevation is not None:
            # slope's second scale is at the ladder's step: its interval, which the
            # cursor's square sets - and, a ladder of bare values having none, the
            # gap from the active elevation, which moves as it does
            elevation.ladderChanged.connect(lambda _: self.update() if self.slope else None)
            elevation.changed.connect(lambda _: self.update() if self.slope else None)
        self.refresh()
        self.raise_()

    # ------------------------------------------------------------ layout
    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if obj is self._viewport and event.type() == QEvent.Type.Resize:   # identity, no C++ asked
            self.place()
        return False

    def place(self):
        """Over the viewport's right edge, centred."""
        vp = self._viewport.geometry()
        h = max(120, int(vp.height() * 0.55))
        w = WIDTH + GUTTER
        self.setGeometry(vp.right() - w - MARGIN + 1, vp.top() + (vp.height() - h) // 2, w, h)

    def bar_rect(self) -> QRect:
        """The coloured bar, in this widget's own coordinates - in slope,
        with room under it to say what its second scale is."""
        below = CAPTION + 8 if self.slope else 8
        return QRect(self.width() - WIDTH, 8, WIDTH, self.height() - 8 - below)

    def step(self) -> float | None:
        """The ladder's step at the active elevation: its interval, or the
        gap to the rung above - or below, at the top. None with no elevation
        to read, or a ladder of one rung."""
        if self.elevation is None:
            return None
        ladder, active = self.elevation.ladder, self.elevation.value
        if ladder.interval:
            return float(ladder.interval)
        up, down = ladder.above(active), ladder.below(active)
        step = up - active if up is not None else (active - down if down is not None else None)
        return step if step is not None and step > 0 else None

    def spacing_ticks(self, step: float | None = None) -> list[tuple[float, int, str]]:
        """Slope's second scale (#207): at some angles up the bar, how far
        apart contours at the ladder's step lie on ground that steep, as
        (degrees, y, '5° 114 m') - those with room between the ends' labels and
        each other. ``step`` the ladder's, if already read."""
        step = self.step() if step is None else step
        if not self.slope or step is None or step <= 0 or self.land is None:
            return []
        r = self.bar_rect()
        out, last = [], r.bottom() - 11          # clear of the 0° at the foot
        for deg in SPACING_TICKS:
            if deg >= self.land[1]:
                break
            y = self.y_for(deg)
            if last - y < 14 or y - r.top() < 16:     # crowding the last, or the top's label
                continue
            out.append((deg, y, f'{deg:g}° {scale.apart_m(step, deg):,.0f} m'))
            last = y
        return out

    # -------------------------------------------------------------- data
    @property
    def has_land(self) -> bool:
        return self.land is not None and self.layer.style.mode != 'hillshade'

    @property
    def slope(self) -> bool:
        return self.layer.style.mode == 'slope'

    @property
    def difference(self) -> bool:
        return self.layer.style.mode == 'difference'

    @property
    def fixed(self) -> bool:
        """A scale of its own, which no pinch moves: slope's degrees, or a
        difference's metres either side of nothing changed."""
        return self.slope or self.difference

    def refresh(self, *_):
        """What the bar spans: the land in the surface, else nothing to show."""
        shaded = self.layer.shaded
        style = self.layer.style
        if shaded is None:
            self.land = None
        elif style.mode == 'slope':
            self.land = (0.0, shade.SLOPE_MAX)                  # degrees, whatever the ground
        elif style.mode == 'difference':
            half = shaded.difference_span
            self.land = (-half, half) if shaded.difference is not None else None
        elif style.scaling.mode == 'view' and style.scaling.window is not None:
            self.land = style.scaling.range_for(shaded.dem)     # what is in view, as the map is coloured
        else:
            land = shaded.dem[shaded.dem > 0]
            self.land = (float(land.min()), float(land.max())) if land.size and land.max() > land.min() else None
        self.setToolTip(
            'slope in degrees; beside it, how far apart contours a step of the ladder apart lie on ground '
            'that steep' if self.slope else
            'the ramp as the surface shows it - drag to pinch about a height, '
            'wheel for the width, right click to pinch on the active elevation')
        self.place()
        self.setVisible(self.has_land)
        self.update()
        self.changed.emit()

    def colours(self, values) -> np.ndarray | None:
        """RGBA for elevations - or degrees, while slope is shown - as the
        bar and the map colour them; None in hillshade, which has no colours,
        and with no surface. The profile fills under its line with this."""
        if self.layer.shaded is None or self.layer.style.mode == 'hillshade':
            return None
        values = np.asarray(values, dtype=float)
        if self.slope:
            return shade.SLOPE_RAMP.rgba(values)
        if self.difference:
            half = self.layer.shaded.difference_span or surface_difference.SPAN_MIN_M
            return surface_difference.DIFF_RAMP.rescaled(-half, half).rgba(np.nan_to_num(values))
        style = self.layer.style
        return shade.ramp_rgba(RAMPS[style.ramp](), values, style.scaling, self.layer.shaded.dem)

    def value_at(self, y: int) -> float:
        """The elevation at a row of the bar - top is high."""
        lo, hi = self.land
        r = self.bar_rect()
        t = 1.0 - (y - r.top()) / max(1, r.height() - 1)
        return lo + max(0.0, min(1.0, t)) * (hi - lo)

    def y_for(self, value: float) -> int:
        lo, hi = self.land
        r = self.bar_rect()
        t = (value - lo) / (hi - lo) if hi > lo else 0.0
        return int(round(r.top() + (1.0 - max(0.0, min(1.0, t))) * (r.height() - 1)))

    # ---------------------------------------------------------- control
    def pinch(self, centre: float | None = None, width: float | None = None):
        """Set the pinch and switch the scaling to it, through the panel."""
        s = self.layer.style.scaling
        centre = s.centre if centre is None else centre
        width = max(MIN_WIDTH, s.width if width is None else width)
        p = self.panel
        p.centre.blockSignals(True); p.width.blockSignals(True)
        p.centre.setValue(centre); p.width.setValue(width)
        p.centre.blockSignals(False); p.width.blockSignals(False)
        if p.scaling.currentText() != 'pinch':
            p.scaling.setCurrentText('pinch')          # fires _changed
        else:
            p._changed()
        # what the panel holds, which is what the layer got - a spin box clamps
        self.pinched.emit(p.centre.value(), p.width.value())

    def pinch_on_active(self):
        if self.elevation is not None:
            self.pinch(centre=self.elevation.value)

    # -- the moves, in this widget's coordinates; the event handlers call them
    def press(self, pos: QPoint, button) -> bool:
        if not self.has_land or self.fixed:
            return False
        if button == Qt.MouseButton.RightButton:
            self.pinch_on_active()
        elif button == Qt.MouseButton.LeftButton:
            self.pinch(centre=round(self.value_at(pos.y()), 1))
        else:
            return False
        return True

    def move(self, pos: QPoint, buttons) -> bool:
        if not self.has_land or self.fixed or not (buttons & Qt.MouseButton.LeftButton):
            return False
        self.pinch(centre=round(self.value_at(pos.y()), 1))
        return True

    def wheel(self, delta: int) -> bool:
        if not self.has_land or self.fixed or not delta:
            return False
        w = self.layer.style.scaling.width
        self.pinch(width=round(w / WHEEL_FACTOR if delta > 0 else w * WHEEL_FACTOR, 1))
        return True

    def mousePressEvent(self, event):
        self.press(event.position().toPoint(), event.button())
        event.accept()

    def mouseMoveEvent(self, event):
        self.move(event.position().toPoint(), event.buttons())
        event.accept()

    def wheelEvent(self, event):
        d = event.angleDelta()
        self.wheel(d.y() or d.x())
        event.accept()

    # ------------------------------------------------------------ paint
    def paintEvent(self, event):
        if not self.has_land:
            return
        style = self.layer.style
        lo, hi = self.land
        r = self.bar_rect()
        # the bar: each row is one elevation, coloured as compose() colours a cell
        rgba = self.colours(np.linspace(hi, lo, r.height()))
        img = QImage(1, r.height(), QImage.Format.Format_RGBA8888)
        for i, c in enumerate(rgba):
            img.setPixelColor(0, i, QColor(int(c[0]), int(c[1]), int(c[2])))
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.drawImage(r, img)
        p.setPen(QPen(QColor(60, 60, 60), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(r.adjusted(0, 0, -1, -1))
        font = QFont(); font.setPointSize(8); p.setFont(font)
        labels = QRect(0, r.top(), r.left() - 5, r.height())         # left of the bar, right-aligned
        right = int(Qt.AlignmentFlag.AlignRight)
        # the ends to the metre, or a tenth where the span is under ten: the
        # land's own extremes read 1061.819 m and 0.012 m, which says nothing
        # a reader wants and crowds the bar
        nice = (lambda v: f'{v:.1f}') if hi - lo < 10 else (lambda v: f'{round(v):,}')
        if self.slope:
            top, low = f'{format_ele(hi)}°+', f'{format_ele(lo)}°'
        elif self.difference:
            top, low = f'+{nice(hi)} m', f'−{nice(-lo)} m'
        else:
            top, low = f'{nice(hi)} m', f'{nice(lo)} m'
        p.drawText(QRect(labels.left(), r.top() - 2, labels.width(), 14), right, top)
        p.drawText(QRect(labels.left(), r.bottom() - 11, labels.width(), 14), right, low)
        if self.slope:
            step = self.step()                   # once: the ticks and their caption at one step
            ticks = self.spacing_ticks(step)
            p.setPen(QPen(QColor(60, 60, 60), 1))
            for _deg, y, text in ticks:
                p.drawLine(r.left() - 4, y, r.left() - 1, y)
                p.drawText(QRect(labels.left(), y - 7, labels.width() - 4, 14), right, text)
            if ticks:
                small = QFont(); small.setPointSize(7); p.setFont(small)
                p.drawText(QRect(0, r.bottom() + 4, self.width(), CAPTION), int(Qt.AlignmentFlag.AlignRight),
                           f'apart at {format_ele(step)} m')
        if style.scaling.mode == 'pinch' and not self.fixed:
            s = style.scaling
            y0, y1 = self.y_for(s.centre + s.width / 2), self.y_for(s.centre - s.width / 2)
            yc = self.y_for(s.centre)
            red = QColor(200, 30, 30)
            p.setPen(QPen(red, 2))
            p.drawRect(QRect(r.left() - 2, y0 - 1, r.width() + 3, max(3, y1 - y0 + 2)))
            p.setBrush(red); p.setPen(Qt.PenStyle.NoPen)
            p.drawPolygon([QPoint(r.left() - 3, yc), QPoint(r.left() - 10, yc - 5), QPoint(r.left() - 10, yc + 5)])
            p.setPen(QPen(red, 1))
            p.drawText(QRect(labels.left(), yc - 7, labels.width() - 8, 14), right, f'{format_ele(s.centre)} ±{format_ele(s.width / 2)}')
        p.end()
