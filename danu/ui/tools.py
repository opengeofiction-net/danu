"""The drawing tools - R13, R15, R16 and R17 on screen.

Two tools over the map. **Draw** puts down a contour at the active elevation
one click at a time, continues an existing one when the first click lands on
its end, and snaps to the nodes of contours and coastlines within reach.
**Select** picks a node or a way, drags a node, inserts one with a double
click on a segment, and deletes with the key. Every change is a command from
``danu.core.edits`` on one history over the working set, so undo and redo
walk back through drawing and selecting alike.

Crossing (R16) is warned live - the rubber band turns red and the status line
says which contour - and refused on the click. A node snapped from another
square is a position, not a shared node: each square is its own file and a
way cannot reference a node in another.

The tools hold state and issue commands; the ``EditOverlay`` draws the rubber
band, the snap mark and the selection; the window owns the menu.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from itertools import pairwise

import numpy as np
from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QGraphicsItem

from ..checks import landforms as checks_landforms
from ..checks import loops
from ..checks.files import API_LIMIT
from ..core import crossfix, edits, geometry, profile
from ..core.chains import LINE_KINDS, Chain, Link, Network, component, free_end_side, node_key
from ..core.ladder import format_ele
from ..core.square import Relation, Square, SquareName, Way, WorkingSet, flat_tags, is_coastline, parse_ele
from ..surface import cliff, held
from ..water import burn, coastfit, contradict, flatten, lassofit
from ..water.overpass import flows
from . import labels
from . import mercator as m
from .contours import ContourLayer, landform_kind, water_feature, water_tags
from .mapview import MapView, update_around, view_scale, visible_rect
from .mapview import box as _bbox

# what the landform tool draws (#191), in the order its menu lists them: the
# lines, the cliffs, the areas - those closed as rings
LANDFORM_TOOL_KINDS = ('ridge', 'arete', 'valley', 'gully', 'gorge', 'cliff', 'earth_bank', 'dry_lake', 'plateau')
AREA_KINDS = ('dry_lake', 'plateau')
# the tools that draw lines, alike: a contour, and a landform (#191)
DRAWING = ('draw', 'landform')


def _named(way) -> str:
    """A line, said: the ridge, the 120 m contour (#191)."""
    kind = landform_kind(way.tags)
    if kind is not None:
        return f'the {kind.replace("_", " ")}'
    return f'the {format_ele(way.ele)} m contour' if way.ele is not None else 'the way'


def _a(kind: str) -> str:
    """A landform kind with its article: a ridge, an arete."""
    said = kind.replace('_', ' ')
    return f'{"an" if said[0] in "aeiou" else "a"} {said}'


SNAP_PX = 10.0                  # a node this close is the one meant
FINISH_PX = 24.0                # and this close, when a redraw is being finished on its contour
PICK_PX = 8.0                   # a way this close is the one meant
DRAG_PX = 3.0                   # a press that moves less is a click
# a click again this near the last is the next thing there: a click meant for
# the same spot drifts by several pixels, and within a pick's reach the same
# things are under it
CYCLE_PX = 8.0
FAST_PX = 4.0                   # a held button that travels this far is drawing, not clicking
SIMPLIFY_PX = 2.0               # a fast-drawn stroke is simplified to within this of itself on release
MARQUEE_PX = 3.0                # a lasso takes a point each time the cursor has gone this far


def _inside(xy: np.ndarray, poly: np.ndarray) -> np.ndarray:
    """Which of the points ``xy`` (n by 2) lie inside the polygon - even-odd,
    so a lasso drawn over itself picks what it went round once. Edge by edge,
    every point at a time: a lasso has hundreds of edges, a square tens of
    thousands of nodes."""
    x, y = xy[:, 0], xy[:, 1]
    inside = np.zeros(len(xy), dtype=bool)
    xj, yj = poly[-1]
    for xi, yi in poly:
        if yi != yj:
            crosses = (yi > y) != (yj > y)
            inside ^= crosses & (x < (xj - xi) * (y - yi) / (yj - yi) + xi)
        xj, yj = xi, yi
    return inside


def _transform_of(kind: str, start, end, pivot):
    """A drag from ``start`` to ``end`` as a function of a scene point: moved
    by it, turned about the pivot by the angle it swept, or scaled about the
    pivot by how much farther from it, or nearer, it ended (#201)."""
    sx, sy = start; ex, ey = end; px, py = pivot
    if kind == 'move':
        dx, dy = ex - sx, ey - sy
        return lambda x, y: (x + dx, y + dy)
    if kind == 'rotate':
        a = math.atan2(ey - py, ex - px) - math.atan2(sy - py, sx - px)
        c, s = math.cos(a), math.sin(a)
        return lambda x, y: (px + (x - px) * c - (y - py) * s, py + (x - px) * s + (y - py) * c)
    k = max(0.01, math.hypot(ex - px, ey - py) / max(1e-9, math.hypot(sx - px, sy - py)))
    return lambda x, y: (px + (x - px) * k, py + (y - py) * k)


_KEYS = {Qt.Key.Key_Shift: Qt.KeyboardModifier.ShiftModifier, Qt.Key.Key_Control: Qt.KeyboardModifier.ControlModifier,
         Qt.Key.Key_Alt: Qt.KeyboardModifier.AltModifier, Qt.Key.Key_Meta: Qt.KeyboardModifier.MetaModifier}
_VERBS = {'move': 'moved', 'rotate': 'turned', 'scale': 'scaled'}


def _kind_of(mods) -> str | None:
    """What a drag from a picked node does with these keys held, as JOSM
    has it: nothing held moves, shift and ctrl turn, ctrl and alt scale."""
    C, S, A = (Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.ShiftModifier,
               Qt.KeyboardModifier.AltModifier)
    held = mods & (C | S | A)
    return 'move' if not held else 'rotate' if held == (C | S) else 'scale' if held == (C | A) else None


def _whole_kind(mods) -> str | None:
    """What a shift-drag of a contour does with these keys held. Shift is
    the press, the whole line, so it is not read: ctrl turns, ctrl and alt
    scale - shift and ctrl, shift, ctrl and alt as the mapper holds them.
    Shift let go mid-drag changes nothing."""
    C, A = Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.AltModifier
    held = mods & (C | A)
    return 'move' if not held else 'rotate' if held == C else 'scale' if held == (C | A) else None


_ROTATE_CURSOR = None


def _cursor(kind: str | None) -> QCursor:
    """The pointer for a transform: four arrows to move, a turning arrow to
    turn - Qt has none, so it is drawn - and a corner's to scale."""
    global _ROTATE_CURSOR
    if kind == 'move':
        return QCursor(Qt.CursorShape.SizeAllCursor)
    if kind == 'scale':
        return QCursor(Qt.CursorShape.SizeFDiagCursor)
    if kind == 'join':
        return QCursor(Qt.CursorShape.DragLinkCursor)
    if kind == 'rotate':
        if _ROTATE_CURSOR is None:
            pix = QPixmap(24, 24)
            pix.fill(Qt.GlobalColor.transparent)
            p = QPainter(pix)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            for colour, width in ((Qt.GlobalColor.white, 4.0), (Qt.GlobalColor.black, 2.0)):
                pen = QPen(colour, width); pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                p.drawArc(QRectF(4, 4, 16, 16), 90 * 16, 270 * 16)        # three quarters round
                p.drawLine(QPointF(12, 4), QPointF(16, 1))                # the arrow's head, at the top
                p.drawLine(QPointF(12, 4), QPointF(16, 7))
            p.end()
            _ROTATE_CURSOR = QCursor(pix, 12, 12)
        return _ROTATE_CURSOR
    return QCursor(Qt.CursorShape.ArrowCursor)


def _middle(points: dict) -> tuple[float, float]:
    """The middle of the box round some scene points: what a turn or a
    scale goes about."""
    xy = np.array(list(points.values()))
    return tuple((xy.min(axis=0) + xy.max(axis=0)) / 2)


def _transformed(kind: str, start, end, pivot) -> tuple[str, str]:
    """How a transform is said: the verb, and by how much."""
    sx, sy = start; ex, ey = end; px, py = pivot
    if kind == 'move':
        (lon0, lat0), (lon1, lat1) = m.scene_to_lonlat(sx, sy), m.scene_to_lonlat(ex, ey)
        metres = math.hypot((lon1 - lon0) * 111320 * math.cos(math.radians(lat0)), (lat1 - lat0) * 110540)
        return 'moved', f'{metres:,.0f} m'
    if kind == 'rotate':
        a = math.degrees(math.atan2(ey - py, ex - px) - math.atan2(sy - py, sx - px))
        a = (a + 180) % 360 - 180
        # the scene's y runs down, so a positive angle there is clockwise on the map
        return 'turned', f'{abs(a):.0f}° {"clockwise" if a > 0 else "anticlockwise"}'
    k = max(0.01, math.hypot(ex - px, ey - py) / max(1e-9, math.hypot(sx - px, sy - py)))
    return 'scaled', f'×{k:.2f}'


@dataclass
class Selection:
    """What is selected: a way, a node of one, a spot height, or a relation.

    A spot height is the one with no way, since it belongs to none - so every
    reader of ``way`` has to ask, and ``spot`` is the question. That is the
    whole of what R36 costs the selection: a node that is its own constraint
    rather than a vertex of something."""
    square: Square
    way: Way | None
    node: int | None = None
    # a relation, chosen from the gone-from-upstream dock - G5c. A lake is a
    # relation and not one of its rings, and deleting it has to mean the lake.
    # Nothing on the map selects one: a click lands on a line, and which of
    # the relations naming that line was meant is not something a click says
    relation: Relation | None = None

    @property
    def spot(self) -> bool:
        """A node selected with no way around it.

        Which is a spot height by convention rather than by construction: it
        answers *is there no way, but a node* and is read as *is this a spot
        height*. A relation selection is the other way-less case - G5c's, from
        the gone dock - and it says what it is, as this asked a third case to:
        ``relation`` is set and ``node`` is not, so this stays False for it.
        Readers that act on a selection ask ``relation`` first.
        """
        return self.way is None and self.node is not None


@dataclass(frozen=True)
class Issue:
    """One thing a grade found and says - G6d-3: a span it left ungraded,
    or a gap it walked across. Each has its place, so the panel's list and
    the profile can take the map to it rather than leave a mapper to search
    for a coordinate."""
    kind: str                 # 'side', 'gap', 'climb', 'steep', 'unburned' or 'narrower'
    text: str
    path: tuple               # scene points: the span, or the one point of a gap
    span: tuple | None = None  # (d0, d1) along the profile, when on the stem it shows
    river: tuple | None = None  # a climb's: its stem, scene points, for the burn (G7b)


ISSUE_ORDER = {'side': 0, 'gap': 1, 'climb': 2, 'steep': 3, 'unburned': 4, 'narrower': 5}
# said when a flattened lake's new level is carried to its outline; its
# contours were clipped against the old one
_FOLLOW = ' - its outline follows; F flattens it again to redo its contours'
# on the map, and lighter in the profile: a climb is a fault, red
# a level a contour beside it contradicts (G7c) is a fault too, orange
ISSUE_PEN = {'climb': QColor(200, 30, 30, 200), 'steep': QColor(230, 120, 0, 220)}


def _path(points) -> QPainterPath:
    path = QPainterPath(QPointF(*points[0]))
    for pt in points[1:]:
        path.lineTo(*pt)
    return path


# a proposal's lines, bold on a white casing so they stand off the contours
# under them: what goes red and dashed, what is laid green; and each place a
# proposal lists that has no pen of its own, ringed
_GONE = QColor(215, 20, 20)
_LAID = QColor(0, 150, 70)
_PLACE = QColor(220, 0, 130)


def _paint_bold(painter: QPainter, runs, colour: QColor, width: float, style=Qt.PenStyle.SolidLine) -> None:
    casing = QPen(QColor(255, 255, 255, 220), width + 3.0)
    casing.setCosmetic(True)
    pen = QPen(colour, width)
    pen.setCosmetic(True)
    pen.setStyle(style)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    paths = [_path(run) for run in runs or () if len(run) >= 2]
    for p in (casing, pen):
        painter.setPen(p)
        for path in paths:
            painter.drawPath(path)


def _paint_lasso(painter: QPainter, ring) -> None:
    """A lasso a fit works inside: wide, dashed, orange - drawn from the
    moment Shift+K is pressed until the proposal is let go."""
    if len(ring) < 3:
        return
    path = _path(ring)
    path.closeSubpath()
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for pen in (QPen(QColor(255, 255, 255, 220), 7.0), QPen(QColor(255, 120, 0, 240), 4.0, Qt.PenStyle.DashLine)):
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.drawPath(path)


def _point_at(scene, dist, d):
    """The scene point ``d`` metres along a run of points."""
    for (a, da), (b, db) in pairwise(zip(scene, dist, strict=True)):
        if da <= d <= db:
            t = 0.0 if db == da else (d - da) / (db - da)
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
    return scene[0] if d <= dist[0] else scene[-1]


def span_issues(label, scene, dist, rejected, shown) -> list:
    """The spans a grade left ungraded: each a climb, the contours and the
    river disagreeing - a fault in one or the other."""
    out = []
    stem = tuple(tuple(p) for p in scene)
    for d0, d1, e0, e1 in rejected:
        run = [_point_at(scene, dist, d0)]
        run += [pt for pt, x in zip(scene, dist, strict=True) if d0 < x < d1]
        run.append(_point_at(scene, dist, d1))
        lo, hi = min(e0, e1), max(e0, e1)
        text = (f'{label}: the contours climb from {lo:g} to {hi:g} m going downstream '
                '- left ungraded')
        out.append(Issue('climb', text, tuple(run), (d0, d1) if shown else None, stem))
    return out


def steep_issues(label, scene, dist, found, shown) -> list:
    """Where a contour beside the river contradicts its level - G7c: each
    stretch of river, said with the worst of it."""
    out = []
    for c in found:
        run = [_point_at(scene, dist, c.d0)]
        run += [pt for pt, x in zip(scene, dist, strict=True) if c.d0 < x < c.d1]
        run.append(_point_at(scene, dist, c.d1))
        way = 'above' if c.diff > 0 else 'below'
        text = (f'{label}: the {c.ele:g} m contour comes {c.apart_m:.0f} m from it, '
                f'up to {abs(c.diff):.0f} m {way} its level, {c.level:g} m there - a cell apart; '
                'move the contour or fix the level')
        # one above the river's level is set back from it by B, as a climb's
        # run is; one below is the level's to fix
        out.append(Issue('steep', text, tuple(run), (c.d0, c.d1) if shown else None,
                         tuple(tuple(p) for p in scene) if c.diff > 0 else None))
    return out


MOUTH_M = 50.0             # a river's end this near a coastline or a lake's shore reaches it


def _shores(ws) -> list:
    """The water a river's end may reach, with its level: every coastline of
    the set at 0 m, and every lake with a level set - a closed water way's,
    or a water relation's on its member ways - as (west, south, east, north,
    points, level, closed)."""
    out = []

    def add(q, w, level):
        pts = np.array([(q.nodes[x].lon, q.nodes[x].lat) for x in w.refs if x in q.nodes])
        if len(pts) >= 2:
            out.append((*pts.min(0), *pts.max(0), pts, level, w.refs[0] == w.refs[-1]))
    for q in ws.squares.values():
        for w in q.ways.values():
            if is_coastline(w):
                add(q, w, 0.0)
            elif w.tags.get('natural') == 'water' and w.refs and w.refs[0] == w.refs[-1]:
                level = parse_ele(w.tags.get('ele'))
                if level is not None:
                    add(q, w, level)
        for rel in q.relations.values():
            level = parse_ele(rel.tags.get('ele'))
            if rel.tags.get('natural') != 'water' or level is None:
                continue
            for mb in rel.members:
                if mb.type == 'way' and mb.ref in q.ways:
                    add(q, q.ways[mb.ref], level)
    return out


def _water_ends(shores, seq, dist) -> list:
    """Where a river's vertices (square, node id) end at water with a known
    level, as (distance along, level): each end within MOUTH_M of a
    coastline, 0 m - the build holds it at sea level - or of a lake's shore,
    or inside it, at the lake's level."""
    if len(seq) < 2:
        return []
    out = {}
    for pos in (0, -1):
        sq, r = seq[pos]
        n = sq.nodes.get(r)
        if n is None:
            continue
        kx = 111320.0 * math.cos(math.radians(n.lat))
        pad = MOUTH_M / 110540.0 * 2
        for w_, s_, e_, n_, pts, level, closed in shores:
            if not (w_ - pad <= n.lon <= e_ + pad and s_ - pad <= n.lat <= n_ + pad):
                continue
            xy = (pts - (n.lon, n.lat)) * (kx, 110540.0)
            _, gap = geometry.nearest_point_on_segments((0.0, 0.0), xy[:-1], xy[1:])
            if gap.min() <= MOUTH_M or (closed and _holds_origin(xy)):
                out[dist[pos]] = level
                break
    return sorted(out.items())


def _holds_origin(xy) -> bool:
    """Whether the origin is inside a closed ring of points."""
    x0, y0, x1, y1 = xy[:-1, 0], xy[:-1, 1], xy[1:, 0], xy[1:, 1]
    up = (y0 > 0) != (y1 > 0)
    with np.errstate(divide='ignore', invalid='ignore'):
        x = x0 + (0 - y0) * (x1 - x0) / (y1 - y0)
    return bool(np.count_nonzero(up & (x > 0)) % 2)


def _with_ends(known, ends) -> list:
    """The levels known along a river, with each water end's - in place of
    anything else said at the same place."""
    return sorted({(d, e) for d, e in known if not any(abs(d - d_) < 1e-6 for d_, _ in ends)}
                  | set(ends))


def _burnable(issue) -> bool:
    """A climb, or a contour crowding the river above its level: B's."""
    return issue is not None and issue.kind in ('climb', 'steep') and bool(issue.river)


def steep_part(n: int) -> str:
    return (f'{n} place{"s" * (n != 1)} where a contour within {contradict.CELL_M:g} m is over '
            f'{contradict.LIMIT_M:g} m off its level')


def gap_issue(kind, label, gap_m, lon, lat) -> Issue:
    """A gap walked across - ``side`` for a tributary short of its river's
    side, ``gap`` for one between two ways end to end."""
    if kind == 'side':
        what = ('ends on its river without a node they share' if gap_m < 0.05
                else f'stops {gap_m:g} m short of the river it joins')
    else:
        what = ('two nodes on one spot between its ways, not merged' if gap_m < 0.05
                else f'a {gap_m:g} m gap between its ways')
    return Issue(kind, f'{label}: {what}, at {lat:.5f}, {lon:.5f} - a mapping error, '
                 'to join upstream', (m.lonlat_to_scene(lon, lat),))


@dataclass
class Proposal:
    """A grade worked out and not yet applied - G6b. R24 asks for an
    elevation "from the contours it touches", and the spec for it shown
    before it lands: this is what is shown, and Accept is one step.

    Dropped by any edit and by any change of selection: it was worked out
    against the square as it was, for the feature that was selected.
    """
    square: Square
    feature: object                       # the Way or Relation it is for
    # what Accept does, as one step: a lake's, which is in one square. A
    # river's is ``steps`` below, since a chain may span squares - a proposal
    # carries one or the other, never both
    command: object
    summary: str
    # a river's profile, for the panel to draw - metres along it, and per
    # vertex the level proposed and the level it has now
    dist: list | None = None
    levels: list | None = None
    current: list | None = None
    known: list | None = None             # (metres, contour) where one crosses
    rejected: list | None = None          # (d0, d1, e0, e1) spans left ungraded
    # for the map: each proposed level at its place, and each rejected span
    preview: list | None = None
    # what the grade found and says, each with its place: spans left ungraded,
    # gaps walked across - for the panel's list and the map (G6d-3)
    issues: list | None = None
    # a chain's (G6d): what Accept does when the grade spans squares - one
    # step on the history across them - and the ways of the chain and the gaps
    # it was walked across, for the map
    steps: list | None = None
    chain_paths: list | None = None
    # a flatten's (G7a): the contours it takes out of the water and back from
    # its shore, as scene runs, and how far it draws the contours back
    removed: list | None = None
    pull_back_m: float | None = None      # the strength the proposal was made at
    # what kind of proposal it is, and the strength's name in the panel; and
    # a burn's (G7b): the lines it draws and the pieces it drops
    kind: str = 'grade'
    strength_label: str | None = None
    added: list | None = None
    dropped: list | None = None
    joins: list | None = None             # (scene x, y, gap metres)
    # a lasso fit's: the lasso, then the area inside it fitted, as scene rings
    outline: list | None = None

    @property
    def acceptable(self) -> bool:
        return self.command is not None or bool(self.steps)


class EditController(QObject):
    """The tools, the history and the selection, over one working set."""

    edited = Signal()                # after any command, undo or redo
    editedWays = Signal(object, object, object)   # and which ways and spot heights, in which
                                                  # square, for the preview
    message = Signal(str)            # for the status line
    toolChanged = Signal(str)
    landformKindChanged = Signal(str)
    # whenever the selection is set, to anything - the selection panel's cue.
    # Emitted on every assignment rather than on a change, because telling a
    # change means comparing Selections, and a Selection's dataclass equality
    # compares its Square, which is every node and way in it
    selectionChanged = Signal()
    stepped = Signal(str, object)    # 'did', 'undid' or 'redid', and the step's (square, command) pairs - H4c
    proposalChanged = Signal()       # a grade proposed, accepted or dropped
    placeAsked = Signal(float, float, float, float)   # west, south, east, north: show it
    flattened = Signal(object, object)                # square, lake: a flatten accepted

    def __init__(self, view: MapView, layer: ContourLayer, elevation, parent=None):
        super().__init__(parent)
        self.view, self.layer, self.elevation = view, layer, elevation
        self.history = edits.SetUndoStack()
        self.working_set: WorkingSet | None = None
        self.overlay = EditOverlay(self)
        view.scene().addItem(self.overlay)
        self.tool = 'select'
        self._selection: Selection | None = None
        # the other contour of a same-level touch chosen in the Validation
        # panel, its way id: E absorbs the pair with nothing lassoed
        self.partner: int | None = None
        self.proposal: Proposal | None = None
        self.focused_issue: Issue | None = None   # the one the map was last taken to
        self.finding_at: tuple | None = None      # (square, way, lon, lat): a Validation row's place
        self.pull_back_m = flatten.PULL_BACK_M        # how far a flatten draws contours back
        self.setback_m = burn.SETBACK_M               # a burn's setback per contour step
        self.push_m = crossfix.PUSH_M                 # how far a crossing contour is pushed back
        # where a long job runs: the window gives its pool; here, on the spot
        self.runner = lambda job: job.run()
        self._burn_job: list | None = None            # what the last burn was asked to burn
        self._last_grade: str | None = None           # 'chain' or 'network': what G last did
        # where contours cross, for the map to mark while the Validation panel is
        # open (G8a): scene points, and those of the row chosen
        self.marks: list = []
        self.marks_focus: list = []
        # a proposal is of the square as it was and the feature then selected
        self.selectionChanged.connect(self._drop_proposal)
        self.edited.connect(self._drop_proposal)
        # drawing
        self.drawing: tuple[Square, int, bool] | None = None      # square, way id, at the end
        # what the landform tool draws (#191): a natural=* of LANDFORM_TOOL_KINDS
        self.landform_kind = 'ridge'
        self.pending: tuple[Square, int | None, tuple[float, float]] | None = None   # first click
        self.cursor: tuple[float, float] | None = None           # scene
        self.snap: tuple[Square, int, float, float] | None = None  # square, node, x, y
        self.crossing: list = []
        # a fast draw: the button held and dragged
        self._stroke: list[tuple[float, float]] | None = None
        # how the distance from the last node is written by the pointer: Preferences › Labels
        self.distance_style = labels.default('distance')
        self._press_added = False            # the press put a node down that a dropped stroke should take back
        # the contour a redraw began on, whose crossings do not block: the
        # stretch being redrawn goes when the new one lands, so a line that
        # cuts across a wiggle is refused on what results, not on every click
        self.redraw_origin: tuple[Square, int] | None = None
        # dragging a node
        self._press: QPointF | None = None
        self._drag: tuple[Square, int, tuple[float, float]] | None = None    # square, node, before (lon, lat)
        self._dragged = False
        self._cycle = None                   # (where, what was there, which) of the last click
        # carrying a whole contour - shift and drag (G8b): square, way, the
        # kind of drag, where it began, its pivot, what the drag did before
        # the keys last changed (a function of a scene point), and the kinds
        # it has been; and the contour as it would be, in scene points
        self._carry: tuple | None = None
        # where a node dragged with ctrl would join or merge if let go here:
        # (square, the other way, the end it joins or None for a merge)
        self.drop_target: tuple | None = None
        self._aim_memo: tuple = (None, {})       # the drag asked of, and what was found
        self.ghost: list | None = None
        # many nodes picked at once (#201): by square, the node ids - on
        # contours, rivers, coastlines, and spot heights - beside the one
        # selection, which picking clears and which clears it. A lasso or a
        # rectangle being drawn: shape, what it does, the points so far
        self.picked: dict = {}
        # the lasso or rectangle that picked them, as (lon, lat) - when one
        # did, alone: Shift+K fits the coast inside it. Shift or ctrl adding
        # to it or taking away leaves no one shape, and drops it
        self.lasso: list | None = None
        # where a fit is being worked out: the lasso, as scene points, drawn
        # until the proposal comes - so what it operates on shows at once
        self.fit_cue: list | None = None
        self.marquee: tuple[str, str, list[QPointF]] | None = None
        # what a lasso picks: 'all', or only nodes on contours at the active
        # elevation, or in a range - (kind, from, to); the panel sets it
        self.pick_filter: tuple[str, float, float] = ('all', 0.0, 0.0)
        # what is picked being moved, turned or scaled (#201): the kind now,
        # where it began, the pivot, every picked node's scene point when it
        # began, those when the drag began, and the kinds the drag has been -
        # keys pressed or let go mid-drag change it, as JOSM's; and the picked
        # as they would be, while the button is held
        self._transform: tuple | None = None
        self.pointer: str | None = None       # which transform the pointer says
        self.transform_ghost: dict | None = None
        self.measure = None                  # H3b's tool, the window's to give
        view.tool = self
        # the left button selects in every tool now; the right moves the map,
        # and a trackpad's two fingers on macOS
        view.setDragMode(MapView.DragMode.NoDrag)

    @property
    def selection(self) -> Selection | None:
        return self._selection

    @selection.setter
    def selection(self, value: Selection | None) -> None:
        # a property so that the twenty-odd places that set it say so without
        # each having to remember to
        self._selection = value
        self.partner = None                      # a touch's other contour, for E: this selection's alone
        self.finding_at = None                   # a Validation row's place: its selection's alone
        if value is not None:
            self.picked = {}                     # one thing selected, or many: not both
            self.lasso = None
        self.selectionChanged.emit()

    def set_picked(self, picked: dict, lasso: list | None = None) -> None:
        """Many nodes picked, by square name: the one selection goes.
        ``lasso`` the shape that picked them, as (lon, lat), if one did."""
        self.picked = {name: set(ids) for name, ids in picked.items() if ids}
        self.lasso = lasso if self.picked else None
        if self.picked:
            self._selection = None
        self.selectionChanged.emit()
        self.overlay.update()

    def picked_count(self) -> int:
        return sum(len(ids) for ids in self.picked.values())

    # ------------------------------------------------------------ setup
    def set_working_set(self, ws: WorkingSet | None):
        self.working_set = ws
        self.history = edits.SetUndoStack()
        self.selection = None
        self._stop_drawing()
        self.edited.emit()

    def set_tool(self, name: str):
        if name not in ('select', 'draw', 'spot', 'measure', 'landform'):
            raise ValueError(name)
        if name != self.tool:
            self._stop_drawing()
            self._cycle = None                       # a click after another tool's is a first one
            self.tool = name
            self.view.setDragMode(MapView.DragMode.NoDrag)
            if self.measure is not None and name != 'measure' and not self.measure.done:
                # a line half drawn goes; one ended stays, with its profile,
                # measured again as the edits made against it land
                self.measure.clear()
            self.view.viewport().setCursor(Qt.CursorShape.ArrowCursor if name == 'select'
                                           else Qt.CursorShape.CrossCursor)
            self.pointer = None
            self.toolChanged.emit(name)
            self.overlay.update()

    def _px(self, px: float) -> float:
        return px / m.scale_for_zoom(self.view.zoom)

    # ---------------------------------------------------------- history
    def do(self, square: Square, cmd: edits.Command):
        self.history.do(square, cmd)
        self.stepped.emit('did', [(square, cmd)])
        ways, spots = cmd.ways(square), cmd.spots(square)
        self.layer.refresh(square, ways)
        self.layer.refresh_spots(square, spots)
        self.editedWays.emit(square, ways, spots)
        self.edited.emit()
        if self.drawing is not None:
            # the line being drawn is the selection, as a spot height placed
            # is: the panel said what was selected before it was begun
            sq, wid, _ = self.drawing
            if sq is square and wid in square.ways:
                sel = self.selection
                if sel is None or sel.square is not square or sel.way is None or sel.way.id != wid:
                    self.selection = Selection(square, square.ways[wid])

    def undo(self):
        self._history_move(self.history.undo_across(), 'undid')

    def redo(self):
        self._history_move(self.history.redo_across(), 'redid')

    def do_across(self, steps) -> None:
        """A step that spans squares, done forward - the import's path onto
        the history, and the same path back off it that undo takes.

        It used to be written out again in the window, which was the same
        three lines minus ``_after_history_move``. That was harmless while an
        import only added: nothing under the selection could vanish, so there
        was nothing to clear. G5's reconciliation replaces superseded features,
        which means deleting ways, and then the forward path would leave a
        selection pointing at a way no longer in the square while the undo
        path cleared it. One entry point, so the two cannot differ.
        """
        steps = list(steps)
        if not steps:
            return
        self.history.do_across(steps)
        self.stepped.emit('did', steps)
        self._refresh_step(steps)

    def _refresh_step(self, step) -> None:
        for square, cmd in step:
            ways, spots = cmd.ways(square), cmd.spots(square)
            self.layer.refresh(square, ways)
            self.layer.refresh_spots(square, spots)
            self._after_history_move(square, ways, spots)

    def _history_move(self, step, verb: str):
        """One step off the history, or back on, however many squares it
        touched. An import lands in up to nine files at once and comes back
        the same way - R40 asks for one undoable step and this is where that
        stops being one square's business."""
        if not step:
            return
        self.stepped.emit(verb, step)
        self._refresh_step(step)
        self.message.emit(f'{verb} {step[0][1].describe()}')

    def _after_history_move(self, square: Square, ways=(), spots=()):
        if ways or spots:
            self.editedWays.emit(square, ways, spots)
        if self.drawing and (self.drawing[0] is square) and self.drawing[1] not in square.ways:
            self.drawing = None                      # the way being drawn was undone away
        if (self.selection and self.selection.relation is not None
                and self.selection.relation.id not in self.selection.square.relations):
            self.selection = None
        elif self.selection and self.selection.way is not None and self.selection.way.id not in self.selection.square.ways:
            self.selection = None
        elif self.selection and self.selection.node is not None and self.selection.node not in self.selection.square.nodes:
            # a spot height undone away is nothing at all; a node of a way is
            # the way with no node picked
            self.selection = None if self.selection.spot else replace(self.selection, node=None)
        if self.picked and self.working_set is not None:
            kept = {n: {i for i in ids if self.working_set.square(n) is not None and i in self.working_set.square(n).nodes}
                    for n, ids in self.picked.items()}
            if kept != self.picked:
                self.set_picked(kept, self.lasso)    # what an edit took away: the lasso the same
        self.overlay.update()
        self.edited.emit()

    def dirty(self) -> bool:
        return bool(self.history.dirty_squares())

    # ------------------------------------------------------------ events
    # each returns True when it consumed the event
    def mouse_press(self, event, pos: QPointF) -> bool:
        if self.tool == 'measure' and self.measure is not None:
            return self.measure.mouse_press(event, pos)       # H3b: any map, a set or none
        if self.working_set is None:
            return False
        if self.tool in DRAWING:
            if event.button() == Qt.MouseButton.LeftButton:
                added = self._draw_click(pos)
                # if the button stays down and travels, the rest is a stroke
                self._stroke = [(pos.x(), pos.y())] if (self.drawing or self.pending) else None
                self._press_added = added
                return True
            if event.button() == Qt.MouseButton.RightButton:
                self.finish_line()
                return True
            return False
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        if self.tool == 'spot':
            self._place_spot(pos)
            return True
        if self.picked and self._start_transform(event, pos):
            return True
        whole = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if whole and self._on_selected_contour(pos):
            # the contour already selected - from the Validation panel, as a rule
            # - is the one carried, though another runs nearer the press: in
            # a massif's thirty contours a press is near several (G8b)
            sel = self.selection
            self._start_carry(sel.square, sel.way, event.modifiers(), pos)
            self._cycle = None
            return True
        choices = self._choices(pos, whole, event.modifiers())
        if not choices:
            # nothing here: a lasso, or with alt a rectangle, picks the nodes
            # in it - shift adding to what is picked, ctrl taking away (#201).
            # The left button no longer moves the map; the right does
            self._cycle = None
            mods = event.modifiers()
            op = ('remove' if mods & Qt.KeyboardModifier.ControlModifier else
                  'add' if mods & Qt.KeyboardModifier.ShiftModifier else 'set')
            shape = 'rect' if mods & Qt.KeyboardModifier.AltModifier else 'lasso'
            self.marquee = (shape, op, [QPointF(pos)])
            return True
        # a click again where the last was, with nothing dragged between, is
        # the next of what is there - as JOSM's, though JOSM asks for alt
        # the same things there, in whatever order the distances now put
        # them: a click a pixel or two off reorders a recovered copy and the
        # ring it lies on, and paging started again at the first, for ever
        keys = [key for key, _ in choices]
        k = 0
        c = self._cycle
        if c is not None and not self._dragged and set(keys) == set(c[1]) \
                and (pos - c[0]).manhattanLength() <= self._px(CYCLE_PX):
            # the next after the one chosen last, in the order it was chosen in
            want = c[1][(c[2] + 1) % len(c[1])]
            keys = list(c[1])
            choices = sorted(choices, key=lambda kv: keys.index(kv[0]))
            k = keys.index(want)
        self._cycle = (pos, keys, k)
        self._dragged = False
        choices[k][1]()
        if len(choices) > 1:
            self.message.emit(f'{k + 1} of {len(choices)} here - click again for the next')
        self.overlay.update()
        return True

    def _choices(self, pos: QPointF, whole: bool, mods=Qt.KeyboardModifier.NoModifier) -> list:
        """What a click at ``pos`` could mean, in the order it means them,
        each a key and what choosing it does. A spot height first - a few
        pixels across, on ground a contour runs through, so a click that
        could mean either means the small thing; then a node; then the lines,
        contours and rivers, nearest first; then the outlines of water areas,
        last - a stream inside its river area is a click on the stream (the
        review of H6). Shift is the line, not a node or a spot height: a
        contour's nodes are some 87 m apart in Gobras, under the snap radius
        at every zoom that shows a whole contour."""
        out = []
        if not whole:
            hit = self.layer.pick_spot(pos.x(), pos.y(), self._px(SNAP_PX), self.view.zoom)
            if hit is not None:
                out.append((('spot', hit[0].name, hit[1]), lambda h=hit: self._choose_spot(h, pos)))
            node = self.layer.pick_node(pos.x(), pos.y(), self._px(SNAP_PX))
            if node is not None:
                way = self._way_holding(node[0], node[1])
                if way is not None:
                    out.append((('node', node[0].name, node[1]),
                                lambda n=node, w=way: self._choose_node(n, w, pos)))
        tol = self._px(PICK_PX)
        lines = [(d, ('way', sq.name, way.id),
                  lambda sq=sq, way=way: self._choose_contour(sq, way, whole, pos, mods))
                 for sq, way, d in self.layer.pick_lines(pos.x(), pos.y(), tol)]
        outlines = []
        for wet in self.layer.pick_waters(pos.x(), pos.y(), tol):
            if landform_kind(wet[1].tags) is not None:
                # a landform is a line as a contour is (#191): selected, carried
                # with shift, its points dragged - an area's ring the same
                lines.append((wet[2], ('way', wet[0].name, wet[1].id),
                              lambda sq=wet[0], way=wet[1]: self._choose_contour(sq, way, whole, pos, mods)))
                continue
            entry = (wet[2], ('water', wet[0].name, wet[1].id), lambda wet=wet: self._select_water(wet[:5], whole))
            (outlines if wet[5] else lines).append(entry)
        for group in (lines, outlines):
            out.extend((key, fn) for _d, key, fn in sorted(group, key=lambda e: e[0]))
        return out

    def _choose_spot(self, hit, pos: QPointF) -> None:
        square, nid, _ = hit
        self.selection = Selection(square, None, nid)
        spot = self.layer.spots.get((square.name, nid))
        if spot is not None:                       # a peak with no ele has none to pick up
            self.elevation.pick_up(spot.ele)
        n = square.nodes[nid]
        self._drag = (square, nid, (n.lon, n.lat))
        self._press = pos

    def _choose_node(self, node, way, pos: QPointF) -> None:
        square, nid, _ = node
        self.selection = Selection(square, way, nid)
        self.elevation.pick_up(way.ele)          # selecting is picking up, as space does
        n = square.nodes[nid]
        self._drag = (square, nid, (n.lon, n.lat))
        self._press = pos

    def _choose_contour(self, square, way, whole: bool, pos: QPointF, mods) -> None:
        self.selection = Selection(square, way)
        self.elevation.pick_up(way.ele)
        if whole:
            # shift is the line; shift and a drag carries it - a contour
            # whose shape is right and whose place is not (G8b)
            self._start_carry(square, way, mods, pos)

    def _start_carry(self, square, way, mods, pos: QPointF) -> None:
        """A shift-press on a contour: dragged, it carries it - with ctrl
        too it turns it about its middle, with ctrl and alt it scales it
        there, as a drag of what is picked does."""
        kind = _whole_kind(mods) or 'move'
        here = {r: self.layer.node_xy(square, r) for r in way.refs if r in square.nodes}
        pivot = _middle(here) if here else (pos.x(), pos.y())
        self._carry = (square, way, kind, QPointF(pos), pivot, lambda x, y: (x, y), [kind])
        self.ghost = None
        self._set_pointer(kind)

    def _select_water(self, wet, whole: bool) -> None:
        """A click on water - G6a. A lake, when the line is its ring; a
        point on a river, when the click is on one of its vertices, since
        that is where a river's level lives (decision 1); otherwise the way.
        Shift is the whole line, as it is for a contour.

        No drag. Upstream owns where water is - G5a - and a vertex moved here
        goes back on the next import, so offering to move one would offer an
        edit that does not last."""
        square, way, _, vid, vdist = wet
        feature = water_feature(square, way)
        if isinstance(feature, Relation):
            self.selection = Selection(square, None, relation=feature)
            ele = feature.ele
        elif not whole and not way.closed and not cliff.is_cliff(way) and vdist <= self._px(SNAP_PX):
            # a cliff is whole: its heights are the way's, not its points' (#191)
            self.selection = Selection(square, way, vid)
            ele = parse_ele(square.nodes[vid].tags.get('ele')) if vid in square.nodes else None
        else:
            self.selection = Selection(square, way)
            ele = way.ele
        if ele is not None:
            self.elevation.pick_up(ele)              # selecting is picking up, as for a contour
        self.overlay.update()

    def mouse_move(self, event, pos: QPointF) -> bool:
        self.cursor = (pos.x(), pos.y())
        if self.tool == 'measure' and self.measure is not None:
            return self.measure.mouse_move(event, pos)
        if self.working_set is None:
            return False
        if self.tool in DRAWING:
            if self._stroke is not None and event.buttons() & Qt.MouseButton.LeftButton:
                last = self._stroke[-1]
                if abs(pos.x() - last[0]) + abs(pos.y() - last[1]) >= self._px(FAST_PX):
                    self._stroke.append((pos.x(), pos.y()))
            self._update_snap(pos)
            self._update_crossing()
            self.overlay.update()
            return True
        if self._transform is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self._retransform(event.modifiers(), pos)
            kind, start, pivot, base, _orig0, _kinds = self._transform
            if self.transform_ghost is None and (pos - start).manhattanLength() < self._px(DRAG_PX):
                return True
            f = _transform_of(kind, (start.x(), start.y()), (pos.x(), pos.y()), pivot)
            self.transform_ghost = {k: f(*xy) for k, xy in base.items()}
            self.overlay.update()
            return True
        if self.tool == 'select' and not event.buttons():
            self._hover(event.modifiers(), pos)
        if self.marquee is not None and event.buttons() & Qt.MouseButton.LeftButton:
            shape, op, pts = self.marquee
            if shape == 'rect':
                self.marquee = (shape, op, [pts[0], QPointF(pos)])
            elif (pos - pts[-1]).manhattanLength() >= self._px(MARQUEE_PX):
                pts.append(QPointF(pos))
            self.overlay.update()
            return True
        if self._carry is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self._recarry(event.modifiers(), pos)
            square, way, _kind, start, _pivot, _prior, _kinds = self._carry
            if self.ghost is None and (pos - start).manhattanLength() < self._px(DRAG_PX):
                return True
            f = self._carried(pos)
            self.ghost = [f(*self.layer.node_xy(square, r)) for r in way.refs if r in square.nodes]
            self.overlay.update()
            return True
        if self._drag is not None and event.buttons() & Qt.MouseButton.LeftButton:
            if not self._dragged and (pos - self._press).manhattanLength() < self._px(DRAG_PX):
                return True
            self._dragged = True
            square, nid, _ = self._drag
            lon, lat = m.scene_to_lonlat(pos.x(), pos.y())
            n = square.nodes[nid]
            n.lon, n.lat = lon, lat
            self.layer.refresh(square, self._ways_holding(square, nid))
            self._aim(event.modifiers(), pos)
            self.overlay.update()
            return True
        return False

    def mouse_release(self, event, pos: QPointF) -> bool:
        if self.tool == 'measure' and self.measure is not None:
            return self.measure.mouse_release(event, pos)
        if self._transform is not None:
            kind, start, pivot, _base, orig0, kinds = self._transform
            self._transform = None
            ghost, self.transform_ghost = self.transform_ghost, None
            if ghost is not None:
                done = list(dict.fromkeys(kinds))
                what = (_transformed(kind, (start.x(), start.y()), (pos.x(), pos.y()), pivot) if len(done) == 1
                        else (' and '.join(_VERBS[k] for k in done), ''))
                self._put_picked(orig0, ghost, what)
            self._hover(event.modifiers(), pos)
            self.overlay.update()
            return True
        if self.marquee is not None:
            shape, op, pts = self.marquee
            self.marquee = None
            self._pick_within(shape, op, [*pts, QPointF(pos)])
            self.overlay.update()
            return True
        if self._carry is not None:
            f = self._carried(pos)
            square, way, kind, start, pivot, _prior, kinds = self._carry
            self._carry = None
            ghost, self.ghost = self.ghost, None
            if ghost is not None:
                done = list(dict.fromkeys(kinds))
                what = (_transformed(kind, (start.x(), start.y()), (pos.x(), pos.y()), pivot) if len(done) == 1
                        else (' and '.join(_VERBS[k] for k in done), ''))
                self._put_down(square, way, f, what)
            self._hover(event.modifiers(), pos)
            self.overlay.update()
            return True
        if self._stroke is not None:
            stroke, self._stroke = self._stroke, None
            if len(stroke) > 1:
                self._fast_draw(stroke)
                return True
        if self._drag is None:
            return False
        square, nid, before = self._drag
        self._drag = None
        if self.drop_target is not None:
            self.drop_target = None
            self._set_pointer(None)
        if not self._dragged:
            return True
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier and self._join(square, nid, before, pos):
            return True
        n = square.nodes[nid]
        after = (n.lon, n.lat)
        bad = self._node_crossings(square, nid)
        # a contour that already crosses moves freely, as a picked one does
        # (G8b): the mapper is mending it, a node at a time
        was = self._node_contours_crossed(square, nid, before)
        if bad and not was:
            n.lon, n.lat = before                  # R16: refused on commit, put back
            self.layer.refresh(square, self._ways_holding(square, nid))
            self.message.emit('not moved: ' + self._describe_crossing(bad))
            self.overlay.update()
            return True
        now = self._node_contours_crossed(square, nid) if was else set()
        n.lon, n.lat = before                      # the command does the move, so undo has it exact
        self.do(square, edits.MoveNode(nid, before, after))
        said = self._moved_what()
        if was:
            c = f'{len(now)} contour{"s" * (len(now) != 1)}'
            said += ('; it crosses nothing now' if not now else
                     f'; it still crosses {c}' if len(now) == len(was) else
                     f'; it crosses {c}, was {len(was)}')
        self.message.emit(said)
        return True

    def _start_transform(self, event, pos: QPointF) -> bool:
        """A press on a picked node: dragged, it moves what is picked - with
        shift and ctrl it turns it about its middle, with ctrl and alt it
        scales it there (#201). Any other keys, or a press elsewhere, is not
        this."""
        kind = _kind_of(event.modifiers())
        if kind is None:
            return False
        orig = self._picked_points()
        if not self._near_picked(orig, pos):
            return False
        self._transform = (kind, QPointF(pos), _middle(orig), orig, orig, [kind])
        self.transform_ghost = None
        self._set_pointer(kind)
        return True

    def _picked_points(self) -> dict:
        return {(name, i): self.layer.node_xy(self.working_set.square(name), i)
                for name, ids in self.picked.items() if self.working_set.square(name) is not None
                for i in ids if i in self.working_set.square(name).nodes}

    def _near_picked(self, points: dict, pos: QPointF) -> bool:
        near = self._px(SNAP_PX)
        return any(abs(x - pos.x()) <= near and abs(y - pos.y()) <= near for x, y in points.values())

    def _set_pointer(self, kind: str | None) -> None:
        """The pointer, saying which transform a drag is, or would be."""
        if kind != self.pointer:
            self.pointer = kind
            self.view.viewport().setCursor(_cursor(kind))

    def _retransform(self, mods, pos: QPointF) -> None:
        """The keys held changed mid-drag: the drag goes on as what they now
        say, from where things are - so a move, a turn and a scale can follow
        one another in one drag, as JOSM's. Keys that say none of them leave
        it as it was."""
        kind, start, pivot, base, orig0, kinds = self._transform
        now = _kind_of(mods)
        if now is None or now == kind:
            return
        here = self.transform_ghost or base
        self._transform = (now, QPointF(pos), _middle(here), dict(here), orig0, [*kinds, now])
        self._set_pointer(now)

    def _carried(self, pos: QPointF):
        """The whole of a carry's drag, to ``pos``, as a function of a scene
        point: the last keys' part after what went before."""
        _square, _way, kind, start, pivot, prior, _kinds = self._carry
        f = _transform_of(kind, (start.x(), start.y()), (pos.x(), pos.y()), pivot)
        return lambda x, y: f(*prior(x, y))

    def _recarry(self, mods, pos: QPointF) -> None:
        """The keys changed mid-carry: as ``_retransform``, it goes on as
        what they now say, from where the contour is."""
        square, way, kind, _start, _pivot, _prior, kinds = self._carry
        now = _whole_kind(mods)
        if now is None or now == kind:
            return
        f = self._carried(pos)
        here = {r: f(*self.layer.node_xy(square, r)) for r in way.refs if r in square.nodes}
        self._carry = (square, way, now, QPointF(pos), _middle(here), f, [*kinds, now])
        self._set_pointer(now)

    def _hover(self, mods, pos: QPointF) -> None:
        """Over a picked node, the pointer says what a drag from it would do;
        anywhere else, it is the select tool's."""
        if self.tool != 'select':
            return                               # the other tools' pointers are their own
        if self.picked and self._near_picked(self._picked_points(), pos):
            self._set_pointer(_kind_of(mods))
        else:
            self._set_pointer(None)

    def _put_picked(self, orig: dict, moved: dict, what: tuple[str, str]) -> None:
        """The picked put where the drag left them, as one step across the
        squares - under the rule a carried contour keeps (G8b): contours that
        crossed nothing may not be put down crossing something; ones that
        already crossed move freely, and the status says how it went."""
        ws = self.working_set
        squares = {name for name, _ in moved}
        ways = {}                                         # the contours whose course changes
        for name in squares:
            sq = ws.square(name)
            ids = {i for (n, i) in moved if n == name}
            for wid, way in sq.ways.items():
                if way.ele is not None and (name, wid) not in self.layer.water and ids.intersection(way.refs):
                    ways[(name, wid)] = way
        keys = set(ways)

        def course(key, way, where):
            name = key[0]
            sq = ws.square(name)
            return [where.get((name, r)) or self.layer.node_xy(sq, r) for r in way.refs if r in sq.nodes]

        old = {k: course(k, w, {}) for k, w in ways.items()}
        new = {k: course(k, w, moved) for k, w in ways.items()}
        before, after = self._crossed(old, keys), self._crossed(new, keys)
        n = len(moved)
        if after and not before:
            outside = sorted((k for k in after if k not in keys), key=str)
            self.marks_focus = []
            for k in keys:
                for o in outside[:3]:
                    self.marks_focus += self.layer.crossing_points(new[k], o)
            self.message.emit(f'not {what[0]}: the {len(keys)} contour{"s" * (len(keys) != 1)} picked '
                              f'cross nothing now, and would cross {len(after)} - ringed')
            return
        self.marks_focus = []
        steps = []
        for name in sorted(squares, key=str):
            sq = ws.square(name)
            cmds = []
            for (nn, i), (x, y) in moved.items():
                if nn != name or i not in sq.nodes:
                    continue
                node = sq.nodes[i]
                cmds.append(edits.MoveNode(i, (node.lon, node.lat), m.scene_to_lonlat(x, y)))
            if cmds:
                steps.append((sq, edits.Compound(cmds, f'{what[0]} {len(cmds)} nodes')))
        self.do_across(steps)
        said = f'{what[0]} {n:,} node{"s" * (n != 1)}' + (f' {what[1]}' if what[1] else '')
        if keys:
            c = f'{len(after)} contour{"s" * (len(after) != 1)}'
            said += ('; they cross nothing now' if not after else
                     f'; they still cross {c}' if len(after) == len(before) else
                     f'; they cross {c}, were {len(before)}')
        self.message.emit(said)
        self.overlay.update()

    def _crossed(self, courses: dict, keys: set) -> set:
        """What a set of contour courses crosses: the contours not among them,
        by the layer, and each other, as they are given here - two moving
        together are measured where they will be, not where one of them was."""
        out = set()
        for pts in courses.values():
            if len(pts) >= 2:
                out |= self.layer.crossed_by(pts, skip=keys)
        items = [(k, np.asarray(p, dtype=float)) for k, p in courses.items() if len(p) >= 2]
        for a in range(len(items)):
            ka, pa = items[a]
            for b in range(a + 1, len(items)):
                kb, pb = items[b]
                sa, sb = pb[:-1], pb[1:]
                if any(geometry.crossings(p, q, sa, sb).any() for p, q in zip(pa[:-1], pa[1:], strict=True)):
                    out |= {ka, kb}
        return out

    def _pick_within(self, shape: str, op: str, pts: list[QPointF]) -> None:
        """The lasso or rectangle let go: the nodes inside it picked, added
        or taken away. Hardly moved, it was a click on nothing - which clears,
        as it always has, unless it was to add or take away."""
        xs, ys = [p.x() for p in pts], [p.y() for p in pts]
        if max(xs) - min(xs) < self._px(DRAG_PX) and max(ys) - min(ys) < self._px(DRAG_PX):
            if op == 'set':
                self.selection = None
                self.set_picked({})
            return
        if shape == 'rect':
            (x0, y0), (x1, y1) = (xs[0], ys[0]), (xs[-1], ys[-1])
            poly = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        else:
            poly = list(zip(xs, ys, strict=True))
        found = self._nodes_in(poly)
        lasso = None
        if op == 'set':
            picked = found
            lasso = [m.scene_to_lonlat(x, y) for x, y in poly]
        else:
            picked = {n: set(ids) for n, ids in self.picked.items()}
            sel = self.selection
            if op == 'add' and sel is not None and sel.relation is None and (sel.way is not None or sel.node is not None):
                # added to what is selected: a contour chosen, then its pieces lassoed (Absorb)
                ids = {sel.node} if sel.node is not None else set(sel.way.refs)
                picked.setdefault(sel.square.name, set()).update(ids)
            for n, ids in found.items():
                if op == 'add':
                    picked.setdefault(n, set()).update(ids)
                else:
                    picked[n] = picked.get(n, set()) - ids
        self.set_picked(picked, lasso)
        n = self.picked_count()
        said = self._filter_said()
        self.message.emit((f'{n:,} node{"s" * (n != 1)} picked' if n else 'nothing picked') + said)

    def _level_passes(self, ele: float | None) -> bool:
        kind, lo, hi = self.pick_filter
        if kind == 'all':
            return True
        if ele is None:
            return False
        if kind == 'active':
            return abs(ele - self.elevation.value) < 1e-6
        a, b = sorted((lo, hi))
        return a - 1e-9 <= ele <= b + 1e-9

    def _filter_said(self) -> str:
        """What the filter is, after what was picked - so one left on is not
        mistaken for an odd lasso."""
        kind, lo, hi = self.pick_filter
        if kind == 'active':
            return f', at {format_ele(self.elevation.value)} m'
        if kind == 'range':
            a, b = sorted((lo, hi))
            return f', {format_ele(a)}-{format_ele(b)} m'
        return ''

    def _nodes_in(self, poly: list[tuple[float, float]]) -> dict:
        """The nodes inside a polygon of scene points, by square: every way's,
        contours and water alike, and the spot heights."""
        P = np.asarray(poly, dtype=float)
        (x0, y0), (x1, y1) = P.min(axis=0), P.max(axis=0)
        west, north = m.scene_to_lonlat(x0, y0)
        east, south = m.scene_to_lonlat(x1, y1)
        out = {}
        for name, sq in self.working_set.squares.items():
            if self.pick_filter[0] == 'all':
                ids = {r for w in sq.ways.values() for r in w.refs}
                ids |= {nid for (sn, nid) in self.layer.spots if sn == name}
            else:
                # by level: a contour's, a coastline's own or else 0, a lake flattened to
                # one its outline's (G7a), a spot height's own. A river has no
                # one level, and none of its own on the way, so is left out
                ids = set()
                for way in sq.ways.values():
                    ele = way.ele if way.ele is not None else (0.0 if is_coastline(way) else None)
                    if self._level_passes(ele):
                        ids.update(way.refs)
                ids |= {nid for (sn, nid), spot in self.layer.spots.items()
                        if sn == name and self._level_passes(spot.ele)}
            cand = [i for i in ids if (n := sq.nodes.get(i)) is not None
                    and west <= n.lon <= east and south <= n.lat <= north]
            if not cand:
                continue
            xy = np.array([self.layer.node_xy(sq, i) for i in cand], dtype=float)
            inside = _inside(xy, P)
            got = {cand[k] for k in np.flatnonzero(inside)}
            if got:
                out[name] = got
        return out

    def _join(self, square: Square, nid: int, before, pos: QPointF) -> bool:
        """Ctrl and a drag of a contour's end onto another's: the two joined
        into one way - or onto its own other end, which closes it (G8d). Onto
        another's line, not a node, the two are merged (``_merge_onto``).
        False when neither is under the drop, which leaves it an ordinary
        move; a join refused puts the end back and says why."""
        hit = self.layer.pick_node(pos.x(), pos.y(), self._px(SNAP_PX), skip=(square.name, nid))
        if hit is None:
            return self._merge_onto(square, nid, before, pos)
        there, target, _ = hit
        n = square.nodes[nid]

        def refuse(why):
            n.lon, n.lat = before
            self.layer.refresh(square, self._ways_holding(square, nid))
            self.message.emit(f'not joined: {why}')
            self.overlay.update()
            return True
        if there is not square:
            return refuse('that end is in another square - a contour joins its neighbour at the '
                          'square\'s edge, not here')
        mine = [w for w in self._ways_holding(square, nid) if self._line(square, square.ways[w])]
        theirs = [w for w in self._ways_holding(square, target) if self._line(square, square.ways[w])]
        if len(mine) != 1 or len(theirs) != 1:
            return refuse('only the end of one contour joins the end of another')
        wid, oid = mine[0], theirs[0]
        kinds = {landform_kind(square.ways[w].tags) for w in (wid, oid)}
        if len(kinds) != 1:
            return refuse('a contour joins a contour, a landform one of its kind (#191)')
        cmd = edits.join_ways(square, wid, nid, oid, target)
        if isinstance(cmd, str):
            return refuse(cmd)
        # R16 for the one segment that changes: from the end's neighbour to
        # the node it joins - a landform's crossing nothing it can break
        way = square.ways[wid]
        near = way.refs[-2] if way.refs[-1] == nid else way.refs[1]
        bad = [] if kinds != {None} else self.layer.crossings(
            self.layer.node_xy(square, near), self.layer.node_xy(square, target), way.ele)
        if bad:
            return refuse(self._describe_crossing(bad))
        n.lon, n.lat = before                      # the command does it, so undo has it exact
        self.do(square, cmd)
        self.selection = Selection(square, square.ways[wid])
        name = _named(way)
        self.message.emit(f'closed {name}' if wid == oid else f'joined {name} to way {oid} - one way now')
        self.overlay.update()
        return True

    def _aim(self, mods, pos: QPointF) -> None:
        """A node dragged: with ctrl, where letting go would join it or merge
        its contour - the other way haloed, and the pointer a link's. Only
        what would be done: nothing shown is nothing joined."""
        target = None
        if mods & Qt.KeyboardModifier.ControlModifier:
            square, nid, _ = self._drag
            if self._aim_memo[0] is not self._drag:
                self._aim_memo = (self._drag, {})
            target = self._drop_on(square, nid, pos, self._aim_memo[1])
        self.drop_target = target
        self._set_pointer('join' if target is not None else None)

    def _drop_on(self, square: Square, nid: int, pos: QPointF, memo: dict) -> tuple | None:
        """What a ctrl drop of the node at ``pos`` would join or merge with,
        as ``drop_target`` has it - None if it would be refused or nothing.
        Asked at every move of the mouse: what the node's own ways are, and
        whether a node or a way would take it, are kept in ``memo`` for the
        drag - each a scan of every way in the square, and nothing the drag
        changes."""
        # the layer as it was at the press: only the node dragged has moved
        # since, and it is passed over, as its own contour is
        hit = self.layer.pick_node(pos.x(), pos.y(), self._px(SNAP_PX), skip=(square.name, nid), as_built=True)
        if hit is not None:
            there, target, _ = hit
            if there is not square:
                return None
            if ('node', target) not in memo:
                mine = [w for w in self._holding(square, nid, memo) if square.ways[w].ele is not None]
                theirs = [w for w in self._ways_holding(square, target) if square.ways[w].ele is not None]
                ok = (len(mine) == 1 and len(theirs) == 1
                      and not isinstance(edits.join_ways(square, mine[0], nid, theirs[0], target), str))
                memo[('node', target)] = (square, theirs[0], target) if ok else None
            return memo[('node', target)]
        aim = self._merge_target(square, nid, pos, memo, as_built=True)
        if aim is None:
            return None
        way, other, seg = aim
        if ('way', other.id) not in memo:
            # by way, not segment: a segment refuses only at a node the two
            # share, and a shared node is refused on every segment
            ok = not isinstance(edits.splice_ways(square, way.id, nid, other.id, seg), str)
            memo[('way', other.id)] = (square, other.id, None) if ok else None
        return memo[('way', other.id)]

    def _holding(self, square: Square, nid: int, memo: dict | None) -> set[int]:
        """The ways holding the node dragged - kept for the drag in ``memo``."""
        if memo is None:
            return self._ways_holding(square, nid)
        if 'mine' not in memo:
            memo['mine'] = self._ways_holding(square, nid)
        return memo['mine']

    def _merge_target(self, square: Square, nid: int, pos: QPointF, memo: dict | None = None,
                      as_built: bool = False):
        """The contour the node's would merge with at ``pos``, and the segment
        of it: (its own, the other, the segment), or None."""
        contour = [w for w in self._holding(square, nid, memo) if self._mergeable(square, square.ways[w])]
        if len(contour) != 1:
            return None
        way = square.ways[contour[0]]
        hits = sorted((d, w.id) for sq, w, d in self.layer.pick_lines(pos.x(), pos.y(), self._px(PICK_PX), as_built)
                      if sq is square and w.id != way.id and w.ele == way.ele and self._mergeable(square, w))
        if not hits:
            return None
        other = square.ways[hits[0][1]]
        pts = np.array([self.layer.node_xy(square, r) for r in other.refs])
        _, dist = geometry.nearest_point_on_segments((pos.x(), pos.y()), pts[:-1], pts[1:])
        return way, other, int(np.argmin(dist))

    def _merge_onto(self, square: Square, nid: int, before, pos: QPointF) -> bool:
        """Ctrl and a drag of a node of a contour onto the line of another at
        its level: the two made one, the node gone and each run on through
        the other where it was (``edits.splice_ways``) - one step with the
        drag, under G8b's rule. Two open lines meeting are not one line,
        and are refused. False when no such line is under the drop."""
        aim = self._merge_target(square, nid, pos)
        if aim is None:
            return False
        way, other, seg = aim
        n = square.nodes[nid]
        after = (n.lon, n.lat)
        # put back: the step is a MoveNode to where it was dropped, then the
        # splice that takes it away, so one undo has it exact
        n.lon, n.lat = before
        self.layer.refresh(square, self._ways_holding(square, nid))
        cmd = edits.splice_ways(square, way.id, nid, other.id, seg)
        if isinstance(cmd, str):
            self.message.emit(f'not merged: {cmd}')
            self.overlay.update()
            return True
        keep = cmd.commands[0].way_id
        gone = other.id if keep == way.id else way.id
        refs = cmd.commands[0].pieces[0][1]
        moved = ''
        # nor left crossing itself, where a segment beside the one dropped on
        # would not: the ring's free nodes laid into a segment away from where
        # it hangs on the line ran the line out and back across itself
        # (N44E026, w-49971357 onto w-49970141's segment 92). Not refused -
        # the mapper is tidying - but laid in beside, the nearest that is
        # clean, or where dropped when none is
        tags = dict(square.ways[keep].tags)

        def crossed(rs):
            return bool(loops.find_in(square, Way(id=keep, refs=rs, tags=tags)))
        if not any(loops.find_in(square, w) for w in (way, other)) and crossed(refs):
            last = len(other.refs) - 2
            for d in (1, -1, 2, -2, 3, -3):
                s2 = seg + d
                if not 0 <= s2 <= last:
                    continue
                c2 = edits.splice_ways(square, way.id, nid, other.id, s2)
                if isinstance(c2, str):
                    continue
                r2 = c2.commands[0].pieces[0][1]
                if not crossed(r2):
                    cmd, refs, moved = c2, r2, ' - laid in beside where it was dropped, so it does not cross itself'
                    break
        coords = [(square.nodes[r].lon, square.nodes[r].lat) for r in refs]     # the node is not among them
        self._put_absorbed(square, square.ways[keep], [way, other], (cmd, coords),
                           edits.MoveNode(nid, before, after), f'merged way {gone} into', moved)
        return True

    def _mergeable(self, square: Square, way: Way) -> bool:
        """A contour E may take: not water, not a coastline."""
        return way.ele is not None and (square.name, way.id) not in self.layer.water and not way.tags.get('natural')

    @staticmethod
    def _ring_area(square: Square, way: Way) -> float:
        xy = [(square.nodes[r].lon, square.nodes[r].lat) for r in way.refs if r in square.nodes]
        return abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in pairwise(xy)))

    def applies(self, name: str) -> bool:
        """Whether the action ``name`` would do something to the selection -
        delete, delete contour, split or unglue - for the map's buttons to be
        greyed by (H6b). The keys and the menu stay live, to say why not."""
        if name not in ('edit.delete', 'edit.delete_way', 'edit.split', 'edit.unglue'):
            raise KeyError(name)
        sel = self.selection
        if sel is None:
            return False
        if name == 'edit.delete':
            return True
        if name == 'edit.delete_way':
            return sel.relation is not None or sel.way is not None
        if sel.relation is not None or sel.way is None or sel.node is None:
            return False
        if name == 'edit.split':
            return (self._line(sel.square, sel.way)
                    and edits.split_refusal(sel.square, sel.way.id, sel.node) is None)
        return edits.unglue_refusal(sel.square, sel.way.id, sel.node) is None

    def unglue(self):
        """U: the node selected left to its contour alone - every other
        contour holding it given a node of its own, drawn a few metres back
        into its own bend (G8e). R16: contours of two levels may not meet."""
        sel = self.selection
        if sel is None or sel.relation is not None or sel.way is None or sel.node is None:
            self.message.emit('choose a node contours share, then U unglues it')
            return
        cmd = edits.unglue_node(sel.square, sel.way.id, sel.node, self.history.alloc(sel.square))
        if isinstance(cmd, str):
            self.message.emit(f'not unglued: {cmd}')
            return
        n = len(cmd.commands)
        self.do(sel.square, cmd)
        self.selection = Selection(sel.square, sel.square.ways[sel.way.id], sel.node)
        self.message.emit(f'unglued {n} contour{"s" * (n != 1)} from the node, each drawn up to '
                          f'{edits.SPLIT_GAP_M:g} m back into its own line')
        self.overlay.update()

    def absorb(self):
        """E: the contour picked made one line with the pieces of it picked
        beside it - a valley's tip and the rings up the river from it - by
        danu.core.absorb, the pieces gone, one step. The open contour
        picked is the one kept, or the largest ring if all are rings; two
        open is refused. Under G8b's rule: one that crossed nothing
        may not be made to cross. Nothing picked, a same-level touch chosen
        in the Validation panel is the pair absorbed."""
        ws, sel = self.working_set, self.selection
        if ws is not None and not self.picked and self.partner is not None and sel is not None \
                and sel.way is not None and self.partner in sel.square.ways:
            # a touch chosen in the Validation panel: the contour selected and the other
            square = sel.square
            ways = [w for w in (sel.way, square.ways[self.partner]) if self._mergeable(square, w)]
        elif not self.picked or ws is None:
            self.message.emit('pick the contour and the pieces beside it - select it and Shift-lasso '
                              'the pieces, or lasso them all - then E absorbs them')
            return
        elif len(self.picked) != 1:
            self.message.emit('not absorbed: the picks are in more than one square')
            return
        else:
            (name, ids), = self.picked.items()
            square = ws.square(name)
            ways = [w for w in square.ways.values() if self._mergeable(square, w) and ids.intersection(w.refs)]
        if len(ways) < 2:
            self.message.emit('not absorbed: pick a contour and at least one piece of it')
            return
        # the one kept: the open contour - the pieces are rings - or, all
        # rings, the largest. Two open is a contour picked by mistake, which
        # absorbing would delete
        open_ = [w for w in ways if not w.closed]
        if len(open_) > 1:
            self.message.emit(f'not absorbed: {len(open_)} open contours picked - absorb keeps one, '
                              'and takes the rings beside it')
            return
        main = open_[0] if open_ else max(ways, key=lambda w: self._ring_area(square, w))
        # GDAL's geometry, asked for when it is used: the editor runs without it
        from ..core import absorb as absorb_
        got = absorb_.absorb(square, main.id, [w.id for w in ways if w is not main], self.history.alloc(square))
        if isinstance(got, str):
            self.message.emit(f'not absorbed: {got}')
            return
        n = len(ways) - 1
        self._put_absorbed(square, main, ways, got, None, f'absorbed {n} piece{"s" * (n != 1)} into')

    def _put_absorbed(self, square: Square, main: Way, ways: list, got, first, said: str, also: str = '') -> None:
        """An absorb done, after ``first`` if there is one - under G8b's rule:
        a contour that crossed nothing may not be made to cross."""
        cmd, coords = got
        keys = {(square.name, w.id) for w in ways}
        here = [self.layer.node_xy(square, r) for r in main.refs if r in square.nodes]
        there = [tuple(map(float, p)) for p in m.lonlat_to_scene_array([c[0] for c in coords], [c[1] for c in coords])]
        before, after = self.layer.crossed_by(here, skip=keys), self.layer.crossed_by(there, skip=keys)
        what = f'the {format_ele(main.ele)} m contour'
        if after and not before:
            self.marks_focus = [p for k in sorted(after, key=str)[:3] for p in self.layer.crossing_points(there, k)]
            self.message.emit(f'not {said.split()[0]}: {what} crosses nothing now, and would cross '
                              f'{len(after)} contour{"s" * (len(after) != 1)} - ringed')
            self.overlay.update()
            return
        self.marks_focus = []
        self.do(square, cmd if first is None else edits.Compound([first, cmd], cmd.describe()))
        self.selection = Selection(square, square.ways[main.id])
        said = f'{said} {what}'
        if after:
            said += f'; it crosses {len(after)} contour{"s" * (len(after) != 1)}, was {len(before)}'
        self.message.emit(said + also)
        self.overlay.update()

    def mark_coastline(self, on: bool):
        """The 0 m line selected made a coastline, or a plain contour again -
        the selection panel's Coastline. Not every sea-level line is the
        coast, so the mapper says which; the way keeps the direction it was
        drawn in, which the canvas then shows and Reverse turns."""
        sel = self.selection
        if sel is None or sel.relation is not None or sel.way is None:
            self.message.emit('choose a 0 m line to make it a coastline')
            return
        cmd = edits.mark_coastline(sel.square, sel.way.id, on)
        if isinstance(cmd, str):
            self.message.emit(f'not changed: {cmd}')
            return
        self.do(sel.square, cmd)
        self.message.emit('a coastline now: land on the left of the way it runs, sea on the right - '
                          'R reverses it' if on else 'a 0 m contour again, not a coastline')

    def toggle_coastline(self):
        """K: the 0 m line selected made the coastline, or the coastline
        selected a plain 0 m contour again - Edit › Coastline's Mark, the
        panel's Coastline button by key."""
        sel = self.selection
        way = sel.way if sel is not None and sel.relation is None else None
        self.mark_coastline(not (way is not None and is_coastline(way)))

    def reverse_coastline(self):
        """R: the coastline selected turned round, so the sea is on its other
        side - the one edit that changes which way a coastline runs; and a
        cliff or an earth bank, so its drop is on the other side (#191)."""
        sel = self.selection
        if sel is None or sel.relation is not None or sel.way is None:
            self.message.emit('choose a coastline, a cliff or an earth bank, then R reverses it')
            return
        cmd = edits.reverse_coastline(sel.square, sel.way.id)
        if isinstance(cmd, str):
            self.message.emit(f'not reversed: {cmd}')
            return
        self.do(sel.square, cmd)
        self.message.emit('coastline reversed: the sea is on the other side' if cmd.what == 'coastline'
                          else f'{cmd.what} reversed: its low side is on the other side')

    def split(self):
        """P: the contour selected split at the node selected, its two new
        ends unglued and drawn back apart - or, closed, opened there into
        one line (G8d). Ctrl and a drag of one end onto the other joins it
        again."""
        sel = self.selection
        if sel is None or sel.relation is not None or sel.way is None or sel.node is None:
            self.message.emit('choose a node of a contour, then P splits it there')
            return
        if not self._line(sel.square, sel.way):
            self.message.emit('only a contour or a landform splits here')
            return
        closed = sel.way.closed
        cmd = edits.split_way(sel.square, sel.way.id, sel.node, self.history.alloc(sel.square))
        if isinstance(cmd, str):
            self.message.emit(f'not split: {cmd}')
            return
        self.do(sel.square, cmd)
        self.selection = Selection(sel.square, sel.square.ways[sel.way.id])
        name = _named(sel.way)
        apart = f'its ends drawn {edits.SPLIT_GAP_M:g} m back either side'
        self.message.emit((f'opened {name} at the node, {apart}' if closed else
                           f'split {name} in two at the node, {apart}')
                          + ' - ctrl and a drag of one end onto the other joins it again')
        self.overlay.update()

    def _on_selected_contour(self, pos: QPointF) -> bool:
        """Whether a press lands on the contour selected whole."""
        sel = self.selection
        if (sel is None or sel.way is None or sel.node is not None or sel.relation is not None
                or sel.way.id not in sel.square.ways or not self._line(sel.square, sel.way)):
            return False
        pts = np.array([self.layer.node_xy(sel.square, r) for r in sel.way.refs if r in sel.square.nodes])
        if len(pts) < 2:
            return False
        _, dist = geometry.nearest_point_on_segments((pos.x(), pos.y()), pts[:-1], pts[1:])
        return float(dist.min()) <= self._px(PICK_PX)

    def _put_down(self, square: Square, way: Way, f, what: tuple[str, str]) -> None:
        """The contour carried, put where the drag left it - G8b: ``f`` the
        drag as a function of a scene point, ``what`` how it is said.

        R16 asked of the move, not of the contour. A contour that already
        crosses others is in breach of it, and the mapper moving it is
        repairing that: it moves freely, and the status says how the move
        went - fewer crossings, more, or none. The first version refused any
        move that made a crossing it did not have, and the 425 m rogue on
        gobras, threaded through thirty-six contours, could then go nowhere:
        50 m any way crossed three or four new ones. A contour that crosses
        nothing may not be moved into a crossing - that is good data, and the
        refusal names the contour and rings where."""
        def move(lon, lat):
            return m.scene_to_lonlat(*f(*m.lonlat_to_scene(lon, lat)))
        key = (square.name, way.id)
        here = [self.layer.node_xy(square, r) for r in way.refs if r in square.nodes]
        there = [f(x, y) for x, y in here]
        kind = landform_kind(way.tags)
        if kind is not None and way.ele is None:
            # a landform is no contour: it runs across them as it likes (#191)
            before = after = set()
            name = f'the {kind.replace("_", " ")}'
        else:
            before = self.layer.crossed_by(here, skip=key)
            after = self.layer.crossed_by(there, skip=key)
            name = f'the {format_ele(way.ele)} m contour'
        if after and not before:
            sq_name, wid = sorted(after, key=str)[0]
            other = self.working_set.square(sq_name).ways.get(wid)
            other_is = (f'the {format_ele(other.ele)} m contour, way {wid}' if other is not None
                        else f'way {wid}')
            self.marks_focus = self.layer.crossing_points(there, (sq_name, wid))
            self.message.emit(f'not {what[0]}: {name} crosses nothing now, and would cross {other_is}'
                              + (f' and {len(after) - 1} more' if len(after) > 1 else '')
                              + ' - ringed')
            return
        self.marks_focus = []
        cmd = edits.translate_way(square, way.id, move, self.history.alloc(square))
        if kind is not None and way.ele is None:
            cmd.what = kind.replace('_', ' ')
        self.do(square, cmd)
        said = f'{what[0]} {name}' + (f' {what[1]}' if what[1] else '')
        if cmd.copies:
            said += f'; it came away from {len(cmd.copies)} node{"s" * (len(cmd.copies) != 1)} it shared'
        n = f'{len(after)} contour{"s" * (len(after) != 1)}'
        if kind is not None and way.ele is None:
            pass                                   # it crosses what it likes
        elif not after:
            said += '; it crosses nothing now'
        elif len(after) == len(before):
            said += f'; it still crosses {n}'
        else:
            said += f'; it crosses {n}, was {len(before)}'
        self.message.emit(said)

    def _moved_what(self) -> str:
        sel = self.selection
        if sel is not None and sel.spot:
            spot = self.layer.spots.get((sel.square.name, sel.node))
            return f'moved the {format_ele(spot.ele)} m spot height' if spot else 'moved a spot height'
        if sel is not None and sel.way is not None and (sel.way.ele is not None or landform_kind(sel.way.tags)):
            return f'moved a node of {_named(sel.way)}'
        return 'moved a node'

    def _place_spot(self, pos: QPointF) -> None:
        """A spot height at the active elevation, where the click landed.

        R37: the only thing that can say how high a hill goes, since its
        contours can only bracket it. So the elevation this takes is the one
        the panel is holding - the mapper sets the height and then says where
        - and an off-ladder value is expected rather than suspect here, which
        is what a summit is.
        """
        lon, lat = m.scene_to_lonlat(pos.x(), pos.y())
        square = self.working_set.at(lon, lat) if self.working_set else None
        if square is None:
            self.message.emit('outside the working set')
            return
        ele = self.elevation.value
        nid = self.history.alloc(square).take()
        self.do(square, edits.AddNode(nid, (lon, lat), {'ele': format_ele(ele)}))
        self.selection = Selection(square, None, nid)
        self.message.emit(f'spot height at {format_ele(ele)} m')
        self.overlay.update()

    def mouse_double_click(self, event, pos: QPointF) -> bool:
        if self.tool == 'measure' and self.measure is not None:
            return self.measure.mouse_double_click(event, pos)
        if self.working_set is None or event.button() != Qt.MouseButton.LeftButton:
            return False
        if self.tool in DRAWING:
            self.finish_line()
            return True
        if self.layer.pick_node(pos.x(), pos.y(), self._px(SNAP_PX)) is not None:
            return True                              # a node: the press selected it
        hit = self.layer.pick(pos.x(), pos.y(), self._px(PICK_PX)) or self._pick_landform(pos)
        if hit is None:
            return False
        square, way, _, seg = hit
        a = self.layer.node_xy(square, way.refs[seg]); b = self.layer.node_xy(square, way.refs[seg + 1])
        ax, ay = a; bx, by = b
        dx, dy = bx - ax, by - ay
        t = max(0.0, min(1.0, ((pos.x() - ax) * dx + (pos.y() - ay) * dy) / (dx * dx + dy * dy or 1.0)))
        lon, lat = m.scene_to_lonlat(ax + t * dx, ay + t * dy)
        nid = self.history.alloc(square).take()
        self.do(square, edits.InsertNode(way.id, seg + 1, nid, (lon, lat)))
        self.selection = Selection(square, way, nid)
        self.message.emit(f'inserted a node into {_named(way)}')
        self.overlay.update()
        return True

    def key_release(self, event) -> bool:
        return self._keys_changed(event, pressed=False)

    def _keys_changed(self, event, pressed: bool) -> bool:
        """A modifier pressed or let go: mid-drag it changes what the drag
        does; hovering, what the pointer says. Qt 6 gives a modifier key's
        event the state after it; the key is added or taken off all the same,
        which is the same answer there and the right one where a platform's
        event says the state before."""
        mod = _KEYS.get(event.key())
        if mod is None or self.working_set is None:
            return False
        mods = event.modifiers() | mod if pressed else event.modifiers() & ~mod
        if self.cursor is None:
            return False
        pos = QPointF(*self.cursor)
        if self._transform is not None:
            self._retransform(mods, pos)
            return True
        if self._carry is not None:
            self._recarry(mods, pos)
            return True
        if self._drag is not None and self._dragged:
            self._aim(mods, pos)
            self.overlay.update()
            return False
        self._hover(mods, pos)
        return False

    def key_press(self, event) -> bool:
        if self._keys_changed(event, pressed=True):
            return True
        key = event.key()
        if self.proposal is not None and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.accept_proposal()
            return True
        if self.proposal is not None and key == Qt.Key.Key_Escape:
            self.cancel_proposal()
            return True
        if self.tool == 'measure' and self.measure is not None and self.measure.key_press(event):
            return True                              # Esc with no line falls through to the select tool
        if key == Qt.Key.Key_Escape:
            if self.tool in DRAWING and (self.drawing or self.pending):
                self._stop_drawing()
            else:
                self.selection = None
                self.set_picked({})
                self.set_tool('select')
                self.overlay.update()
            return True
        if self.tool in DRAWING and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.finish_line()
            return True
        if self.tool in DRAWING and key == Qt.Key.Key_Backspace and self.drawing:
            self.undo()
            return True
        return False

    # ------------------------------------------------------------- draw
    def _draw_click(self, pos: QPointF) -> bool:
        """One click of the draw tool. True when it put a command on the
        history - a node added or a way begun - so a stroke that is dropped
        can take the press's node back with it."""
        self._update_snap(pos)
        self._update_crossing()
        if self.blocking():
            self.message.emit('not drawn: ' + self._describe_crossing(self.blocking()))
            return False
        x, y = self._point(pos)
        lon, lat = m.scene_to_lonlat(x, y)
        ele = self.elevation.value
        tag = self.elevation.model.tag
        if self.drawing is None and self.pending is None:
            # the first click: onto the end of a contour at this elevation continues it
            cont = self._continuable(ele)
            if cont is not None:
                square, way, at_end = cont
                self.drawing = (square, way.id, at_end)
                self.message.emit(f'continuing {self._what(ele)}; right click or Enter ends it')
                self.overlay.update()
                return False
            square = self.working_set.at(lon, lat)
            if square is None:
                self.message.emit('outside the working set')
                return False
            node = self.snap[1] if self.snap and self.snap[0] is square else None
            # begun on a contour at this elevation: what follows may be a redraw
            origin = self._way_at(square, node, ele) if node is not None and self._landform() is None else None
            self.redraw_origin = (square, origin.id) if origin is not None else None
            self.pending = (square, node, (lon, lat))
            self.message.emit(f'redrawing the {format_ele(ele)} m contour - end on it with Enter or a right click'
                              if origin is not None else
                              f'drawing {_a(self._landform())} in {square.name}' if self._landform()
                              else f'drawing at {format_ele(ele)} m in {square.name}')
            self.overlay.update()
            return False
        if self.pending is not None:
            square, first, first_coord = self.pending
            alloc = self.history.alloc(square)
            wid = alloc.take()
            second = self.snap[1] if self.snap and self.snap[0] is square else None
            if second is not None and self._on_origin(square, second):
                second = None                    # not onto the contour being redrawn - see below
            cmds = []
            fresh_ids, fresh_coords = [], []
            if first is None:
                fresh_ids.append(alloc.take()); fresh_coords.append(first_coord)
            if second is None:
                fresh_ids.append(alloc.take()); fresh_coords.append((lon, lat))
            cmds.append(edits.AddWay(wid, fresh_ids, fresh_coords, self._new_tags(tag)))
            if first is not None:
                cmds.append(edits.ExtendWayWithExisting(wid, False, first))
            if second is not None:
                cmds.append(edits.ExtendWayWithExisting(wid, True, second))
            cmd = cmds[0] if len(cmds) == 1 else edits.Compound(cmds, f'draw {tag} m')
            self.pending = None
            self.drawing = (square, wid, True)
            if second is not None and self._join_onto(square, wid, cmd, second, ele):
                return True
            self.do(square, cmd)
            self.overlay.update()
            return True
        square, wid, at_end = self.drawing
        node = self.snap[1] if self.snap and self.snap[0] is square else None
        # not onto the contour being redrawn. Drawing a new section means
        # drawing alongside the old one, and its nodes are eighty metres apart
        # in Gobras - so click after click landed on one, each ending the
        # redraw at once over a sliver of contour and starting a fresh line.
        # A redraw ends when the line does: Enter, a right click, a double
        # click, or letting go of a stroke
        if node is not None and self._on_origin(square, node):
            node = None
        way = square.ways[wid]
        if node is not None and node in way.refs and node != way.refs[0 if at_end else -1]:
            # onto its own node other than the far end: a loop, refused
            self.message.emit('a line may not cross itself')
            return False
        if node is not None:
            self._close_onto(square, wid, at_end, node, ele)
        else:
            self.do(square, edits.ExtendWay(wid, at_end, self.history.alloc(square).take(), (lon, lat)))
            self.overlay.update()
        return True

    def _close_onto(self, square: Square, wid: int, at_end: bool, node: int, ele: float):
        """The line has come back to a node that was already there. If it
        began on the same contour, that is a redraw of the stretch between
        the two; otherwise it joins, as a shared node."""
        swap = self._section_replacement(square, wid, at_end, node)
        if swap is not None:
            cmd, target, drawn = swap
            self.do(square, cmd)
            # R16 is answered here rather than at every click: a line redrawing
            # a stretch crosses the stretch as often as not, and that crossing
            # goes with it. What has to hold is the contour that results
            bad = self._crossings_along(square, target, cmd.commands[-2].refs)
            if bad:
                self.undo()
                # the line stays open: stopped, it would hang off the contour
                # as a fork (#201)
                self.message.emit('not redrawn: the result ' + self._describe_crossing(bad)
                                  + ' - bring the line back elsewhere, or Escape drops it')
                self.overlay.update()
                return
            self.message.emit(f'redrew {len(cmd.commands[-2].old) - 2} nodes of the '
                              f'{format_ele(ele)} m contour as {drawn}')
            self.drawing = self.pending = None
            self.crossing = []
            self.selection = Selection(square, target)
            self.overlay.update()
            return
        if self.redraw_origin is not None and node not in square.ways[wid].refs:
            # begun partway along one contour and ended on another: joined, the
            # one it began on would fork where it began (#201). Back to its own
            # first node is a ring hung there, as it always was
            self.message.emit(f'a redraw ends back on the {format_ele(ele)} m contour it began on, '
                              'not another - or Escape drops it')
            self.overlay.update()
            return
        step = edits.ExtendWayWithExisting(wid, at_end, node)
        if self._join_onto(square, wid, step, node, ele):
            return
        self.do(square, step)
        if square.ways[wid].closed:
            self.message.emit(f'closed {self._what(ele)}')
            self.redraw_origin = None            # finished, a ring: nothing to take back
            self._stop_drawing()
            return
        self.overlay.update()

    def _join_onto(self, square: Square, wid: int, step: edits.Command, node: int, ele: float) -> bool:
        """A line ended on the free end of another contour at its level: the
        two made one way, as Ctrl and a drag of an end onto it does - in one
        step with what put the node on, so one undo takes both back, and the
        line is finished. The contour already there keeps its id - or, when
        the line continued one from the main map onto a new one, that one
        does: a way uploaded is not deleted for one that never was. Not past
        the API's limit on one way, and not a coastline, whose direction is
        where the sea is. False, and the line shares the node as before."""
        if self.redraw_origin is not None:
            return False
        ends = [w for w in square.ways.values() if w.id != wid and self._alike(w, ele) and not w.closed
                and node in (w.refs[0], w.refs[-1])]
        if len(ends) != 1:
            return False
        other, name = ends[0], self._what(ele)
        step.apply(square)                         # join_ways reads the line as it will be
        try:
            drawn = square.ways[wid]
            n = len(drawn.refs) + len(other.refs) - 1
            keep, gone = (wid, other.id) if other.version is None and drawn.version is not None else (other.id, wid)
            cmd = edits.join_ways(square, keep, node, gone, node) if n <= API_LIMIT else None
        finally:
            step.undo(square)
        if not isinstance(cmd, edits.Command):
            why = cmd or f'one way would be {n:,} nodes, past the {API_LIMIT:,} the API takes'
            self.message.emit(f'ended on {name}, way {other.id}, not joined: {why}')
            return False
        self.do(square, edits.Compound([step, cmd], f'join {name}'))
        self.drawing = self.pending = None
        self.crossing = []
        self.selection = Selection(square, square.ways[keep])
        self.message.emit(f'joined {name} - one way now, way {keep}')
        self.overlay.update()
        return True

    def _fast_draw(self, stroke: list[tuple[float, float]]):
        """The button was held and dragged: the stroke, simplified to what
        a mapper would have clicked, goes on as one step. The press already
        put its first point down, so the stroke continues from there. A
        stroke that crosses anything is dropped whole and said so."""
        ele, tag = self.elevation.value, self.elevation.model.tag
        pts = geometry.simplify(stroke, self._px(SIMPLIFY_PX))[1:]   # the first is the press, already down
        # a stroke let go on an existing node ends on it, so that drawing a
        # replacement in one gesture means what the same line clicked means
        square_now = self.drawing[0] if self.drawing else (self.pending[0] if self.pending else None)
        hit = self._snap_at(stroke[-1][0], stroke[-1][1])
        end_node = hit[1] if hit is not None and square_now is not None and hit[0] is square_now else None
        if end_node is not None and self.drawing:
            refs = self.drawing[0].ways[self.drawing[1]].refs
            at_end = self.drawing[2]
            if end_node == refs[-1 if at_end else 0]:
                # let go on the node its own press put down: a click whose
                # hand moved, and joining onto it held the node twice in a row
                # - w-65047261 in Gobras City, at every such click
                return
            if end_node in refs and end_node != refs[0 if at_end else -1]:
                # onto its own line other than the far end: a loop, refused
                # as a click onto it is
                if self._press_added:
                    self.undo()
                self.message.emit('stroke not drawn: a line may not cross itself')
                return
        if end_node is not None:
            pts = pts[:-1]
        if not pts:
            if end_node is not None and self.drawing:
                self._close_onto(self.drawing[0], self.drawing[1], self.drawing[2], end_node, ele)
            return
        anchor = self._anchor()
        if anchor is None:
            return
        for p in pts if self._landform() is None else ():      # a landform crosses what it likes
            found = self.layer.crossings(anchor, p, ele)
            if self.redraw_origin is not None:
                sq, wid = self.redraw_origin
                found = [c for c in found if not (c[0] is sq and c[1].id == wid)]
            if found:
                if self._press_added:
                    # the press's node was the start of this stroke; it goes with it
                    self.undo()
                self.message.emit('stroke not drawn: ' + self._describe_crossing(found))
                return
            anchor = p
        coords = [m.scene_to_lonlat(x, y) for x, y in pts]
        cmds: list[edits.Command] = []
        if self.pending is not None:
            square, first, first_coord = self.pending
            alloc = self.history.alloc(square)
            wid = alloc.take()
            if first is None:                     # the press was a fresh point: it leads the way
                all_coords = [first_coord, *coords]
                cmds.append(edits.AddWay(wid, [alloc.take() for _ in all_coords], all_coords, self._new_tags(tag)))
            else:                                 # the press snapped onto a node: shared, at the start
                cmds.append(edits.AddWay(wid, [alloc.take() for _ in coords], coords, self._new_tags(tag)))
                cmds.append(edits.ExtendWayWithExisting(wid, False, first))
            self.pending = None
            self.drawing = (square, wid, True)
        else:
            square, wid, at_end = self.drawing
            alloc = self.history.alloc(square)
            for c in coords:
                cmds.append(edits.ExtendWay(wid, at_end, alloc.take(), c))
        self.do(square, edits.Compound(cmds, f'draw {len(pts)} nodes of {self._what(ele)}') if len(cmds) > 1 else cmds[0])
        self.message.emit(f'{len(pts)} nodes from a stroke of {len(stroke)}, {self._what(ele)}')
        if end_node is not None:
            self._close_onto(square, self.drawing[1], self.drawing[2], end_node, ele)
        self.overlay.update()

    def _section_replacement(self, square: Square, wid: int, at_end: bool, node: int):
        """A line begun on a contour and brought back to it is a redraw of the
        stretch between the two points, not a second way beside it - the
        review asked for it and R13 is the place for it. Both ends must be
        nodes of one contour at the elevation being drawn at: a line that
        ends on a different contour, or on one at another level, still joins
        as it did.

        Returns the commands, the contour, and how many nodes were drawn.
        """
        temp = square.ways[wid]
        ele = temp.ele
        if ele is None or node in temp.refs or self.redraw_origin is None:
            return None
        # the contour the line began on, as recorded when it began, rather than
        # whichever way happens to hold both ends: two contours at one
        # elevation can share a node, and the wrong one would be spliced.
        # A way's direction means nothing anywhere else, but a coastline
        # carries the land on its left and the sea on its right, so it is
        # never re-spliced or turned: _way_at never names one as the origin
        origin_square, origin_id = self.redraw_origin
        target = origin_square.ways.get(origin_id)
        began = temp.refs[0] if at_end else temp.refs[-1]
        if (target is None or origin_square is not square or target.id == wid or target.ele != ele
                or began not in target.refs or node not in target.refs):
            return None
        run = list(temp.refs) if at_end else list(reversed(temp.refs))
        # a last point put down on top of where it joins is that node twice
        # over, and a segment of no length between them
        if len(run) > 1:
            x, y = self.layer.node_xy(square, node)
            lx, ly = self.layer.node_xy(square, run[-1])
            if math.hypot(lx - x, ly - y) < self._px(4.0):
                run.pop()
        run.append(node)                                  # from where it began to where it came back
        i, j = target.refs.index(began), target.refs.index(node)
        if i > j:
            i, j = j, i
            run.reverse()
        cmds: list[edits.Command] = []
        if target.closed:
            # two ways round a ring; the one it was drawn along is the one meant
            body = len(target.refs) - 1
            inner, outer = target.refs[i:j + 1], target.refs[j:-1] + target.refs[:i + 1]
            if self._how_far(square, run[1:-1], outer) < self._how_far(square, run[1:-1], inner):
                cmds.append(edits.RotateRing(target.id, j))
                i, j = 0, (i - j) % body
                run.reverse()
        cmds.append(edits.ReplaceSection(target.id, i, j, run))
        cmds.append(edits.DeleteWay(wid))                 # after the splice, so its nodes are not orphans
        drawn = len(run) - 2
        return edits.Compound(cmds, f'redraw {drawn} nodes of a {format_ele(ele)} m contour'), target, drawn

    def _on_origin(self, square: Square, node: int) -> bool:
        """Is this node one of the contour a redraw began on?"""
        if self.redraw_origin is None:
            return False
        sq, wid = self.redraw_origin
        way = sq.ways.get(wid)
        return sq is square and way is not None and node in way.refs

    def _landform(self) -> str | None:
        """What is being drawn, when it is a landform (#191) - the draw
        tool's machinery is the landform tool's - or None for a contour."""
        return self.landform_kind if self.tool == 'landform' else None

    def _new_tags(self, tag: str) -> dict:
        """A new line's tags: a contour's elevation, or what landform it is."""
        kind = self._landform()
        return {'natural': kind} if kind is not None else {'ele': tag}

    def _what(self, ele: float) -> str:
        """The line being drawn, said."""
        kind = self._landform()
        return f'the {kind.replace("_", " ")}' if kind is not None else f'the {format_ele(ele)} m contour'

    def _alike(self, way: Way, ele: float) -> bool:
        """Whether a way is one a line being drawn continues or joins: a
        contour at its level, never a coastline; a landform of its kind."""
        kind = self._landform()
        if kind is not None:
            return way.tags.get('natural') == kind
        return way.ele == ele and not is_coastline(way)

    def set_landform_kind(self, kind: str) -> None:
        """What the landform tool draws, and the tool taken up to draw it."""
        if kind not in LANDFORM_TOOL_KINDS:
            raise ValueError(kind)
        if kind != self.landform_kind and self.tool == 'landform':
            self._stop_drawing()
        self.landform_kind = kind
        self.set_tool('landform')
        self.message.emit(f'drawing {_a(kind)}: as a contour is drawn - click or drag, '
                          'Enter or a right click ends it' + (' and closes it' if kind in AREA_KINDS else '')
                          + (' - its low side on the right' if kind in ('cliff', 'earth_bank') else ''))
        self.landformKindChanged.emit(kind)

    def finish_line(self):
        """End the line. A redraw joins back to the contour it began on if
        its last node came near one - which is what the mapper was aiming at,
        rather than at a particular node of it."""
        if self.drawing is not None and self.redraw_origin is not None:
            square, wid, at_end = self.drawing
            way = square.ways.get(wid)
            sq, owid = self.redraw_origin
            origin = sq.ways.get(owid)
            if way is not None and origin is not None and way.ele is not None:
                last = way.refs[-1 if at_end else 0]
                node = self._nearest_of(sq, origin, self.layer.node_xy(square, last), self._px(FINISH_PX))
                if node is not None and node != last:
                    self._close_onto(square, wid, at_end, node, way.ele)
                    return
                # not back on it. Ended here, the line would be left hanging off
                # the node it began on - a contour of three branches, which
                # qhfreddy found two of (#201). It stays open instead
                self.message.emit(f'a redraw ends back on the {format_ele(way.ele)} m contour it began on - '
                                  'bring the line back near one of its nodes, or Escape drops it')
                self.overlay.update()
                return
        kind = self._landform()
        if self.drawing is not None and kind is not None:
            square, wid, _ = self.drawing
            way = square.ways.get(wid)
            if way is not None and kind in AREA_KINDS and not way.closed:
                # an area ends closed (#191): three points at least, or it is none
                if len(way.refs) < 3:
                    self.message.emit(f'a {kind.replace("_", " ")} is an area: three points at least')
                    return
                self.do(square, edits.ExtendWayWithExisting(wid, True, way.refs[0]))
            if wid in square.ways:
                self.selection = Selection(square, square.ways[wid])
                self.message.emit(f'{kind.replace("_", " ")} drawn: give it its '
                                  + ('top and its height' if kind in ('cliff', 'earth_bank') else
                                     'level' if kind in AREA_KINDS else
                                     'heights - grade it, or levels at its points'))
        self._stop_drawing()

    def _nearest_of(self, square: Square, way: Way, point: tuple[float, float], within: float) -> int | None:
        best, best_d = None, within
        for ref in way.refs:
            if ref not in square.nodes:
                continue
            x, y = self.layer.node_xy(square, ref)
            d = math.hypot(x - point[0], y - point[1])
            if d <= best_d:
                best, best_d = ref, d
        return best

    def _way_at(self, square: Square, node: int, ele: float) -> Way | None:
        """The contour at this elevation holding a node, if there is one - and
        never a coastline, which is never redrawn: its direction is where the
        sea is, and a coastline here carries ele=0 as well, so the elevation
        alone does not keep it out."""
        return next((w for w in square.ways.values() if w.ele == ele and node in w.refs and not is_coastline(w)),
                    None)

    def _crossings_along(self, square: Square, way: Way, refs: list[int]) -> list:
        """What a run of a way's own refs crosses, now that it is in place."""
        found: list = []
        for a, b in pairwise(refs):
            if a not in square.nodes or b not in square.nodes:
                continue
            for c in self.layer.crossings(self.layer.node_xy(square, a), self.layer.node_xy(square, b), way.ele):
                if c not in found:
                    found.append(c)
        return found

    def _how_far(self, square: Square, drawn: list[int], arc: list[int]) -> float:
        """How far what was drawn lies, on average, from a stretch of the
        contour - ends included, so the stretch is the whole polyline.

        Asked this way round, from the drawing to the stretch. The other way
        round reads zero for a stretch with no nodes between its ends, which
        is any two neighbours in the file: clicking those and drawing the long
        way round then replaced nothing at all and left the original where it
        was, which is what the review saw.
        """
        pts = np.array([self.layer.node_xy(square, r) for r in arc], dtype=float)
        if len(pts) < 2:
            return float('inf')
        a, b = pts[:-1], pts[1:]
        if not drawn:
            # nothing was drawn between the two ends, so there is nothing for a
            # stretch to be near: take the one that is shorter on the ground,
            # which is a length like the other answer rather than a node count
            return float(np.hypot(*(b - a).T).sum())
        total = 0.0
        for nid in drawn:
            _, d = geometry.nearest_point_on_segments(self.layer.node_xy(square, nid), a, b)
            total += float(d.min())
        return total / len(drawn)

    def _continuable(self, ele: float) -> tuple[Square, Way, bool] | None:
        """The contour whose end the snap is on, if it is at this elevation
        and not closed: (square, way, at the end rather than the start)."""
        if self.snap is None:
            return None
        square, nid, _, _ = self.snap
        for way in square.ways.values():
            if self._alike(way, ele) and not way.closed and len(way.refs) >= 2:
                if way.refs[-1] == nid:
                    return square, way, True
                if way.refs[0] == nid:
                    return square, way, False
        return None

    def blocking(self) -> list:
        """The crossings that refuse a click - every one but those with the
        contour a redraw began on."""
        if self.redraw_origin is None:
            return self.crossing
        sq, wid = self.redraw_origin
        return [c for c in self.crossing if not (c[0] is sq and c[1].id == wid)]

    def _stop_drawing(self):
        if self.drawing is not None and self.redraw_origin is not None:
            # a redraw not brought back - Escape, another tool, another set:
            # taken back, not left as a fork (#201). One step, which undo
            # puts back
            square, wid, _ = self.drawing
            if wid in square.ways:
                self.drawing = None
                self.do(square, edits.DeleteWay(wid))
                sel = self.selection
                if sel is not None and sel.square is square and sel.way is not None and sel.way.id == wid:
                    self.selection = None            # not a way that is gone
                self.message.emit('the redraw was dropped: it did not come back to the contour')
        self.drawing = None
        self.pending = None
        self.crossing = []
        self.redraw_origin = None
        self.overlay.update()

    def _update_snap(self, pos: QPointF):
        hit = self._snap_at(pos.x(), pos.y())
        if hit is None:
            self.snap = None
            return
        square, nid, (x, y) = hit
        self.snap = (square, nid, x, y)

    def _snap_at(self, x: float, y: float):
        """The node a line being drawn snaps to near a scene point, as
        (square, id, (x, y)), or None. A contour's: any node of a line. A
        landform's (#191): a node of a landform - its own to continue or
        close, another's to meet - or a peak, a saddle, a sinkhole, where a
        ridge or a valley naturally runs; never a contour's, which would tie
        the two together."""
        tol = self._px(SNAP_PX)
        if self._landform() is None:
            hit = self.layer.pick_node(x, y, tol)
            return None if hit is None else (hit[0], hit[1], self.layer.node_xy(hit[0], hit[1]))
        spot = self.layer.pick_spot(x, y, tol, self.view.zoom)
        if spot is not None:
            sq, nid = spot[0], spot[1]
            node = sq.nodes.get(nid)
            if node is not None and node.tags.get('natural') in held.SPOT_KINDS:
                return sq, nid, m.lonlat_to_scene(node.lon, node.lat)
        for sq, way, _d in self.layer.pick_lines(x, y, tol) + [
                (w[0], w[1], w[2]) for w in self.layer.pick_waters(x, y, tol)]:
            if landform_kind(way.tags) is None:
                continue
            best = self._nearest_of(sq, way, (x, y), tol)
            if best is not None:
                return sq, best, self.layer.node_xy(sq, best)
        return None

    def _point(self, pos: QPointF) -> tuple[float, float]:
        return (self.snap[2], self.snap[3]) if self.snap else (pos.x(), pos.y())

    def _anchor(self) -> tuple[float, float] | None:
        """Where the rubber band starts: the last node drawn, or the first click."""
        if self.drawing:
            square, wid, at_end = self.drawing
            way = square.ways.get(wid)
            if way is None:
                return None
            return self.layer.node_xy(square, way.refs[-1 if at_end else 0])
        if self.pending:
            return m.lonlat_to_scene(*self.pending[2])
        return None

    def drawing_distance(self) -> tuple[str, tuple[float, float]] | None:
        """Point by point, the ground from the last node to where the next
        would go, written, and where that is - or None: not drawing, or a
        fast draw's stroke under way. Measured as the scale bar is, at the
        middle of the two: over a step, as true as the bar."""
        if self.tool not in DRAWING or self._stroke is not None:
            return None
        anchor = self._anchor()
        target = (self.snap[2], self.snap[3]) if self.snap else self.cursor
        if anchor is None or target is None:
            return None
        from .scale import metres_per_scene_unit
        _, lat = m.scene_to_lonlat((anchor[0] + target[0]) / 2, (anchor[1] + target[1]) / 2)
        d = math.hypot(target[0] - anchor[0], target[1] - anchor[1]) * metres_per_scene_unit(lat)
        return labels.metres(d), target

    def _update_crossing(self):
        a = self._anchor()
        if a is None or self.cursor is None:
            self.crossing = []
            return
        if self._landform() is not None:
            self.crossing = []                         # a ridge runs across the contours
            return
        q = (self.snap[2], self.snap[3]) if self.snap else self.cursor
        self.crossing = self.layer.crossings(a, q, self.elevation.value)
        if self.blocking():
            self.message.emit(self._describe_crossing(self.blocking()))

    @staticmethod
    def _describe_crossing(found) -> str:
        square, way, proper = found[0]
        what = f'the {format_ele(way.ele)} m contour' if way.ele is not None else 'a way'
        verb = 'crosses' if proper else 'meets'
        more = f' and {len(found) - 1} more' if len(found) > 1 else ''
        return f'{verb} {what}{more} - contours may not cross'

    # ----------------------------------------------------------- select
    def delete_way(self):
        """The selected contour, whole, whether a node of it or the line is
        what was clicked - the way to be rid of a contour that should not be
        there at all."""
        sel = self.selection
        if sel is None:
            self.message.emit('nothing selected')
            return
        if sel.relation is not None:
            self._delete_relation(sel)
            return
        if sel.way is None:
            # a spot height is selected: Delete takes it, and this is the
            # action for being rid of a whole contour
            self.message.emit('that is a spot height, not a contour')
            return
        if sel.way.id not in sel.square.ways:
            self.selection = None
            self.message.emit('that contour is already gone')
            return
        nodes, what = len(sel.way.refs), format_ele(sel.way.ele) if sel.way.ele is not None else None
        self.do(sel.square, edits.DeleteWay(sel.way.id))
        self.selection = None
        self.message.emit(f'deleted the {what} m contour, {nodes} nodes' if what
                          else f'deleted a way of {nodes} nodes')
        self.overlay.update()

    def cut_loop(self, loop):
        """O: the loop chosen in the Validation panel cut out of its contour - G8c.
        Proposed with what goes struck through, accepted as one step: on a
        closed contour it is the shorter of the two sides that goes, and
        which that is should be seen before it is done."""
        if loop is None:
            self.message.emit('choose a contour that crosses itself in the Validation panel, '
                              'then O cuts out the loop')
            return
        square = self.working_set.squares.get(loop.contour[0]) if self.working_set else None
        way = square.ways.get(loop.contour[1]) if square is not None else None
        if way is None:
            self.message.emit(f'way {loop.contour[1]} is no longer there')
            return
        c = loops.cut(square, way, loop, self.history.alloc)
        if isinstance(c, str):
            self.message.emit(f'not cut: {c}')
            return
        self.set_tool('select')
        self.selection = Selection(square, way)
        nodes = f'{c.nodes} node{"s" * (c.nodes != 1)}'
        text = (f'{c.doubles} node{"s" * (c.doubles != 1)} of the {format_ele(way.ele)} m contour held '
                'twice in a row, held once' if c.doubles else
                f'cut out the loop: {c.metres:,.0f} m of the {format_ele(way.ele)} m contour and {nodes} go')
        self._set_proposal(Proposal(
            square, way, c.command, text, issues=[], removed=[[m.lonlat_to_scene(lon, lat) for lon, lat in c.removed]],
            kind='loop'))

    def delete_selected(self):
        if self.picked:
            self._delete_picked()
            return
        sel = self.selection
        if sel is None:
            self.message.emit('nothing selected')
            return
        if sel.relation is not None:
            self._delete_relation(sel)
            return
        if sel.spot:
            if sel.node not in sel.square.nodes:
                # as the contour action checks its way: DeleteNode pops the
                # node and a menu item is reachable without a history move in
                # between, so this is the difference between a message and a
                # KeyError out of a menu
                self.selection = None
                self.message.emit('that spot height is already gone')
                return
            spot = self.layer.spots.get((sel.square.name, sel.node))
            what = format_ele(spot.ele) if spot else None
            self.do(sel.square, edits.DeleteNode(sel.node))
            self.selection = None
            self.message.emit(f'deleted the {what} m spot height' if what else 'deleted a spot height')
        elif (sel.node is not None and sel.way is not None
              and (sel.square.name, sel.way.id) in self.layer.water and not self._line(sel.square, sel.way)):
            # a point on a river: Delete takes its level, not the point. The
            # vertex is upstream's and comes back on the next import - G5a -
            # where the level is the mapper's and would not
            node = sel.square.nodes.get(sel.node)
            if node is None or 'ele' not in node.tags:
                self.message.emit("no level at that point; a river's vertices are upstream's")
                return
            was = node.tags['ele']        # before the step: it replaces the tags
            after = {k: v for k, v in node.tags.items() if k != 'ele'}
            self.do(sel.square, edits.SetNodeTags(sel.node, dict(node.tags), after))
            self.message.emit(f'removed the {was} m level')
        elif sel.node is not None:
            self.do(sel.square, edits.DeleteNode(sel.node))
            self.selection = Selection(sel.square, sel.way) if sel.way.id in sel.square.ways else None
            self.message.emit('deleted a node')
        else:
            self.do(sel.square, edits.DeleteWay(sel.way.id))
            self.selection = None
            kind = landform_kind(sel.way.tags)
            self.message.emit(f'deleted the {kind.replace("_", " ")}' if kind else
                              f'deleted the {format_ele(sel.way.ele)} m contour' if sel.way.ele is not None
                              else 'deleted a way')
        self.overlay.update()

    def _delete_picked(self) -> None:
        """Every node picked deleted, as one step across the squares - but a
        river's: its vertices are upstream's and come back on the next import
        (G5a), so they stay, and are said."""
        steps, gone, kept = [], 0, 0
        for name, ids in self.picked.items():
            sq = self.working_set.square(name)
            if sq is None:
                continue
            river = {r for (sn, wid) in self.layer.water if sn == name and wid in sq.ways
                     and not self._line(sq, sq.ways[wid]) for r in sq.ways[wid].refs}
            ids = [i for i in sorted(ids) if i in sq.nodes]
            mine = [i for i in ids if i not in river]
            kept += len(ids) - len(mine)
            if mine:
                steps.append((sq, edits.Compound([edits.DeleteNode(i) for i in mine],
                                                 f'delete {len(mine)} nodes')))
                gone += len(mine)
        self.do_across(steps)
        self.set_picked({})
        said = f'deleted {gone:,} node{"s" * (gone != 1)}'
        if kept:
            said += f"; {kept:,} on rivers kept - a river's vertices are upstream's"
        self.message.emit(said)
        self.overlay.update()

    def set_level(self):
        """L: the active elevation, as the level of the selected water - R24
        by hand, G6a. Water only, as the menu says; the selection panel is
        what re-levels a contour or a spot height, through ``set_ele`` as this
        does."""
        sel = self.selection
        if sel is not None and sel.relation is None and not (
                sel.way is not None and (sel.square.name, sel.way.id) in self.layer.water):
            self.message.emit('setting a level is for water - a contour takes its level '
                              'when it is drawn')
            return
        self.set_ele(self.elevation.value)

    def set_spot_kind(self, kind: str | None) -> bool:
        """The selected spot height's kind - its ``natural`` tag: a peak, a
        volcano, a saddle, a sinkhole, or None for a plain spot height. One
        step on the history. What the build makes of each is #191's: a saddle
        is read as the top of a pass, a sinkhole may be as low as it likes, a
        peak and a plain one are what they always were."""
        sel = self.selection
        if sel is None or not sel.spot or sel.node not in sel.square.nodes:
            self.message.emit('no spot height selected')
            return False
        sq, node = sel.square, sel.square.nodes[sel.node]
        if node.tags.get('natural') == kind:
            return False
        after = {k: v for k, v in node.tags.items() if k != 'natural'}
        if kind:
            after['natural'] = kind
        self.do(sq, edits.SetNodeTags(sel.node, dict(node.tags), after))
        self.message.emit(f'spot height: {kind or "plain"}')
        return True

    def set_landform(self, kind: str) -> bool:
        """The selected landform made another - its ``natural`` tag: a ridge
        an arete, a valley a gorge, a cliff a ridge; any kind to any other,
        its other tags kept (#191). A way, or a flat area's relation. One step
        on the history.

        A contour is made a landform, and a landform with one height a
        contour - ``kind`` 'contour' - by ``edits.contour_landform`` (R55): a
        cliff turned so the contours beside it put its low side on its
        right."""
        sel = self.selection
        feature = None
        if sel is not None and sel.relation is not None:
            feature = sel.relation
        elif sel is not None and sel.way is not None and not sel.spot:
            feature = sel.way
        contour = self.selected_contour()
        if contour is not None and kind == 'contour':
            return False
        if contour is not None or (kind == 'contour' and sel is not None and sel.relation is None
                                   and feature is not None):
            return self._contour_landform(sel.square, feature, kind)
        if feature is None or landform_kind(feature.tags) is None:
            self.message.emit('no landform selected')
            return False
        was = feature.tags.get('natural')
        if kind == was:
            return False
        if kind == 'contour':
            self.message.emit(f'a {was.replace("_", " ")} relation has no one way to be a contour')
            return False
        after = {**feature.tags, 'natural': kind}
        cmd = (edits.SetRelationTags(feature.id, dict(feature.tags), after) if sel.relation is not None
               else edits.SetTags(feature.id, dict(feature.tags), after))
        self.do(sel.square, cmd)
        self.message.emit(f'{was.replace("_", " ")} made {_a(kind)}')
        self.overlay.update()
        return True

    def selected_contour(self) -> Way | None:
        """The contour selected, whole or by a node of it - not a coastline,
        water, a landform or a fill line - or None."""
        sel = self.selection
        if sel is None or sel.relation is not None or sel.way is None or sel.spot or self.picked:
            return None
        way = sel.way
        if (way.ele is None or landform_kind(way.tags) is not None or is_coastline(way)
                or 'danu:fill' in way.tags or (sel.square.name, way.id) in self.layer.water):
            return None
        return way

    def _contour_landform(self, square: Square, way: Way, kind: str) -> bool:
        """A contour made a landform, or a landform a contour (R55)."""
        if kind != 'contour' and kind not in LANDFORM_TOOL_KINDS:
            raise ValueError(kind)
        reverse = False
        if kind in edits.DIRECTED:
            back, right = checks_landforms.square_votes(square, way)
            reverse = back > right
        was = (f'the {format_ele(way.ele)} m contour' if landform_kind(way.tags) is None
               else f'the {way.tags["natural"].replace("_", " ")}')
        cmd = edits.contour_landform(square, way.id, kind, reverse=reverse)
        if isinstance(cmd, str):
            self.message.emit(f'not changed: {cmd}')
            return False
        self.do(square, cmd)
        if kind == 'contour':
            said = f'{was} made a contour at {format_ele(way.ele)} m'
        elif kind in edits.DIRECTED:
            said = (f'{was} made {_a(kind)}, its top at {format_ele(way.ele)} m - '
                    + ('turned so its low side is on its right, as the contours beside it say' if reverse
                       else 'its low side on its right; R reverses it'))
        elif kind in edits.FLAT_KINDS:
            said = f'{was} made {_a(kind)}, held flat at {format_ele(way.ele)} m'
        else:
            said = f'{was} made {_a(kind)}, with no levels yet: G grades it'
        self.message.emit(said)
        self.overlay.update()
        return True

    def set_height(self, value: float | None) -> bool:
        """The selected cliff's or earth bank's ``height`` - the drop from
        its top to its foot, on its right - set, or taken off with None. One
        step on the history (#191)."""
        sel = self.selection
        if sel is None or sel.way is None or not cliff.is_cliff(sel.way):
            self.message.emit('no cliff selected')
            return False
        if value is not None and value <= 0:
            self.message.emit('a cliff drops: its height is more than 0 m')
            return False
        sq, way = sel.square, sel.way
        after = {k: v for k, v in way.tags.items() if k != 'height'}
        if value is not None:
            after['height'] = format_ele(value)
        if after == way.tags:
            return False
        self.do(sq, edits.SetTags(way.id, dict(way.tags), after))
        what = f'{format_ele(value)} m' if value is not None else 'no height'
        self.message.emit(f'{way.tags["natural"].replace("_", " ")} height: {what}')
        self.overlay.update()
        return True

    def set_ele(self, value: float | None) -> bool:
        """The selection's elevation set to ``value``, or cleared with None -
        the one property the selection panel edits, and what L does with the
        active elevation. Answers whether anything changed.

        - A **contour** is its elevation: setting re-levels it, the edit there
          was no way to make before; clearing is refused, since a way with no
          elevation is not a contour. A node of one is the contour.
        - A **spot height** likewise: setting moves its value, clearing is
          refused - Delete removes it.
        - A **lake** takes one level, on its relation or on its one closed way;
          clearing takes it off.
        - A **river** takes a level at a point - the vertex selected - because
          it descends; selected whole, it is asked for a point. A river area
          is refused outright: R27, flowing water is never held flat.
        """
        sel = self.selection
        if sel is None:
            self.message.emit('nothing selected')
            return False
        text = format_ele(value) if value is not None else None
        sq = sel.square

        def retagged(tags: dict) -> dict:
            if text is None:
                return {k: v for k, v in tags.items() if k != 'ele'}
            return {**tags, 'ele': text}

        def unchanged(tags: dict) -> bool:
            # the level it already has is no step on the history - so L at a
            # lake already at the active elevation, and Enter on the panel's
            # unchanged field, leave Ctrl+Z where it was
            if retagged(tags) == tags:
                self.message.emit(f'already {what}')
                return True
            return False

        what = f'{text} m' if text is not None else 'no level'
        if sel.relation is not None:
            rel = sel.relation
            if rel.id not in sq.relations:
                self.selection = None
                self.message.emit('that relation is already gone')
                return False
            name = rel.tags.get('name') or 'the lake'
            if flows(rel.tags):
                self.message.emit(f'{name} flows, so it has no one level (R27): grade it instead')
                return False
            if unchanged(rel.tags):
                return False
            after = retagged(rel.tags)
            follow = flatten.relevel(sq, rel, after.get('ele'))
            self.do(sq, edits.Compound([edits.SetRelationTags(rel.id, dict(rel.tags), after), *follow],
                                       name=f'{name}: {what}'))
            self.message.emit(f'{name}: {what}' + _FOLLOW * bool(follow))
        elif sel.spot:
            if sel.node not in sq.nodes:
                self.selection = None
                self.message.emit('that spot height is already gone')
                return False
            if value is None:
                self.message.emit('a spot height is its elevation - Delete removes it')
                return False
            node = sq.nodes[sel.node]
            if unchanged(node.tags):
                return False
            self.do(sq, edits.SetNodeTags(sel.node, dict(node.tags), retagged(node.tags)))
            self.message.emit(f'spot height: {what}')
        elif sel.way is not None and cliff.is_cliff(sel.way):
            # its top's elevation (#191), on the way, set or taken off: a
            # cliff with none is still a cliff, a wall the fill does not cross
            way = sel.way
            if unchanged(way.tags):
                return False
            self.do(sq, edits.SetTags(way.id, dict(way.tags), retagged(way.tags)))
            self.message.emit(f'{way.tags["natural"].replace("_", " ")} top: {what}')
        elif sel.way is not None and (sq.name, sel.way.id) in self.layer.water:
            way = sel.way
            name = way.tags.get('name')
            if sel.node is not None and sel.node in sq.nodes:
                node = sq.nodes[sel.node]
                if unchanged(node.tags):
                    return False
                self.do(sq, edits.SetNodeTags(sel.node, dict(node.tags), retagged(node.tags)))
                kind = landform_kind(way.tags)
                self.message.emit(f'{what} at a point on {name or ("the " + kind.replace("_", " ") if kind else "the river")}')
            elif way.closed and flows(way.tags):
                self.message.emit(f'{name or "a river area"} flows, so it has no one level '
                                  '(R27): grade it instead')
                return False
            elif flows(way.tags) or not way.closed:
                self.message.emit('a river descends, so its level is set at a point on it: '
                                  'click one of its vertices, or grade it')
                return False
            elif not (water_tags(way.tags) or flat_tags(way.tags)):
                self.message.emit('more than one water relation names this ring; '
                                  'the level belongs to the lake, not to its ring')
                return False
            else:
                if unchanged(way.tags):
                    return False
                after = retagged(way.tags)
                follow = flatten.relevel(sq, way, after.get('ele'))
                self.do(sq, edits.Compound([edits.SetTags(way.id, dict(way.tags), after), *follow],
                                           name=f'{name or "the lake"}: {what}'))
                self.message.emit(f'{name or "the lake"}: {what}' + _FOLLOW * bool(follow))
        elif sel.way is not None:
            if value is None:
                self.message.emit('a contour is its elevation - without one it is not a contour')
                return False
            way = sel.way
            if unchanged(way.tags):
                return False
            self.do(sq, edits.SetTags(way.id, dict(way.tags), retagged(way.tags)))
            self.message.emit(f'contour re-levelled to {what}')
        else:
            return False
        self.overlay.update()
        return True

    def grade(self):
        """G: a level from the contours, for the selected water - R24's other
        half, G6b - proposed, not applied. Enter accepts it as one step,
        Escape drops it.

        A river is graded between the contours it crosses, by distance along
        it, descending only: ``profile.grade_along``, the batch grader's rule.
        A span where the contours climb is left ungraded and said so - not
        forced down, which would invent ground nobody drew. A lake takes its
        outlet, failing that the lowest contour on its rim:
        ``ContourLayer.outlet``, the batch grader's rule again. A river area is
        refused - R27, and it is graded through the river that runs down it.
        """
        self._last_grade = 'chain'
        sel = self.selection
        if sel is None:
            self.message.emit('nothing selected')
            return
        sq = sel.square
        if sel.relation is not None and water_tags(sel.relation.tags):
            # R27 for a relation as for a closed way: a river area mapped as a
            # multipolygon went down the lake path and was proposed one flat
            # level, which is how the Bosco River's area got its mouth's height
            if flows(sel.relation.tags):
                self.message.emit(f'{sel.relation.tags.get("name") or "a river area"} flows, '
                                  'so it has no one level (R27): grade the river that runs '
                                  'down it')
            else:
                self._propose_lake(sq, sel.relation)
        elif sel.way is not None and cliff.is_cliff(sel.way):
            self.message.emit('a cliff is not graded: give it the elevation of its top and its height')
        elif sel.relation is not None and flat_tags(sel.relation.tags) or (
                sel.way is not None and sel.way.closed and flat_tags(sel.way.tags)
                and not water_tags(sel.way.tags)):
            self.message.emit('a dry lake or a plateau is held flat: give it its level, or flatten it')
        elif sel.way is not None and (sq.name, sel.way.id) in self.layer.water:
            way = sel.way
            if way.closed and flows(way.tags):
                self.message.emit('a river area flows, so it has no one level (R27): '
                                  'grade the river that runs down it')
            elif way.closed and water_tags(way.tags):
                self._propose_lake(sq, way)
            elif way.closed:
                self.message.emit('more than one water relation names this ring; '
                                  'grade the lake, not its ring')
            else:
                self._propose_river(sq, way)
        else:
            self.message.emit('grading is for water - select a river or a lake')

    def _along_chain(self, chain):
        """A chain's vertices in one order, as (square, node id), each one's
        distance along it, and where contours cross it - the pieces end to
        end, each turned to continue the last, the distances and crossings
        carried across each link and across any gap walked."""
        seq, dist, known, offset = [], [], [], 0.0
        crossed = {(j.after, j.before): j for j in chain.joins}
        for i, link in enumerate(chain.links):
            refs, d = self.layer.along(link.square, link.way)
            if len(refs) < 2:
                continue
            cr = self.layer.crossings_of(link.square, link.way)
            length = d[-1]
            if link.backwards:
                refs, d = refs[::-1], [length - x for x in reversed(d)]
                cr = [(length - x, e) for x, e in cr]
            if i:
                j = crossed.get((chain.links[i - 1].way.id, link.way.id))
                if j is not None:
                    offset += j.gap_m              # a gap: its length is distance too
                elif seq and seq[-1][1] == refs[0]:
                    refs, d = refs[1:], d[1:]       # the node the two share, once
            seq += [(link.square, r) for r in refs]
            dist += [offset + x for x in d]
            known += [(offset + x, e) for x, e in cr]
            offset += length
        return seq, dist, sorted(set(known))

    def _at_crossings(self, sq: Square, way: Way, seq, dist, known, near_m: float = 1.0):
        """A landform's vertices with a new one wherever a contour crosses it
        between two of its own (#191): a ridge drawn as a few long strokes
        across the contours has no point there to carry their level - an
        arete of two points crossing thirteen contours graded none - and the
        held line is its levels at its points. Answers the sequence and the
        distances with the new points in place, and the new points as
        {node id: (lon, lat)}, their ids taken from the square's allocator."""
        if len(seq) < 2:
            return seq, dist, {}
        alloc = self.history.alloc(sq)
        coords = [(sq.nodes[r].lon, sq.nodes[r].lat) for _s, r in seq]
        out_seq, out_dist, added = [seq[0]], [dist[0]], {}
        cross = sorted({d for d, _e in known})
        j = 0
        for k in range(len(seq) - 1):
            d0, d1 = dist[k], dist[k + 1]
            while j < len(cross) and cross[j] <= d0 + near_m:
                j += 1
            while j < len(cross) and cross[j] < d1 - near_m:
                d = cross[j]
                f = (d - d0) / (d1 - d0)
                (x0, y0), (x1, y1) = coords[k], coords[k + 1]
                nid = alloc.take()
                added[nid] = (x0 + (x1 - x0) * f, y0 + (y1 - y0) * f)
                out_seq.append((sq, nid))
                out_dist.append(d)
                j += 1
            out_seq.append(seq[k + 1])
            out_dist.append(d1)
        return out_seq, out_dist, added

    def _propose_river(self, sq: Square, way: Way) -> None:
        """A river graded as the chain it belongs to - G6d. The ways it was
        split into, end to end, crossing gaps of up to ``chains.TOLERANCE_M``
        between free ends: the vertices in one order, the distances and the
        crossings carried across each link, one grade along the lot."""
        kind = held.landform(way)
        if kind is not None:
            # a ridge or a valley drawn as a line (#191): the way alone - the
            # river network's chains are of rivers - and no shore to run to
            chain = Chain([Link(sq, way, False)])
            seq, dist, known = self._along_chain(chain)
            seq, dist, added = self._at_crossings(sq, way, seq, dist, known)
        else:
            added = {}
            chain = Network(self.working_set).chain_of(sq, way)
            seq, dist, known = self._along_chain(chain)
            water = _water_ends(self._shore_lines(), seq, dist)
            known = _with_ends(known, water)
        name = way.tags.get('name') or f'way {way.id}'
        pieces = len(chain.links)
        if len(known) < 2:
            self.message.emit(f'{name} crosses {len(known)} contour'
                              f'{"" if len(known) == 1 else "s"}'
                              + (f' along its {pieces} ways' if pieces > 1 else '')
                              + ' - not enough to grade from')
            return
        if held.is_crest(way):
            # a crest rises and falls between the contours it crosses: graded
            # straight between each pair, nothing rejected, no way downstream
            levels, rejected, upstream = profile.grade_crest(known, dist), [], False
        else:
            levels, rejected, upstream = profile.grade_along(known, dist)
        # to the decimetre: the build rasterises to the metre, and a level
        # interpolated to the millimetre is precision nobody measured - but a
        # metre would make a slow river a staircase
        levels = [round(v, 1) if v is not None else None for v in levels]
        current = [None if r in added else parse_ele(s2.nodes[r].tags.get('ele')) for s2, r in seq]

        def lonlat(s2, r):
            return added[r] if r in added else (s2.nodes[r].lon, s2.nodes[r].lat)
        # an imported node is one OSM node in every file that holds it - a
        # junction in two squares of the chain, or a node a contour in a third
        # square was snapped to - and its level goes into every one of them
        everywhere = list(self.working_set.squares.values())
        changes: dict = {}
        replaced = 0
        for (s2, r), lv, cur in zip(seq, levels, current, strict=True):
            if lv is None:
                continue
            text = format_ele(lv)
            if r in added:
                changes.setdefault(s2.name, {})[r] = ({}, {'ele': text})
                continue
            for holder in ([s2] if r < 0 else [x for x in everywhere if r in x.nodes]):
                tags = holder.nodes[r].tags
                if tags.get('ele') == text or r in changes.get(holder.name, {}):
                    continue
                if holder is s2:
                    replaced += cur is not None
                changes.setdefault(holder.name, {})[r] = (dict(tags), {**tags, 'ele': text})
        steps = []
        by_name = {x.name: x for x in everywhere}
        for sq_name, ch in changes.items():
            ids = tuple(link.way.id for link in chain.links if link.square.name == sq_name)
            levels_set = edits.SetNodeLevels(ch, ids, f'grade {name}')
            if added and sq_name == sq.name:
                # the points at its crossings put in first, then levelled with
                # the rest: one step, and Ctrl+Z takes both back
                # each at its place in the finished way, in order, so each
                # index is right when it goes in; the way itself kept, so a
                # selection of it stays one
                inserts = [edits.InsertNode(way.id, i, r, added[r])
                           for i, (_s, r) in enumerate(seq) if r in added]
                levels_set = edits.Compound([*inserts, levels_set], f'grade {name}')
            steps.append((by_name[sq_name], levels_set))
        graded = [v for v in levels if v is not None]
        # points counted as nodes, not as places along the chain: a way that
        # passes through one of its own nodes twice - Wandrasoon Creek's
        # 30384414 does - gives that node two distances and two levels, and the
        # first visit in walking order is the one written above. That is not
        # always the upstream one - the chain is walked in the direction the
        # clicked way was drawn - but the two levels lie between the same two
        # crossings, a few metres apart
        points = len({(s2.name, r) for s2, r in seq})
        levelled = len({(s2.name, r) for (s2, r), lv in zip(seq, levels, strict=True)
                        if lv is not None})
        # proposed even when nothing grades: the profile is what shows why
        parts = [f'{name}' + (f': a chain of {pieces} ways' if pieces > 1 else '')
                 + f', {len(known)} crossings, {levelled} of {points} points levelled'
                 + (f', {max(graded):g} to {min(graded):g} m' if graded else '')]
        if added:
            parts.append(f'{len(added)} point{"s" * (len(added) != 1)} added where contours cross it')
        # a span is left ungraded only where the contours climb: the contours
        # and the river disagreeing
        if rejected:
            parts.append(f'{len(rejected)} span{"s" * (len(rejected) != 1)} left ungraded '
                         '- where the contours climb')
        river = [lonlat(s2, r) for s2, r in seq]
        steep = [] if held.is_crest(way) else contradict.find(self.working_set, river, dist, levels)
        if steep:
            parts.append(steep_part(len(steep)))
        if upstream:
            parts.append('drawn upstream - graded from its higher end')
        if chain.joins:
            # crossed for the grade, and said - each in the list, with where
            # it is - so the mapping error is fixed where it was made rather
            # than hidden here
            parts.append(f'walked across {len(chain.joins)} gap'
                         f'{"s" * (len(chain.joins) != 1)} between its ways - '
                         'a mapping error, to join upstream')
        if replaced:
            parts.append(f'replaces {replaced} level{"s" * (replaced != 1)} set before')
        if not steps and levelled:
            parts.append('already graded so - nothing to change')
        elif not steps:
            parts.append('no point of it lies between two crossings - nothing to change')
        pts = [m.lonlat_to_scene(*lonlat(s2, r)) for s2, r in seq]
        # six of the seven gaps on the gobras set are two nodes on one spot,
        # never merged - "a 0 m gap" would say nothing a mapper can act on
        issues = sorted(span_issues(name, pts, dist, rejected, True)
                        + steep_issues(name, pts, dist, steep, True)
                        + [gap_issue('gap', name, j.gap_m, j.lon, j.lat) for j in chain.joins],
                        key=lambda i: ISSUE_ORDER[i.kind])
        chain_paths = []
        for link in chain.links:
            ns = link.square.nodes
            run = [m.lonlat_to_scene(ns[r].lon, ns[r].lat) for r in link.way.refs if r in ns]
            if len(run) >= 2:
                chain_paths.append(run)
        joins = [(*m.lonlat_to_scene(j.lon, j.lat), j.gap_m) for j in chain.joins]
        self._set_proposal(Proposal(
            sq, way, None, '; '.join(parts), dist, levels, current, known, rejected,
            [(*pt, lv) for pt, lv in zip(pts, levels, strict=True) if lv is not None], issues,
            steps=steps, chain_paths=chain_paths, joins=joins))

    def grade_network(self):
        """Shift+G: the river network the selected way belongs to, graded as
        one - G6d-2, proposed like any grade.

        The network is everything connected: by a node shared, by a gap end
        to end, or by an end that stops short of another line's side within
        ``chains.TOLERANCE_M``. It is split into stems - by name first, where
        the name carries a stem on through a confluence (445 of the gobras
        set's 632), and where it does not, chains that stop there. A stem is
        graded after the stems its ends sit on, so a tributary's lower end
        takes the level its river has at the confluence; among stems ready
        together, named before unnamed and then the longer first, which is
        the length fallback for the confluences names do not settle; stems
        that wait on each other in a ring are taken in that order too. A
        level set by an earlier stem is not changed by a later one.
        """
        self._last_grade = 'network'
        sel = self.selection
        if (sel is None or sel.way is None or sel.relation is not None
                or sel.way.tags.get('waterway') not in LINE_KINDS):
            self.message.emit('select a river or a stream to grade its network')
            return
        sq0, way0 = sel.square, sel.way
        net = Network(self.working_set)
        members = component(net, sq0, way0)
        if not members:
            members = [(sq0, way0)]
        metres = {(s.name, w.id): (self.layer.along(s, w)[1] or [0.0])[-1] for s, w in members}
        by_name: dict = {}
        for s, w in members:
            if w.tags.get('name'):
                by_name[w.tags['name']] = by_name.get(w.tags['name'], 0.0) + metres[(s.name, w.id)]
        order = sorted(members, key=lambda sw: (
            not sw[1].tags.get('name'),
            -by_name.get(sw[1].tags.get('name'), 0.0),
            -metres[(sw[0].name, sw[1].id)]))
        stems, claimed = [], set()
        for s, w in order:
            if (s.name, w.id) in claimed:
                continue
            stem = net.stem_of(s, w, claimed)
            stems.append(stem)
            claimed |= {(link.square.name, link.way.id) for link in stem.links}
        owner = {(link.square.name, link.way.id): i
                 for i, st in enumerate(stems) for link in st.links}
        profiles = [self._along_chain(st) for st in stems]
        keys = [{node_key(s2, r) for s2, r in prof[0]} for prof in profiles]
        # where each stem's ends meet another stem: at a node, or at a side
        ends, needs = [], []
        for i, (st, (seq, _dist, _)) in enumerate(zip(stems, profiles, strict=True)):
            here, deps = [], set()
            if not seq:
                ends.append(here); needs.append(deps)
                continue
            first, last = st.links[0], st.links[-1]
            for pos, link, at_start in ((0, first, not first.backwards),
                                        (-1, last, last.backwards)):
                k = node_key(*seq[pos])
                for j, kj in enumerate(keys):
                    if j != i and k in kj:
                        deps.add(j)
                side = free_end_side(net, link.square, link.way, at_start)
                if side is not None:
                    j = owner.get((side.square.name, side.way.id))
                    if j is not None and j != i:
                        deps.add(j)
                        here.append((pos, side))
            ends.append(here)
            needs.append(deps)
        rank = {i: (not stems[i].links[0].way.tags.get('name'),
                    -(profiles[i][1][-1] if profiles[i][1] else 0.0)) for i in range(len(stems))}
        done, sequence = set(), []
        while len(done) < len(stems):
            ready = [i for i in rank if i not in done and needs[i] <= done]
            # a ring of stems each waiting on another is broken by the same
            # priority: named, then longer
            pick = min(ready or [i for i in rank if i not in done], key=rank.get)
            done.add(pick)
            sequence.append(pick)
        levels_at: dict = {}
        mine = None                                   # the selected way's stem, for the profile
        issues, all_rejected, joins = [], [], []
        crossings = climbs = steep = 0
        contours = contradict.gather(self.working_set)
        shores = self._shore_lines()
        for i in sequence:
            seq, dist, known = profiles[i]
            if len(seq) < 2:
                continue
            label = next((link.way.tags['name'] for link in stems[i].links
                          if link.way.tags.get('name')),
                         f'an unnamed {stems[i].links[0].way.tags.get("waterway", "stream")} '
                         f'(way {stems[i].links[0].way.id})')
            extra = [(dist[n], levels_at[node_key(s2, r)]) for n, (s2, r) in enumerate(seq)
                     if node_key(s2, r) in levels_at]
            for pos, side in ends[i]:
                ns, refs = side.square.nodes, side.way.refs
                a = levels_at.get(node_key(side.square, refs[side.seg]))
                b = levels_at.get(node_key(side.square, refs[side.seg + 1]))
                if a is not None and b is not None:
                    extra.append((dist[pos], round(a + (b - a) * side.t, 1)))
                pt = seq[pos]
                n = pt[0].nodes[pt[1]]
                joins.append((*m.lonlat_to_scene(n.lon, n.lat), side.gap_m))
                issues.append(gap_issue('side', label, side.gap_m, n.lon, n.lat))
            for j in stems[i].joins:
                joins.append((*m.lonlat_to_scene(j.lon, j.lat), j.gap_m))
                issues.append(gap_issue('gap', label, j.gap_m, j.lon, j.lat))
            water = _water_ends(shores, seq, dist)
            pts = _with_ends(set(known) | set(extra), water)
            crossings += len(known)
            if len(pts) < 2:
                continue
            # where it meets a stem graded before it is known too, as the sea and a
            # lake with a level are: a tributary's last stretch is graded down to it
            lv, rejected, _ = profile.grade_along(pts, dist)
            lv = [round(v, 1) if v is not None else None for v in lv]
            for (s2, r), v in zip(seq, lv, strict=True):
                if v is not None:
                    levels_at.setdefault(node_key(s2, r), v)
            climbs += len(rejected)
            scene = [m.lonlat_to_scene(s2.nodes[r].lon, s2.nodes[r].lat) for s2, r in seq]
            shown = any((link.square.name, link.way.id) == (sq0.name, way0.id)
                        for link in stems[i].links)
            issues += span_issues(label, scene, dist, rejected, shown)
            found = contradict.find(self.working_set, [(s2.nodes[r].lon, s2.nodes[r].lat) for s2, r in seq],
                                    dist, lv, contours)
            steep += len(found)
            issues += steep_issues(label, scene, dist, found, shown)
            if shown:
                cur = [parse_ele(s2.nodes[r].tags.get('ele')) for s2, r in seq]
                mine = (dist, [levels_at.get(node_key(s2, r)) for s2, r in seq], cur, pts, rejected)
                all_rejected = rejected
        # named after its main river - the first named stem graded - and not
        # the tributary that happened to be clicked
        name = next((stems[i].links[0].way.tags['name'] for i in sequence
                     if stems[i].links[0].way.tags.get('name')), 'unnamed')
        if not levels_at:
            self.message.emit(f'the {name} network crosses {crossings} contour'
                              f'{"s" * (crossings != 1)} along its {len(stems)} stem'
                              f'{"s" * (len(stems) != 1)} - not enough to grade from')
            return
        everywhere = list(self.working_set.squares.values())
        by_sq = {x.name: x for x in everywhere}
        changes: dict = {}
        replaced = 0
        for k, v in levels_at.items():
            text = format_ele(v)
            holders = ([(by_sq[k[0]], k[1])] if isinstance(k, tuple)
                       else [(x, k) for x in everywhere if k in x.nodes])
            for holder, nid in holders:
                tags = holder.nodes[nid].tags
                if tags.get('ele') == text:
                    continue
                replaced += 'ele' in tags
                changes.setdefault(holder.name, {})[nid] = (dict(tags), {**tags, 'ele': text})
        steps = []
        for sq_name, ch in changes.items():
            ids = tuple(link.way.id for st in stems for link in st.links
                        if link.square.name == sq_name)
            steps.append((by_sq[sq_name], edits.SetNodeLevels(ch, ids, f'grade the {name} network')))
        points = {node_key(s2, r) for prof in profiles for s2, r in prof[0]}
        named = sum(1 for st in stems if st.links and st.links[0].way.tags.get('name'))
        values = list(levels_at.values())
        parts = [f'{name} network: {len(stems)} stem{"s" * (len(stems) != 1)} ({named} named), '
                 f'{crossings} crossing{"s" * (crossings != 1)}, '
                 f'{len(levels_at)} of {len(points)} points levelled'
                 + (f', {max(values):g} to {min(values):g} m' if values else '')]
        if climbs:
            parts.append(f'{climbs} span{"s" * (climbs != 1)} left ungraded '
                         '- where the contours climb')
        if steep:
            parts.append(steep_part(steep))
        gaps = [x for x in issues if x.kind in ('side', 'gap')]
        if gaps:
            # each in the list, with where it is, so it is fixed where it was made
            sides = sum(x.kind == 'side' for x in gaps)
            parts.append(f'walked across {len(gaps)} gap{"s" * (len(gaps) != 1)}'
                         + (f', {sides} where a tributary stops short of its river'
                            if sides else '')
                         + ' - mapping errors, to join upstream')
        if replaced:
            parts.append(f'replaces {replaced} level{"s" * (replaced != 1)} set before')
        if not steps:
            parts.append('already graded so - nothing to change')
        preview = []
        for k, v in levels_at.items():
            s2, nid = ((by_sq[k[0]], k[1]) if isinstance(k, tuple)
                       else next((x, k) for x in everywhere if k in x.nodes))
            n = s2.nodes[nid]
            preview.append((*m.lonlat_to_scene(n.lon, n.lat), v))
        chain_paths = []
        for st in stems:
            for link in st.links:
                ns = link.square.nodes
                run = [m.lonlat_to_scene(ns[r].lon, ns[r].lat) for r in link.way.refs if r in ns]
                if len(run) >= 2:
                    chain_paths.append(run)
        dist, levels, current, known, _ = mine if mine else (None, None, None, None, None)
        self._set_proposal(Proposal(
            sq0, way0, None, '; '.join(parts), dist, levels, current, known, all_rejected,
            preview, sorted(issues, key=lambda x: ISSUE_ORDER[x.kind]),
            steps=steps, chain_paths=chain_paths, joins=joins))

    def burn(self, setback_m: float | None = None, every: bool = False, again: bool = False):
        """B: burn the climb chosen in the grade's list or on its profile -
        G7b, R25. Shift+B: every climb the grade found. Proposed, not
        applied: the whole run the climb is part of, every contour above the
        run's level kept ``setback_m`` back from the river for each step it
        stands above it, and closed along the notch's edge. Enter accepts it
        as one step.

        ``again`` proposes the last burn again at a new setback - the
        strength tried before it is accepted."""
        if setback_m is not None:
            self.setback_m = float(setback_m)
        if again and self._burn_job is not None:
            job = self._burn_job
        else:
            p = self.proposal
            climbs = [i for i in (p.issues or ()) if i.kind == 'climb' and i.river] if p else []
            if every and not climbs and self._last_grade and self.selection is not None:
                # the grade is gone - a burn accepted replaced it - so a second
                # Shift+B, the way a spur's neighbours are reached, grades again:
                # the same kind of grade as last time (G or Shift+G), of what is
                # selected now
                (self.grade if self._last_grade == 'chain' else self.grade_network)()
                p = self.proposal
                climbs = [i for i in (p.issues or ()) if i.kind == 'climb' and i.river] if p else []
            if every:
                if not climbs:
                    self.message.emit('grade a river or a network first (G or Shift+G): '
                                      'Shift+B burns the climbs it finds')
                    return
                rivers = {i.river: None for i in climbs}
                job = [(river, None) for river in rivers]
            else:
                issue = self.focused_issue
                if not _burnable(issue):
                    issue = self._burnable_here()
                if issue is None:
                    return
                mid = issue.path[len(issue.path) // 2]
                job = [(issue.river, m.scene_to_lonlat(*mid), issue.kind == 'steep')]
        self._burn_job = job
        steps, used = [], set()
        total = burn.Plan()
        for river, place, *near in job:
            lonlat = [m.scene_to_lonlat(x, y) for x, y in river]
            if near and near[0]:
                p = burn.plan_near(self.working_set, lonlat, self.history.alloc, place,
                                   setback_m=self.setback_m)
            else:
                p = burn.plan(self.working_set, lonlat, self.history.alloc, setback_m=self.setback_m,
                              only=place)
            # two rivers may share a contour; it is cut once, and the second
            # is left for another burn
            for sq, compound in p.steps:
                keep = [c for c in compound.commands if not ({(sq.name, w) for w in c.ways(sq)} & used)]
                if len(keep) < len(compound.commands):
                    total.skipped.append(('shares a contour with another river burned - burn again',
                                          *lonlat[len(lonlat) // 2]))
                for c in keep:
                    used |= {(sq.name, w) for w in c.ways(sq)}
                if keep:
                    steps.append((sq, edits.Compound(keep, name=compound.name)))
            for name in ('burned', 'contours_cut', 'pushed'):
                setattr(total, name, getattr(total, name) + getattr(p, name))
            total.removed += p.removed
            total.added += p.added
            total.dropped += p.dropped
            total.skipped += p.skipped
            total.narrowed += p.narrowed
        parts = []
        if total.burned:
            parts.append(f'burn: {total.burned} climb{"s" * (total.burned != 1)}, '
                         f'{total.contours_cut} contour{"s" * (total.contours_cut != 1)} cut and closed '
                         f'along the river {self.setback_m:g} m a step back')
            if total.pushed:
                parts.append(f'{total.pushed} near it pushed back')
            if total.dropped:
                parts.append(f'{len(total.dropped)} piece{"s" * (len(total.dropped) != 1)} too thin '
                             'to keep, dropped')
        elif total.pushed:
            parts.append(f'set back: {total.pushed} contour{"s" * (total.pushed != 1)} crowding the '
                         f'river, {self.setback_m:g} m a step back')
        else:
            parts.append('nothing burned')
        if total.narrowed:
            k = len(total.narrowed)
            parts.append(f'{k} narrower than asked, where the full setback crossed a contour - see the list')
        if total.skipped:
            parts.append(f'{len(total.skipped)} not burned - see the list')
        issues = [Issue('unburned', f'not burned: {why}, at {lat:.5f}, {lon:.5f}',
                        (m.lonlat_to_scene(lon, lat),)) for why, lon, lat in total.skipped]
        issues += [Issue('narrower', f'burned at {d:g} m a step: at {self.setback_m:g} m a rim crossed a '
                                     f'contour, at {lat:.5f}, {lon:.5f}', (m.lonlat_to_scene(lon, lat),))
                   for d, lon, lat in total.narrowed]
        scene = lambda runs: [[m.lonlat_to_scene(lon, lat) for lon, lat in r] for r in runs]  # noqa: E731
        sel = self.selection
        square = sel.square if sel is not None else (steps[0][0] if steps else None)
        self._set_proposal(Proposal(
            square, sel.way if sel is not None else None, None, '; '.join(parts),
            issues=issues, steps=steps or None, removed=scene(total.removed),
            pull_back_m=self.setback_m, kind='burn', strength_label='Setback per contour step',
            added=scene(total.added), dropped=scene(total.dropped)))

    def _shore_lines(self) -> list:
        """The set's coastlines and levelled lakes, for finding where its
        rivers end at water - kept until an edit."""
        was = getattr(self, '_shores_for', None)
        if was is None or was[0] is not self.working_set or was[1] != self.history.generation:
            self._shores_for, self._shores = (self.working_set, self.history.generation), _shores(self.working_set)
        return self._shores

    def _burnable_here(self) -> Issue | None:
        """B with no climb chosen, but a waterway selected - a row of
        Validation's climbing rivers, or a click: the way graded (G), and of
        what the grade finds B can act on, the one nearest the place the row
        named, or the worst climb. Said, and None, when there is nothing."""
        sel = self.selection
        if sel is None or sel.way is None or not sel.way.tags.get('waterway'):
            self.message.emit('choose a climb in the grade\'s list or on its profile, or select '
                              'a river, then B burns it - Shift+B burns them all')
            return None
        at = self.finding_at
        if at is not None and at[:2] != (sel.square.name, sel.way.id):
            at = None
        self.grade()
        p = self.proposal
        found = [i for i in (p.issues or ()) if _burnable(i)] if p else []
        if not found and at is not None:
            # the surface climbs here and the crossings do not: a contour
            # beside the river, nearer than the build's cell - w37737, the
            # 175 m 17 m from it at 162 m. What crowds it there is set back
            ns = sel.square.nodes
            river = tuple(m.lonlat_to_scene(ns[r].lon, ns[r].lat) for r in sel.way.refs if r in ns)
            return Issue('steep', 'the surface climbs here: a contour crowding the river',
                         (m.lonlat_to_scene(*at[2:]),), None, river)
        if not found:
            self.message.emit(f'{p.summary if p else "not graded"} - nothing for B here: no climb in its '
                              'crossings, and no contour crowding it above its level')
            return None
        if at is not None:
            x, y = m.lonlat_to_scene(*at[2:])
            found.sort(key=lambda i: min(math.hypot(px - x, py - y) for px, py in i.path))
        else:
            found.sort(key=lambda i: i.kind != 'climb')
        return found[0]

    def flatten(self, pull_back_m: float | None = None):
        """F: flatten the selected lake at its level - G7a, R26 - proposed, not
        applied. The level goes on its outline, which the build reads as a
        contour; the contours in the water are deleted and those crossing its
        shore drawn back from it by ``pull_back_m`` - or, at the level next to
        its either side, pushed round it that far out. Enter accepts it as one
        step across every square it touches.

        At the level the lake has: G grades one from its outlet or rim, L or
        the panel sets one by hand - which is R26's "a chosen level" without a
        second way of choosing it.

        Worked out on a worker: roantra's estuary, relation 470435, takes
        seconds, and the window said it was not responding. An edit, or
        another selection, made meanwhile drops it."""
        if pull_back_m is not None:
            self.pull_back_m = float(pull_back_m)
        sel = self.selection
        feature = None
        if sel is not None and sel.relation is not None and water_tags(sel.relation.tags):
            feature = sel.relation
        elif sel is not None and sel.relation is not None and flat_tags(sel.relation.tags):
            feature = sel.relation
        elif (sel is not None and sel.way is not None and sel.way.closed
              and flat_tags(sel.way.tags)):
            feature = sel.way
        if feature is None:
            self.message.emit('select a lake, a dry lake or a plateau to flatten')
            return
        sq = sel.square
        name = feature.tags.get('name') or 'the lake'
        ws, gen, at = self.working_set, self.history.generation, self.pull_back_m

        def work():
            try:
                return flatten.plan(ws, sq, feature, self.history.alloc, pull_back_m=at)
            except flatten.Refused as why:
                return why

        def done(p):
            if self._flatten_job is not job:
                return                     # a later F is the one asked
            if isinstance(p, flatten.Refused):
                self.message.emit(f'{name} cannot be flattened: {p}')
                return
            now = self.selection
            if (self.working_set is not ws or self.history.generation != gen or now is None
                    or (now.relation if now.relation is not None else now.way) is not feature):
                self.message.emit(f'{name} changed, or another was chosen, while it was worked out - F again')
                return
            self._propose_flatten(sq, feature, name, p, at)

        def failed(why):
            self.message.emit(f'{name} not flattened: {why.splitlines()[0]}')
        from .background import Job
        self.message.emit(f'flattening {name}…')
        job = self._flatten_job = Job(work, done, failed)
        self.runner(job)

    def _propose_flatten(self, sq, feature, name, p, at) -> None:
        text = format_ele(p.level)
        parts = [f'{name} flattened at {text} m']
        if p.outline_ways:
            parts.append(f'the level on its outline, {p.outline_ways} way{"s" * (p.outline_ways != 1)}')
        if p.deleted:
            parts.append(f'{p.deleted} contour{"s" * (p.deleted != 1)} in the water removed')
        if p.wrapped:
            parts.append(f'{p.wrapped} at the level next to its pushed round it, '
                         f'up to {at:g} m out')
        if p.pulled:
            parts.append(f'{p.pulled} crossing its shore drawn back {at:g} m')
        if p.clipped:
            parts.append(f'{p.clipped} at its level cut at the shore')
        if not p.steps:
            parts = [f'{name} is already flat at {text} m - nothing to change']
            # nothing to accept, and nothing left to do: a reshaped lake that
            # comes out flat as it is - its fill lines were all a reshape left
            # stale, and there are none now - is flattened again as it stands.
            # The gone dock strikes its row; a lake it is not listing is no row
            # - and one reaching squares not open, below, is not done yet
        # a lake reaching squares not open has contours in its water this
        # cannot see: roantra's estuary, held in N46E028, reaches four more
        ws = self.working_set
        reach = {SquareName(math.floor(lon), math.floor(lat)) for ring in p.outline for lon, lat in ring}
        unseen = sorted(str(n) for n in reach if n not in ws.squares)
        if not p.steps and not unseen:
            self.flattened.emit(sq, feature)
        if unseen:
            parts.append(f'it reaches {", ".join(unseen)}, not open here - their contours are left as '
                         'they are; open a set holding them to flatten it there too')
        pts = [m.lonlat_to_scene(lon, lat) for ring in p.outline for lon, lat in ring]
        centre = (sum(x for x, _ in pts) / len(pts), sum(y for _, y in pts) / len(pts))
        self._set_proposal(Proposal(
            sq, feature, None, '; '.join(parts), preview=[(*centre, p.level)], issues=[],
            steps=p.steps or None,
            chain_paths=[[m.lonlat_to_scene(lon, lat) for lon, lat in ring] for ring in p.outline],
            removed=[[m.lonlat_to_scene(lon, lat) for lon, lat in run] for run in p.removed],
            added=[[m.lonlat_to_scene(lon, lat) for lon, lat in run] for run in p.added] or None,
            pull_back_m=at, kind='flatten', strength_label='Draw back from the shore'))

    def push_crossings(self, push_m: float | None = None):
        """Shift+P: the open square's contours that stray across the line at
        the next level - a recovered 10 m over the main map's coastline -
        pushed back off it as one line each, between it and the next
        (``danu.core.crossfix``); proposed, on a worker, then Enter takes it
        as one step. What is not plain is left to the Validation panel."""
        if push_m is not None:
            self.push_m = float(push_m)
        ws = self.working_set
        if ws is None:
            return
        gen, at = self.history.generation, self.push_m
        self.message.emit('pushing back crossing contours…')

        def done(p):
            if self._push_job is not job:
                return                     # a later Shift+P is the one asked
            if self.working_set is not ws or self.history.generation != gen:
                self.message.emit('the set changed while crossings were looked at - Shift+P again')
                return
            if not p.pushed:
                self.message.emit(f'no crossing in {ws.centre} could be pushed back - '
                                  f'{p.left:,} left to the Validation panel' if p.left else
                                  f'no crossings in {ws.centre}')
                return
            summary = (f'{p.pushed} contour{"s" * (p.pushed != 1)} pushed back off the next level, up to '
                       f'{at:g} m: {p.fixed:,} crossing{"s" * (p.fixed != 1)} gone, {p.left:,} left to the '
                       'Validation panel')
            sq = ws.squares[ws.centre]
            self._set_proposal(Proposal(
                sq, None, None, summary, issues=[], steps=p.steps,
                removed=[[m.lonlat_to_scene(lon, lat) for lon, lat in run] for run in p.removed],
                added=[[m.lonlat_to_scene(lon, lat) for lon, lat in run] for run in p.added],
                pull_back_m=at, kind='push', strength_label='Push back from the line crossed'))

        def failed(why):
            self.message.emit(f'crossings not pushed back: {why.splitlines()[0]}')
        from .background import Job
        job = self._push_job = Job(lambda: crossfix.plan(ws, self.history.alloc, only={ws.centre}, pull_back_m=at),
                                   done, failed)
        self.runner(job)

    def fit_coast(self):
        """Shift+K: the contours fitted to the coast. With nodes picked by a
        lasso, inside it (``danu.water.lassofit``): the islands wholly in it
        as below, and the coast running through it - its contours below the
        highest level picked laid again between the coast and that level.
        Otherwise the islands of the coastline selected, or of every coastline
        with a node picked - their low contours laid again between the coast
        and the lowest of their contours that keeps off it
        (``danu.water.coastfit``). Proposed, on a worker, the lasso drawn
        while it is; Enter takes it as one step across the squares it is in."""
        ws = self.working_set
        if ws is None:
            return
        self._drop_cue()                   # an earlier Shift+K's, still being worked out
        if self.lasso and self.picked:
            lasso = list(self.lasso)
            picked = {name: set(ids) for name, ids in self.picked.items()}
            self.fit_cue = [m.lonlat_to_scene(lon, lat) for lon, lat in lasso]
            self.overlay.update()
            work = lambda report: lassofit.plan(ws, lasso, picked, self.history.alloc, report=report)  # noqa: E731
            nothing = 'no contour crosses the coast in the lasso'
        else:
            chosen = []
            sel = self.selection
            if sel is not None and sel.relation is None and sel.way is not None and is_coastline(sel.way):
                chosen.append((sel.square, sel.way))
            for name, ids in self.picked.items():
                sq = ws.square(name)
                if sq is None:
                    continue
                chosen += [(sq, w) for w in sq.ways.values() if is_coastline(w) and ids.intersection(w.refs)]
            if not chosen:
                self.message.emit('choose a coastline, or lasso a stretch of coast up to the level to keep '
                                  'under, then Shift+K fits the contours to the coast')
                return
            work = lambda report: coastfit.plan(ws, chosen, self.history.alloc)  # noqa: E731
            nothing = 'no contour crosses the coast chosen'
        gen = self.history.generation
        self.message.emit('fitting the contours to the coast…')

        def done(p):
            if self._fit_job is not job:
                return                     # a later Shift+K is the one asked
            self._drop_cue()
            if self.working_set is not ws or self.history.generation != gen:
                self.message.emit('the set changed while the coast was fitted - Shift+K again')
                return
            refused = '; '.join(sorted({why for why, _, _ in p.refused}))
            if not p.steps:
                self.message.emit('nothing to fit: ' + (refused if refused else nothing))
                return
            levels = ', '.join(format_ele(v) for v in sorted(p.levels))
            replaced = (f'{p.dropped} contour{"s" * (p.dropped != 1)} replaced by {p.laid}, at {levels} m')
            n = p.islands
            if p.upper is not None:
                summary = f'fitted to the coast in the lasso, under {format_ele(p.upper)} m: {replaced}'
                if n:
                    summary += f'; {n} island{"s" * (n != 1)} wholly in it among them'
            else:
                summary = (f'{n} island{"s" * (n != 1)} fitted to the coast: {p.dropped} contour'
                           f'{"s" * (p.dropped != 1)} crossing it or at sea replaced by {p.laid}, at {levels} m')
            if p.left:
                summary += f'; {p.left} that would still have crossed not laid'
            if p.pinched:
                k = len(p.pinched)
                summary += (f'; {k} place{"s" * (k != 1)} where a contour kept comes too near the coast '
                            'for the levels below it - listed')
            if p.refused:
                summary += f'; {len(p.refused)} not fitted - {refused}'
            sq = p.steps[0][0]
            issues = [Issue('unfitted', f'not fitted: {why}, at {lat:.5f}, {lon:.5f}',
                            (m.lonlat_to_scene(lon, lat),)) for why, lon, lat in p.refused]
            issues += [Issue('pinched', f'no room for {", ".join(format_ele(v) for v in levels)} m between the '
                                        f'coast and the contour kept, at {lat:.5f}, {lon:.5f}',
                             (m.lonlat_to_scene(lon, lat),)) for levels, lon, lat in p.pinched]
            scene = lambda runs: [[m.lonlat_to_scene(lon, lat) for lon, lat in r] for r in runs]  # noqa: E731
            self._set_proposal(Proposal(
                sq, None, None, summary, issues=issues, steps=p.steps,
                removed=scene(p.removed), added=scene(p.added), kind='fit',
                outline=scene(p.outline) or None))

        def failed(why):
            if self._fit_job is job:
                self._drop_cue()
            self.message.emit(f'not fitted to the coast: {why.splitlines()[0]}')
        from .background import Job
        job = self._fit_job = Job(lambda: work(job.report), done, failed, on_progress=self.message.emit)
        self.runner(job)

    def fit_valley(self):
        """Shift+E: the levels a lasso picks laid again along the valley in
        it, off a surface its river is the floor of (``danu.water.valleyfit``):
        a valley's splinters gone, its contours run up it, the sides held as
        drawn, its knolls kept. Proposed, on a worker, the lasso drawn while
        it is; Enter takes it as one step."""
        ws = self.working_set
        if ws is None:
            return
        if not self.picked or not self.lasso:
            self.message.emit('lasso a valley with its river, and the levels to lay again along it - '
                              'set the range filter to them - then Shift+E fits them to the river')
            return
        self._drop_cue()
        lasso = list(self.lasso)
        picked = {name: set(ids) for name, ids in self.picked.items()}
        self.fit_cue = [m.lonlat_to_scene(lon, lat) for lon, lat in lasso]
        self.overlay.update()
        gen = self.history.generation
        self.message.emit('fitting the valley…')

        def done(p):
            if self._valley_job is not job:
                return                     # a later Shift+E is the one asked
            self._drop_cue()
            if self.working_set is not ws or self.history.generation != gen:
                self.message.emit('the set changed while the valley was fitted - Shift+E again')
                return
            if p.refused or not p.steps:
                self.message.emit(f'not fitted: {p.refused or "nothing to lay again"}')
                return
            levels = ', '.join(format_ele(v) for v in p.levels)
            named = list(dict.fromkeys(r for r in p.rivers if r))
            unnamed = sum(1 for r in p.rivers if not r)
            if unnamed:
                named.append('a stream' if unnamed == 1 else f'{unnamed} streams')
            river = ' and '.join(named)
            summary = f'{levels} m laid again along {river}: {p.laid} line{"s" * (p.laid != 1)}'
            if p.splinters:
                summary += f', {p.splinters} splinter{"s" * (p.splinters != 1)} gone'
            if p.knolls:
                summary += f'; {p.knolls} knoll{"s" * (p.knolls != 1)} kept'
            if p.pinched:
                k = len(p.pinched)
                summary += f'; {k} place{"s" * (k != 1)} where a line laid joins nothing - listed'
            issues = [Issue('pinched', f'{", ".join(format_ele(v) for v in lv)} m laid joins nothing, '
                                       f'at {lat:.5f}, {lon:.5f}', (m.lonlat_to_scene(lon, lat),))
                      for lv, lon, lat in p.pinched]
            scene = lambda runs: [[m.lonlat_to_scene(lon, lat) for lon, lat in r] for r in runs]  # noqa: E731
            self._set_proposal(Proposal(
                p.steps[0][0], None, None, summary, issues=issues, steps=p.steps,
                removed=scene(p.removed), added=scene(p.added), kind='fit',
                outline=scene(p.outline) or None))

        def failed(why):
            if self._valley_job is job:
                self._drop_cue()
            self.message.emit(f'not fitted: {why.splitlines()[0]}')
        from ..water import valleyfit  # GDAL and numpy, asked for when they are used
        from .background import Job
        job = self._valley_job = Job(
            lambda: valleyfit.plan(ws, lasso, picked, self.history.alloc, report=job.report),
            done, failed, on_progress=self.message.emit)
        self.runner(job)

    def _drop_cue(self) -> None:
        if self.fit_cue is not None:
            self.fit_cue = None
            self.overlay.update()

    def _propose_lake(self, sq: Square, feature) -> None:
        name = feature.tags.get('name') or 'the lake'
        found = self.layer.outlet(sq, feature)
        if found is None:
            self.message.emit(f'{name}: no graded river reaches it and no contour '
                              'crosses its shore - nothing to grade from')
            return
        level, how, higher = found
        text = format_ele(round(level, 1))
        before = dict(feature.tags)
        after = {**before, 'ele': text}
        if isinstance(feature, Relation):
            cmd = edits.SetRelationTags(feature.id, before, after)
            ring = [sq.ways[mem.ref] for mem in feature.members
                    if mem.type == 'way' and mem.ref in sq.ways]
        else:
            cmd = edits.SetTags(feature.id, before, after)
            ring = [feature]
        was = before.get('ele')
        if how == 'outlet':
            why = ' - the lowest graded river level in it'
        elif higher is not None:
            # a graded river reaches it, higher than its shore: flowing in
            why = (f' - the lowest contour its shore crosses; a graded river reaches it '
                   f'at {higher:g} m, above that, so flows in rather than out - grade '
                   'the one that drains it')
        else:
            why = (' - the lowest contour its shore crosses; grade the river that drains '
                   'it for a truer level')
        summary = (f'{name}: {text} m, from its {how}' + why
                   + (f'; replaces {was} m' if was is not None and was != text else ''))
        follow = flatten.relevel(sq, feature, text)
        if follow:
            cmd = edits.Compound([cmd, *follow], name=f'{name}: {text} m')
            summary += _FOLLOW
        if was == text:
            cmd, summary = None, f'{name} is already at {text} m, from its {how}'
        xs = [m.lonlat_to_scene(sq.nodes[r].lon, sq.nodes[r].lat)
              for w in ring for r in w.refs if r in sq.nodes]
        centre = (sum(x for x, _ in xs) / len(xs), sum(y for _, y in xs) / len(xs)) if xs else (0, 0)
        self._set_proposal(Proposal(sq, feature, cmd, summary,
                                    preview=[(*centre, round(level, 1))], issues=[]))

    def show_issue(self, issue: Issue) -> None:
        """Take the map to something a grade found, and outline it - G6d-3,
        from the panel's list or a click on the profile."""
        self.focused_issue = issue
        lonlat = [m.scene_to_lonlat(x, y) for x, y in issue.path]
        lons, lats = [a for a, _ in lonlat], [b for _, b in lonlat]
        self.placeAsked.emit(min(lons), min(lats), max(lons), max(lats))
        self.message.emit(issue.text)
        self.overlay.update()

    def _set_proposal(self, proposal: Proposal | None) -> None:
        self.proposal = proposal
        self.focused_issue = None
        if proposal is not None:
            self.message.emit(proposal.summary + (' - Enter accepts, Escape drops it'
                                                  if proposal.acceptable else ''))
        self.proposalChanged.emit()
        self.overlay.update()

    def accept_proposal(self) -> bool:
        p = self.proposal
        if p is None or not p.acceptable:
            self._set_proposal(None)
            return False
        self.proposal = None                       # before the step, which drops it
        if p.steps:
            self.do_across(p.steps)                # a chain may run into the next square
        else:
            self.do(p.square, p.command)
        self.message.emit(f'accepted: {p.summary}')
        if p.kind == 'flatten':
            self.flattened.emit(p.square, p.feature)
        if p.kind == 'loop' and p.feature.id in p.square.ways:
            # the cut replaced the way: the selection is the contour as it is now
            self.selection = Selection(p.square, p.square.ways[p.feature.id])
        self.proposalChanged.emit()
        self.overlay.update()
        return True

    def cancel_proposal(self) -> None:
        if self.proposal is not None:
            self.message.emit('grade dropped')
            self._set_proposal(None)

    def _drop_proposal(self) -> None:
        if self.proposal is not None:
            self.proposal = None
            self.proposalChanged.emit()
            self.overlay.update()

    def _delete_relation(self, sel: Selection):
        """The lake, with the untagged rings that are nothing without it -
        ``edits.delete_relation`` says which. One step, so Ctrl+Z is the lake
        back whole."""
        if sel.relation.id not in sel.square.relations:
            self.selection = None
            self.message.emit('that relation is already gone')
            return
        cmd = edits.delete_relation(sel.square, sel.relation.id)
        rings = len(cmd.commands) - 1
        self.do(sel.square, cmd)
        self.selection = None
        name = sel.relation.tags.get('name')
        what = f'"{name}"' if name else 'a relation'
        self.message.emit(f'deleted {what}' + (f' and its {rings} ring{"s" * (rings != 1)}'
                                              if rings else ''))
        self.overlay.update()

    @staticmethod
    def _ways_holding(square: Square, nid: int) -> set[int]:
        return edits.ways_holding(square, nid)

    def _pick_landform(self, pos: QPointF):
        """The landform nearest a point, as ``layer.pick`` gives a contour:
        (square, way, distance, segment index) - None for none in reach."""
        tol = self._px(PICK_PX)
        for sq, way, d, *_ in self.layer.pick_waters(pos.x(), pos.y(), tol):
            if landform_kind(way.tags) is None:
                continue
            pts = np.array([self.layer.node_xy(sq, r) for r in way.refs if r in sq.nodes], dtype=float)
            if len(pts) < 2:
                continue
            _t, dist = geometry.nearest_point_on_segments((pos.x(), pos.y()), pts[:-1], pts[1:])
            return sq, way, d, int(dist.argmin())
        return None

    def _line(self, square: Square, way: Way) -> bool:
        """A line edited as a contour is (#191): a contour, or a landform - a
        ridge, a cliff, a dry lake's ring - whatever its heights. Not water,
        whose course is upstream's (G5a), nor a coastline's direction."""
        return ((way.ele is not None and (square.name, way.id) not in self.layer.water)
                or landform_kind(way.tags) is not None)

    def _way_holding(self, square: Square, nid: int) -> Way | None:
        """The way a node pressed on is selected and dragged as part of: a
        contour's, or a landform's (#191) - a ridge's points are moved as a
        contour's are. Not water's: upstream owns where water is (G5a)."""
        landform = None
        for w in square.ways.values():
            if nid in w.refs:
                if w.ele is not None and (square.name, w.id) not in self.layer.water:
                    return w
                if landform is None and landform_kind(w.tags) is not None:
                    landform = w
        return landform

    def _node_contours_crossed(self, square: Square, nid: int, at=None) -> set:
        """What the contours holding a node cross, the node where it is or
        at ``at`` (lon, lat) - the measure a picked move is held to."""
        keys = {(square.name, wid) for wid in self._ways_holding(square, nid)
                if square.ways[wid].ele is not None and (square.name, wid) not in self.layer.water}
        p = m.lonlat_to_scene_array([at[0]], [at[1]])[0] if at is not None else None
        courses = {k: [(float(p[0]), float(p[1])) if r == nid and p is not None else self.layer.node_xy(square, r)
                       for r in square.ways[k[1]].refs if r in square.nodes] for k in keys}
        return self._crossed(courses, keys)

    def _node_crossings(self, square: Square, nid: int) -> list:
        """R16 for the segments either side of a node, after a move - the only
        two that moved, so the only two that can newly cross anything."""
        p = self.layer.node_xy(square, nid)
        found = []
        for wid in self._ways_holding(square, nid):
            way = square.ways[wid]
            if way.ele is None:
                continue
            for i, ref in enumerate(way.refs):
                if ref != nid:
                    continue
                for j in (i - 1, i + 1):
                    if 0 <= j < len(way.refs):
                        q = self.layer.node_xy(square, way.refs[j])
                        found += [c for c in self.layer.crossings(p, q, way.ele) if c not in found]
        return found


# what the overlay draws in pixels round its points - a halo, a handle, a
# ring, a mark - reaches this far: its redraws are padded by it
OVERLAY_PAD_PX = 24.0
DISTANCE_AT_PX = (14.0, 14.0)      # the drawing distance's top left, from the pointer
# more marks changed than this, and the whole is redrawn rather than each
MARKS_ONE_BY_ONE = 400


class EditOverlay(QGraphicsItem):
    """The rubber band, the snap mark, the selection and its node handles.

    ``update()`` redraws what it showed and what it shows now, not the whole
    map: a node dragged redrew every contour in view, 30 to 50 ms on roantra,
    on every mouse move. What it may have shown is kept as the rectangles of
    each state redrawn or painted since (``_shown``); a state it can't bound
    cheaply - a grade proposed, a transform, a relation chosen - is the whole
    view, as before."""

    def __init__(self, ctl: EditController):
        super().__init__()
        self.ctl = ctl
        self.setZValue(200)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemUsesExtendedStyleOption)
        self._shown: list | None = None          # None: not known, the whole

    def boundingRect(self) -> QRectF:
        return QRectF(-m.WORLD, -m.WORLD, 3 * m.WORLD, 3 * m.WORLD)

    def update(self, *args) -> None:
        if args:
            super().update(*args)
            return
        now = self.extent()
        was, self._shown = self._shown, now
        if now is None or was is None:
            super().update()
        else:
            update_around(self, was + now, OVERLAY_PAD_PX)

    def marks_changed(self, old: list, new: list) -> None:
        """The checks' marks changed from ``old`` to ``new``: those that
        went or came redrawn, and nothing where they are the same."""
        if old == new:
            return
        gone = set(old) ^ set(new)
        if len(gone) > MARKS_ONE_BY_ONE:
            super().update()
            return
        update_around(self, [QRectF(x, y, 0, 0) for x, y in gone], OVERLAY_PAD_PX)

    def _way_box(self, square, way) -> QRectF | None:
        g = self.ctl.layer._geoms.get((square.name, way.id))
        if g is not None:
            return _bbox(g.pts)
        return _bbox([m.lonlat_to_scene(lon, lat) for lon, lat in square.coords(way)])

    def extent(self) -> list | None:
        """Where what the overlay now draws lies, besides the checks' marks
        - each a rectangle in the scene - or None where that isn't bounded
        here, and the whole is."""
        ctl = self.ctl
        if ctl.proposal is not None or ctl.transform_ghost is not None:
            return None
        sel = ctl.selection
        if sel is not None and sel.relation is not None:
            return None
        pts: list = []
        out: list = []
        if ctl.picked and ctl.working_set is not None:
            for name, ids in ctl.picked.items():
                sq = ctl.working_set.square(name)
                if sq is not None:
                    pts += [ctl.layer.node_xy(sq, i) for i in ids if i in sq.nodes]
        if ctl.marquee is not None:
            pts += [(p.x(), p.y()) for p in ctl.marquee[2]]
        if ctl.fit_cue:
            pts += list(ctl.fit_cue)
        if sel is not None:
            if sel.way is not None and sel.way.id in sel.square.ways:
                out.append(self._way_box(sel.square, sel.square.ways[sel.way.id]))
            if sel.node is not None and sel.node in sel.square.nodes:
                pts.append(ctl.layer.node_xy(sel.square, sel.node) if not sel.spot
                           else m.lonlat_to_scene(sel.square.nodes[sel.node].lon, sel.square.nodes[sel.node].lat))
        pts += list(ctl.marks_focus or ())
        if ctl.drop_target is not None:
            square, wid, end = ctl.drop_target
            if wid in square.ways:
                out.append(self._way_box(square, square.ways[wid]))
        if ctl.ghost:
            pts += list(ctl.ghost)
        if ctl.tool in DRAWING:
            anchor = ctl._anchor()
            if anchor is not None:
                pts.append(anchor)
            if ctl.snap is not None:
                pts.append((ctl.snap[2], ctl.snap[3]))
            if ctl.cursor is not None:
                pts.append(ctl.cursor)
            if ctl._stroke:
                pts += list(ctl._stroke)
            written = ctl.drawing_distance()
            scale = view_scale(self)
            if written is not None and scale:
                out.append(self._distance_box(written, scale))
        if pts:
            out.append(_bbox(pts))
        return [r for r in out if r is not None]

    def _distance_box(self, written, scale: float) -> QRectF:
        """Where the drawing distance is written, in the scene: below and to
        the right of the pointer, clear of its arrow."""
        text, (x, y) = written
        w, h = labels.text_size(text, self.ctl.distance_style)
        return QRectF(x + DISTANCE_AT_PX[0] / scale, y + DISTANCE_AT_PX[1] / scale, w / scale, h / scale)

    def _painted(self) -> None:
        """What was painted, added to what may be on screen - a state it
        drew that no ``update`` was asked for."""
        if self._shown is None:
            return
        now = self.extent()
        if now is None:
            self._shown = None
            return
        shown = self._shown + now
        if len(shown) > 8:
            x0 = min(r.left() for r in shown)
            y0 = min(r.top() for r in shown)
            x1 = max(r.right() for r in shown)
            y1 = max(r.bottom() for r in shown)
            shown = [QRectF(x0, y0, x1 - x0, y1 - y0)]
        self._shown = shown

    def _paint_proposal(self, painter: QPainter, proposal) -> None:
        """A grade not yet accepted - G6b. The spans left ungraded in red, and
        each proposed level as an amber diamond, hollow: a level that is not
        there yet, apart from the water's own diamonds, which are. A lake's is
        its value, written at its middle."""
        scale = painter.worldTransform().m11() or 1.0
        # the whole chain being graded, not only the way that was clicked:
        # the grade is the chain's, and so is what it will change (G6d)
        chain = QPen(QColor(255, 140, 0, 90), 9.0)
        chain.setCosmetic(True)
        painter.setPen(chain)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for run in proposal.chain_paths or ():
            path = QPainterPath(QPointF(*run[0]))
            for pt in run[1:]:
                path.lineTo(*pt)
            painter.drawPath(path)
        # what goes: struck through in red, dashed, so the contour under it
        # still shows what is being lost
        _paint_bold(painter, proposal.removed, _GONE, 3.5, Qt.PenStyle.DashLine)
        # a lasso fit's: the lasso dashed, and the area it fits shaded
        if proposal.outline:
            _paint_lasso(painter, proposal.outline[0])
            area = QPainterPath()
            area.setFillRule(Qt.FillRule.OddEvenFill)
            for run in proposal.outline[1:]:
                if len(run) >= 3:
                    area.addPolygon(QPolygonF([QPointF(*pt) for pt in run]))
            edge = QPen(QColor(255, 140, 0, 200), 1.5)
            edge.setCosmetic(True)
            painter.setPen(edge)
            painter.setBrush(QColor(255, 140, 0, 45))
            painter.drawPath(area)
            painter.setBrush(Qt.BrushStyle.NoBrush)
        # the new lines, solid, and the pieces a burn drops, grey (G7b)
        _paint_bold(painter, proposal.added, _LAID, 4.0)
        _paint_bold(painter, proposal.dropped, QColor(90, 90, 90), 3.0, Qt.PenStyle.DotLine)
        # each gap walked across: a ring, so the mapping error can be found
        ring = QPen(QColor(120, 60, 0), 2.0)
        ring.setCosmetic(True)
        for x, y, _gap in proposal.joins or ():
            painter.setPen(ring)
            painter.drawEllipse(QPointF(x, y), 9.0 / scale, 9.0 / scale)
        # the spans left ungraded, as the profile shades them: a climb red,
        # ground nobody contoured grey; and the one the list or the profile
        # last took the map to, outlined under it
        focus = self.ctl.focused_issue
        for issue in proposal.issues or ():
            if issue is focus:
                mark = QPen(QColor(255, 220, 0, 230), 12.0)
                mark.setCosmetic(True)
                painter.setPen(mark)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                if len(issue.path) == 1:
                    painter.drawEllipse(QPointF(*issue.path[0]), 14.0 / scale, 14.0 / scale)
                else:
                    painter.drawPath(_path(issue.path))
            if issue.kind not in ISSUE_PEN:
                if len(issue.path) == 1:        # a place listed: not fitted, not absorbed, pinched
                    for pen in (QPen(QColor(255, 255, 255, 220), 6.0), QPen(_PLACE, 3.0)):
                        pen.setCosmetic(True)
                        painter.setPen(pen)
                        painter.setBrush(Qt.BrushStyle.NoBrush)
                        painter.drawEllipse(QPointF(*issue.path[0]), 10.0 / scale, 10.0 / scale)
                continue
            pen = QPen(ISSUE_PEN[issue.kind], 4.0)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(_path(issue.path))
        amber = QColor(220, 140, 0)
        h = 4.5 / scale
        # dark on a white halo: the river under it is haloed orange as the
        # selection, and amber on orange is not there at all
        halo = QPen(QColor(255, 255, 255, 230), 3.6)
        halo.setCosmetic(True)
        pen = QPen(QColor(120, 60, 0), 1.6)
        pen.setCosmetic(True)
        lake = not isinstance(proposal.feature, Way) or proposal.feature.closed
        for x, y, level in proposal.preview or ():
            if lake:
                painter.save()
                painter.translate(x, y)
                painter.scale(1.0 / scale, 1.0 / scale)
                font = painter.font()
                font.setBold(True)
                painter.setFont(font)
                text = f'{level:g} m ?'
                painter.setPen(QPen(QColor(255, 255, 255, 230), 4.0))
                painter.drawText(QPointF(-20, 5), text)
                painter.setPen(amber.darker(140))
                painter.drawText(QPointF(-20, 5), text)
                painter.restore()
                continue
            diamond = [QPointF(x, y - h), QPointF(x + h, y), QPointF(x, y + h), QPointF(x - h, y)]
            painter.setPen(halo)
            painter.drawPolygon(diamond)
            painter.setPen(pen)
            painter.drawPolygon(diamond)

    def _paint_marks(self, painter: QPainter, ctl, rect: QRectF, px: float) -> None:
        """Every crossing in view as a small red cross, and those of the row
        chosen in the Validation panel larger, ringed - G8a. In pixels, as a
        spot height is: a crossing is a point at any zoom."""
        pen = QPen(QColor(210, 20, 20), 1.6)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        h = 3.5 * px
        for x, y in ctl.marks:
            if rect.contains(QPointF(x, y)):
                painter.drawLine(QPointF(x - h, y - h), QPointF(x + h, y + h))
                painter.drawLine(QPointF(x - h, y + h), QPointF(x + h, y - h))
        if ctl.marks_focus:
            ring = QPen(QColor(210, 20, 20), 2.2)
            ring.setCosmetic(True)
            painter.setPen(ring)
            for x, y in ctl.marks_focus:
                if rect.contains(QPointF(x, y)):
                    painter.drawEllipse(QPointF(x, y), 7 * px, 7 * px)

    def _paint_picked(self, painter: QPainter, ctl, px: float) -> None:
        """The nodes picked, as the one selected node is drawn; and the lasso
        or rectangle being drawn."""
        if ctl.picked and ctl.working_set is not None:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 140, 0))
            h = 2.5 * px                         # smaller than the one selected node's: there are hundreds
            for name, ids in ctl.picked.items():
                sq = ctl.working_set.square(name)
                if sq is None:
                    continue
                for i in ids:
                    if i in sq.nodes:
                        x, y = ctl.layer.node_xy(sq, i)
                        painter.drawRect(QRectF(x - h, y - h, 2 * h, 2 * h))
        if ctl.transform_ghost is not None and ctl.working_set is not None:
            # where what is picked would go: the segments with a picked end,
            # dashed - what changes, and where it meets what does not - and
            # the picked as marks there
            ghost = ctl.transform_ghost
            pen = QPen(QColor(255, 140, 0), 1.5); pen.setCosmetic(True); pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen); painter.setBrush(Qt.BrushStyle.NoBrush)
            path = QPainterPath()
            for name, ids in ctl.picked.items():
                sq = ctl.working_set.square(name)
                if sq is None:
                    continue
                for way in sq.ways.values():
                    if not ids.intersection(way.refs):
                        continue
                    refs = [r for r in way.refs if r in sq.nodes]
                    for r0, r1 in pairwise(refs):
                        if r0 in ids or r1 in ids:
                            path.moveTo(*(ghost.get((name, r0)) or ctl.layer.node_xy(sq, r0)))
                            path.lineTo(*(ghost.get((name, r1)) or ctl.layer.node_xy(sq, r1)))
            painter.drawPath(path)
            painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(QColor(255, 140, 0, 160))
            h = 2.5 * px
            for x, y in ghost.values():
                painter.drawRect(QRectF(x - h, y - h, 2 * h, 2 * h))
        if ctl.fit_cue:
            _paint_lasso(painter, ctl.fit_cue)
        if ctl.marquee is not None:
            shape, op, pts = ctl.marquee
            pen = QPen(QColor(255, 140, 0) if op != 'remove' else QColor(200, 30, 30), 1.5)
            pen.setCosmetic(True); pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(QColor(255, 140, 0, 30))
            if shape == 'rect' and len(pts) == 2:
                painter.drawRect(QRectF(pts[0], pts[1]).normalized())
            elif len(pts) >= 2:
                path = QPainterPath(pts[0])
                for p in pts[1:]:
                    path.lineTo(p)
                path.closeSubpath()
                painter.drawPath(path)

    def paint(self, painter: QPainter, option, widget=None):
        try:
            self._paint(painter, option)
        finally:
            self._painted()

    def _paint(self, painter: QPainter, option):
        ctl = self.ctl
        scale = painter.worldTransform().m11()
        px = 1.0 / scale
        # culled by the part redrawn, padded: a mark or handle whose point is
        # just outside it is drawn into it, not cut off
        pad = OVERLAY_PAD_PX * px
        rect = visible_rect(painter, option, self.boundingRect()).adjusted(-pad, -pad, pad, pad)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint_picked(painter, ctl, px)
        sel = ctl.selection
        if sel is not None and sel.spot and sel.node in sel.square.nodes:
            node = sel.square.nodes[sel.node]
            x, y = m.lonlat_to_scene(node.lon, node.lat)
            pen = QPen(QColor(255, 140, 0), 2.5); pen.setCosmetic(True)
            painter.setPen(pen); painter.setBrush(Qt.BrushStyle.NoBrush)
            h = 7 * px
            painter.drawRect(QRectF(x - h, y - h, 2 * h, 2 * h))
        if (sel is not None and sel.relation is not None
                and sel.relation.id in sel.square.relations):
            # the relation's member ways, haloed, without the per-node marks:
            # nothing here edits a relation's vertices, and a lake's rings run
            # to thousands of them
            halo = QPen(QColor(255, 140, 0, 140), 7.0); halo.setCosmetic(True)
            painter.setPen(halo); painter.setBrush(Qt.BrushStyle.NoBrush)
            for mem in sel.relation.members:
                way = sel.square.ways.get(mem.ref) if mem.type == 'way' else None
                if way is None:
                    continue
                pts = [m.lonlat_to_scene(lon, lat) for lon, lat in sel.square.coords(way)]
                if len(pts) >= 2:
                    path = QPainterPath(QPointF(*pts[0]))
                    for p in pts[1:]:
                        path.lineTo(*p)
                    painter.drawPath(path)
        if sel is not None and sel.way is not None and sel.way.id in sel.square.ways:
            pts = [m.lonlat_to_scene(lon, lat) for lon, lat in sel.square.coords(sel.way)]
            if len(pts) >= 2:
                path = QPainterPath(QPointF(*pts[0]))
                for p in pts[1:]:
                    path.lineTo(*p)
                halo = QPen(QColor(255, 140, 0, 110), 7.0); halo.setCosmetic(True)
                painter.setPen(halo); painter.drawPath(path)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(255, 140, 0))
                # not while a grade is proposed: at a zoom that shows a river
                # whole, these vertex marks and its proposed levels were the
                # same size, close in colour and on the same line - a mark on
                # the river has to mean one thing
                if len(pts) <= 4000 and ctl.proposal is None:
                    h = 2.5 * px
                    for x, y in pts:
                        if rect.contains(QPointF(x, y)):
                            painter.drawRect(QRectF(x - h, y - h, 2 * h, 2 * h))
            if sel.node is not None and sel.node in sel.square.nodes:
                x, y = ctl.layer.node_xy(sel.square, sel.node)
                pen = QPen(QColor(200, 0, 0), 2.0); pen.setCosmetic(True)
                painter.setPen(pen); painter.setBrush(Qt.BrushStyle.NoBrush)
                h = 5 * px
                painter.drawRect(QRectF(x - h, y - h, 2 * h, 2 * h))
        # a grade not yet accepted, over the selection's halo: drawn under it,
        # the red of a rejected span was hidden by the orange of the river
        # being graded, which is the river it is on
        if ctl.proposal is not None:
            self._paint_proposal(painter, ctl.proposal)
        if ctl.marks:
            self._paint_marks(painter, ctl, rect, px)
        if ctl.drop_target is not None:
            # where a ctrl drop would join or merge: the other way haloed
            # green, and the end it would join ringed
            square, wid, end = ctl.drop_target
            way = square.ways.get(wid)
            if way is not None:
                halo = QPen(QColor(0, 170, 60, 150), 8.0); halo.setCosmetic(True)
                painter.setPen(halo); painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(_path([ctl.layer.node_xy(square, r) for r in way.refs if r in square.nodes]))
                if end is not None and end in square.nodes:
                    x, y = ctl.layer.node_xy(square, end)
                    ring = QPen(QColor(0, 150, 50), 2.5); ring.setCosmetic(True)
                    painter.setPen(ring)
                    h = 8 * px
                    painter.drawEllipse(QRectF(x - h, y - h, 2 * h, 2 * h))
        if ctl.ghost:
            # the contour being carried, where it would go (G8b)
            pen = QPen(QColor(255, 140, 0), 2.5, Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(_path(ctl.ghost))
        if ctl.tool not in DRAWING:
            return
        anchor = ctl._anchor()
        target = (ctl.snap[2], ctl.snap[3]) if ctl.snap else ctl.cursor
        if ctl._stroke is not None and len(ctl._stroke) > 1:
            # a fast draw in progress: the mouse's own path, as it will be laid
            pen = QPen(QColor(30, 30, 30), 1.5); pen.setCosmetic(True)
            painter.setPen(pen)
            path = QPainterPath(QPointF(*ctl._stroke[0]))
            for p in ctl._stroke[1:]:
                path.lineTo(*p)
            painter.drawPath(path)
        elif anchor is not None and target is not None:
            colour = QColor(200, 0, 0) if ctl.blocking() else QColor(30, 30, 30)
            pen = QPen(colour, 1.5, Qt.PenStyle.DashLine); pen.setCosmetic(True)
            painter.setPen(pen)
            painter.drawLine(QPointF(*anchor), QPointF(*target))
            written = ctl.drawing_distance()
            if written is not None:
                box = self._distance_box(written, scale)
                labels.write(painter, painter.worldTransform().map(box.topLeft()), written[0],
                             ctl.distance_style, colour)
        if ctl.snap is not None:
            pen = QPen(QColor(0, 120, 255), 2.0); pen.setCosmetic(True)
            painter.setPen(pen); painter.setBrush(Qt.BrushStyle.NoBrush)
            r = 6 * px
            painter.drawEllipse(QPointF(ctl.snap[2], ctl.snap[3]), r, r)
