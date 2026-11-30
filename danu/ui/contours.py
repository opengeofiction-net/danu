"""Contours as vectors over the map - R12.

One QGraphicsItem for the whole working set. The ways are projected once, when
the set is given, into one QPainterPath per elevation, so painting is a few
dozen path strokes rather than thousands, and every way at 250 m is the one
colour it should be. Labels are placed once too: the midpoint of each way and
the bearing of the segment it falls on.

Level of detail by zoom, because a degree square at zoom 7 is 90 pixels wide
and a thousand contours in it are a smudge:

- below ZOOM_INDEX nothing is drawn; the squares' outlines (phase 1, D) say
  where the contours are
- from ZOOM_INDEX only the index contours: every fifth distinct level in the
  working set, until the ladder is inferred (phase 3) and "index" can mean
  every fifth rung of it. Not every 100 m: OGF ladders are odd - 101, 151,
  201 - and a square can have no round hundred in it at all
- from ZOOM_ALL every contour
- from ZOOM_LABELS labels too, on ways long enough on screen to carry one.
  Two zooms above ZOOM_ALL rather than one: the contours are what a mapper is
  reading at z12 and z13, and the labels were a third of what it cost to draw
  them

Colour is by elevation through a Ramp. The default is the spectral ramp over
the working set's own range, because the tiles' hypsometric ramp - available
as the other choice - makes a low square all one green. Alpha is ignored for
lines: the hypsometric ramp is transparent at sea level so the water shows
through a raster, and a contour at 0 m still wants drawing.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from itertools import chain, pairwise

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsItem

from ..core import geometry, profile
from ..core.rings import is_closed, relation_rings
from ..core.square import (
    Relation,
    Square,
    SquareName,
    Way,
    WorkingSet,
    flat_tags,
    is_coastline,
    parse_ele,
    water_tags,
)
from ..surface.ramp import Ramp, spectral
from . import labels as labels_style
from . import mercator as m
from .mapview import box as _bbox
from .mapview import device_scene_rect, update_around, visible_rect

ZOOM_INDEX = 8
ZOOM_ALL = 11
# a way bigger than the view by more than PART_VIEW each way is drawn as its
# parts of PART_N vertices in it, not whole: the rings round N20E066's 1991 m
# top are kilometres long and all of them are in a z19 view by their boxes -
# 145 ms of each repaint of a node dragged there, drawn whole. Parts next to
# each other are drawn as one line, and those PART_PAD_PX off the view are
# not drawn: drawn apart, two parts' ends darkened the vertex they share
PART_N = 256
PART_VIEW = 2.0
PART_PAD_PX = 8.0
# 14, not 12. Labels are the most expensive thing this layer draws for what
# they tell you, and they cost most where they say least: a contour carries one
# label however far in you are, so zooming out puts more of them on screen and
# makes each one smaller. Measured in one run, so the columns subtract:
#
#        labels from 12        labels from 14      saved
#   z12  33.6 ms, 86 labels    23.2 ms,  0        10.4 ms
#   z13  21.7 ms, 55 labels    14.6 ms,  0         7.2 ms
#   z14  13.2 ms, 11 labels    13.2 ms, 11             -
#
# About a third of a *repaint* at z12 and z13. Not a third of an edit: an edit
# is two repaints on top of a solve, so the 7.2 ms at z13 is about 14 of some
# 145, which is worth having and is not the same claim.
ZOOM_LABELS = 14
# spot heights appear here. Not at every zoom this layer draws at, which is
# what they did first: a working set holds as many of them as it holds
# hilltops, and at z8 to z11 they are a scatter of dots over index contours
# too coarse to place them against. The value beside one waits for
# ZOOM_LABELS either way
ZOOM_SPOTS = 12
# a graded river's levels: every one labelled from here; at ZOOM_LABELS up
# to it, only those with no label within WATER_LABEL_PX - a river graded at
# every vertex wrote its numbers over each other at z14 and z15 (G6d-3). The
# diamonds are all drawn at every zoom: where a level is matters as much as
# what it is
ZOOM_WATER_LABELS = 16

# what is drawn in pixels round a point or a line - a label, a spot height's
# value, a coastline's arrow, a pen's width - reaches this far from it: an
# edit's redraw is padded by it, and a paint culls by its rect padded by it,
# so a label just outside the part redrawn is drawn into it, not cut off
DRAWN_PAD_PX = 64.0
LINE_PAD_PX = 4.0                     # a line's own: half the widest pen, and some
WATER_LABEL_PX = 60.0
# how the lines meet the surface under them, which colours the ground by the
# same ramp they are drawn in - so a line in its own colour on ground of its
# own height was all but invisible. Compared on gobras over Normal, Multiply,
# Colour burn, Hard light, Difference and Divide, in the ramp's colours and a
# fixed dark and light, at z12, z14 and z16, two read: dark lines multiplied
# onto the ground, which read without burying it; and each level's colour
# colour-burned into it, darker and of its hue, so it still says its height by
# the legend. Which is the mapper's, from the surface panel
STYLES = ('dark', 'height')
DARK = QColor(32, 32, 32)
# and how heavy: thinner where they are dense, heavier where they are few.
# An index contour keeps its weight against the rest at every zoom
WIDTHS = ((12, 0.7), (15, 1.0), (99, 1.2))         # up to this zoom, an ordinary contour's px
INDEX_WEIGHT = 1.8
# the active level, over them all whatever the style
ACTIVE = QColor(0, 0, 0)
ACTIVE_WIDTH = 4.0
# A coastline's direction is data - land on the left, sea on the right - so
# it is shown: a chevron the way it runs and a tick on the sea side, every
# COAST_SPACING_PX along it whatever the zoom, so a coastline drawn backwards,
# which floods the land, is seen without clicking each way
COAST = QColor(0, 90, 200)
COAST_SEA = QColor(0, 160, 240)
COAST_HALO = QColor(255, 255, 255, 220)
COAST_SPACING_PX = 90.0
COAST_ARROW_PX = 9.0
COAST_WIDTH = 2.4


def line_width(zoom: float, index: bool) -> float:
    """A contour's width in screen pixels at a zoom."""
    w = next(px for upto, px in WIDTHS if zoom <= upto + 0.5)
    return round(w * (INDEX_WEIGHT if index else 1.0), 2)
INDEX_EVERY_N = 5
MIN_LABEL_PX = 80.0
FONT_PT = 9
# the spot height marker's radius, in pixels: a point on the ground, so it
# does not grow with the zoom
SPOT_PX = 3.5
# the one colour all water is drawn in. Not from the ramp: none of it has an
# elevation to take a colour from until G6, and a river is where the valley
# floor is rather than how high it is
# a blue the hypsometric ramp cannot make. Spectral runs from (43, 131, 186)
# at the bottom of the square up through teal into green, and the water was
# (70, 130, 190) - which puts a 40 m contour 18 units away in RGB and
# everything under 80 m within 33. On a coastal square almost every contour is
# under 80 m, so the whole sheet read as drainage; the mapper who reported it
# said "contours are getting drawn as water", which is exactly what it looked
# like. 80 units clear of the nearest ramp colour is what buys the difference,
# and it has to come out of the darkness rather than the hue, because the hue
# between blue and green is where the ramp spends its first two hundred metres.
# The test asks for 60 and this gives 80: the floor is what must hold if the
# ramp changes, and the margin above it is this colour's own
WATER = QColor(20, 70, 140, 200)
# the fill is far fainter than the edge it sits inside. Water is drawn in the
# contour layer, which is over the surface preview and over the tiles, so a
# body filled at the edge's own alpha would blank the hypsometric tint and
# whatever the backdrop shows - the ground the mapper is working against. The
# faint wash says "inside", the firm edge says "shore", and between them a
# lake stops reading as a very round contour
WATER_FILL = QColor(20, 70, 140, 58)
# the landforms (#191), styled after JOSM's standard map style: its shapes -
# a cliff's teeth hanging on its low side, a ridge and a valley a plain line -
# in its colours, darkened where JOSM draws on black and this on a light map.
# A floor - a valley, a gully, a gorge - dashed, as it runs as water does; a
# crest solid. Neither is the ramp's, so none is taken for a contour
CREST = QColor(0, 47, 0, 220)              # ridge, valley: JOSM's natural#002f00
ARETE = QColor(105, 105, 105, 230)         # JOSM's #e6e6e6, lost on white
CLIFF = QColor(95, 95, 95, 240)            # JOSM's #b2b2b2
BARE_SPOT = QColor(90, 90, 90)              # a peak, a saddle or a sinkhole with no ele, hollow
EARTH_BANK = QColor(156, 111, 50, 240)     # JOSM's, as it is
# the flat landforms, which JOSM does not style: a dry lake's pale clay and a
# plateau's brown, as water's wash and edge are
DRY_LAKE = QColor(170, 140, 80, 220)
PLATEAU = QColor(130, 100, 60, 220)
FILL_ALPHA = 50
LANDFORM_PENS = {
    'ridge': (CREST, Qt.PenStyle.SolidLine), 'arete': (ARETE, Qt.PenStyle.SolidLine),
    'valley': (CREST, Qt.PenStyle.DashLine), 'gully': (CREST, Qt.PenStyle.DotLine),
    'gorge': (CREST, Qt.PenStyle.DashLine),
    'cliff': (CLIFF, Qt.PenStyle.SolidLine), 'earth_bank': (EARTH_BANK, Qt.PenStyle.SolidLine),
    'dry_lake': (DRY_LAKE, Qt.PenStyle.DashLine), 'plateau': (PLATEAU, Qt.PenStyle.DashLine),
}
LANDFORM_KINDS = tuple(LANDFORM_PENS)
# a cliff's teeth, as JOSM's cliff_pattern.svg repeats them: a triangle every
# 9 px, 5 px along the line and 7 px down from it, on its right - the low side
TOOTH_SPACING_PX, TOOTH_BASE_PX, TOOTH_LENGTH_PX = 9.0, 5.0, 7.0
# and the marks on the other lines, JOSM's plain lines given the symbols of a
# topographic map: a ridge's and an arete's ticks either side, falling away
# from its crest - an arete's sharper and closer; a gorge's walls, teeth either
# side hanging in toward its floor. As (spacing, length, base) in pixels
MARKS = {'cliff': (TOOTH_SPACING_PX, TOOTH_LENGTH_PX, TOOTH_BASE_PX),
         'earth_bank': (TOOTH_SPACING_PX, TOOTH_LENGTH_PX, TOOTH_BASE_PX),
         'ridge': (10.0, 4.0, 0.0), 'arete': (6.0, 5.0, 0.0), 'gorge': (12.0, 7.0, 6.0)}
# what a spot height is said to be, drawn as JOSM draws its icon - a peak's
# triangle, a saddle's notch, a sinkhole's pit - in the elevation's colour
SPOT_KINDS = ('peak', 'volcano', 'saddle', 'sinkhole')


def landform_kind(tags: dict) -> str | None:
    """What a way or relation with these tags is drawn as, of
    LANDFORM_KINDS - a ``natural`` value - or None."""
    kind = tags.get('natural')
    return kind if kind in LANDFORM_PENS else None


def landform_pen(kind: str, width: float = 1.4) -> QPen:
    colour, style = LANDFORM_PENS.get(kind, (CREST, Qt.PenStyle.DashLine))
    pen = QPen(colour, width, style)
    pen.setCosmetic(True)
    return pen


def landform_fill(kind: str | None) -> QColor:
    """A body's wash: water's, or a flat landform's."""
    if kind is None:
        return WATER_FILL
    c = QColor(LANDFORM_PENS.get(kind, (DRY_LAKE, None))[0])
    c.setAlpha(FILL_ALPHA)
    return c


@dataclass
class _Piece:
    """One way's contour, and the rectangle it occupies.

    One path per *way*, where this used to keep one per elevation. A level's
    path is every way at that elevation joined together, so on a working set
    it spans nearly the whole of it, and culling by its rectangle culls
    nothing: the gobras 3x3 redrew 341,694 points on every paint, which was
    150.8 ms of a 153 ms repaint - every pan, and every edit. Per way the
    rectangle is the way's own and the cull is worth doing.

    What it costs is a drawPath and a rectangle test per way rather than per
    level. The test is nothing; the call has some overhead, and at a zoom
    where everything is visible it is paid for no saving - which is why it is
    measured at both ends in tests/ui/test_contours.py rather than assumed.

    It carries its elevation and its label so that an edit can take one way
    out without looking at the others - see ``_drop_way``. The elevation is
    what makes that cheap, being the key into ``paths``. What makes identity
    *necessary* is that two ways drawing the same line hold equal paths, equal
    rectangles and equal labels, so equality cannot tell them apart; and what
    makes it *sufficient* is that ``_label`` builds a new object per call, so
    a piece and its label each belong to one way. A cached or shared ``Label``
    would break ``_drop_way``, not merely change what is drawn."""
    path: QPainterPath
    rect: QRectF
    ele: float | None     # None for water: it has no elevation until G6
    label: 'Label | None'  # and None for water: nothing labels it
    # a contour's points; its parts' rectangles, made the first time it is
    # drawn bigger than the view; and the lines last drawn of them, by which
    # parts - not compared: pieces go by identity
    pts: np.ndarray | None = field(default=None, compare=False, repr=False)
    parts: list | None = field(default=None, compare=False, repr=False)
    runs: tuple = field(default=((), []), compare=False, repr=False)
    # a water fill's rings, as arrays, for one too big to draw whole every
    # paint; and its path cut to the view last drawn, by that view
    rings: list | None = field(default=None, compare=False, repr=False)
    cut: tuple = field(default=(None, None), compare=False, repr=False)
    # the landform it is drawn as (#191), LANDFORM_KINDS - a line, or a flat
    # area's ring or fill - or None for water; last, as the fields before it
    # are given by position
    landform: str | None = field(default=None, compare=False)

    def fill(self, view: QRectF) -> QPainterPath:
        """What of a water fill to draw in ``view``: the whole path, or for
        one of more than BIG_FILL points, the path cut to the view. Roantra's
        sea, r470432, is 113,963 points and its rectangle every view's: drawn
        whole it was 6 ms of every paint, of the whole view or of a node's few
        pixels.

        Cut to half a view more than the view each way, and that kept while
        the view stays inside it at about its size: cut to the view alone, a
        pan cut it again at every step, which was 46 ms of each step on
        roantra at z14 - its sea and the lagoon beside it."""
        if self.rings is None:
            return self.path
        held = self.cut[0]
        if (held is None or not held.contains(view)
                or held.width() > CUT_KEPT * view.width() or held.height() > CUT_KEPT * view.height()):
            w, h = view.width() / 2, view.height() / 2
            held = view.adjusted(-w, -h, w, h)
            self.cut = (held, _cut_rings(self.rings, held.left(), held.top(), held.right(), held.bottom()))
        return self.cut[1]

    def drawn(self, rect: QRectF, scale: float) -> list:
        """What of it to draw in a view: the whole path, or, for a long way
        far bigger than the view, its parts in it - each run of them one line."""
        r = self.rect
        if (self.pts is None or len(self.pts) <= PART_N
                or (r.width() <= PART_VIEW * rect.width() and r.height() <= PART_VIEW * rect.height())):
            return [self.path]
        if self.parts is None:
            self.parts = []
            for j in range(0, len(self.pts) - 1, PART_N):
                (x0, y0), (x1, y1) = self.pts[j:j + PART_N + 1].min(0), self.pts[j:j + PART_N + 1].max(0)
                self.parts.append(QRectF(float(x0) - 1, float(y0) - 1, float(x1 - x0) + 2, float(y1 - y0) + 2))
        pad = PART_PAD_PX / scale
        view = rect.adjusted(-pad, -pad, pad, pad)
        on = [k for k, pr in enumerate(self.parts) if pr.intersects(view)]
        runs = []
        for k in on:
            if runs and runs[-1][1] == k:
                runs[-1][1] = k + 1
            else:
                runs.append([k, k + 1])
        key = tuple(map(tuple, runs))
        if key != self.runs[0]:
            paths = []
            for a, b in key:
                pts = self.pts[a * PART_N:b * PART_N + 1].tolist()
                path = QPainterPath()
                path.moveTo(pts[0][0], pts[0][1])
                for x, y in pts[1:]:
                    path.lineTo(x, y)
                paths.append(path)
            self.runs = (key, paths)
        return self.runs[1]


class _Counted(dict):
    """A dict that counts its changes, so what is worked out from it - the
    rectangles a paint culls by - is worked out again only when it changed.
    Every way a dict is changed in place is counted here, ``|=`` among them:
    one missed would leave a paint culling by rectangles gone stale."""
    gen = 0

    def __setitem__(self, k, v):
        self.gen += 1
        super().__setitem__(k, v)

    def __delitem__(self, k):
        self.gen += 1
        super().__delitem__(k)

    def pop(self, *a):
        self.gen += 1
        return super().pop(*a)

    def popitem(self):
        self.gen += 1
        return super().popitem()

    def clear(self):
        self.gen += 1
        super().clear()

    def setdefault(self, k, v=None):
        if k not in self:
            self.gen += 1
        return super().setdefault(k, v)

    def update(self, *a, **k):
        self.gen += 1
        super().update(*a, **k)

    def __ior__(self, other):
        self.update(other)
        return self


BIG_FILL = 4000
CUT_KEPT = 4.5      # a cut, twice its view across, is kept a zoom step in and not two


def _cut_ring(pts: np.ndarray, x0: float, y0: float, x1: float, y1: float) -> np.ndarray:
    """A ring cut to a rectangle, side by side (Sutherland-Hodgman), in
    numpy. Inside the rectangle it is the ring exactly; what it adds runs
    along the rectangle's sides, which ``_Piece.fill`` keeps outside the
    view. ``pts`` is the ring without its closing point."""
    for axis, bound, above in ((0, x0, True), (0, x1, False), (1, y0, True), (1, y1, False)):
        if len(pts) == 0:
            break
        q = np.roll(pts, -1, axis=0)                       # each edge, p to q
        a = pts[:, axis] >= bound if above else pts[:, axis] <= bound
        b = q[:, axis] >= bound if above else q[:, axis] <= bound
        cross = a != b
        with np.errstate(divide='ignore', invalid='ignore'):
            t = np.where(cross, (bound - pts[:, axis]) / (q[:, axis] - pts[:, axis]), 0.0)
        x = pts + t[:, None] * (q - pts)
        x[:, axis] = np.where(cross, bound, x[:, axis])
        # in to in: q; in to out: where it leaves; out to in: where it comes
        # in, then q; out to out: nothing
        first = np.where((a & b)[:, None], q, x)
        out = np.stack([first, q], axis=1)
        keep = np.stack([a | b, ~a & b], axis=1)
        pts = out[keep]
    return pts


def _cut_rings(rings: list, x0: float, y0: float, x1: float, y1: float) -> QPainterPath:
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.OddEvenFill)
    for ring in rings:
        cut = _cut_ring(ring, x0, y0, x1, y1)
        if len(cut) < 3:
            continue
        pts = cut.tolist()
        path.moveTo(pts[0][0], pts[0][1])
        for x, y in pts[1:]:
            path.lineTo(x, y)
        path.closeSubpath()
    return path


def _member_ways(rel) -> tuple:
    """The way ids a relation names, in order - what a fill was built from."""
    return tuple(mem.ref for mem in rel.members if mem.type == 'way')


def _water_members(square: Square) -> frozenset:
    """The ways a square's water relations are made of. A multipolygon's rings
    carry no tagging of their own, so this is what says they are water.

    The same test as ``_is_water``, deliberately: the import only asks
    Overpass for ``relation["natural"="water"]``, so a ``type=waterway``
    relation does not arrive from there - but one can be drawn, or already be
    in a square, and its member ways carry no tagging of their own either. A
    relation the predicates disagreed about would draw its rings on one path
    and not the other.
    """
    ids, kinds = set(), {}
    for rel in square.relations.values():
        water, flat = water_tags(rel.tags), flat_tags(rel.tags)
        if not (water or flat):
            continue
        # and a dry lake's or a plateau's (#191), held flat as a lake is
        kind = None if water else landform_kind(rel.tags)
        for mem in rel.members:
            if mem.type == 'way':
                ids.add(mem.ref)
                if kind is not None:
                    kinds[mem.ref] = kind
    out = _Members(ids)
    out.kinds = kinds
    return out


class _Members(frozenset):
    """The ways a square's water and flat relations are made of, and which
    landform each ring of a flat relation is - its relation's."""
    kinds: dict = {}


def water_feature(square: Square, way: Way):
    """What a click on a water way means - G6a. The lake it is a ring of,
    when exactly one water relation names it; otherwise the way itself.

    A lake is the relation and not its ring: its level is the relation's, and
    a ring is untagged. Two water relations naming one ring - a lake sharing
    a shore with a river area - leave the click without an answer, and the
    way is what it gets; G5c's dock selects either relation by name.
    """
    naming = [r for r in square.relations.values() if (water_tags(r.tags) or flat_tags(r.tags))
              and any(mem.type == 'way' and mem.ref == way.id for mem in r.members)]
    return naming[0] if len(naming) == 1 else way


def is_outline(way: Way) -> bool:
    """A water way that bounds an area - a lake's ring, a river area, a ring
    a relation names - rather than a line the water runs along: anything but
    an open waterway. A ring a relation names may be open, split among
    several ways, and carries no tags of its own - the relation has them - so
    untagged is an outline. A click near both means the line (the review of
    H6)."""
    return way.closed or 'waterway' not in way.tags or way.tags.get('waterway') == 'riverbank'


def _marks(pts, along, step: float, rect: QRectF | None = None) -> list:
    """Marks every ``step`` along a line from half that in, as (x, y, dx,
    dy), the unit vector the way it runs - those within ``rect``, if one
    is given. A coastline's and a cliff's."""
    if along[-1] <= 0:
        return []
    at = np.arange(step / 2, along[-1], step)
    i = np.clip(np.searchsorted(along, at, side='right') - 1, 0, len(pts) - 2)
    seg = pts[i + 1] - pts[i]
    length = np.hypot(seg[:, 0], seg[:, 1])
    ok = length > 0
    f = np.where(ok, (at - along[i]) / np.where(ok, length, 1), 0)
    xy = pts[i] + seg * f[:, None]
    d = seg / np.where(ok, length, 1)[:, None]
    if rect is not None:
        ok &= ((xy[:, 0] >= rect.left()) & (xy[:, 0] <= rect.right())
               & (xy[:, 1] >= rect.top()) & (xy[:, 1] <= rect.bottom()))
    return [(float(x), float(y), float(dx), float(dy)) for (x, y), (dx, dy) in zip(xy[ok], d[ok], strict=True)]


def _spot_mark(kind: str | None) -> QPainterPath:
    """A spot height's marker in pixels about its point: a ring, or the shape
    of JOSM's icon for what it is said to be - a peak's or a volcano's
    triangle, a saddle's notched block, a sinkhole's triangle pointing down
    into its pit. Cached: there are five."""
    got = _SPOT_MARKS.get(kind)
    if got is not None:
        return got
    r = SPOT_PX
    path = QPainterPath()
    if kind in ('peak', 'volcano'):
        h = r * 1.8
        path.moveTo(0, -h)
        path.lineTo(h, h * 0.75)
        path.lineTo(-h, h * 0.75)
        path.closeSubpath()
    elif kind == 'sinkhole':
        h = r * 1.8
        path.moveTo(0, h)
        path.lineTo(h, -h * 0.75)
        path.lineTo(-h, -h * 0.75)
        path.closeSubpath()
    elif kind == 'saddle':
        # JOSM's saddle.svg: a block with a V cut into its top
        w = r * 1.6
        path.moveTo(-w, -w)
        path.lineTo(0, -w * 0.15)
        path.lineTo(w, -w)
        path.lineTo(w, w * 0.8)
        path.lineTo(-w, w * 0.8)
        path.closeSubpath()
    else:
        path.addEllipse(QPointF(0, 0), r, r)
    _SPOT_MARKS[kind] = path
    return path


_SPOT_MARKS: dict = {}


def _kind(way: Way, members) -> str | None:
    """The landform a way is drawn as: its own, or its flat relation's."""
    return landform_kind(way.tags) or getattr(members, 'kinds', {}).get(way.id)


def _is_water(way: Way) -> bool:
    """A way an import brought, or a mapper drew, as water - or a landform
    (#191). A ridge or a valley drawn as a line is drawn, picked, levelled at
    points and graded as a river is; a cliff and a flat area are drawn and
    picked as water is, with or without a height, each in its own style.

    ``natural=water`` or any ``waterway``. A multipolygon's member rings carry
    neither - the relation holds the tagging - so ``set_working_set`` marks
    them from the relation; this answers for the way alone."""
    return water_tags(way.tags) or landform_kind(way.tags) is not None


@dataclass(frozen=True)       # replaced, never changed: a paint culls them by arrays of where they were
class Spot:
    """A node carrying an elevation, projected - R36's spot height.

    It is not a `WayGeom` of one point. A way is a line and everything about
    drawing, picking and culling one is about the line; a spot height is a
    place and a number, and the only thing it shares with a contour is the
    colour its elevation gives it."""
    square: Square
    node_id: int
    ele: float
    x: float          # scene
    y: float
    # a vertex of water carrying a level - G6a, decision 1: a waterway's level
    # is `ele` on its vertices, since a river descends and one number on the
    # way cannot say so. Drawn apart from a spot height a mapper placed, so a
    # graded river of three hundred vertices does not bury them; and never
    # picked as one, because a spot height selected is a node Delete removes
    on_water: bool = False
    # what it is said to be (#191), of SPOT_KINDS, drawn as JOSM draws it
    kind: str | None = None


@dataclass
class Label:
    ele: float
    x: float          # scene
    y: float
    angle: float      # degrees, upright
    length: float     # of the way, scene units


@dataclass
class WayGeom:
    """One way projected: the square it is in, the way, its elevation (None
    for a coastline drawn with none, whose line ``coasts`` draws) and its points
    in scene units. The layer keeps one per way so an edit re-projects the
    ways it touched and nothing else.

    ``refs`` are the node ids those points belong to, in the same order and the
    same number: a way can name a node the square does not have - JOSM will
    save a way whose node was deleted under it - and that ref has no point.
    Kept together because the alternative, pairing ``way.refs`` with ``pts``
    afterwards, silently pairs every ref after a gap with the next node's
    position, so a click snapped to one node and dragged another."""
    square: Square
    way: Way
    ele: float | None
    pts: np.ndarray
    refs: list[int] = field(default_factory=list)
    # the landform it is drawn as (#191), a ring of a flat relation the
    # relation's: LANDFORM_KINDS, or None
    kind: str | None = None

    def __post_init__(self):
        # _rebuild_arrays builds the node index by putting refs against points
        # one for one, so a WayGeom whose two disagreed would file a node at
        # another node's position - which is the bug this pairing replaced.
        # Whether each ref is one the square has is _project's business; that
        # they line up is every caller's, so it is checked here
        if self.refs and len(self.refs) != len(self.pts):
            raise ValueError(f'{len(self.refs)} refs against {len(self.pts)} points')

    # A cache, not a field: annotated with a default inside a dataclass body it
    # became a constructor parameter and part of __repr__ and __eq__, which is
    # not what a lazily built index of the object's own data should be.
    _node_ref: list[tuple[Square, int]] | None = field(
        init=False, repr=False, compare=False, default=None)

    @property
    def node_ref(self) -> list[tuple[Square, int]]:
        """(square, ref) per point, which is what the layer's node index is
        made of. Built once here rather than per rebuild.

        It caches ``refs`` and ``square``, which a WayGeom does not change
        after ``_project`` builds it - an edited way is re-projected into a new
        one rather than mutated. That invariant is what makes the cache safe.
        """
        if self._node_ref is None:
            self._node_ref = [(self.square, r) for r in self.refs]
        return self._node_ref


def _room(taken: dict, px: float, py: float) -> bool:
    """Whether a label at (px, py), in pixels, is clear of every label placed
    so far by WATER_LABEL_PX - and if it is, take the place. Pixels at the
    zoom painted, counted from the scene's origin and not the window's, so
    the cells - and the labels kept - do not change as the map pans."""
    cx, cy = math.floor(px / WATER_LABEL_PX), math.floor(py / WATER_LABEL_PX)
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for qx, qy in taken.get((cx + dx, cy + dy), ()):
                if (qx - px) ** 2 + (qy - py) ** 2 < WATER_LABEL_PX ** 2:
                    return False
    taken.setdefault((cx, cy), []).append((px, py))
    return True


class ContourLayer(QGraphicsItem):
    def __init__(self):
        super().__init__()
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemUsesExtendedStyleOption)
        self.setZValue(100)
        self.working_set: WorkingSet | None = None
        # per way, not per level: see _Piece and paint()
        self.paths: dict[float, list[_Piece]] = {}
        self.labels: list[Label] = []
        self.ramp: Ramp = spectral()
        self.index_levels: set[float] = set()
        self.active: float | None = None          # the active elevation, drawn heavier
        self.style = 'dark'                       # how the lines meet the ground: STYLES
        # the surface's layer, which the window sets: what 'height' burns its
        # colours into, where there is one drawn
        self.ground = None
        self._geoms: dict[tuple[SquareName, int], WayGeom] = {}
        # the piece each way contributes, so an edit can replace one of them
        self._pieces: dict[tuple[SquareName, int], _Piece] = _Counted()
        # the rectangles a paint culls by, as arrays, by what they are of:
        # (what they were worked out from and its count, the pieces, the array)
        self._boxes: dict = {}
        # and the spot heights, by square and node. Drawn over the contours and
        # picked before them: a spot height is a few pixels across and sits on
        # ground a contour runs through, so a click that could mean either
        # means the small thing
        self.spots: dict[tuple[SquareName, int], Spot] = _Counted()
        # how the contours' elevations are written: Preferences › Labels
        self.label_style = labels_style.default('contours')
        # a peak, a saddle or a sinkhole with no ``ele`` (#191): the main map
        # has them by the thousand. Drawn hollow and picked, to be given one;
        # kept apart, so nothing that reads a spot height's level meets one
        self.bare_spots: dict[tuple[SquareName, int], Spot] = _Counted()
        # each one's place as arrays, by which a paint culls them: walking
        # roantra's 40,000 spot heights in Python was 20 ms of every paint
        self._spot_xy: dict[str, tuple] = {}
        # the water, drawn under everything. Here and not only in
        # set_working_set because _paint_water reads it, and a layer can be
        # painted before it is given a set
        self.water: dict[tuple[SquareName, int], _Piece] = _Counted()
        self.fills: dict[tuple[SquareName, int], _Piece] = _Counted()    # lakes' fill lines, G7a
        # the coastlines, whose direction is drawn over everything: their
        # points, the length along them to each, and their rectangle
        self.coasts: dict[tuple[SquareName, int], tuple] = {}
        self.drawn_coast_marks = 0
        # the cliffs and earth banks (#191), whose teeth are drawn over the
        # lines, with or without a height: as a coastline's, and their kind
        self.marked: dict[tuple[SquareName, int], tuple] = {}
        self.drawn_teeth = 0
        # how many water ways name each vertex, so a node carrying `ele` can
        # be told apart as a level on a river rather than a spot height. Here
        # and not only in set_working_set, for the reason `water` is
        self._water_refs: dict[tuple[SquareName, int], int] = {}
        # and the bodies among it, as filled shapes: by relation where one
        # holds the rings, by way where a way is its own ring
        self.water_fills: dict[tuple, _Piece] = _Counted()
        # the member ways each relation fill was built from, so an edit that
        # rewrote a member list is noticed - the changed way ids alone cannot
        # say that a relation stopped naming one
        self._rel_members: dict[tuple, tuple] = {}
        # whether a level has appeared or emptied since index_levels was last
        # worked out, which is the only thing that can move an index contour
        self._levels_moved = False
        # every segment of every contour, and every node of every contour and
        # coastline, as parallel arrays: the nearest of a hundred thousand,
        # or the crossings of a new segment with all of them, is one
        # vectorised operation, not a walk
        self._ways: list[WayGeom] = []
        self._way_at: dict = {}                # (square name, way id) -> its index in _ways
        self._seg_start: list[int] = []        # each of _ways' first segment
        self._node_at: dict = {}               # (square name, way id) -> its first point in _node_xy
        self._seg_a = np.zeros((0, 2)); self._seg_b = np.zeros((0, 2))
        self._seg_lo = np.zeros((0, 2)); self._seg_hi = np.zeros((0, 2))     # each segment's rectangle
        self._seg_ele = np.zeros(0); self._seg_way = np.zeros(0, dtype=np.int64); self._seg_i = np.zeros(0, dtype=np.int64)
        self._node_xy = np.zeros((0, 2)); self._node_ref: list[tuple[Square, int]] = []
        self._arrays_stale = False
        self._geoms_at_build: dict = {}        # (square name, way id) -> the geometry its points in _node_xy are
        self._dead_segs = self._dead_nodes = 0  # emptied by _patch_arrays, until the next build
        self._grade_index = None             # see _graded_index
        self._seg_grid = None                # see _segment_grid
        self._text: dict[tuple[str, str], QPainterPath] = {}
        self._bounds = QRectF()
        # what the last paint did, for tests and for a status line
        self.drawn_levels = 0
        # how many ways the cull let through, for tests. The level pass only:
        # the active level is drawn again over the top and counting that would
        # count the same ways twice
        self.drawn_ways = 0
        self.drawn_labels = 0
        self.drawn_spots = 0
        self.drawn_water_levels = 0
        self.labelled_water_levels = 0
        self.drawn_lake_levels = 0
        self.drawn_water = 0
        self.drawn_water_fills = 0

    # ------------------------------------------------------------ data
    def set_working_set(self, ws: WorkingSet | None, ramp: Ramp | None = None):
        self.prepareGeometryChange()
        self.working_set = ws
        # _text is not cleared with them: it is keyed on the label's string and
        # the font, and the strings are elevations, which are the same from one
        # working set to the next. It grows with the distinct pairs ever shown,
        # which is bounded and small - and the font being in the key is what
        # makes not clearing safe, since there is otherwise no eviction.
        self.paths, self.labels, self.index_levels = {}, [], set()
        self._geoms, self._pieces, self.spots, self.water = {}, _Counted(), _Counted(), _Counted()
        self.bare_spots = _Counted()
        self.fills, self.coasts, self.marked = _Counted(), {}, {}
        self.water_fills, self._rel_members = _Counted(), {}
        self._water_refs: dict[tuple[SquareName, int], int] = {}
        if ws is None:
            self._bounds = QRectF()
            self._arrays_stale = True
            self.update()
            return
        w, s, e, n = ws.bounds
        x0, y0 = m.lonlat_to_scene(w, n)
        x1, y1 = m.lonlat_to_scene(e, s)
        self._bounds = QRectF(x0, y0, x1 - x0, y1 - y0)
        rng = ws.elevation_range()
        self.ramp = ramp if ramp is not None else spectral(*rng) if rng else spectral()
        # every square, not ws.present(): present means *has a file*, and an
        # import can fill a square that has none (#87). Drawn from present()
        # alone, water imported there vanished from the canvas on any rebuild
        # while the square still held it. Nothing in the app rebuilds before
        # such a square is saved today - a test that did is what found it - and
        # an absent square with nothing in it costs nothing to walk
        for square in ws.squares.values():
            # a multipolygon's rings carry no tagging of their own - the
            # relation holds it - so a layer that asked the way alone would
            # draw a lake as nothing. Gathered once per square rather than
            # asked per way, which on 112 relations and four thousand ways is
            # the difference between a lookup and a search
            members = _water_members(square)
            for geom in self._project_all(square, square.ways.values(), members):
                self._geoms[(square.name, geom.way.id)] = geom
            self._add_water_fills(square, members)
        for key, geom in self._geoms.items():
            self._add_geom(key, geom)
        for square in getattr(ws, 'extra', {}).values():
            self._alongside(square)
        # the spots after the water, not with the ways: whether a node is a
        # spot height or a level on a river depends on the water's vertices
        # having been counted, and they are counted as the water is added
        for square in ws.squares.values():
            for nid, node in square.nodes.items():
                if 'ele' in node.tags or node.tags.get('natural') in SPOT_KINDS:   # the spots start empty
                    self._project_spot(square, nid)
        self._reindex()
        self._levels_moved = False
        self._arrays_stale = True
        self.update()

    def _add_geom(self, key, geom) -> None:
        self._add_coast(key, geom)
        self._add_marked(key, geom)
        if geom.ele is not None:
            self._add_way(key, geom)
        elif 'danu:fill' in geom.way.tags:
            self._add_fill(key, geom)
        else:
            # whatever is not a contour and was kept is water or a
            # coastline; a coastline's line and direction are _add_coast's,
            # and `_project` is what decided either of them was worth
            # keeping at all
            if geom.way.tags.get('natural') != 'coastline':
                self._add_water(key, geom)

    def _alongside(self, square: Square) -> None:
        """A square of the zone read alongside the set: its water and no
        more - all of that square's water, projected whole, and painted where
        it falls within the set, as everything here is; the sea, held two
        squares away, so shows where it reaches in. That square's contours
        are not the set's."""
        members = _water_members(square)
        water = [way for way in square.ways.values()
                 if way.id in members or way.tags.get('natural') in ('water', 'coastline')
                 or 'waterway' in way.tags or 'danu:fill' in way.tags]
        for geom in self._project_all(square, water, members):
            key = (square.name, geom.way.id)
            self._geoms[key] = geom
            self._add_geom(key, geom)
        self._add_water_fills(square, members)

    def add_alongside(self, squares) -> None:
        """Squares read alongside the set since it was drawn."""
        for square in squares:
            self._alongside(square)
        self._reindex()
        self._arrays_stale = True
        self.update()

    @staticmethod
    def _project(square: Square, way: Way, water_members=frozenset()) -> WayGeom | None:
        """A contour, a coastline or water, with at least two placed nodes;
        anything else is not a line and is not kept.

        Water joined when an import could put it in a square - G4c. It is kept
        for the same reason a coastline is, which is that a mapper drawing
        contours along a valley needs to see where the river is, and it is
        drawn in a colour of its own because it has no elevation to take one
        from.

        The refs are carried alongside the points, so both drop a node the
        square does not have and the two stay aligned."""
        got = ContourLayer._placed(square, way, water_members)
        if got is None:
            return None
        ele, refs = got
        nodes = square.nodes
        pts = m.lonlat_to_scene_array([nodes[r].lon for r in refs], [nodes[r].lat for r in refs])
        return WayGeom(square, way, ele, pts, refs, _kind(way, water_members))

    @staticmethod
    def _project_all(square: Square, ways, water_members=frozenset()) -> list[WayGeom]:
        """``_project`` of many ways, their points projected in one call.

        A call a way was 19,488 small numpy calls on roantra's N45E027 set:
        1.2 s on the UI thread alone, and 10 s beside the checks scan on its
        worker, each call a chance for the worker to take the GIL - which,
        at startup, put "not responding" over the window."""
        nodes = square.nodes
        kept = [(way, *got) for way in ways if (got := ContourLayer._placed(square, way, water_members)) is not None]
        if not kept:
            return []
        refs = [r for _, _, rs in kept for r in rs]
        pts = m.lonlat_to_scene_array([nodes[r].lon for r in refs], [nodes[r].lat for r in refs])
        ends = np.cumsum([len(rs) for _, _, rs in kept])[:-1]
        return [WayGeom(square, way, ele, p, rs, _kind(way, water_members))
                for (way, ele, rs), p in zip(kept, np.split(pts, ends), strict=True)]

    @staticmethod
    def _placed(square: Square, way: Way, water_members=frozenset()) -> tuple[float | None, list[int]] | None:
        """What ``_project`` keeps of a way before it is projected: its level
        and its placed nodes' ids, or None for a way not drawn."""
        water = _is_water(way) or way.id in water_members
        # a lake's outline with a level - flattened at it (G7a) - is still
        # water here: drawn, filled and picked as the lake, its level the
        # lake's. The build reads it as a contour, which is what makes the lake
        # flat. A waterway *line* with an ele is a contour as it always was -
        # see Square.contours
        # and a dry lake's or a plateau's (#191), held flat as a lake is
        body = way.id in water_members or (flat_tags(way.tags) and way.closed)
        fill = 'danu:fill' in way.tags
        ele = None if body or fill else way.ele
        if ele is None and not water and not fill and way.tags.get('natural') != 'coastline':
            return None
        nodes = square.nodes
        refs = [r for r in way.refs if r in nodes]
        return (ele, refs) if len(refs) >= 2 else None

    def _project_spot(self, square: Square, node_id: int) -> None:
        """Put a node in the spot dict if it carries a usable elevation, and
        take it out if it does not. Called for every node a command names, so
        it is also how one stops being a spot height."""
        key = (square.name, node_id)
        node = square.nodes.get(node_id)
        # the same rule a way's elevation is read by, and the same function:
        # ele=TBD on a lake outlet and ele=tbd on a peak are not elevations,
        # and neither is inf. A mapper should not see one of those drawn as
        # ground at 0 m, or at all
        ele = parse_ele(node.tags.get('ele')) if node is not None else None
        kind = node.tags.get('natural') if node is not None else None
        self.bare_spots.pop(key, None)
        if ele is None:
            self.spots.pop(key, None)
            if kind in SPOT_KINDS:
                x, y = m.lonlat_to_scene(node.lon, node.lat)
                self.bare_spots[key] = Spot(square, node_id, math.nan, x, y, kind=kind)
            return
        x, y = m.lonlat_to_scene(node.lon, node.lat)
        # a peak or a saddle on a ridge is drawn as one, not as a level on it
        self.spots[key] = Spot(square, node_id, ele, x, y,
                               on_water=self._water_refs.get(key, 0) > 0 and kind not in SPOT_KINDS,
                               kind=kind if kind in SPOT_KINDS else None)

    def refresh_spots(self, square: Square, node_ids) -> None:
        """Some nodes of a square changed - re-project the ones that are spot
        heights and drop the ones that are not.

        Only the ids given, where ``set_working_set`` walks every node. What
        makes that safe is ``Command.spots()``: a command names every node
        whose standing as a constraint it may change, and the only command
        that writes a node's tags - ``SetNodeTags`` - names its own. A command
        added later that mutates tags without declaring them would leave the
        canvas showing something the build does not, which is the divergence
        the whole arrangement exists to prevent.
        """
        if not node_ids:
            return
        dirty = []
        for nid in node_ids:
            key = (square.name, nid)
            was = self.spots.get(key) or self.bare_spots.get(key)
            self._project_spot(square, nid)
            now = self.spots.get(key) or self.bare_spots.get(key)
            if was is not now:
                dirty += [QRectF(s.x, s.y, 0, 0) for s in (was, now) if s is not None]
        update_around(self, dirty, DRAWN_PAD_PX)

    def refresh(self, square: Square, way_ids: set[int]):
        """Some ways of a square changed - an edit, or its undo. Re-project
        them, replace what they draw, and mark the arrays stale.

        Only those ways. This used to rebuild every way at the elevations they
        were and are at, because the pieces were reachable only through the
        level that held them: moving one node of a 175 m contour on the gobras
        3x3 re-projected 723 ways and 28,618 points, and cost 27 ms of a 50 ms
        budget on every edit at every zoom - the largest thing left on the UI
        thread once F5c had finished with the painting. A piece now knows its
        own level and label, so taking one out is a list removal by identity
        and putting one back is one path.
        """
        # once for the call, not once per way: the same reason set_working_set
        # gathers it once per square
        members = _water_members(square)
        changed = []                            # (key, geom as it was, geom as it is), None for none
        # what this changes on the map, to redraw that and nothing else: the
        # ways as they were and are, and the water fills rebuilt for them
        fills_before = {k: p for k, p in self.water_fills.items() if k[0] == square.name}
        labels = []                             # each way's label as it was and is: it moves with the line
        for wid in way_ids:
            key = (square.name, wid)
            labels.append(self._pieces.get(key))
            self._drop_way(key)
            self.fills.pop(key, None)
            self.coasts.pop(key, None)
            self.marked.pop(key, None)
            old = self._geoms.pop(key, None)
            if self.water.pop(key, None) is not None and old is not None:
                for r in old.refs:
                    k = (square.name, r)
                    if self._water_refs.get(k, 0) <= 1:
                        self._water_refs.pop(k, None)
                    else:
                        self._water_refs[k] -= 1
            way = square.ways.get(wid)
            geom = (self._project(square, way, members)
                    if way is not None else None)
            changed.append((key, old, geom))
            if geom is not None:
                self._geoms[key] = geom
                self._add_geom(key, geom)
        # unguarded, and the 0.25 ms it costs on the gobras square that holds
        # six thousand ways is worth it. The guard was "did one of these ways
        # have a fill or a line", which is false for an ordinary contour edit
        # - and the one thing in here that an ordinary edit can have broken is
        # a relation's member list, which names no changed way at all. The
        # check for it was unreachable on the only path where it is the only
        # thing that could fire
        self._refresh_water_fills(square, way_ids)
        whole = self._levels_moved                # which levels are index ones may have changed
        if self._levels_moved:
            self._reindex()
            self._levels_moved = False
        if not self._patch_arrays(changed):
            self._arrays_stale = True
        if whole:
            self.update()
            return
        dirty = [r for key, old, new in changed for r in self._changed_part(key, old, new)]
        for (key, _, _), was in zip(changed, labels, strict=True):
            now = self._pieces.get(key)
            dirty += [QRectF(p.label.x, p.label.y, 0, 0) for p in (was, now) if p is not None and p.label is not None]
        for k in set(fills_before) | {k for k in self.water_fills if k[0] == square.name}:
            was, now = fills_before.get(k), self.water_fills.get(k)
            if was is not now:
                dirty += [p.rect for p in (was, now) if p is not None]
        update_around(self, dirty, DRAWN_PAD_PX)

    def _in(self, name: str, source: dict, pieces, rect: QRectF) -> list:
        """Those of ``pieces()`` whose rectangle meets ``rect``, in their
        order - by one array test, not a QRectF.intersects each: that was
        33,000 calls a paint on roantra, 10 ms whatever part was redrawn.
        The array is built again when ``source``, a ``_Counted``, changed -
        known by its identity and its count: ``set_working_set`` makes new
        dicts, so a new id. A plain dict is built again every call."""
        key = (id(source), getattr(source, 'gen', None))
        hit = self._boxes.get(name)
        if hit is None or hit[0] != key or key[1] is None:
            items = list(pieces())
            arr = np.array([(p.rect.left(), p.rect.top(), p.rect.right(), p.rect.bottom()) for p in items],
                           dtype=float).reshape(-1, 4)
            hit = self._boxes[name] = (key, items, arr)
        _, items, arr = hit
        if not items:
            return []
        on = ((arr[:, 2] > rect.left()) & (arr[:, 0] < rect.right())
              & (arr[:, 3] > rect.top()) & (arr[:, 1] < rect.bottom()))
        return [items[i] for i in np.flatnonzero(on)]

    def _changed_part(self, key, old, new) -> list:
        """Where a way's drawing changed: only round the points that moved,
        and the segments either side of them, when it has the same nodes as
        before - a node dragged on a contour across the view redrew the view -
        or the whole of it as it was and is. A coastline is whole: its arrows
        are spaced from its start, and one node moved moves them all."""
        same = (old is not None and new is not None and key not in self.coasts and key not in self.marked
                and old.refs == new.refs and len(old.pts) == len(new.pts) and len(old.pts) > 0)
        if not same:
            return [b for g in (old, new) if g is not None for b in (_bbox(g.pts),) if b is not None]
        moved = np.flatnonzero(np.any(old.pts != new.pts, axis=1))
        if not len(moved):
            return []
        closed = len(old.refs) > 2 and old.refs[0] == old.refs[-1]
        n = len(old.pts)
        idx = np.concatenate([moved - 1, moved, moved + 1])
        idx = np.unique(idx % n if closed else idx[(idx >= 0) & (idx < n)])
        return [_bbox(old.pts[idx]), _bbox(new.pts[idx])]

    # a patch leaves the segments and points of what it replaced in the
    # arrays, emptied; past this share of them, the emptied counted in, the
    # arrays are built whole - so they hold at most a third more than is live
    DEAD_SHARE = 0.25

    def _patch_arrays(self, changed) -> bool:
        """The arrays brought up to date in place, for ``changed``: (key, the
        way's geometry as it was, as it is), None where there is none. A way
        whose points only moved - a node dragged, nodes picked and moved,
        turned or scaled - has its slice written again, and its segments that
        moved are taken out of the grid cells they left and put in the ones
        they reached. Any other - a node added or taken out, a merge, a way
        drawn or deleted - has its old segments and points emptied and taken
        out of the grid, and the new appended. False, and nothing touched,
        when the arrays are stale - built whole when next asked - or when
        what is emptied has grown past ``DEAD_SHARE`` of them.

        Building them again was most of a node move's time on roantra's
        N45E030 set: 64 ms for the arrays and 261 ms for the grid, over 1.2
        million segments, for the two segments either side of one node. And
        after any edit that changed a way's nodes - a merge, on N44E029 with
        its water, 1.26 million segments - the next release paid 0.3 to 0.8 s
        for the arrays and 0.7 s for the grid."""
        if self._arrays_stale:
            return False
        same, other = [], []
        for key, old, new in changed:
            if (old is not None and new is not None and old.ele == new.ele and old.refs == new.refs
                    and key in self._node_at and (new.ele is None or key in self._way_at)):
                same.append((key, new))
            elif old is not None or new is not None:
                other.append((key, old, new))
        dead_segs = self._dead_segs + sum(len(self._ways[self._way_at[k]].pts) - 1 for k, _, _ in other
                                          if k in self._way_at)
        dead_nodes = self._dead_nodes + sum(len(self._geoms_at_build[k].pts) for k, _, _ in other if k in self._node_at)
        if dead_segs > self.DEAD_SHARE * max(len(self._seg_a), 1) or \
                dead_nodes > self.DEAD_SHARE * max(len(self._node_xy), 1):
            return False
        grid = self._seg_grid
        for key, g in same:
            j = self._node_at[key]
            self._node_xy[j:j + len(g.pts)] = g.pts
            self._geoms_at_build[key] = g
            i = self._way_at.get(key)
            if i is None:
                continue                           # a coastline with no level: no segments
            s0, n = self._seg_start[i], len(g.pts) - 1
            old_a, old_b = self._seg_a[s0:s0 + n].copy(), self._seg_b[s0:s0 + n].copy()
            self._ways[i] = g
            self._seg_a[s0:s0 + n] = g.pts[:-1]
            self._seg_b[s0:s0 + n] = g.pts[1:]
            self._seg_lo[s0:s0 + n] = np.minimum(g.pts[:-1], g.pts[1:])
            self._seg_hi[s0:s0 + n] = np.maximum(g.pts[:-1], g.pts[1:])
            if grid is None:
                continue
            for k in np.flatnonzero((old_a != self._seg_a[s0:s0 + n]).any(axis=1)
                                    | (old_b != self._seg_b[s0:s0 + n]).any(axis=1)).tolist():
                seg = s0 + k
                before = self._cells(old_a[k], old_b[k])
                after = self._cells(self._seg_a[seg], self._seg_b[seg])
                for c in before - after:
                    left = grid[c][grid[c] != seg]
                    if len(left):
                        grid[c] = left
                    else:
                        del grid[c]
                for c in after - before:
                    grid[c] = np.append(grid[c], seg) if c in grid else np.array([seg], dtype=np.int64)
        if other:
            self._replace_ways(other)
        self._dead_segs, self._dead_nodes = dead_segs, dead_nodes
        self._grade_index = None                   # by node and cell; asked of rarely, built again then
        return True

    def _replace_ways(self, other) -> None:
        """``_patch_arrays``'s ways that are not the same ways moved: the old
        emptied - its points and segments NaN, which no box or distance test
        meets, and its segments out of the grid - and the new appended."""
        grid = self._seg_grid
        gone: dict = {}                            # grid cell -> segments to take out of it
        for key, _old, _new in other:
            j = self._node_at.pop(key, None)
            if j is not None:
                g = self._geoms_at_build.pop(key)
                self._node_xy[j:j + len(g.pts)] = np.nan
            i = self._way_at.pop(key, None)
            if i is None:
                continue
            s0, n = self._seg_start[i], len(self._ways[i].pts) - 1
            if grid is not None:
                for k in range(s0, s0 + n):
                    for c in self._cells(self._seg_a[k], self._seg_b[k]):
                        gone.setdefault(c, []).append(k)
            for arr in (self._seg_a, self._seg_b, self._seg_lo, self._seg_hi):
                arr[s0:s0 + n] = np.nan
            self._ways[i] = None
        for c, segs in gone.items():
            left = grid[c][~np.isin(grid[c], segs)]
            if len(left):
                grid[c] = left
            else:
                del grid[c]
        new = [(key, g) for key, _old, g in other if g is not None]
        pts = [g.pts for _, g in new if len(g.pts)]
        if pts:
            at = len(self._node_xy)
            for key, g in new:
                if len(g.pts):
                    self._node_at[key] = at
                    self._geoms_at_build[key] = g
                    at += len(g.pts)
            self._node_xy = np.concatenate([self._node_xy, *pts])
            self._node_ref += list(chain.from_iterable(g.node_ref for _, g in new if len(g.pts)))
        ways = [(key, g) for key, g in new if g.ele is not None]
        if not ways:
            return
        start = len(self._seg_a)
        counts = [len(g.pts) - 1 for _, g in ways]
        for (key, g), n in zip(ways, counts, strict=True):
            self._way_at[key] = len(self._ways)
            self._seg_start.append(start)
            self._ways.append(g)
            start += n
        a = np.concatenate([g.pts[:-1] for _, g in ways])
        b = np.concatenate([g.pts[1:] for _, g in ways])
        first = len(self._seg_a)
        self._seg_a = np.concatenate([self._seg_a, a])
        self._seg_b = np.concatenate([self._seg_b, b])
        self._seg_lo = np.concatenate([self._seg_lo, np.minimum(a, b)])
        self._seg_hi = np.concatenate([self._seg_hi, np.maximum(a, b)])
        self._seg_ele = np.concatenate([self._seg_ele, np.repeat([float(g.ele) for _, g in ways], counts)])
        self._seg_way = np.concatenate([self._seg_way, np.repeat(
            np.arange(len(self._ways) - len(ways), len(self._ways), dtype=np.int64), counts)])
        self._seg_i = np.concatenate([self._seg_i, np.concatenate([np.arange(n, dtype=np.int64) for n in counts])])
        if grid is not None:
            added: dict = {}
            for k in range(first, len(self._seg_a)):
                for c in self._cells(self._seg_a[k], self._seg_b[k]):
                    added.setdefault(c, []).append(k)
            for c, segs in added.items():
                more = np.array(segs, dtype=np.int64)
                grid[c] = np.concatenate([grid[c], more]) if c in grid else more

    def _cells(self, a, b) -> set:
        """The grid cells a segment's rectangle covers, as ``_segment_grid``
        puts it in them."""
        x0, y0 = np.floor(np.minimum(a, b) / self.GRID).astype(np.int64).tolist()
        x1, y1 = np.floor(np.maximum(a, b) / self.GRID).astype(np.int64).tolist()
        return {(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)}

    def _add_water_fills(self, square: Square, members) -> None:
        """Every water body of one square, as a filled shape - the open path.

        A relation first, as one path holding every ring it stitched, with an
        odd-even fill: an island in a lake is an inner ring, and filling each
        ring on its own would paint the island solid. Odd-even makes it a hole
        out of the geometry rather than out of a role we would have to trust.

        Then the closed ways that are water in their own right - a small lake
        drawn as one way, and `waterway=riverbank`, which is 115 ways and 114
        of them closed on the gobras box, river surface that would otherwise
        draw as an outline. A member of a water relation is skipped, because
        its ring is in the relation's path already.

        Open ways are not here at all. A river is a line and has no inside,
        and a ring the square edge cut is an open chain that `closed_rings`
        does not return - it keeps its outline and gets no fill, which is the
        honest answer when the rest of the lake is in a square nobody opened.
        """
        for rel in square.relations.values():
            self._relation_fill(square, rel)
        for way in square.ways.values():
            self._way_fill(square, way, members)

    def _relation_fill(self, square: Square, rel) -> None:
        key = (square.name, 'rel', rel.id)
        self.water_fills.pop(key, None)
        self._rel_members[key] = _member_ways(rel)
        if not (water_tags(rel.tags) or flat_tags(rel.tags)):
            return
        paths = [self._ring_path(square, r) for r in relation_rings(square, rel)]
        self._put_fill(key, [p for p in paths if p], parse_ele(rel.tags.get('ele')),
                       None if water_tags(rel.tags) else landform_kind(rel.tags))

    def _way_fill(self, square: Square, way: Way, members) -> None:
        """A closed water way's own fill, unless a water relation names it.

        The skip is safe even when the relation straddles the square edge and
        most of it cannot be stitched: a closed member *is* a ring, so
        `closed_rings` returns it whatever happens to the cut pieces around
        it, and the relation's path holds it. A review read the skip as
        dropping such a member's fill on the floor; the test that was written
        to show it instead showed the relation filled.

        ``members`` must be the union of what the square's water relations
        name *now*, and never the set of ways whose membership moved. The two
        look interchangeable because a way that joined a relation is in both.
        A way that *left* one is in the moved set and is not a member, and
        handed the moved set it would be skipped here and drawn by nobody -
        which is the fault this argument was widened to fix.
        """
        key = (square.name, 'way', way.id)
        self.water_fills.pop(key, None)
        if way.id in members or not (water_tags(way.tags) or flat_tags(way.tags)) or not is_closed(way):
            return
        ring = self._ring_path(square, way.refs)
        self._put_fill(key, [ring] if ring else [], parse_ele(way.tags.get('ele')),
                       None if water_tags(way.tags) else landform_kind(way.tags))

    @staticmethod
    def _ring_path(square: Square, refs) -> list:
        """A ring's nodes in scene units, or nothing at all.

        Every node, not merely enough of them. A way can be in a square whose
        nodes are not all in it - ``_project`` allows for exactly that, and
        draws the part it knows - but a line may stop short where a shape may
        not: joining the two sides of a missing node fills across a gap and
        draws a shore nobody mapped, which is the straddling case again by
        another road. A body we cannot draw truthfully keeps its outline and
        gets no fill.
        """
        nodes = square.nodes
        placed = [nodes[r] for r in refs if r in nodes]
        if len(placed) != len(refs) or len(placed) < 4:
            return []
        pts = m.lonlat_to_scene_array([n.lon for n in placed], [n.lat for n in placed])
        return pts.tolist()

    def _put_fill(self, key, rings: list, ele: float | None = None, kind: str | None = None) -> None:
        if not rings:
            return
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.OddEvenFill)
        for ring in rings:
            path.moveTo(ring[0][0], ring[0][1])
            for x, y in ring[1:]:
                path.lineTo(x, y)
            path.closeSubpath()
        piece = _Piece(path, path.boundingRect(), ele, None, landform=kind)
        if sum(len(r) for r in rings) > BIG_FILL:
            # without the closing point, as _cut_ring takes them: it closes
            # each ring itself, last point to first - _ring_path's rings close
            arrays = [np.asarray(r, dtype=float) for r in rings]
            piece.rings = [a[:-1] if len(a) > 1 and (a[0] == a[-1]).all() else a for a in arrays]
        self.water_fills[key] = piece

    def _refresh_water_fills(self, square: Square, way_ids) -> None:
        """The fills a set of changed ways can have altered, and no others.

        Redoing the square instead costs 50 ms on N20E086, which holds seventy
        per cent of the gobras box's water - a whole frame on the UI thread,
        on every edit near a river, which is the cost phase 4 was spent taking
        out of ``refresh``. A way can only change its own fill and the fills
        of the relations that name it, so those are what is rebuilt. Walking
        the square's 112 relations to find which name it is a scan of the
        relations and not of the four thousand ways.
        """
        changed = set(way_ids)
        moved = set()           # ways that joined or left a relation
        for rel in square.relations.values():
            key = (square.name, 'rel', rel.id)
            was, now = self._rel_members.get(key), _member_ways(rel)
            # a way it names changed, or the names themselves did. The second
            # half is what G5 needs: reconciliation replaces superseded
            # features, which rewrites member lists, and a relation that lost
            # its outer ring that way names no changed id at all
            if was != now or any(mem.type == 'way' and mem.ref in changed
                                 for mem in rel.members):
                moved |= set(was or ()) ^ set(now)
                self._relation_fill(square, rel)
        for key in [k for k in self._rel_members
                    if k[0] == square.name and k[2] not in square.relations]:
            moved |= set(self._rel_members[key])
            self.water_fills.pop(key, None)
            del self._rel_members[key]
        members = _water_members(square)
        # the ways, and with them the ways whose *membership* moved. A closed
        # lake that leaves a relation had its ring drawn by that relation's
        # path and has none of its own - skipped by _way_fill for being a
        # member - so without this it simply vanishes; one that joins a
        # relation keeps a standalone fill under the relation's and is drawn
        # twice. Neither way changed, so neither is in `changed`
        for wid in changed | moved:
            way = square.ways.get(wid)
            if way is None:
                self.water_fills.pop((square.name, 'way', wid), None)
            else:
                self._way_fill(square, way, members)

    def _add_water(self, key: tuple[SquareName, int], g: WayGeom) -> None:
        """A water way's path and rectangle, in the pass that draws under the
        contours."""
        pts = g.pts.tolist()
        path = QPainterPath()
        path.moveTo(pts[0][0], pts[0][1])
        for x, y in pts[1:]:
            path.lineTo(x, y)
        xs, ys = g.pts[:, 0], g.pts[:, 1]
        rect = QRectF(float(xs.min()) - 1, float(ys.min()) - 1,
                      float(xs.max() - xs.min()) + 2, float(ys.max() - ys.min()) + 2)
        self.water[key] = _Piece(path, rect, None, None, landform=g.kind)
        for r in g.refs:
            k = (key[0], r)
            self._water_refs[k] = self._water_refs.get(k, 0) + 1

    def _add_coast(self, key: tuple[SquareName, int], g: WayGeom) -> None:
        """A coastline's points and the length along it to each, for the
        marks that show its direction, and its path: drawn in the coast's own
        colour over whatever level it is the line of."""
        if not is_coastline(g.way):
            return
        pts = np.asarray(g.pts, dtype=float)
        along = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))])
        xs, ys = pts[:, 0], pts[:, 1]
        rect = QRectF(float(xs.min()) - 1, float(ys.min()) - 1,
                      float(xs.max() - xs.min()) + 2, float(ys.max() - ys.min()) + 2)
        path = QPainterPath()
        path.moveTo(*pts[0])
        for x, y in pts[1:].tolist():
            path.lineTo(x, y)
        self.coasts[key] = (pts, along, rect, path)

    def _add_marked(self, key: tuple[SquareName, int], g: WayGeom) -> None:
        """A cliff's or an earth bank's points and the length along them, for
        its teeth: as a coastline's, drawn whether it has its height or not."""
        kind = g.way.tags.get('natural')
        if kind not in MARKS:
            return
        pts = np.asarray(g.pts, dtype=float)
        along = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))])
        xs, ys = pts[:, 0], pts[:, 1]
        rect = QRectF(float(xs.min()) - 1, float(ys.min()) - 1,
                      float(xs.max() - xs.min()) + 2, float(ys.max() - ys.min()) + 2)
        self.marked[key] = (pts, along, rect, kind)

    def _add_fill(self, key: tuple[SquareName, int], g: WayGeom) -> None:
        """A lake's fill line (G7a): drawn faintly over its water, and in
        nothing a click or a grade reads - it is the lake's level, laid across
        it for the build, and not a line of its own."""
        path = QPainterPath()
        pts = g.pts.tolist()
        path.moveTo(*pts[0])
        for x, y in pts[1:]:
            path.lineTo(x, y)
        self.fills[key] = _Piece(path, path.boundingRect().adjusted(-1, -1, 1, 1), None, None)

    def _add_way(self, key: tuple[SquareName, int], g: WayGeom) -> None:
        """One way's path, rectangle and label, into the level it draws at."""
        # tolist() first: stepping a numpy (n, 2) array row by row in
        # Python builds an array scalar per coordinate, and there are
        # 342,000 of them in the gobras 3x3. The same path building over
        # plain floats is 66 ms against 400 ms, measured on that set
        pts = g.pts.tolist()
        path = QPainterPath()
        path.moveTo(pts[0][0], pts[0][1])
        for x, y in pts[1:]:
            path.lineTo(x, y)
        xs, ys = g.pts[:, 0], g.pts[:, 1]
        # grown by a unit, so a straight east-west contour - whose rect has
        # no height - still intersects anything
        rect = QRectF(float(xs.min()) - 1, float(ys.min()) - 1,
                      float(xs.max() - xs.min()) + 2, float(ys.max() - ys.min()) + 2)
        piece = _Piece(path, rect, g.ele, self._label(g.ele, pts), g.pts)
        self._pieces[key] = piece
        if g.ele not in self.paths:
            self._levels_moved = True
        self.paths.setdefault(g.ele, []).append(piece)
        self.labels.append(piece.label)

    def _drop_way(self, key: tuple[SquareName, int]) -> None:
        """Whatever that way was drawing, out - and nothing else.

        By identity rather than by equality: two ways at one elevation can
        hold equal paths, equal rectangles and equal labels, and a fixture
        where 39 of 94 contours are an exact copy of another is not
        hypothetical here. What makes identity enough for the label, which is
        not keyed on anything, is that ``_label`` builds a new one per call -
        so a ``Label`` belongs to exactly one piece and appears in ``labels``
        exactly once.
        """
        piece = self._pieces.pop(key, None)
        if piece is None:
            return
        # not pieces.remove(piece): list.remove takes the first element that
        # compares equal, and only checks identity per element on the way past
        # - so an earlier way drawing the same line would go instead of this
        # one, which is the whole hazard the loop below exists to avoid
        pieces = self.paths[piece.ele]
        for i, p in enumerate(pieces):
            if p is piece:
                del pieces[i]
                break
        else:
            # _add_way writes both and this pops _pieces first, so the two
            # cannot disagree - and if they ever do, the quiet failure is a
            # level that has emptied without _levels_moved being set, which
            # leaves every index contour from there up misnumbered and says
            # nothing. Loud instead
            raise AssertionError(f'{key} is in _pieces but not in paths[{piece.ele}]')
        if not pieces:
            del self.paths[piece.ele]
            self._levels_moved = True
        for i, lab in enumerate(self.labels):
            if lab is piece.label:
                del self.labels[i]
                break
        else:
            # the same disagreement as above and just as quiet: a label left
            # behind is drawn at a level with no piece under it
            raise AssertionError(f'{key} has a label that is not in labels')

    def _reindex(self) -> None:
        """Every fifth level is an index contour, counted over the levels that
        are drawn - so a level appearing or emptying moves the rest, and
        nothing else does. Called on an edit only when one of those happened:
        sorting every drawn level is small against re-projecting 723 ways, but
        it is still a cost that grows with the working set, which is the shape
        this whole change is for."""
        self.index_levels = set(sorted(self.paths)[::INDEX_EVERY_N])

    def _ensure_arrays(self):
        """The flat arrays, if an edit has been made since they were last
        built.

        Nothing in ``paint`` reads them - they are for picking a contour, a
        node, or the crossings a prospective segment would make - so building
        them when an edit arrives spends 14.5 ms of every edit on an answer
        that is usually asked for later, or never. Drawing a contour node by
        node paid it once per node and used it on none of them."""
        if self._arrays_stale:
            self._rebuild_arrays()
            self._arrays_stale = False
            self._grade_index = self._seg_grid = None

    def _rebuild_arrays(self):
        """The flat segment and node arrays, from the per-way geometry.

        Always replaced: a set with no contours after one with many must not
        leave the old segments behind for pick to find.

        Built with one vectorised operation per array rather than one small
        array per way. The per-way form cost 136 ms on the gobras 3x3 - paid on
        every edit, since an edit to one way rebuilds all of them - of which
        almost none was the concatenation: it was six thousand calls to
        ``np.full`` and ``np.arange``, and a Python loop over all 342,000 points
        to build the node index."""
        empty = np.zeros((0, 2))
        self._ways = [g for g in self._geoms.values() if g.ele is not None]
        self._way_at = {(g.square.name, g.way.id): i for i, g in enumerate(self._ways)}
        # a projected way always has two points or more, so every count is >= 1
        counts = np.array([len(g.pts) - 1 for g in self._ways], dtype=np.int64)
        if not len(counts):
            self._seg_a = self._seg_b = empty
            self._seg_ele = np.zeros(0)
            self._seg_way = np.zeros(0, dtype=np.int64)
            self._seg_i = np.zeros(0, dtype=np.int64)
        else:
            self._seg_a = np.concatenate([g.pts[:-1] for g in self._ways])
            self._seg_b = np.concatenate([g.pts[1:] for g in self._ways])
            self._seg_ele = np.repeat(np.array([g.ele for g in self._ways], dtype=float), counts)
            self._seg_way = np.repeat(np.arange(len(self._ways), dtype=np.int64), counts)
            # the per-way 0..n-1 ramp, without a per-way arange: a running
            # index minus where each way starts
            starts = np.concatenate(([0], np.cumsum(counts)[:-1]))
            self._seg_i = np.arange(counts.sum(), dtype=np.int64) - np.repeat(starts, counts)
        self._seg_start = np.concatenate(([0], np.cumsum(counts)[:-1])).tolist() if len(counts) else []
        self._seg_lo = np.minimum(self._seg_a, self._seg_b)
        self._seg_hi = np.maximum(self._seg_a, self._seg_b)
        geoms = list(self._geoms.values())                # contours and coastlines both
        pts = [g.pts for g in geoms if len(g.pts)]
        self._node_at, at = {}, 0
        for g in geoms:
            if len(g.pts):
                self._node_at[(g.square.name, g.way.id)] = at
                at += len(g.pts)
        self._node_xy = np.concatenate(pts) if pts else empty
        self._node_ref = list(chain.from_iterable(g.node_ref for g in geoms if len(g.pts)))
        self._geoms_at_build = {(g.square.name, g.way.id): g for g in geoms if len(g.pts)}
        self._dead_segs = self._dead_nodes = 0

    @staticmethod
    def _label(ele: float, pts: list[tuple[float, float]]) -> Label:
        """Midpoint by length, and the bearing there, turned upright."""
        seg = [math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in pairwise(pts)]
        total = sum(seg)
        half, run = total / 2.0, 0.0
        for (a, b), d in zip(pairwise(pts), seg, strict=True):
            if run + d >= half and d > 0:
                t = (half - run) / d
                x, y = a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])
                ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
                if ang > 90 or ang <= -90:
                    ang += 180 if ang <= -90 else -180
                return Label(ele, x, y, ang, total)
            run += d
        return Label(ele, pts[0][0], pts[0][1], 0.0, total)

    # ---------------------------------------------------------- queries
    def pick(self, x: float, y: float, tolerance: float) -> tuple[Square, Way, float, int] | None:
        """The contour nearest a scene point, within a scene-unit tolerance,
        as (square, way, distance, segment index); None when nothing is that
        close. Space picks up its elevation, the tools continue it and
        insert into the segment."""
        self._ensure_arrays()
        near = self._segments_in(x - tolerance, y - tolerance, x + tolerance, y + tolerance)
        if not len(near):
            return None
        t, dist = geometry.nearest_point_on_segments((x, y), self._seg_a[near], self._seg_b[near])
        k = int(dist.argmin())
        if dist[k] > tolerance:
            return None
        i = near[k]
        g = self._ways[int(self._seg_way[i])]
        return g.square, g.way, float(dist[k]), int(self._seg_i[i])

    def _segments_in(self, x0: float, y0: float, x1: float, y1: float, as_built: bool = False) -> np.ndarray:
        """The segments whose rectangle reaches a box, ascending - what the
        picks and the drawn segment's crossings test exactly. A segment
        within a distance of a point, or meeting a segment, has its
        rectangle within that box, and four comparisons over the 1.2 million
        segments of roantra's N45E030 set are a few milliseconds where the
        exact tests over them all were 200 ms, on every move of the mouse
        while drawing."""
        if not as_built:
            self._ensure_arrays()
        lo, hi = self._seg_lo, self._seg_hi
        grid = self._seg_grid
        if grid is not None:
            # by the grid, once there is one - kept as edited, so it is there
            # after the first crossing check: a segment whose rectangle reaches
            # the box shares a cell with it. The comparisons over every
            # segment were 29 ms each on N44E029's 1.26 million, and a node
            # let go asks several
            c0x, c0y = math.floor(x0 / self.GRID), math.floor(y0 / self.GRID)
            c1x, c1y = math.floor(x1 / self.GRID), math.floor(y1 / self.GRID)
            if (c1x - c0x + 1) * (c1y - c0y + 1) <= self.GRID_BOX_CELLS:
                parts = [grid[(cx, cy)] for cx in range(c0x, c1x + 1) for cy in range(c0y, c1y + 1)
                         if (cx, cy) in grid]
                if not parts:
                    return np.zeros(0, dtype=np.int64)
                cand = np.unique(np.concatenate(parts))
                keep = (hi[cand, 0] >= x0) & (lo[cand, 0] <= x1) & (hi[cand, 1] >= y0) & (lo[cand, 1] <= y1)
                return cand[keep]
        return np.flatnonzero((hi[:, 0] >= x0) & (lo[:, 0] <= x1) & (hi[:, 1] >= y0) & (lo[:, 1] <= y1))

    def pick_lines(self, x: float, y: float, tolerance: float,
                   as_built: bool = False) -> list[tuple[Square, Way, float]]:
        """Every contour within a tolerance of a scene point, nearest first,
        as (square, way, distance) - what a click there could mean, for the
        select tool to go through. No vertex: a click on a contour's line
        is the way; a node is ``pick_node``'s. ``as_built``: the arrays as
        they were last built, though an edit or a drag has moved something
        since - see ``pick_node``."""
        if not as_built:
            self._ensure_arrays()
        box = self._segments_in(x - tolerance, y - tolerance, x + tolerance, y + tolerance, as_built)
        if not len(box):
            return []
        _t, dist = geometry.nearest_point_on_segments((x, y), self._seg_a[box], self._seg_b[box])
        near: dict[int, float] = {}
        for k in np.flatnonzero(dist <= tolerance):
            w = int(self._seg_way[box[k]])
            near[w] = min(near.get(w, math.inf), float(dist[k]))
        return [(self._ways[w].square, self._ways[w].way, d) for w, d in sorted(near.items(), key=lambda kv: kv[1])]

    def pick_node(self, x: float, y: float, tolerance: float,
                  skip: tuple | None = None, as_built: bool = False) -> tuple[Square, int, float] | None:
        """The node - of a contour or a coastline, R15's two snap targets -
        nearest a scene point within a tolerance, as (square, id, distance).
        ``skip`` is a (square name, node id) passed over - the node being
        dragged, which is under the cursor itself. ``as_built`` asks of the
        arrays as they were last built: a node dragged makes them stale at
        every move, and building them again for the whole set was most of a
        move's time with ctrl held, for an answer only that node changes."""
        if not as_built:
            self._ensure_arrays()
        if not len(self._node_xy):
            return None
        xy = self._node_xy
        # the box first, then the distance of those in it: sorting every node
        # of the set by distance was 50 ms of every move while drawing
        near = np.flatnonzero((np.abs(xy[:, 0] - x) <= tolerance) & (np.abs(xy[:, 1] - y) <= tolerance))
        dist = np.hypot(*(xy[near] - (x, y)).T)
        for k in np.argsort(dist, kind='stable'):
            if dist[k] > tolerance:
                return None
            i = near[k]
            square, ref = self._node_ref[int(i)]
            if skip is None or (square.name, ref) != skip:
                return square, ref, float(dist[k])
        return None

    def crossings(self, p: tuple[float, float], q: tuple[float, float], ele: float) -> list[tuple[Square, Way, bool]]:
        """R16 for one prospective segment: the contours it would cross, and
        those at another elevation it would so much as touch, each with
        whether it is crossed outright (True) or only met (False). The way
        being drawn is not exempt: the new segment meets its last one at a
        shared node, which is a touch at the same elevation and allowed, and
        anything more is a contour crossing itself."""
        self._ensure_arrays()
        e = geometry.EPS
        near = self._segments_in(min(p[0], q[0]) - e, min(p[1], q[1]) - e, max(p[0], q[0]) + e, max(p[1], q[1]) + e)
        if not len(near):
            return []
        a, b = self._seg_a[near], self._seg_b[near]
        proper = geometry.crossings(p, q, a, b)
        touch = geometry.touches(p, q, a, b) & (self._seg_ele[near] != ele)
        out: dict[int, tuple[Square, Way, bool]] = {}
        for k in np.flatnonzero(proper | touch):
            g = self._ways[int(self._seg_way[near[k]])]
            hit = out.get(id(g.way))
            if hit is None or (proper[k] and not hit[2]):
                out[id(g.way)] = (g.square, g.way, bool(proper[k]))
        return list(out.values())

    def crossed_by(self, pts, skip=None) -> set:
        """The contours a run of scene points properly crosses, as (square
        name, way id) - for a contour about to be moved (G8b), so by the grid
        ``crossings_of`` reads rather than every segment for every segment:
        the 425 m rogue's 613 segments against all 420,000 is seconds.
        ``skip`` is the (square name, way id) of the way being moved, which
        its own old place does not cross - or a set of them, when several
        move together (#201)."""
        self._ensure_arrays()
        grid = self._segment_grid()
        out = set()
        skips = skip if isinstance(skip, (set, frozenset)) else {skip}
        if not len(self._seg_ele):
            return out
        pts = np.asarray(pts, dtype=float)
        if len(pts) < 2:
            return out
        # every segment's candidates gathered by the grid, then every pair
        # asked at once: a segment at a time, the "did it cross before" a
        # node let go asks of its whole contour was 0.9 s for 2,000 nodes
        P, Q = pts[:-1], pts[1:]
        c0 = np.floor(np.minimum(P, Q) / self.GRID).astype(np.int64).tolist()
        c1 = np.floor(np.maximum(P, Q) / self.GRID).astype(np.int64).tolist()
        mine, theirs = [], []
        for k, ((x0, y0), (x1, y1)) in enumerate(zip(c0, c1, strict=True)):
            for cx in range(x0, x1 + 1):
                for cy in range(y0, y1 + 1):
                    cand = grid.get((cx, cy))
                    if cand is not None:
                        mine.append(np.full(len(cand), k, dtype=np.int64))
                        theirs.append(cand)
        if not mine:
            return out
        k, cand = np.concatenate(mine), np.concatenate(theirs)
        hit = geometry.pair_crossings(P[k], Q[k], self._seg_a[cand], self._seg_b[cand])
        for w in np.unique(self._seg_way[cand[hit]]).tolist():
            g = self._ways[w]
            key = (g.square.name, g.way.id)
            if key not in skips:
                out.add(key)
        return out

    def crossing_points(self, pts, key) -> list:
        """Where a run of scene points properly crosses one contour, as scene
        points - to ring what a refused move would have crossed (G8b)."""
        self._ensure_arrays()
        i = self._way_at.get(key)
        if i is None:
            return []
        mine = np.array([i], dtype=np.int64)
        segs = np.flatnonzero(np.isin(self._seg_way, mine))
        a, b = self._seg_a[segs], self._seg_b[segs]
        out = []
        pts = np.asarray(pts, dtype=float)
        for p, q in zip(pts[:-1], pts[1:], strict=True):
            hit = geometry.crossings(p, q, a, b)
            if hit.any():
                t = geometry.crossing_t(p, q, a[hit], b[hit])
                out += [tuple(p + (q - p) * tt) for tt in t if not np.isnan(tt)]
        return out

    def line_crossings(self, pts) -> tuple[list, list]:
        """What a line of scene points crosses - H3b's profile: the contours,
        as (segment of the line, t along it, elevation), by the grid
        ``crossings_of`` reads; and the water, as (segment, t, square, way,
        segment of the water way, t along that), culled by each way's own
        rectangle as ``pick_water`` is."""
        pts = np.asarray(pts, dtype=float)
        contours, water = [], []
        self._ensure_arrays()
        grid = self._segment_grid()
        for k, (p, q) in enumerate(zip(pts[:-1], pts[1:], strict=True)):
            if not len(self._seg_ele):
                break
            x0, y0 = np.floor(np.minimum(p, q) / self.GRID).astype(np.int64)
            x1, y1 = np.floor(np.maximum(p, q) / self.GRID).astype(np.int64)
            parts = [grid[(cx, cy)] for cx in range(x0, x1 + 1) for cy in range(y0, y1 + 1)
                     if (cx, cy) in grid]
            if not parts:
                continue
            cand = np.unique(np.concatenate(parts)) if len(parts) > 1 else parts[0]
            hit = geometry.crossings(p, q, self._seg_a[cand], self._seg_b[cand])
            if hit.any():
                t = geometry.crossing_t(p, q, self._seg_a[cand][hit], self._seg_b[cand][hit])
                contours += [(k, float(tt), float(e)) for tt, e in zip(t, self._seg_ele[cand][hit], strict=True)
                             if not np.isnan(tt)]
        lo, hi = pts.min(axis=0), pts.max(axis=0)
        for key, piece in self.water.items():
            r = piece.rect
            if r.right() < lo[0] or r.left() > hi[0] or r.bottom() < lo[1] or r.top() > hi[1]:
                continue
            g = self._geoms.get(key)
            if g is None or len(g.pts) < 2:
                continue
            a, b = g.pts[:-1], g.pts[1:]
            for k, (p, q) in enumerate(zip(pts[:-1], pts[1:], strict=True)):
                hit = geometry.crossings(p, q, a, b)
                if not hit.any():
                    continue
                t = geometry.crossing_t(p, q, a[hit], b[hit])
                # and where on the water way: the line's crossing point put to its segment
                for tt, j in zip(t, np.flatnonzero(hit), strict=True):
                    if np.isnan(tt):
                        continue
                    x = p + (q - p) * tt
                    seg = b[j] - a[j]
                    u = float(np.dot(x - a[j], seg) / (np.dot(seg, seg) or 1.0))
                    water.append((k, float(tt), g.square, g.way, int(j), u))
        return contours, water

    def node_xy(self, square: Square, node_id: int) -> tuple[float, float]:
        """Where a node is in the scene, by the projection the layer's own
        geometry is made with - the array one - so that a node read here and
        the same node as the end of a segment in ``crossings`` are the same
        point to the bit. ``lonlat_to_scene`` can differ from it in the last
        place, and on MSYS2's Python it does: a stroke snapped onto a contour's
        node then ended a millionth of a unit off that contour's line, and was
        refused as crossing it."""
        n = square.nodes[node_id]
        x, y = m.lonlat_to_scene_array([n.lon], [n.lat])[0]
        return float(x), float(y)

    def set_style(self, style: str) -> None:
        if style not in STYLES:
            raise ValueError(style)
        if style != self.style:
            self.style = style
            self.update()

    def set_active(self, ele: float | None):
        if ele != self.active:
            self.active = ele
            self.update()

    def colour(self, ele: float) -> QColor:
        r, g, b, _ = self.ramp.colour(ele)
        return QColor(r, g, b)

    def is_index(self, ele: float) -> bool:
        return ele in self.index_levels

    # ------------------------------------------------------------ paint
    def boundingRect(self) -> QRectF:
        return self._bounds

    def paint(self, painter: QPainter, option, widget=None):
        # all three together, before the early returns: drawn_ways was reset
        # further down and kept last paint's count whenever this returned
        # early, so below ZOOM_INDEX it reported ways drawn while
        # drawn_levels correctly reported none
        self.drawn_levels = self.drawn_labels = self.drawn_ways = 0
        if not self.paths:
            return
        scale = painter.worldTransform().m11()
        zoom = m.zoom_for_scale(scale)
        if zoom < ZOOM_INDEX:
            return
        rect = visible_rect(painter, option, self._bounds)
        if rect.isEmpty():
            return
        # what is culled by: the part being redrawn, padded by what is drawn
        # in pixels round a line or a point - so a label whose point is just
        # outside a part an edit redraws is drawn into it, not cut off there
        pad, lpad = DRAWN_PAD_PX / scale, LINE_PAD_PX / scale
        view = device_scene_rect(painter).adjusted(-pad, -pad, pad, pad)
        near = rect.adjusted(-pad, -pad, pad, pad)              # points, and what is written by them
        rect = rect.adjusted(-lpad, -lpad, lpad, lpad)          # lines
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint_water(painter, rect, scale, zoom, near)
        # said rather than inherited: a contour is a line, and the pass below
        # sets a pen per level and no brush
        painter.setBrush(Qt.BrushStyle.NoBrush)
        dark = self.style == 'dark'
        levels = []
        # the rectangle is each way's own. A level's ways joined into one
        # path have a rectangle that spans the working set, and culling by
        # it culls nothing - see _Piece. Level by level, in order
        seen = self._in('ways', self._pieces, lambda: (p for e in sorted(self.paths) for p in self.paths[e]), rect)
        by_level: dict = {}
        for piece in seen:
            by_level.setdefault(piece.ele, []).append(piece)
        for ele, visible in by_level.items():
            index = self.is_index(ele)
            if zoom < ZOOM_ALL and not index:
                continue
            pen = QPen(DARK if dark else self.colour(ele), line_width(zoom, index))
            pen.setCosmetic(True)
            levels.append((pen, [path for piece in visible for path in piece.drawn(rect, scale)]))
            self.drawn_ways += len(visible)
            self.drawn_levels += 1
        for mode, clip in self.blends(dark, rect):
            painter.save()
            painter.setCompositionMode(mode)
            if clip is not None:
                painter.setClipPath(clip)
            for pen, drawn in levels:
                painter.setPen(pen)
                for path in drawn:
                    painter.drawPath(path)
            painter.restore()
        # what goes over the lines is drawn as it is: the active level, the
        # spot heights and the labels keep their own colours
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        if self.active is not None and self.active in self.paths and zoom >= ZOOM_INDEX:
            # the level being drawn at, over everything: the mapper needs to
            # see where it already runs. Black and heavy - in its own colour
            # it was lost, a blue line on blue ground
            active = by_level.get(self.active, [])
            if active:
                pen = QPen(ACTIVE, ACTIVE_WIDTH)
                pen.setCosmetic(True)
                painter.setPen(pen)
                for piece in active:
                    for path in piece.drawn(rect, scale):
                        painter.drawPath(path)
        self._paint_marks(painter, near, scale, zoom)
        self._paint_coasts(painter, near, scale, zoom)
        self._paint_spots(painter, near, scale, zoom, view)
        if zoom >= ZOOM_LABELS:
            self._paint_labels(painter, near, scale, zoom)

    def coast_marks(self, key, scale: float, rect: QRectF | None = None) -> list:
        """Where a coastline's marks go at a scale: (x, y, dx, dy) per mark,
        the unit vector the way it runs, every COAST_SPACING_PX along it from
        half that in - those within ``rect``, if one is given. The sea is to
        the right of (dx, dy), which on a scene whose y runs down is (-dy, dx)."""
        pts, along, _, _ = self.coasts[key]
        return _marks(pts, along, COAST_SPACING_PX / scale, rect)

    def line_marks(self, key, scale: float, rect: QRectF | None = None) -> list:
        """Where a cliff's teeth go at a scale, as ``coast_marks``: every
        TOOTH_SPACING_PX along it, its low side to the right of (dx, dy)."""
        pts, along, _, kind = self.marked[key]
        return _marks(pts, along, MARKS[kind][0] / scale, rect)

    def _paint_marks(self, painter: QPainter, rect: QRectF, scale: float, zoom: float) -> None:
        """The marks on the landforms drawn as lines, over the contours as a
        coastline's are, so one drawn as the contour its top makes still reads
        as what it is: a cliff's and an earth bank's teeth on its right, its
        low side, as JOSM draws them; a ridge's and an arete's ticks either
        side; a gorge's teeth either side hanging in to its floor. From the
        zoom every contour is drawn at: below it, marks a few pixels apart
        are a smear."""
        self.drawn_teeth = 0
        if not self.marked or zoom < ZOOM_ALL:
            return
        reach = max(m[1] + m[2] for m in MARKS.values()) / scale
        grown = rect.adjusted(-reach, -reach, reach, reach)
        teeth: dict = {}                 # filled, by kind
        ticks: dict = {}                 # stroked, by kind
        for key, (_, _, box, kind) in self.marked.items():
            if not box.intersects(grown):
                continue
            _step, length, base = (v / scale for v in MARKS[kind])
            b, off = base / 2, 0.5 / scale
            filled = kind != 'ridge' and kind != 'arete'
            path = (teeth if filled else ticks).setdefault(kind, QPainterPath())
            for x, y, dx, dy in self.line_marks(key, scale, grown):
                nx, ny = -dy, dx                          # its right
                if kind == 'gorge':
                    # a wall either side, a tooth on each hanging in to the floor
                    for side in (1, -1):
                        sx, sy = nx * side, ny * side
                        ox, oy = x + sx * (length + off), y + sy * (length + off)
                        path.moveTo(ox - dx * b, oy - dy * b)
                        path.lineTo(ox + dx * b, oy + dy * b)
                        path.lineTo(x + sx * off * 3, y + sy * off * 3)
                        path.closeSubpath()
                elif filled:
                    bx, by = x + nx * off, y + ny * off
                    path.moveTo(bx - dx * b, by - dy * b)
                    path.lineTo(bx + dx * b, by + dy * b)
                    path.lineTo(x + nx * length, y + ny * length)
                    path.closeSubpath()
                else:
                    path.moveTo(x - nx * length, y - ny * length)
                    path.lineTo(x + nx * length, y + ny * length)
                self.drawn_teeth += 1
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        for kind, path in teeth.items():
            painter.setBrush(LANDFORM_PENS[kind][0])
            painter.drawPath(path)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for kind, path in ticks.items():
            pen = QPen(LANDFORM_PENS[kind][0], 1.2)
            pen.setCosmetic(True)
            pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            painter.setPen(pen)
            painter.drawPath(path)
        painter.restore()

    def _paint_coasts(self, painter: QPainter, rect: QRectF, scale: float, zoom: float) -> None:
        """Each coastline in the coast's colour, a V pointing the way it runs
        and a tick on its sea side - drawn at every zoom the contours
        are, since one drawn backwards floods the land."""
        self.drawn_coast_marks = 0
        if not self.coasts:
            return
        a = COAST_ARROW_PX / scale
        grown = rect.adjusted(-2 * a, -2 * a, 2 * a, 2 * a)
        heads, ticks = QPainterPath(), QPainterPath()
        lines = []
        for key, (_, _, box, path) in self.coasts.items():
            if not box.intersects(grown):
                continue
            lines.append(path)
            for x, y, dx, dy in self.coast_marks(key, scale, grown):
                nx, ny = -dy, dx                          # the sea side
                # a V, open at the back: a filled triangle reads as pointing
                # any of three ways, a V only the one
                tx, ty = x + dx * a * 0.5, y + dy * a * 0.5
                heads.moveTo(tx - dx * a + nx * a * 0.7, ty - dy * a + ny * a * 0.7)
                heads.lineTo(tx, ty)
                heads.lineTo(tx - dx * a - nx * a * 0.7, ty - dy * a - ny * a * 0.7)
                ticks.moveTo(x + nx * a * 0.5, y + ny * a * 0.5)
                ticks.lineTo(x + nx * a * 1.6, y + ny * a * 1.6)
                self.drawn_coast_marks += 1
        painter.save()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        pen = QPen(COAST, COAST_WIDTH)
        pen.setCosmetic(True)
        painter.setPen(pen)
        for path in lines:
            painter.drawPath(path)
        pen = QPen(COAST_SEA, COAST_WIDTH)
        pen.setCosmetic(True)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawPath(ticks)
        # the V over a light halo, so it stands off the line it sits on
        for colour, width in ((COAST_HALO, COAST_WIDTH + 2.4), (COAST, COAST_WIDTH)):
            pen = QPen(colour, width)
            pen.setCosmetic(True)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
            painter.setPen(pen)
            painter.drawPath(heads)
        painter.restore()

    def under(self) -> QRectF | None:
        """Where a surface is drawn under the contours, or None: none built,
        or hidden, or faded to nothing."""
        g = self.ground
        if g is None or g.shaded is None or not g.isVisible() or g.opacity() <= 0:
            return None
        return g.sceneBoundingRect()

    def blends(self, dark: bool, rect: QRectF) -> list[tuple[QPainter.CompositionMode, QPainterPath | None]]:
        """How the lines go onto what is under them, as (composition mode,
        clip path or None for all of ``rect``).

        Dark is multiplied in everywhere. Height is colour-burned into the
        surface - darker and of its hue - and that is right only where there
        is a surface to burn into: over the map's near-white background or
        the published tiles, a burn of near-white is near-white, and before a
        surface was built height drew no lines that could be seen at all. So
        it is burned where the surface is drawn and laid on as itself
        everywhere else."""
        if dark:
            return [(QPainter.CompositionMode.CompositionMode_Multiply, None)]
        under = self.under()
        plain = QPainter.CompositionMode.CompositionMode_SourceOver
        burn = QPainter.CompositionMode.CompositionMode_ColorBurn
        if under is None or not under.intersects(rect):
            return [(plain, None)]
        inside = QPainterPath()
        inside.addRect(under)
        if under.contains(rect):
            return [(burn, None)]
        outside = QPainterPath()
        outside.addRect(rect)
        return [(burn, inside), (plain, outside.subtracted(inside))]

    def _paint_water(self, painter: QPainter, rect: QRectF, scale: float = 1.0,
                     zoom: float = 0.0, near: QRectF | None = None):
        """The water, under the contours: the bodies filled, then every
        water way outlined over them.

        Both passes, because they say different things. A lake outlined and
        not filled reads as a very round contour, which is the one thing this
        layer exists to stop; a lake filled and not outlined loses its shore
        where the wash is faint, and the shore is what a mapper is drawing
        against. The fill goes down first so the edge sits on top of it, and a
        ring the square edge cut gets the edge alone - no fill was built for
        it, because it is not a closed ring.

        One colour for all of it rather than the ramp's, because none of it
        has an elevation to take one from - that is G6's, and until then a
        river is where the valley floor is and not how high. Under, because it
        is the context a contour is drawn against and not the work: a mapper
        following a stream wants to see the line they are drawing on top.
        """
        self.drawn_water = self.drawn_water_fills = self.drawn_lake_levels = 0
        # save and restore, because this is the only pass that sets a brush.
        # Without it, a square with fills and no lines left WATER_FILL on the
        # painter at the early return, and the contour pass - which sets a pen
        # and nothing else - filled every closed contour with it. A square
        # with no water at all drew its whole terrain in water: reported from
        # the editor, on a square that had never seen an import. A pass that
        # changes painter state hands it back.
        painter.save()
        try:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(WATER_FILL)
            # cut, for a big one, to the view and a margin: what the cut adds
            # along its sides is outside what is seen
            pad = 8.0 / scale
            view = device_scene_rect(painter).adjusted(-pad, -pad, pad, pad)
            for piece in self._in('water_fills', self.water_fills, self.water_fills.values, rect):
                painter.setBrush(landform_fill(piece.landform))
                painter.drawPath(piece.fill(view))
                self.drawn_water_fills += 1
            painter.setBrush(WATER_FILL)
            if self.fills:
                faint = QPen(WATER.lighter(130), 1.0, Qt.PenStyle.DashLine)
                faint.setCosmetic(True)
                painter.setPen(faint)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                for piece in self._in('fills', self.fills, self.fills.values, rect):
                    painter.drawPath(piece.path)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(WATER_FILL)
            if not self.water:
                return
            pen = QPen(WATER, 1.4)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            landforms: dict = {}
            for piece in self._in('water', self.water, self.water.values, rect):
                if piece.landform:
                    landforms.setdefault(piece.landform, []).append(piece)
                    continue
                painter.drawPath(piece.path)
                self.drawn_water += 1
            # each landform in its own style (#191), after JOSM's
            for kind, pieces in landforms.items():
                painter.setPen(landform_pen(kind))
                for piece in pieces:
                    painter.drawPath(piece.path)
                    self.drawn_water += 1
            self._paint_lake_levels(painter, rect if near is None else near, scale, zoom)
        finally:
            painter.restore()

    def _paint_water_level(self, painter: QPainter, spot: Spot, scale: float, label: bool,
                           font: QFont):
        """A level on a river's vertex: a small diamond in the water's colour,
        hollow, and its value once there is room. Apart from a spot height's
        filled ring in the ramp's colour - decision 1 of G6 - so that a river
        graded at three hundred vertices reads as a river with levels on it
        and not as three hundred hilltops."""
        painter.save()
        painter.translate(spot.x, spot.y)
        painter.scale(1.0 / scale, 1.0 / scale)
        h = SPOT_PX * 0.85
        # the value first, above and to the right, and the mark over it. A
        # spot height's label sits level with the point, which is clear ground
        # for a point on its own; this point is on a line, which runs through
        # wherever that label would go - and the label's white halo, painted
        # after the mark, ate the right half of it. Seen at z16, not counted
        if label:
            self.labelled_water_levels += 1
            tp = self._text_path(f'{spot.ele:g}', font)
            painter.save()
            painter.translate(h + 4.0, -(h + 3.0))
            painter.setPen(QPen(QColor(255, 255, 255, 220), 3.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(tp)
            painter.fillPath(tp, WATER.darker(150))
            painter.restore()
        diamond = [QPointF(0, -h), QPointF(h, 0), QPointF(0, h), QPointF(-h, 0)]
        pen = QPen(QColor(255, 255, 255, 220), 3.0)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPolygon(diamond)
        pen = QPen(WATER.darker(130), 1.6)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.drawPolygon(diamond)
        painter.restore()
        self.drawn_water_levels += 1

    def _paint_lake_levels(self, painter: QPainter, rect: QRectF, scale: float, zoom: float):
        """A still body's level, written on it - G6a. At the middle of its
        extent, in the water's colour, from the zoom spot heights appear at:
        the level of a lake is a single number about a place, as a spot
        height's is, and wants the same room."""
        if zoom < ZOOM_SPOTS:
            return
        font = QFont()
        font.setPointSize(FONT_PT)
        ink = WATER.darker(150)
        for piece in self.water_fills.values():
            if piece.ele is None or not piece.rect.intersects(rect):
                continue
            c = piece.rect.center()
            tp = self._text_path(f'{piece.ele:g} m', font)
            painter.save()
            painter.translate(c)
            painter.scale(1.0 / scale, 1.0 / scale)
            painter.translate(-tp.boundingRect().width() / 2, tp.boundingRect().height() / 2)
            painter.setPen(QPen(QColor(255, 255, 255, 220), 3.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(tp)
            painter.fillPath(tp, ink)
            painter.restore()
            self.drawn_lake_levels += 1

    def _spots_in(self, which: str, rect: QRectF) -> list:
        """The spot heights (``which`` is 'spots' or 'bare_spots') within
        ``rect``, edges included, in the dict's order."""
        spots = getattr(self, which)
        held = self._spot_xy.get(which)
        # by the dict as well as its count: set_working_set makes a new one,
        # whose count starts again
        if held is None or held[0] is not spots or held[1] != spots.gen:
            listed = list(spots.values())
            xy = np.array([(s.x, s.y) for s in listed], dtype=float).reshape(-1, 2)
            held = self._spot_xy[which] = (spots, spots.gen, listed, xy)
        _, _, listed, xy = held
        if not len(listed):
            return []
        on = np.flatnonzero((xy[:, 0] >= rect.left()) & (xy[:, 0] <= rect.right())
                            & (xy[:, 1] >= rect.top()) & (xy[:, 1] <= rect.bottom()))
        return [listed[i] for i in on]

    def _paint_spots(self, painter: QPainter, rect: QRectF, scale: float, zoom: float,
                     view: QRectF | None = None):
        """The spot heights: a ring in the elevation's own colour, and the
        value beside it once there is room for it.

        From ``ZOOM_SPOTS`` up, and not with the index contours. They were
        drawn at every zoom this layer draws at first, on the argument that a
        spot height is not a level - there is one of it - so hiding it with the
        intermediate contours would hide the only thing that says how high a
        hill goes. That is still true about *levels* and was the wrong
        conclusion about *zooms*: a working set holds a spot height per
        hilltop, and at z8 to z11 they are a scatter of dots over index
        contours too coarse to place them against.

        In pixels, not scene units: a marker that scales with the zoom is a dot
        at z12 and a blot at z19, and what it marks is a point either way.
        """
        self.drawn_spots = 0
        if not (self.spots or self.bare_spots) or zoom < ZOOM_SPOTS:
            return
        font = QFont()
        font.setPointSize(FONT_PT)
        self.drawn_water_levels = self.labelled_water_levels = 0
        taken: dict = {}                     # label places so far, by cell, in pixels
        # which water levels are labelled is settled over the whole view, in
        # the same order whatever part of it is redrawn: settled over the
        # part, a level beside an edit took a place a level outside it held,
        # and drew a second label over the first
        view = rect if view is None else view
        x0, y0, x1, y1 = rect.left(), rect.top(), rect.right(), rect.bottom()
        # those that can be drawn or labelled: in the part, or for a water
        # level, in the view its label place is settled over - in their order
        either = rect.united(view)
        for spot in self._spots_in('spots', either):
            inside = x0 <= spot.x <= x1 and y0 <= spot.y <= y1
            if spot.on_water:
                if not (inside if zoom >= ZOOM_WATER_LABELS or zoom < ZOOM_LABELS
                        else view.contains(QPointF(spot.x, spot.y))):
                    continue
                label = zoom >= ZOOM_WATER_LABELS or (
                    zoom >= ZOOM_LABELS and _room(taken, spot.x * scale, spot.y * scale))
                if inside:
                    self._paint_water_level(painter, spot, scale, label, font)
                continue
            if not inside:
                continue
            colour = self.colour(spot.ele)
            painter.save()
            painter.translate(spot.x, spot.y)
            # undoing the view's scale is what makes the radius below a count
            # of device pixels. It is not redundant beside the cosmetic pens:
            # those fix the stroke width, this fixes the size of the thing
            # being stroked
            painter.scale(1.0 / scale, 1.0 / scale)
            # a ring; a peak, a saddle or a sinkhole as JOSM draws it (#191)
            mark = _spot_mark(spot.kind)
            pen = QPen(QColor(255, 255, 255, 220), 3.0)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(mark)
            pen = QPen(colour.darker(130), 1.8)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(colour)
            painter.drawPath(mark)
            if zoom >= ZOOM_LABELS:
                tp = self._text_path(f'{spot.ele:g}', font)
                painter.translate(mark.boundingRect().right() + 3.0, 4.0)
                painter.setPen(QPen(QColor(255, 255, 255, 220), 3.0))
                painter.drawPath(tp)
                painter.fillPath(tp, colour.darker(150))
            painter.restore()
            self.drawn_spots += 1
        # hollow: what it is, and no level yet (#191)
        for spot in self._spots_in('bare_spots', rect):
            if not (x0 <= spot.x <= x1 and y0 <= spot.y <= y1):
                continue
            painter.save()
            painter.translate(spot.x, spot.y)
            painter.scale(1.0 / scale, 1.0 / scale)
            mark = _spot_mark(spot.kind)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for colour, width in ((QColor(255, 255, 255, 220), 3.4), (BARE_SPOT, 1.6)):
                pen = QPen(colour, width)
                pen.setCosmetic(True)
                painter.setPen(pen)
                painter.drawPath(mark)
            if zoom >= ZOOM_LABELS:
                # where the level goes, asked for
                tp = self._text_path('?', font)
                painter.translate(mark.boundingRect().right() + 3.0, 4.0)
                painter.setPen(QPen(QColor(255, 255, 255, 220), 3.0))
                painter.drawPath(tp)
                painter.fillPath(tp, BARE_SPOT)
            painter.restore()
            self.drawn_spots += 1

    def pick_spot(self, x: float, y: float, tolerance: float, zoom: float):
        """The nearest spot height within ``tolerance``, as (square, node id,
        distance), or None.

        Nothing below ``ZOOM_SPOTS``, where they are not drawn. The rule lives
        here rather than at the call site so that picking cannot drift from
        painting: a click that selects something invisible is worse than one
        that selects nothing, because the next keystroke goes somewhere the
        mapper cannot see.
        """
        if zoom < ZOOM_SPOTS:
            return None
        best = None
        for spot in [*self.spots.values(), *self.bare_spots.values()]:
            if spot.on_water:
                continue        # a level on a river: picked as a vertex of it
            d = math.hypot(spot.x - x, spot.y - y)
            if d <= tolerance and (best is None or d < best[2]):
                best = (spot.square, spot.node_id, d)
        return best

    def pick_waters(self, x: float, y: float, tolerance: float) -> list[tuple]:
        """Every water way within ``tolerance``, nearest first: each the five
        ``pick_water`` gives - which is this one's first - and a sixth,
        whether it is an area's outline rather than a line: (square, way,
        distance, nearest vertex id, its distance, outline)."""
        out = []
        for key, piece in self.water.items():
            r = piece.rect
            if not (r.left() - tolerance <= x <= r.right() + tolerance
                    and r.top() - tolerance <= y <= r.bottom() + tolerance):
                continue
            g = self._geoms.get(key)
            if g is None or len(g.pts) < 2:
                continue
            _, dist = geometry.nearest_point_on_segments((x, y), g.pts[:-1], g.pts[1:])
            i = int(dist.argmin())
            if dist[i] > tolerance:
                continue
            vd = np.hypot(g.pts[:, 0] - x, g.pts[:, 1] - y)
            v = int(vd.argmin())
            out.append((g.square, g.way, float(dist[i]), g.refs[v], float(vd[v]), is_outline(g.way)))
        return sorted(out, key=lambda h: h[2])

    def pick_water(self, x: float, y: float, tolerance: float):
        """The water way nearest a scene point, within ``tolerance``, as
        (square, way, distance, nearest vertex id, its distance) - G6a.

        Apart from ``pick``, and kept apart. ``pick`` works the segment arrays
        that the crossing checks share, and water put in them would make every
        contour drawn across a river a refused crossing. Water is culled by
        each way's own rectangle first, which on the gobras 3x3 is four
        thousand rectangle tests and a handful of ways measured.
        """
        hits = self.pick_waters(x, y, tolerance)
        return hits[0][:5] if hits else None

    def along(self, square: Square, way: Way) -> tuple[list[int], list[float]]:
        """A way's placed vertices and each one's distance along it in metres,
        in drawn order - the measure G6b grades by."""
        nodes = square.nodes
        refs = [r for r in way.refs if r in nodes]
        if len(refs) < 2:
            return refs, [0.0] * len(refs)
        seg = profile.seg_lengths([(nodes[r].lon, nodes[r].lat) for r in refs])
        return refs, [0.0, *np.cumsum(seg).tolist()]

    GRID = 2048.0          # scene units a cell, some 570 m at the gobras latitude
    GRID_BOX_CELLS = 64    # a box over more cells than this is asked of every segment

    def _segment_grid(self):
        """Every contour segment by the grid cells its rectangle covers, as
        {(cx, cy): segment indices}, built once per build of the arrays - an
        edit drops it with them.

        Built whole and vectorised: a segment spanning cells is put in each,
        by a ramp over the cells each covers - the cells ``_cells`` gives,
        which ``_patch_arrays`` moves a segment between: change one, change
        both. One cell at a time in Python it
        was 1.7 s on roantra's N45E030 set, paid by the first E or move after
        every edit, for ``crossed_by``'s answer of a tenth of a second."""
        self._ensure_arrays()
        if self._seg_grid is not None:
            return self._seg_grid
        # the segments _patch_arrays emptied are NaN, and in no cell
        live = np.flatnonzero(~np.isnan(self._seg_a[:, 0]))
        c0 = np.floor(np.minimum(self._seg_a[live], self._seg_b[live]) / self.GRID).astype(np.int64)
        c1 = np.floor(np.maximum(self._seg_a[live], self._seg_b[live]) / self.GRID).astype(np.int64)
        ny = c1[:, 1] - c0[:, 1] + 1
        n = (c1[:, 0] - c0[:, 0] + 1) * ny
        seg = np.repeat(np.arange(len(n), dtype=np.int64), n)
        k = np.arange(len(seg), dtype=np.int64) - np.repeat(np.cumsum(n) - n, n)
        cx = c0[seg, 0] + k // ny[seg]
        cy = c0[seg, 1] + k % ny[seg]
        order = np.lexsort((seg, cy, cx))
        seg, cx, cy = live[seg[order]], cx[order], cy[order]   # back to the arrays' own indices
        cut = np.flatnonzero((np.diff(cx) != 0) | (np.diff(cy) != 0)) + 1
        starts = np.concatenate(([0], cut)).tolist()
        ends = [*cut.tolist(), len(seg)]
        self._seg_grid = {(x, y): seg[a:b] for x, y, a, b
                          in zip(cx[starts].tolist(), cy[starts].tolist(), starts, ends, strict=True)} if len(seg) else {}
        return self._seg_grid

    def nearest_at_level(self, x: float, y: float, ele: float, radius: float) -> float | None:
        """How far a scene point is from the nearest contour at ``ele``, in
        scene units, if one is within ``radius``; None if not (#207).

        Asked on every move of the mouse while drawing, so by the grid a ring
        of cells at a time, outwards: a segment not in any cell seen yet lies
        wholly outside them, at least ``k`` cells off after ring ``k``, so the
        search stops once the nearest found is nearer than that. A box over
        the whole radius was every segment on a large set - five kilometres
        is some three hundred cells - and on roantra's 1.2 million that is
        tens of milliseconds a move."""
        self._ensure_arrays()
        grid = self._segment_grid()
        if not grid:
            return None
        cx, cy = math.floor(x / self.GRID), math.floor(y / self.GRID)
        # past the furthest cell holding anything there is nothing to find:
        # read off the grid only for a radius too far to walk out to - an
        # infinite one - as it is every cell, and this is every mouse move
        last = radius / self.GRID
        if last > 1000:
            xs, ys = [c[0] for c in grid], [c[1] for c in grid]
            last = max(abs(cx - min(xs)), abs(cx - max(xs)), abs(cy - min(ys)), abs(cy - max(ys)))
        best, k = math.inf, 0
        while True:
            if k == 0:
                cells = [(cx, cy)]
            else:
                cells = [(cx + i, cy - k) for i in range(-k, k + 1)] + [(cx + i, cy + k) for i in range(-k, k + 1)] \
                    + [(cx - k, cy + j) for j in range(-k + 1, k)] + [(cx + k, cy + j) for j in range(-k + 1, k)]
            parts = [grid[c] for c in cells if c in grid]
            if parts:
                cand = np.concatenate(parts)
                # a level is the same level within a micrometre: both are read from
                # ele tags or stepped along a ladder, format_ele's millimetres apart
                cand = cand[np.abs(self._seg_ele[cand] - ele) < 1e-6]
                if len(cand):
                    _t, dist = geometry.nearest_point_on_segments((x, y), self._seg_a[cand], self._seg_b[cand])
                    best = min(best, float(dist.min()))
            if best <= k * self.GRID or k * self.GRID >= radius or k >= last:
                break
            k += 1
        return best if best <= radius else None

    def _graded_index(self):
        """What ``crossings_of`` asks of every contour, built once per build
        of the arrays rather than on every call: the segments by grid cell, and
        the contour vertices by node.

        G6d-2 asks for the crossings of every way in a river network, and the
        gobras set's largest is 422 ways. Asked of the arrays directly it was
        7.3 s - 17 ms a way, most of it two things repeated per call: a
        rectangle test over every contour segment in the set, and a scan of
        every contour way, building a set of its nodes, for the ones a river
        shares. Neither changes until an edit does, and an edit is what makes
        the arrays stale, so the index is dropped with them.
        """
        self._ensure_arrays()
        if self._grade_index is not None:
            return self._grade_index
        grid = self._segment_grid()
        vertices = {}
        for g in self._ways:
            if g is None:
                continue                         # emptied by _patch_arrays
            for r in g.refs:
                vertices.setdefault((g.square.name, r), float(g.ele))
        self._grade_index = (grid, vertices)
        return self._grade_index

    def crossings_of(self, square: Square, way: Way) -> list[tuple[float, float]]:
        """Where contours cross a way, as (metres along it, elevation) - G6b.

        Against every contour in the working set, not the way's own square:
        a river near a degree line crosses the contours its neighbour holds.
        A crossing is a proper one, or a node the way shares with a contour -
        a contour snapped to a river, which ``geometry.crossings`` counts as a
        touch and not a crossing, but is the clearest crossing there is.
        Shared nodes are looked for in the way's own square only, and that is
        not a gap: a node id belongs to one square's file, and a -5 there is
        not the -5 next door, so a contour held next door cannot share one.
        """
        refs, dist = self.along(square, way)
        if len(refs) < 2:
            return []
        self._ensure_arrays()
        grid, vertices = self._graded_index()
        if not len(self._seg_ele):
            return []
        nodes = square.nodes
        pts = m.lonlat_to_scene_array([nodes[r].lon for r in refs], [nodes[r].lat for r in refs])
        out = []
        for k in range(len(pts) - 1):
            p, q = pts[k], pts[k + 1]
            x0, y0 = np.floor(np.minimum(p, q) / self.GRID).astype(np.int64)
            x1, y1 = np.floor(np.maximum(p, q) / self.GRID).astype(np.int64)
            parts = [grid[(cx, cy)] for cx in range(x0, x1 + 1) for cy in range(y0, y1 + 1)
                     if (cx, cy) in grid]
            if not parts:
                continue
            cand = np.unique(np.concatenate(parts)) if len(parts) > 1 else parts[0]
            a, b = self._seg_a[cand], self._seg_b[cand]
            hit = geometry.crossings(p, q, a, b)
            if hit.any():
                t = geometry.crossing_t(p, q, a[hit], b[hit])
                step = dist[k + 1] - dist[k]
                out.extend((dist[k] + float(tt) * step, float(e))
                           for tt, e in zip(t, self._seg_ele[cand][hit], strict=True)
                           if not np.isnan(tt))
        for i, r in enumerate(refs):
            e = vertices.get((square.name, r))
            if e is not None:
                out.append((dist[i], e))
        return sorted(set(out))

    def outlet(self, square: Square, feature) -> tuple[float, str, float | None] | None:
        """A still body's level - G6b, the batch grader's rule made per lake,
        and corrected for being per lake.

        Two candidates. **The outlet**: a river only descends, so the lowest
        level on a waterway's points inside the body, or on its shore, is where
        water leaves it - graded or set by hand, since a level a mapper put on
        a river is a level on the river. **The rim**: the lowest contour its shore crosses,
        which is where it would spill - so a ceiling on the level.

        The batch grader takes the outlet when there is one and the rim
        otherwise, which is right there because it grades every river at once:
        the outflow is always among them, and always lowest. The editor grades
        one river at a time, and with only the inflow graded the "outlet" is
        where water comes in - on the gobras set, Lake Therran came out 10 m
        above the 15 m contour crossing its own shore. So the level is the
        lower of the two: the outlet whenever it is truly that, as in the
        batch, and never above the spill.

        Answers (level, which candidate it is, the other candidate when that
        was higher), or None when there is neither.
        """
        if isinstance(feature, Relation):
            key = (square.name, 'rel', feature.id)
            rings = [square.ways[mem.ref] for mem in feature.members
                     if mem.type == 'way' and mem.ref in square.ways]
        else:
            key = (square.name, 'way', feature.id)
            rings = [feature]
        fill = self.water_fills.get(key)
        shore = {r for ring in rings for r in ring.refs}
        out = None
        for spot in self.spots.values():
            if not spot.on_water:
                continue
            on_shore = spot.square is square and spot.node_id in shore
            if on_shore or (fill is not None and fill.path.contains(QPointF(spot.x, spot.y))):
                if out is None or spot.ele < out:
                    out = spot.ele
        rim_values = [e for ring in rings for _, e in self.crossings_of(square, ring)]
        rim = min(rim_values) if rim_values else None
        if out is None and rim is None:
            return None
        if rim is None or (out is not None and out <= rim):
            return out, 'outlet', None
        return rim, 'rim', out

    def _text_path(self, text: str, font: QFont) -> QPainterPath:
        """The outline of a label's text, centred on the origin, kept.

        ``addText`` turns a string into glyph outlines, and there are only as
        many distinct strings as there are elevations - 72 on the gobras 3x3
        against 86 labels in one window of it, the same ones again on every
        repaint. The font and the centring depend on nothing else, so the path
        is built once per string.

        Keyed on the string *and the font*. ``FONT_PT`` is a module constant,
        but ``QFont()`` is not: it resolves to the application's default
        family, which a theme or a display can change under a running editor,
        and an outline cached before that would be served after it with no way
        to evict it - the cache is deliberately not cleared between working
        sets. ``QFont.key()`` is what makes that impossible rather than
        unlikely.

        The zoom is not in the key and does not need to be: the path is built
        at one size and ``_paint_labels`` scales the *painter* by the
        reciprocal of the view's scale, so one outline is right at every
        zoom.

        Worth less than it looks: labels went from 9.2 ms of a zoom-13 repaint
        to 7.3, not to nothing. Building the outline is the smaller half of
        drawing a label; the larger is stroking a three-wide halo around it and
        then filling it, and that is per label wherever the path came from.
        """
        key = (text, font.key())
        path = self._text.get(key)
        if path is None:
            path = QPainterPath()
            path.addText(QPointF(0, 0), font, text)
            box = path.boundingRect()
            path.translate(-box.width() / 2, box.height() / 2 - 1)
            self._text[key] = path
        return path

    def _paint_labels(self, painter: QPainter, rect: QRectF, scale: float, zoom: float):
        # one font per paint, not one per label: it is the cache's key as well
        # as what builds the outline
        style = self.label_style
        font = style.font()
        halo = QPen(QColor(255, 255, 255, 220), 3.0)
        halo.setCosmetic(True)
        # tested in Python, not by a QPointF and rect.contains each: every Qt
        # call hands the GIL to a worker that wants it, and sixteen thousand
        # labels on roantra, none drawn at zoom 9, made a startup paint 2 s
        x0, y0, x1, y1 = rect.left(), rect.top(), rect.right(), rect.bottom()
        every = zoom >= ZOOM_ALL
        for lab in self.labels:
            if lab.length * scale < MIN_LABEL_PX or not (x0 <= lab.x <= x1 and y0 <= lab.y <= y1):
                continue
            if not every and not self.is_index(lab.ele):
                continue
            tp = self._text_path(f'{lab.ele:g}', font)
            painter.save()
            painter.translate(lab.x, lab.y)
            painter.rotate(lab.angle)
            painter.scale(1.0 / scale, 1.0 / scale)      # pixels, whatever the zoom
            if style.box:
                labels_style.box_behind(painter, tp.boundingRect())
            else:
                painter.setPen(halo)
                painter.drawPath(tp)
            painter.fillPath(tp, self.colour(lab.ele).darker(130))
            painter.restore()
            self.drawn_labels += 1
