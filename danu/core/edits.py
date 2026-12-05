"""Editing a square: commands with inverses, on an undo stack.

Every change to a Square goes through a Command, and every Command can take
itself back exactly - R17 asks for undo and redo across every operation,
including the compound ones, and the property test asks that an edit followed
by its undo restores the working set exactly, node for node and tag for tag.
Nothing here knows about Qt; the tools in the editor build commands and hand
them to the stack.

Ids are negative and unique within the file, allocated below the lowest the
square holds - R4, as corrected: a square is edited, sent and built as one
file, and JOSM treats a negative id the same way.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from itertools import pairwise

import numpy as np

from . import mend
from .reconcile import Reconciled, reconcile
from .square import Member, Node, Relation, Square, Way, is_coastline, water_tags

# a version the journal never saw: an id a command named only once it had
# taken it out, without saying what it took - see Command.taken
UNSEEN = object()

Coord = tuple[float, float]            # lon, lat


# ------------------------------------------------------------------ ids

class IdAllocator:
    """Fresh negative ids, each below the lowest in use. Nodes, ways and
    relations are three namespaces in OSM, but one counter over all of them
    keeps a file readable by eye and cannot collide with any.

    Below the lowest in every square it has been shown, not just the first.
    One counter per square mints -1 for each of them - the lowest id in a
    square drawn from real data is positive, so -1 is what every such square
    offers first - and a working set is many squares. Two contours drawn in
    two squares then share an id, which is harmless while nothing indexes on
    it and is not once something does: the preview keys a way's last geometry
    on it, and the GeoPackage a build collects writes it as `osm_id`, so a
    saved set already produced two features claiming to be the same way.
    """

    def __init__(self, square: Square):
        self._next = 0
        self.include(square)

    def include(self, square: Square) -> None:
        """Take this square's ids into account as well."""
        lowest = min([0, *square.nodes.keys(), *square.ways.keys(), *square.relations.keys()])
        # lowest is at most 0, so this is the whole of it: the counter only
        # ever moves down, and a square whose ids are all above it changes
        # nothing
        self._next = min(self._next, lowest - 1)

    def take(self) -> int:
        i = self._next
        self._next -= 1
        return i

    def peek(self) -> int:
        return self._next


# ------------------------------------------------------------ commands

class Command:
    """Apply and take back, exactly. Subclasses hold everything they need to
    do both, so a command is replayable after any number of other commands
    have been undone and redone around it."""

    def apply(self, square: Square) -> None:
        raise NotImplementedError

    def undo(self, square: Square) -> None:
        raise NotImplementedError

    def describe(self) -> str:
        return type(self).__name__

    def ways(self, square: Square) -> set[int]:
        """The ways this command changes, adds or removes - what a view has
        to redraw. Asked before apply and after undo alike, so it answers
        from the command's own fields, not from what the square holds."""
        raise NotImplementedError

    def spots(self, square: Square) -> set[int]:
        """The nodes whose standing as a constraint this command may change -
        R36's spot heights, a node carrying ``ele``.

        *May*, and not *does*: like ``ways`` this is answered from the
        command's own fields, and a command that moves a node does not know
        whether that node is a spot height, a vertex of a contour or neither.
        It names the node and the caller asks the square, which is what
        ``ways`` already makes the preview do with a way that may or may not
        carry an elevation.

        Empty by default, because most commands are about ways and the ones
        that are not say so."""
        return set()

    def taken(self, square: Square) -> tuple[dict, dict, dict]:
        """The nodes, ways and relations an apply took out of the square that
        ``touched`` names only once it has run - the orphans a deletion takes
        - by id, as they were. The journal reads their version from here:
        gone from the square, it is the one place left that has them, and an
        autosave's deletion of an imported feature carries it, as JOSM asks
        of a positive id. Empty by default; ``DANU_CHECK_JOURNAL`` holds every
        command the suite runs to it."""
        return {}, {}, {}

    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        """Every node, way and relation this command creates, changes or
        removes - what an autosave writes (H4). Exact where ``ways`` and
        ``spots`` are for redrawing: a relation is named, and so is every
        node a removal takes with it.

        From the command's own fields, as ``ways`` is. Asked before an apply
        or an undo and again after it, and the two answers together are the
        whole: a field an apply fills - the orphans a deletion takes - is
        there after it, and one an undo empties is there before it."""
        raise NotImplementedError(type(self).__name__)


def ways_holding(square: Square, node_id: int) -> set[int]:
    """The ways of a square that reference a node."""
    return {wid for wid, w in square.ways.items() if node_id in w.refs}


@dataclass
class AddWay(Command):
    """A new way through new nodes, tagged - a contour drawn at an elevation."""
    way_id: int
    node_ids: list[int]
    coords: list[Coord]
    tags: dict[str, str]

    def ways(self, square: Square) -> set[int]:
        return {self.way_id}


    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        return set(self.node_ids), {self.way_id}, set()
    def apply(self, square: Square) -> None:
        for nid, (lon, lat) in zip(self.node_ids, self.coords, strict=True):
            square.nodes[nid] = Node(id=nid, lat=lat, lon=lon)
        square.ways[self.way_id] = Way(id=self.way_id, refs=list(self.node_ids), tags=dict(self.tags))

    def undo(self, square: Square) -> None:
        del square.ways[self.way_id]
        for nid in self.node_ids:
            del square.nodes[nid]

    def describe(self) -> str:
        return f'draw {self.tags.get("ele", "?")} m, {len(self.node_ids)} nodes'


@dataclass
class ExtendWay(Command):
    """A new node appended at one end of an existing way - continuing it."""
    way_id: int
    at_end: bool
    node_id: int
    coord: Coord

    def ways(self, square: Square) -> set[int]:
        return {self.way_id}


    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        return {self.node_id}, {self.way_id}, set()
    def apply(self, square: Square) -> None:
        lon, lat = self.coord
        square.nodes[self.node_id] = Node(id=self.node_id, lat=lat, lon=lon)
        refs = square.ways[self.way_id].refs
        refs.append(self.node_id) if self.at_end else refs.insert(0, self.node_id)

    def undo(self, square: Square) -> None:
        refs = square.ways[self.way_id].refs
        refs.pop() if self.at_end else refs.pop(0)
        del square.nodes[self.node_id]

    def describe(self) -> str:
        return 'continue'


@dataclass
class ExtendWayWithExisting(Command):
    """An existing node joined to one end of a way - snapping a continuation
    onto a node already there. The node is shared, not copied."""
    way_id: int
    at_end: bool
    node_id: int

    def ways(self, square: Square) -> set[int]:
        return {self.way_id}


    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        return set(), {self.way_id}, set()
    def apply(self, square: Square) -> None:
        refs = square.ways[self.way_id].refs
        refs.append(self.node_id) if self.at_end else refs.insert(0, self.node_id)

    def undo(self, square: Square) -> None:
        refs = square.ways[self.way_id].refs
        refs.pop() if self.at_end else refs.pop(0)

    def describe(self) -> str:
        return 'join'


@dataclass
class AddNode(Command):
    """A node of its own, tagged - a spot height, which is the only kind of
    node that means anything without a way around it.

    Not ``InsertNode``, which puts a vertex into an existing way. This one
    belongs to nothing: R37 says a spot height is the only thing that can say
    how high a hill goes, and the hill's contours are already drawn."""
    node_id: int
    coord: Coord
    tags: dict[str, str] = field(default_factory=dict)

    def ways(self, square: Square) -> set[int]:
        return set()


    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        return {self.node_id}, set(), set()
    def spots(self, square: Square) -> set[int]:
        return {self.node_id}

    def apply(self, square: Square) -> None:
        lon, lat = self.coord
        square.nodes[self.node_id] = Node(id=self.node_id, lat=lat, lon=lon,
                                          tags=dict(self.tags))

    def undo(self, square: Square) -> None:
        del square.nodes[self.node_id]

    def describe(self) -> str:
        ele = self.tags.get('ele')
        return f'spot height at {ele} m' if ele else 'add node'


@dataclass
class SetNodeTags(Command):
    """A node's tags replaced - a spot height's elevation changed, most
    often, and the way a node becomes or stops being one."""
    node_id: int
    before: dict[str, str]
    after: dict[str, str]

    def ways(self, square: Square) -> set[int]:
        return ways_holding(square, self.node_id)


    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        return {self.node_id}, set(), set()
    def spots(self, square: Square) -> set[int]:
        return {self.node_id}

    def apply(self, square: Square) -> None:
        square.nodes[self.node_id].tags = dict(self.after)

    def undo(self, square: Square) -> None:
        square.nodes[self.node_id].tags = dict(self.before)

    def describe(self) -> str:
        a, b = self.before.get('ele'), self.after.get('ele')
        return f'{a} m -> {b} m' if a != b else 'retag node'


@dataclass
class InsertNode(Command):
    """A new node inserted into a way at an index, between two existing."""
    way_id: int
    index: int
    node_id: int
    coord: Coord

    def ways(self, square: Square) -> set[int]:
        return {self.way_id}


    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        return {self.node_id}, {self.way_id}, set()
    def apply(self, square: Square) -> None:
        lon, lat = self.coord
        square.nodes[self.node_id] = Node(id=self.node_id, lat=lat, lon=lon)
        square.ways[self.way_id].refs.insert(self.index, self.node_id)

    def undo(self, square: Square) -> None:
        refs = square.ways[self.way_id].refs
        assert refs[self.index] == self.node_id
        del refs[self.index]
        del square.nodes[self.node_id]

    def describe(self) -> str:
        return 'insert node'


@dataclass
class MoveNode(Command):
    node_id: int
    before: Coord
    after: Coord

    def ways(self, square: Square) -> set[int]:
        return ways_holding(square, self.node_id)


    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        return {self.node_id}, set(), set()
    def spots(self, square: Square) -> set[int]:
        return {self.node_id}

    def apply(self, square: Square) -> None:
        n = square.nodes[self.node_id]
        n.lon, n.lat = self.after

    def undo(self, square: Square) -> None:
        n = square.nodes[self.node_id]
        n.lon, n.lat = self.before

    def describe(self) -> str:
        return 'move node'


@dataclass
class TranslateWay(Command):
    """A whole way moved - G8b: a contour drawn in the wrong place, its shape
    right, put where it belongs as one step.

    ``moves`` holds the way's own nodes, before and after. A node the way
    shares with another is not moved, which would drag the other with it:
    the way takes a copy at the new place instead (``copies``, old id to new
    id and place), and leaves the other way where it was - a misplaced
    contour moved away from the contours it was snapped to comes away from
    them."""
    way_id: int
    moves: dict[int, tuple[Coord, Coord]]
    copies: dict[int, tuple[int, Coord]]
    what: str = 'contour'                       # how the history names it: a landform's kind (#191)

    def ways(self, square: Square) -> set[int]:
        return {self.way_id}


    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        return set(self.moves) | {new for new, _ in self.copies.values()}, {self.way_id}, set()
    def spots(self, square: Square) -> set[int]:
        # what it writes: the nodes it moves and the copies it makes; a
        # shared node it copied from is left as it was
        return set(self.moves) | {new for new, _ in self.copies.values()}

    def apply(self, square: Square) -> None:
        for nid, (_, (lon, lat)) in self.moves.items():
            n = square.nodes[nid]
            n.lon, n.lat = lon, lat
        for new, (lon, lat) in self.copies.values():
            square.nodes[new] = Node(id=new, lat=lat, lon=lon)
        way = square.ways[self.way_id]
        way.refs = [self.copies[r][0] if r in self.copies else r for r in way.refs]

    def undo(self, square: Square) -> None:
        back = {new: old for old, (new, _) in self.copies.items()}
        way = square.ways[self.way_id]
        way.refs = [back.get(r, r) for r in way.refs]
        for new in back:
            del square.nodes[new]
        for nid, ((lon, lat), _) in self.moves.items():
            n = square.nodes[nid]
            n.lon, n.lat = lon, lat

    def describe(self) -> str:
        return f'move {self.what}'


def translate_way(square: Square, way_id: int, move, alloc: IdAllocator) -> TranslateWay:
    """The command that moves a way by ``move`` - a function from a node's
    (lon, lat) to where it goes - copying the nodes it shares with another
    way rather than moving them."""
    way = square.ways[way_id]
    moves, copies = {}, {}
    for r in dict.fromkeys(way.refs):          # a ring's first node once
        n = square.nodes[r]
        to = move(n.lon, n.lat)
        if ways_holding(square, r) - {way_id}:
            copies[r] = (alloc.take(), to)
        else:
            moves[r] = ((n.lon, n.lat), to)
    return TranslateWay(way_id, moves, copies)


SPLIT_GAP_M = 5.0


def _back(square: Square, frm: int, toward: int, metres: float):
    """The point ``metres`` from node ``frm`` along the line to ``toward`` -
    at most a third of the way, so a short segment keeps a stretch."""
    a, b = square.nodes[frm], square.nodes[toward]
    kx = 111320.0 * math.cos(math.radians(a.lat))
    length = math.hypot((b.lon - a.lon) * kx, (b.lat - a.lat) * 110540.0)
    t = min(metres / length, 1 / 3) if length > 0 else 0.0
    return a.lon + (b.lon - a.lon) * t, a.lat + (b.lat - a.lat) * t


def split_refusal(square: Square, way_id: int, node_id: int) -> str | None:
    """Why ``split_way`` would not split the way at the node, or None if it
    would - asked of the selection too, to grey the map's button (H6b)."""
    way = square.ways.get(way_id)
    if way is None:
        return 'that way is no longer there'
    refs = way.refs
    if node_id not in refs:
        return 'that node is not on it'
    closed = refs[0] == refs[-1] and len(refs) > 3
    if (refs[:-1] if closed else refs).count(node_id) > 1:
        return 'it passes through that node twice - cut out the loop first'
    if not closed and node_id in (refs[0], refs[-1]):
        return 'that is an end already'
    return None


def unglue_refusal(square: Square, way_id: int, node_id: int) -> str | None:
    """Why ``unglue_node`` would not unglue the node, or None if it would."""
    way = square.ways.get(way_id)
    if way is None or node_id not in way.refs:
        return 'that node is not on the way selected'
    if not any(wid != way_id and node_id in w.refs for wid, w in square.ways.items()):
        return 'no other way holds that node'
    return None


def split_way(square: Square, way_id: int, node_id: int, alloc: IdAllocator,
              gap_m: float = SPLIT_GAP_M) -> ReplaceWay | str:
    """A way split at one of its nodes, the two new ends unglued and drawn
    back ``gap_m`` along their own lines, so they come apart where a mapper
    can see and take hold of them. An open way becomes two, the first
    keeping its id; a closed one opens into one line from the node round to
    it. The node itself goes, unless another way holds it. Why not, as a
    string."""
    why = split_refusal(square, way_id, node_id)
    if why is not None:
        return why
    refs = square.ways[way_id].refs
    if refs[0] == refs[-1] and len(refs) > 3:
        k = refs.index(node_id)
        line = refs[k:-1] + refs[:k] + [node_id]           # from the node round to it
        n1, n2 = alloc.take(), alloc.take()
        new = {n1: _back(square, node_id, line[1], gap_m), n2: _back(square, node_id, line[-2], gap_m)}
        return ReplaceWay(way_id, [(way_id, [n1, *line[1:-1], n2])], new)
    k = refs.index(node_id)
    n1, n2 = alloc.take(), alloc.take()
    new = {n1: _back(square, node_id, refs[k - 1], gap_m), n2: _back(square, node_id, refs[k + 1], gap_m)}
    return ReplaceWay(way_id, [(way_id, [*refs[:k], n1]), (alloc.take(), [n2, *refs[k + 1:]])], new)


def unglue_node(square: Square, way_id: int, node_id: int, alloc: IdAllocator,
                gap_m: float = SPLIT_GAP_M) -> Command | str:
    """A node shared by several ways, left to ``way_id`` alone - G8e. Each
    other way holding it gets a node of its own, drawn ``gap_m`` from it into
    its own bend - toward the middle of its two neighbours - so the contours
    come apart where they met, a third of the way there at most. A way that
    runs straight through the node is moved square to its line, away from the
    way that keeps it. Why not, as a string."""
    why = unglue_refusal(square, way_id, node_id)
    if why is not None:
        return why
    way = square.ways[way_id]
    others = sorted(ways_holding(square, node_id) - {way_id})
    n = square.nodes[node_id]
    kx = 111320.0 * math.cos(math.radians(n.lat))
    k = (kx, 110540.0)

    def neighbours(refs):
        """The node's neighbours along a way, in metres from it - a ring's
        closing node has one at each end of its refs."""
        out = []
        for i, r in enumerate(refs):
            if r != node_id:
                continue
            for j in (i - 1, i + 1):
                if 0 <= j < len(refs) and refs[j] != node_id:
                    m = square.nodes[refs[j]]
                    out.append(((m.lon - n.lon) * k[0], (m.lat - n.lat) * k[1]))
        return out
    mine = neighbours(way.refs)
    steps = []
    for oid in others:
        refs = list(square.ways[oid].refs)
        near = neighbours(refs)
        mx = sum(p[0] for p in near) / len(near) if near else 0.0
        my = sum(p[1] for p in near) / len(near) if near else 0.0
        length = math.hypot(mx, my)
        if length < 1e-3 and len(near) >= 2:
            # straight through: square to its line, away from the way kept
            dx, dy = near[0][0] - near[-1][0], near[0][1] - near[-1][1]
            ux, uy = -dy, dx
            norm = math.hypot(ux, uy) or 1.0
            ux, uy = ux / norm, uy / norm
            if mine and sum(ux * p[0] + uy * p[1] for p in mine) > 0:
                ux, uy = -ux, -uy
            d = gap_m
        else:
            ux, uy = (mx / length, my / length) if length else (1.0, 0.0)
            d = min(gap_m, length / 3) if near else gap_m
        nid = alloc.take()
        to = (n.lon + ux * d / k[0], n.lat + uy * d / k[1])
        steps.append(ReplaceWay(oid, [(oid, [nid if r == node_id else r for r in refs])], {nid: to}))
    return Compound(steps, name='unglue')


def join_ways(square: Square, way_id: int, end: int, other_id: int, onto: int) -> Command | str:
    """A way's end ``end`` put onto ``onto``, an end of ``other_id`` - or the
    way's own other end, which closes it. The two become one way, keeping
    the first's id; the dragged end goes, unless another way holds it. Why
    not, as a string."""
    way, other = square.ways.get(way_id), square.ways.get(other_id)
    if way is None or other is None:
        return 'that way is no longer there'
    for w, n in ((way, end), (other, onto)):
        if w.refs[0] == w.refs[-1]:
            return 'a closed contour has no end to join'
        if n not in (w.refs[0], w.refs[-1]):
            return 'only an end joins - that node is in the middle of its contour'
    if way.tags.get('ele') != other.tags.get('ele'):
        return f'the levels differ - {way.tags.get("ele")} m and {other.tags.get("ele")} m'
    # a coastline's direction is where the sea is, so one joins another
    # only head to tail, as both already run - never by turning either
    if is_coastline(way) != is_coastline(other):
        return 'a coastline joins only another coastline'
    if is_coastline(way) and way_id != other_id and not (
            (way.refs[-1] == end and other.refs[0] == onto) or (way.refs[0] == end and other.refs[-1] == onto)):
        return 'the coastlines run against each other - reverse one first (Edit › Coastline › Reverse)'
    clash = sorted(k for k in set(way.tags) & set(other.tags) if way.tags[k] != other.tags[k])
    if clash:
        return f'their tags differ - {clash[0]}: {way.tags[clash[0]]} and {other.tags[clash[0]]}'
    mine = list(way.refs) if way.refs[-1] == end else list(reversed(way.refs))
    if way_id == other_id:
        if len(mine) < 4:
            return 'too short to close'
        if is_coastline(way) and way.refs[0] == end:
            # the head dragged onto the tail: the ring runs from there the
            # way the line ran, rather than turned to close the other way
            return ReplaceWay(way_id, [(way_id, [way.refs[-1], *way.refs[1:]])], {})
        return ReplaceWay(way_id, [(way_id, [*mine[:-1], mine[0]])], {})
    theirs = list(other.refs) if other.refs[0] == onto else list(reversed(other.refs))
    joined = [*mine[:-1], *theirs]
    if is_coastline(way) and way.refs[0] == end:
        # the dragged head onto the other's tail: the other runs first, as
        # both already ran
        joined = [*other.refs[:-1], *way.refs]
    # the tags of both, neither's lost: they agree where they share a key
    steps = [ReplaceWay(way_id, [(way_id, joined)], {}), DeleteWay(other_id)]
    if set(other.tags) - set(way.tags):
        steps.append(SetTags(way_id, dict(way.tags), {**other.tags, **way.tags}))
    return Compound(steps, name='join')


def _laid(square: Square, path: list[int], before: int | None, after: int | None) -> list[int]:
    """``path`` run from ``before`` to ``after``, one way round or the other:
    the way its two joins cross neither each other nor the path, and of two
    that both do or both don't, the shorter joins. Nearness alone, or one
    join's alone, laid a ring crossed over itself where a line's two strands
    came close to it - roantra's N44E026, w-50005438's tip dropped on
    w-49996282 (#298)."""
    k = math.cos(math.radians(square.nodes[path[0]].lat))

    def xy(n):
        p = square.nodes[n]
        return p.lon * k, p.lat

    def far(p, q):
        (x0, y0), (x1, y1) = xy(p), xy(q)
        return math.hypot(x0 - x1, y0 - y1)

    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    def cross(s, t):
        if set(s) & set(t):
            return False                         # joined at a node: meeting, not crossing
        p, q, r, u = map(xy, (*s, *t))
        return side(p, q, r) * side(p, q, u) < 0 and side(r, u, p) * side(r, u, q) < 0

    def cost(run):
        joins = [j for j in ((before, run[0]), (run[-1], after)) if None not in j]
        crossed = (len(joins) == 2 and cross(*joins)) or any(cross(j, s) for j in joins for s in pairwise(run))
        return crossed, sum(far(*j) for j in joins)
    return min((path, path[::-1]), key=cost)


def splice_ways(square: Square, way_id: int, node: int, other_id: int, seg: int) -> Command | str:
    """A contour's node ``node`` put on the line of ``other_id``, between its
    ``seg``-th node and the next: the two become one way. The node goes, and
    the contours run on through each other where it was - a ring dragged
    onto a line, the line runs round it from either side of the node; a
    line's node dragged onto a ring, the line runs round the ring. One of
    the two is a ring: two lines meeting are not one line. The open one keeps
    its id; of two rings, the one already on the server (with a version) -
    an uploaded way is not deleted for one that never was - else
    ``other_id``. Why not, as a string."""
    way, other = square.ways.get(way_id), square.ways.get(other_id)
    if way is None or other is None or way_id == other_id:
        return 'that way is no longer there'
    if node not in way.refs:
        return 'that node is not on the contour'
    if way.ele is None or other.ele is None:
        return 'only contours are merged'
    if way.tags.get('ele') != other.tags.get('ele'):
        return f'the levels differ - {way.tags.get("ele")} m and {other.tags.get("ele")} m'
    if is_coastline(way) or is_coastline(other):
        return 'a coastline is not merged - its direction is where the sea is'
    clash = sorted(k for k in set(way.tags) & set(other.tags) if way.tags[k] != other.tags[k])
    if clash:
        return f'their tags differ - {clash[0]}: {way.tags[clash[0]]} and {other.tags[clash[0]]}'
    if not way.closed and not other.closed:
        return f'way {way_id} and way {other_id} are both open lines - one of them is to be a ring'
    if ways_holding(square, node) - {way_id}:
        return 'that node is shared with another way'
    if not 0 <= seg < len(other.refs) - 1:
        return 'that is not a segment of the line'
    a, b = other.refs[seg], other.refs[seg + 1]
    if node in (a, b):
        return 'the two already share that node'

    if way.closed:
        # the ring opened at the node, laid into the segment between a and b
        ring = way.refs[:-1]
        k = ring.index(node)
        # less any node the line has already - a ring hung on the line at a
        # node, as a loop the tidy made a ring of is, laid through it again
        # passed through it twice (N44E026, w-49971357 on w-49970141)
        on = set(other.refs)
        path = [r for r in ring[k + 1:] + ring[:k] if r not in on]
        if not path:
            return 'the ring is on the line already'
        path = _laid(square, path, a, b)
        refs = [*other.refs[:seg + 1], *path, *other.refs[seg + 1:]]     # a ring's ends untouched
    else:
        # the line's node replaced by the ring, from one end of the segment
        # round to the other, between the nodes either side of it
        ring = other.refs[:-1]
        j = way.refs.index(node)
        before = way.refs[j - 1] if j > 0 else None
        after = way.refs[j + 1] if j + 1 < len(way.refs) else None
        on = set(way.refs)
        path = [r for r in ring[seg + 1:] + ring[:seg + 1] if r not in on]
        if not path:
            return 'the line runs round the ring already'
        path = _laid(square, path, before, after)
        refs = [*way.refs[:j], *path, *way.refs[j + 1:]]
    if not way.closed:
        keep, gone = way_id, other_id
    elif not other.closed:
        keep, gone = other_id, way_id
    else:
        keep, gone = (way_id, other_id) if way.version is not None and other.version is None else (other_id, way_id)
    kept = square.ways[keep]
    steps = [ReplaceWay(keep, [(keep, refs)], {}), DeleteWay(gone)]
    lost = square.ways[gone]
    if set(lost.tags) - set(kept.tags):
        steps.append(SetTags(keep, dict(kept.tags), {**lost.tags, **kept.tags}))
    return Compound(steps, name='merge')


@dataclass
class DeleteNode(Command):
    """A node removed from every way that references it, and from the square.
    A way left with one node is removed too, as part of the same command, so
    the file never holds a way that is not a line. Everything removed is kept
    for the undo, with the positions the refs sat at."""
    node_id: int
    node: Node | None = None
    positions: dict[int, list[int]] = field(default_factory=dict)    # way -> indexes held
    removed_ways: dict[int, Way] = field(default_factory=dict)

    def ways(self, square: Square) -> set[int]:
        return ways_holding(square, self.node_id) | set(self.positions) | set(self.removed_ways)


    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        return {self.node_id}, set(self.positions) | set(self.removed_ways), set()

    def taken(self, square: Square) -> tuple[dict, dict, dict]:
        return {}, dict(self.removed_ways), {}
    def spots(self, square: Square) -> set[int]:
        return {self.node_id}

    def apply(self, square: Square) -> None:
        self.node = square.nodes.pop(self.node_id)
        self.positions, self.removed_ways = {}, {}
        for wid, way in list(square.ways.items()):
            idx = [i for i, r in enumerate(way.refs) if r == self.node_id]
            if not idx:
                continue
            self.positions[wid] = idx
            way.refs = [r for r in way.refs if r != self.node_id]
            if len(way.refs) < 2:
                self.removed_ways[wid] = square.ways.pop(wid)

    def undo(self, square: Square) -> None:
        square.nodes[self.node_id] = self.node
        for wid, way in self.removed_ways.items():
            square.ways[wid] = way
        for wid, idx in self.positions.items():
            refs = square.ways[wid].refs
            for i in idx:                       # ascending, so each index is right when reached
                refs.insert(i, self.node_id)

    def describe(self) -> str:
        return 'delete node'


@dataclass
class DeleteWay(Command):
    """A way removed, and with it the nodes nothing else references."""
    way_id: int
    way: Way | None = None
    orphans: dict[int, Node] = field(default_factory=dict)

    def ways(self, square: Square) -> set[int]:
        return {self.way_id}


    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        return set(self.orphans), {self.way_id}, set()

    def taken(self, square: Square) -> tuple[dict, dict, dict]:
        return dict(self.orphans), {}, {}
    def apply(self, square: Square) -> None:
        self.way = square.ways.pop(self.way_id)
        still_used = {r for w in square.ways.values() for r in w.refs}
        self.orphans = {}
        for r in self.way.refs:
            if r not in still_used and r in square.nodes:
                self.orphans[r] = square.nodes.pop(r)

    def undo(self, square: Square) -> None:
        square.nodes.update(self.orphans)
        square.ways[self.way_id] = self.way

    def describe(self) -> str:
        return f'delete way {self.way.tags.get("ele", "") if self.way else ""}'.strip()


@dataclass
class ReplaceWay(Command):
    """A way replaced by pieces through its own nodes and new ones - a contour
    clipped at a lake's shore, or bent back from a river (G7). No pieces is
    the way removed. Nodes the way held that nothing references afterwards go
    with it, as ``DeleteWay``'s orphans do, and everything is kept for the
    undo. The tags are the way's, on every piece; the first piece may keep
    the way's own id."""
    way_id: int
    pieces: list[tuple[int, list[int]]]
    new_nodes: dict[int, Coord]
    original: Way | None = None
    orphans: dict[int, Node] = field(default_factory=dict)

    def ways(self, square: Square) -> set[int]:
        return {self.way_id, *(wid for wid, _ in self.pieces)}


    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        return set(self.new_nodes) | set(self.orphans), self.ways(square), set()

    def taken(self, square: Square) -> tuple[dict, dict, dict]:
        return dict(self.orphans), {}, {}
    def apply(self, square: Square) -> None:
        self.original = square.ways.pop(self.way_id)
        for nid, (lon, lat) in self.new_nodes.items():
            square.nodes[nid] = Node(id=nid, lat=lat, lon=lon)
        for wid, refs in self.pieces:
            # the piece under the way's own id is that way still, and keeps
            # the main map's version an import gave it; a new one has none
            square.ways[wid] = Way(id=wid, refs=list(refs), tags=dict(self.original.tags),
                                   version=self.original.version if wid == self.way_id else None)
        still_used = {r for w in square.ways.values() for r in w.refs}
        self.orphans = {r: square.nodes.pop(r) for r in dict.fromkeys(self.original.refs)
                        if r not in still_used and r in square.nodes}

    def undo(self, square: Square) -> None:
        for wid, _ in self.pieces:
            del square.ways[wid]
        for nid in self.new_nodes:
            del square.nodes[nid]
        square.nodes.update(self.orphans)
        square.ways[self.way_id] = self.original
        self.orphans = {}

    def describe(self) -> str:
        ele = self.original.tags.get('ele', '') if self.original else ''
        return f'reshape {ele} m contour' if self.pieces else f'remove {ele} m contour'


@dataclass
class SetNodeLevels(Command):
    """Many vertices' tags replaced as one step - a graded river's levels
    (G6b), and Ctrl+Z takes the whole grade back.

    Not a ``Compound`` of ``SetNodeTags``: each of those answers ``ways()``
    by scanning every way in the square for the one node it names, and a
    grade names hundreds. The ways they are vertices of are known here - one
    for a river, several for a chain (G6d) - and are the only ways to redraw:
    their shape has not changed, their levels have.
    """
    changes: dict[int, tuple[dict, dict]]      # node id -> (tags before, after)
    way_ids: tuple[int, ...] = ()               # the ways they are vertices of, to redraw
    name: str = 'set levels'

    def ways(self, square: Square) -> set[int]:
        return set(self.way_ids)


    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        return set(self.changes), set(), set()
    def spots(self, square: Square) -> set[int]:
        return set(self.changes)

    def apply(self, square: Square) -> None:
        for nid, (_, after) in self.changes.items():
            square.nodes[nid].tags = dict(after)

    def undo(self, square: Square) -> None:
        for nid, (before, _) in self.changes.items():
            square.nodes[nid].tags = dict(before)

    def describe(self) -> str:
        return self.name


@dataclass
class SetRelationTags(Command):
    """A relation's tags replaced - a lake's level set, most often (G6a).

    ``ways()`` names the members, as ``DeleteRelation`` does and for the same
    reason: the layer draws a lake's level on the lake, and the lake is
    rebuilt from the ways the relation names - a change to the relation alone
    names no way, so without them the level on the canvas would be the old
    one until something else touched the lake."""
    relation_id: int
    before: dict[str, str]
    after: dict[str, str]

    def ways(self, square: Square) -> set[int]:
        rel = square.relations.get(self.relation_id)
        return {m.ref for m in rel.members if m.type == 'way'} if rel else set()


    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        return set(), set(), {self.relation_id}
    def apply(self, square: Square) -> None:
        square.relations[self.relation_id].tags = dict(self.after)

    def undo(self, square: Square) -> None:
        square.relations[self.relation_id].tags = dict(self.before)

    def describe(self) -> str:
        a, b = self.before.get('ele'), self.after.get('ele')
        return f'{a} m -> {b} m' if a != b else 'retag relation'


@dataclass
class DeleteRelation(Command):
    """A relation removed - the relation alone. ``delete_relation`` is what
    a mapper means by deleting a lake, and builds this into a step with the
    rings that go with it."""
    relation_id: int
    relation: Relation | None = None

    def ways(self, square: Square) -> set[int]:
        """Its member ways, which are drawn as water - filled, outlined - only
        because the relation said so. Gone, they are drawn as what they are on
        their own account, and the layer has to be told to look again."""
        rel = self.relation or square.relations.get(self.relation_id)
        return {m.ref for m in rel.members if m.type == 'way'} if rel else set()


    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        return set(), set(), {self.relation_id}
    def apply(self, square: Square) -> None:
        self.relation = square.relations.pop(self.relation_id)

    def undo(self, square: Square) -> None:
        square.relations[self.relation_id] = self.relation

    def describe(self) -> str:
        name = self.relation.tags.get('name') if self.relation else None
        return f'delete relation {name}' if name else 'delete relation'


def delete_relation(square: Square, relation_id: int) -> Compound:
    """A relation and the member ways that are nothing without it, as one step.

    A lake's ring carries no tags; the relation holds them. Delete the
    relation alone and the ring is left as an untagged line that nothing
    names - the very thing G5b reports as junk on the next import. So a ring
    goes with its relation when it is untagged and no other relation in the
    square names it. A tagged ring is a feature in its own right, and a ring
    another relation also names - a lake sharing a shore with a riverbank -
    still has a use; both stay.
    """
    rel = square.relations[relation_id]
    others = {m.ref for r in square.relations.values() if r.id != relation_id
              for m in r.members if m.type == 'way'}
    rings = []
    for m in rel.members:
        if m.type != 'way' or m.ref in others or m.ref in rings:
            continue
        way = square.ways.get(m.ref)
        if way is not None and not way.tags:
            rings.append(m.ref)
    name = rel.tags.get('name')
    return Compound([DeleteRelation(relation_id), *(DeleteWay(w) for w in rings)],
                    name=f'delete {name}' if name else 'delete relation')


def rotate_ring(refs: list[int], by: int) -> list[int]:
    """A closed way's refs turned so another of its nodes leads. The same ring
    through the same ground; only where it is cut open moves."""
    body = refs[:-1]
    if not body:                     # not reachable through the tools: a closed way
        return list(refs)            # has at least one node. rotate_ring is public
    by %= len(body)
    out = body[by:] + body[:by]
    return out + [out[0]]


@dataclass
class RotateRing(Command):
    """Turn a closed way so a stretch that straddles its join becomes one run
    of consecutive refs, which is the shape ReplaceSection swaps. Any run it
    does not straddle needs no turning.

    The same ring through the same ground, so the build reads the same
    surface from it: measured on the golden square with all 25 of its rings
    turned a third of the way round, 0 of 1,442,401 cells differ.

    Contours only. A way's direction means nothing for these, but a
    ``natural=coastline`` carries the land on its left and the sea on its
    right - ``danu.surface.build.water_mask`` reads the sea from it - and a
    coastline is never turned or spliced. One here carries ``ele=0`` as well,
    so the elevation alone does not keep it out: the redraw never takes a
    coastline for its target (``tools.DrawTool._way_at``)."""
    way_id: int
    by: int

    def ways(self, square: Square) -> set[int]:
        return {self.way_id}


    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        return set(), {self.way_id}, set()
    def apply(self, square: Square) -> None:
        way = square.ways[self.way_id]
        way.refs[:] = rotate_ring(way.refs, self.by)

    def undo(self, square: Square) -> None:
        way = square.ways[self.way_id]
        way.refs[:] = rotate_ring(way.refs, -self.by)

    def describe(self) -> str:
        return 'turn a ring'


@dataclass
class RelayWays(Command):
    """Ways laid again: those ``drop`` names go, and each of ``lay`` (id,
    refs, tags) is put in, through the nodes of theirs that stay where they
    were and ``new_nodes`` where the line moves - a valley's levels fitted to
    its river. A way laid under the id of one dropped is that way still, and
    keeps its version. Nodes no way uses afterwards go, kept for the undo."""
    drop: list[int]
    lay: list[tuple[int, list[int], dict[str, str]]]
    new_nodes: dict[int, Coord]
    gone: dict[int, Way] = field(default_factory=dict)
    orphans: dict[int, Node] = field(default_factory=dict)

    def ways(self, square: Square) -> set[int]:
        return set(self.drop) | {wid for wid, _, _ in self.lay}

    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        return set(self.new_nodes) | set(self.orphans), self.ways(square), set()

    def taken(self, square: Square) -> tuple[dict, dict, dict]:
        laid = {wid for wid, _, _ in self.lay}
        return dict(self.orphans), {wid: w for wid, w in self.gone.items() if wid not in laid}, {}

    def apply(self, square: Square) -> None:
        self.gone = {wid: square.ways.pop(wid) for wid in self.drop}
        for nid, (lon, lat) in self.new_nodes.items():
            square.nodes[nid] = Node(id=nid, lat=lat, lon=lon)
        for wid, refs, tags in self.lay:
            was = self.gone.get(wid)
            square.ways[wid] = Way(id=wid, refs=list(refs), tags=dict(tags),
                                   version=was.version if was is not None else None)
        used = {r for w in square.ways.values() for r in w.refs}
        self.orphans = {r: square.nodes.pop(r) for w in self.gone.values() for r in dict.fromkeys(w.refs)
                        if r not in used and r in square.nodes}

    def undo(self, square: Square) -> None:
        for wid, _, _ in self.lay:
            del square.ways[wid]
        for nid in self.new_nodes:
            del square.nodes[nid]
        square.nodes.update(self.orphans)
        square.ways.update(self.gone)
        self.orphans = {}

    def describe(self) -> str:
        return f'lay {len(self.lay)} ways again, {len(self.new_nodes)} nodes new'


@dataclass
class ReplaceSection(Command):
    """The stretch of a way between two of its own nodes, swapped for another
    run - a contour redrawn between two points of itself.

    ``refs`` carries both ends, which are the way's own nodes and stay; what
    lay between them goes, and any node of it the square no longer uses goes
    with it. The way keeps its id, its tags and its direction, so what the
    build reads is the same contour with a different middle."""
    way_id: int
    start: int                                        # index into refs, start < end
    end: int
    refs: list[int]                                   # the replacement, both ends included
    old: list[int] = field(default_factory=list)
    orphans: dict[int, Node] = field(default_factory=dict)

    def ways(self, square: Square) -> set[int]:
        return {self.way_id}


    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        return set(self.orphans), {self.way_id}, set()

    def taken(self, square: Square) -> tuple[dict, dict, dict]:
        return dict(self.orphans), {}, {}
    def apply(self, square: Square) -> None:
        way = square.ways[self.way_id]
        self.old = way.refs[self.start:self.end + 1]
        way.refs[self.start:self.end + 1] = list(self.refs)
        used = {r for w in square.ways.values() for r in w.refs}
        self.orphans = {nid: square.nodes.pop(nid) for nid in self.old
                        if nid not in used and nid in square.nodes}

    def undo(self, square: Square) -> None:
        way = square.ways[self.way_id]
        way.refs[self.start:self.start + len(self.refs)] = list(self.old)
        square.nodes.update(self.orphans)
        self.orphans = {}

    def describe(self) -> str:
        if not self.old:                         # asked before it has been applied
            return f'redraw a stretch as {len(self.refs) - 2} nodes'
        return f'redraw {len(self.old) - 2} nodes as {len(self.refs) - 2}'


@dataclass
class ReverseWay(Command):
    """A way's nodes in the other order, and nothing else. For the ways
    whose direction is data: a coastline, land on the left and sea on the
    right; a cliff or an earth bank, its low side on the right (#191).
    Turning one round puts the sea, or the drop, on the other side."""
    way_id: int
    what: str = 'coastline'

    def ways(self, square: Square) -> set[int]:
        return {self.way_id}

    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        return set(), {self.way_id}, set()

    def apply(self, square: Square) -> None:
        square.ways[self.way_id].refs.reverse()

    def undo(self, square: Square) -> None:
        square.ways[self.way_id].refs.reverse()

    def describe(self) -> str:
        return f'reverse {self.what}'


# a landform whose direction is data: its low side on the right, as OSM has it
DIRECTED = ('cliff', 'earth_bank')


def directed(way) -> str | None:
    """What a way whose direction matters is - 'coastline', 'cliff',
    'earth bank' - or None for one whose direction means nothing."""
    if is_coastline(way):
        return 'coastline'
    kind = way.tags.get('natural')
    return kind.replace('_', ' ') if kind in DIRECTED else None


def reverse_coastline(square: Square, way_id: int) -> Command | str:
    """The command that turns a coastline, a cliff or an earth bank round,
    or why not, as a string."""
    way = square.ways.get(way_id)
    if way is None:
        return 'that way is no longer there'
    what = directed(way)
    if what is None:
        return 'only a coastline, a cliff or an earth bank has a direction that matters'
    return ReverseWay(way_id, what)


def mark_coastline(square: Square, way_id: int, on: bool) -> Command | str:
    """The command that makes a sea-level line a coastline - ``natural=
    coastline`` added, its ``ele=0`` kept - or makes one a plain 0 m contour
    again; or why not, as a string. Not every 0 m line is the coast: the
    mapper says which. The way keeps the direction it was drawn in, which is
    now where the sea is, so the canvas shows it and Reverse turns it."""
    way = square.ways.get(way_id)
    if way is None:
        return 'that way is no longer there'
    if is_coastline(way) == on:
        return 'it is a coastline already' if on else 'it is not a coastline'
    if on:
        if way.ele != 0:
            return 'only a sea-level line - ele=0 - is a coastline'
        if 'natural' in way.tags:
            return f'it is natural={way.tags["natural"]} already'
        if 'waterway' in way.tags or 'water' in way.tags:
            return 'it is water'
        return SetTags(way_id, dict(way.tags), {**way.tags, 'natural': 'coastline'})
    return SetTags(way_id, dict(way.tags), {k: v for k, v in way.tags.items() if k != 'natural'})


# a landform held flat at its level, an area (R50)
FLAT_KINDS = ('dry_lake', 'plateau')


def contour_landform(square: Square, way_id: int, kind: str, reverse: bool = False) -> Command | str:
    """The command that makes a contour a landform, or a landform with one
    height a contour again (R55); or why not, as a string. Other tags are
    kept, and the contour's ``ele`` goes where the kind has a place for it:

    - a **cliff** or an **earth bank** keeps it as its top's (R51), turned
      round with ``reverse`` so its low side is on its right;
    - a **dry lake** or a **plateau** keeps it as its level (R50), closed;
    - a **ridge**, an **arete**, a **valley**, a **gully** or a **gorge**
      drops it: one height along a crest or a floor says nothing, and G
      grades it.

    ``kind`` 'contour' makes a landform a contour: a cliff with its top's
    ``ele``, a flat area with its level on the way; ``natural`` and a
    cliff's ``height`` go."""
    way = square.ways.get(way_id)
    if way is None:
        return 'that way is no longer there'
    if 'water' in way.tags or water_tags(way.tags):
        return 'it is water'
    was = way.tags.get('natural')
    if kind == 'contour':
        if was is None:
            return 'it is a contour already'
        if way.ele is None:
            return f'the {was.replace("_", " ")} has no one height to be a contour at'
        return SetTags(way_id, dict(way.tags),
                       {k: v for k, v in way.tags.items() if k not in ('natural', 'height', 'contour')})
    if was is not None:
        return f'it is natural={was} already'
    if way.ele is None:
        return 'only a contour - a way with an ele - is made a landform here'
    if kind in FLAT_KINDS and not way.closed:
        return f'a {kind.replace("_", " ")} is an area: only a closed contour is made one'
    drop = ('contour',) if kind in DIRECTED or kind in FLAT_KINDS else ('contour', 'ele')
    after = {**{k: v for k, v in way.tags.items() if k not in drop}, 'natural': kind}
    retag = SetTags(way_id, dict(way.tags), after)
    if reverse and kind in DIRECTED:
        return Compound([retag, ReverseWay(way_id, kind.replace('_', ' '))], name=f'contour made {kind}')
    return retag


@dataclass
class SetTags(Command):
    """A way's tags replaced - the elevation changed, most often."""
    way_id: int
    before: dict[str, str]
    after: dict[str, str]

    def ways(self, square: Square) -> set[int]:
        return {self.way_id}


    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        return set(), {self.way_id}, set()
    def apply(self, square: Square) -> None:
        square.ways[self.way_id].tags = dict(self.after)

    def undo(self, square: Square) -> None:
        square.ways[self.way_id].tags = dict(self.before)

    def describe(self) -> str:
        a, b = self.before.get('ele'), self.after.get('ele')
        return f'{a} m -> {b} m' if a != b else 'retag'


@dataclass
class ImportWater(Command):
    """One import's features into one square, as one step on the history.

    R40 asks for that in as many words - *an import is one undoable step* -
    and the reason is not tidiness. An import writes hundreds of features at
    once over somebody's file; the answer to a bad one has to be Ctrl+Z and
    not an afternoon.

    What it writes is the import *reconciled* with the square - G5a, and
    ``danu/core/reconcile.py`` for the rule. A feature the square already
    holds takes its geometry from upstream and keeps the elevation set on it
    here; until G5a a second import overwrote it whole, which took itself back
    exactly and threw away every elevation set since the first. The merge is
    worked out when the step is applied, against the square as it then is, so
    a redo after an undo works it out again against the square the undo put
    back - the same square, and so the same answer.

    ``upstream_owns`` has no default. It is the line between what upstream is
    the authority for and what the mapper is, and an import that did not say
    where it fell would be making the choice silently - so every caller says.

    The fields are ``new_*`` and not ``nodes``/``ways``/``relations`` because
    a dataclass field named ``ways`` would shadow the ``ways()`` every command
    owes its caller - the instance attribute wins the lookup, and
    ``cmd.ways(square)`` becomes an attempt to call a dict.

    There is no ``relations()`` beside ``ways()`` and ``spots()`` because
    nothing asks for one: the preview burns contours and spot heights, and the
    canvas draws them. A relation is carried and saved and not yet drawn, so
    adding the accessor now would be guessing at what its caller wants.
    """
    upstream_owns: tuple[str, ...]
    new_nodes: dict[int, Node] = field(default_factory=dict)
    new_ways: dict[int, Way] = field(default_factory=dict)
    new_relations: dict[int, Relation] = field(default_factory=dict)
    name: str = 'import water'
    # what the square held at each id before, or None where it held nothing
    before: dict = field(default_factory=dict)
    # what was written: the reconciled features, the vertices a re-route left
    # behind, and the local ways a moved shared node redraws. The last two are
    # kept across an undo, because the driver asks ways() and spots() *after*
    # the undo to know what to redraw, and the answer is the same set
    written: Reconciled | None = field(default=None, repr=False)
    moved: set[int] = field(default_factory=set, repr=False)
    _spots: set[int] | None = field(default=None, repr=False)

    def ways(self, square: Square) -> set[int]:
        # the ways it writes, and the local ones a node it moved redraws - a
        # contour snapped to a river goes where the river goes
        return set(self.new_ways) | self.moved


    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        # before an apply, what it was given; after it, the snapshot of every
        # id it wrote or removed, which the undo empties - so asked before
        # that, it is still there
        b = self.before
        return ({*self.new_nodes, *b.get('nodes', ())}, {*self.new_ways, *b.get('ways', ())},
                {*self.new_relations, *b.get('relations', ())})

    def taken(self, square: Square) -> tuple[dict, dict, dict]:
        # what the snapshot holds of the vertices a re-route took out
        b = self.before.get('nodes', {})
        return {i: b[i] for i in (self.written.removed if self.written else ()) if b.get(i) is not None}, {}, {}
    def spots(self, square: Square) -> set[int]:
        """The nodes that carry an elevation, not every node imported.

        ``spots`` is answered from the command's own fields, and here those
        fields *are* the nodes - so unlike ``MoveNode``, which names a node
        and lets the driver ask the square, this one can tell. It has to: a
        river network is 158,633 vertices on the gobras set and the driver
        walks this on the UI thread, where a hundred and fifty thousand
        no-ops is a stall rather than a saving.

        Once applied, the answer is the elevation-carrying nodes among what
        was *written* - which a held vertex's own `ele` can add to - and it is
        kept across an undo on purpose: the driver asks after the undo to know
        what to redraw, and the nodes the import touched are the ones that
        moved back. It is the import's set, not a fresh look at the square.
        """
        if self._spots is not None:
            return self._spots
        return {i for i, n in self.new_nodes.items() if 'ele' in n.tags}

    def apply(self, square: Square) -> None:
        if self.before:
            # captured once. The stack's undo-then-redo puts the square back
            # before this runs again, so re-snapshotting would give the same
            # answer - but only because of the order the caller happens to
            # use, and a command owns its own invariant: applied twice with
            # no undo between, a second snapshot would record the import and
            # the original would be gone
            self._write(square, self.written)
            return
        w = reconcile(square, self.new_nodes, self.new_ways, self.new_relations,
                      self.upstream_owns)
        self.before = {
            'nodes': {i: square.nodes.get(i) for i in (*w.nodes, *w.removed)},
            'ways': {i: square.ways.get(i) for i in w.ways},
            'relations': {i: square.relations.get(i) for i in w.relations},
        }
        self.written, self.moved = w, w.moved
        # the spot heights among what was written, which is not always what
        # was given: a vertex the mapper put an `ele` on keeps it, and a
        # vertex upstream moved that carries one has to be redrawn where it
        # went
        self._spots = {i for i, n in w.nodes.items() if 'ele' in n.tags}
        self._write(square, w)

    @staticmethod
    def _write(square: Square, w: Reconciled) -> None:
        square.nodes.update(w.nodes)
        square.ways.update(w.ways)
        square.relations.update(w.relations)
        for i in w.removed:
            square.nodes.pop(i, None)

    def undo(self, square: Square) -> None:
        for kind, holder in (('nodes', square.nodes), ('ways', square.ways),
                             ('relations', square.relations)):
            for i, was in self.before.get(kind, {}).items():
                if was is None:
                    holder.pop(i, None)
                else:
                    holder[i] = was
        # `written` goes with the snapshot, so a redo works the merge out
        # afresh; `moved` and the spots stay, because the driver asks for them
        # after this returns to know what the undo just moved back
        self.before, self.written = {}, None

    def describe(self) -> str:
        # ways and relations, not nodes, which is what a feature is here and
        # in ``overpass.Water.__len__``: a river of a thousand vertices is one
        # thing a mapper imported, and saying 158,633 would be true and useless.
        # An import of nothing but nodes - spot heights (G9) - is its nodes
        n = len(self.new_ways) + len(self.new_relations) or len(self.new_nodes)
        return f'{self.name}: {n} features'


@dataclass
class Compound(Command):
    """Several commands as one step of undo. Applied in order, undone in
    reverse; the operations of phase 5 - burn a river, flatten a body - are
    compounds, and so is splitting a long way on save."""
    commands: list[Command]
    name: str = 'compound'

    def ways(self, square: Square) -> set[int]:
        return set().union(*(c.ways(square) for c in self.commands)) if self.commands else set()


    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        out = (set(), set(), set())
        for c in self.commands:
            for into, ids in zip(out, c.touched(square), strict=True):
                into |= ids
        return out

    def taken(self, square: Square) -> tuple[dict, dict, dict]:
        out = ({}, {}, {})
        for c in self.commands:
            for into, got in zip(out, c.taken(square), strict=True):
                into.update(got)
        return out
    def spots(self, square: Square) -> set[int]:
        return set().union(*(c.spots(square) for c in self.commands)) if self.commands else set()

    def apply(self, square: Square) -> None:
        for c in self.commands:
            c.apply(square)

    def undo(self, square: Square) -> None:
        for c in reversed(self.commands):
            c.undo(square)

    def describe(self) -> str:
        return self.name


# ---------------------------------------------------------------- close

@dataclass
class CloseRings(Command):
    """Ways closed by position only - the last node a second one at the
    first's place - closed onto their first node, and each second node
    dropped where nothing else holds it. What recover_squares wrote of every
    ring before it closed them: roantra's 39,971, which Danu took for open
    lines. One command for a square's all, the square's ways read once."""
    closes: list[tuple[int, int]]                 # (way id, the second node's id)
    dropped: dict[int, Node] = field(default_factory=dict)

    def ways(self, square: Square) -> set[int]:
        return {wid for wid, _ in self.closes}

    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        return {nid for _, nid in self.closes}, self.ways(square), set()

    def taken(self, square: Square) -> tuple[dict, dict, dict]:
        return dict(self.dropped), {}, {}

    def apply(self, square: Square) -> None:
        for wid, _ in self.closes:
            refs = square.ways[wid].refs
            refs[-1] = refs[0]
        used = {r for w in square.ways.values() for r in w.refs}
        self.dropped = {nid: square.nodes.pop(nid) for _, nid in self.closes
                        if nid not in used and nid in square.nodes}

    def undo(self, square: Square) -> None:
        square.nodes.update(self.dropped)
        for wid, nid in self.closes:
            square.ways[wid].refs[-1] = nid
        self.dropped = {}

    def describe(self) -> str:
        return f'close {len(self.closes)} ring{"s" * (len(self.closes) != 1)}'


SAME_PLACE = 1e-7               # degrees: a unit of the seventh place the files are written to, a centimetre


def close_rings(square: Square) -> CloseRings | None:
    """The command that closes the square's rings closed by position only -
    a way of at least four nodes whose last is not its first but stands at
    its place - to ``SAME_PLACE``, so a file another tool wrote again
    still reads - that last node carrying no tags of its own - a spot height is
    not a ring's end. None when there are none."""
    closes = []
    for wid in sorted(square.ways):
        refs = square.ways[wid].refs
        if len(refs) < 4 or refs[0] == refs[-1]:
            continue
        a, b = square.nodes.get(refs[0]), square.nodes.get(refs[-1])
        if (a is not None and b is not None and not b.tags
                and abs(a.lon - b.lon) <= SAME_PLACE and abs(a.lat - b.lat) <= SAME_PLACE):
            closes.append((wid, refs[-1]))
    return CloseRings(closes) if closes else None


@dataclass
class TidyContours(Command):
    """What a vectorised square holds that JOSM lists and the checks here did
    not see, the checks comparing node ids and testing proper crossings only
    - roantra's N44E026. Nodes standing at one place, to the seventh place
    the file is written to, made one: 2,705 nodes at 1,206 places there. Each
    way through one is laid through the node kept instead, a node twice in a
    row taken once, and a way left no line - a ring of fewer than three
    places, a line of fewer than two: 138 one-cell knolls and pits - removed.
    A contour of the square's own that comes back to itself is mended as
    ``mend`` says, its spikes cut back and its loops made rings of their own.
    One command for a square's all."""
    merges: dict[int, int]                       # node -> the node kept at its place
    refs: dict[int, list[int]]                   # way -> its refs after
    drop: list[int]                              # ways no longer a line
    rings: list[tuple[int, list[int], dict[str, str]]] = field(default_factory=list)   # loops made ways
    spikes: int = 0
    before: dict[int, list[int]] = field(default_factory=dict)
    gone: dict[int, Way] = field(default_factory=dict)
    dropped: dict[int, Node] = field(default_factory=dict)

    def ways(self, square: Square) -> set[int]:
        return set(self.refs) | {wid for wid, _, _ in self.rings}

    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        return set(self.merges) | set(self.dropped), self.ways(square), set()

    def taken(self, square: Square) -> tuple[dict, dict, dict]:
        return dict(self.dropped), dict(self.gone), {}

    def apply(self, square: Square) -> None:
        self.before = {wid: square.ways[wid].refs for wid in self.refs}
        for wid, refs in self.refs.items():
            square.ways[wid].refs = list(refs)
        for wid, refs, tags in self.rings:
            square.ways[wid] = Way(id=wid, refs=list(refs), tags=dict(tags))
        self.gone = {wid: square.ways.pop(wid) for wid in self.drop}
        loose = set(self.merges) | {r for refs in self.before.values() for r in refs}
        loose -= {r for w in square.ways.values() for r in w.refs}
        self.dropped = {r: square.nodes.pop(r) for r in sorted(loose)
                        if r in square.nodes and (r in self.merges or not square.nodes[r].tags)}

    def undo(self, square: Square) -> None:
        square.nodes.update(self.dropped)
        square.ways.update(self.gone)
        for wid, _, _ in self.rings:
            del square.ways[wid]
        for wid, refs in self.before.items():
            square.ways[wid].refs = refs
        self.before, self.gone, self.dropped = {}, {}, {}

    def describe(self) -> str:
        return 'tidy contours'


def _doubled(square: Square, ids: np.ndarray, key: np.ndarray, member_ways: set[int]) -> dict[int, int]:
    """Node -> the node kept at its place, for the nodes at one place, ``ids``
    and their places' ``key`` sorted by place. Of the nodes at a place, the
    one kept is the one that must be: a main-map node (positive), one carrying
    tags, one a relation names. A place with two such is left as it is, and
    so is one a node of water or a coastline stands at, sharing which would
    weld a shore to a contour; and so is a place where two ways run together,
    a segment of each on the other - Los Pizarrales's 39 contours copied node
    on node, 759 places - which the touches check lists as the duplicates
    they are, sharing their nodes or not."""
    same = np.flatnonzero(key[1:] == key[:-1])
    if not len(same):
        return {}
    named = {m.ref for r in square.relations.values() for m in r.members if m.type == 'node'}
    groups: dict[int, list[int]] = {}
    for i in same:
        groups.setdefault(int(key[i]), [int(ids[i])]).append(int(ids[i + 1]))
    doubled = {r for g in groups.values() for r in g}
    shore = set()
    for way in square.ways.values():
        if (way.id in member_ways or water_tags(way.tags) or is_coastline(way)) and not doubled.isdisjoint(way.refs):
            shore.update(way.refs)
    place = {r: k for k, g in groups.items() for r in g}
    holders: dict[int, set[int]] = {}
    for way in square.ways.values():
        for r in way.refs:
            if r in place:
                holders.setdefault(place[r], set()).add(way.id)
    together = set()
    for way in square.ways.values():
        if doubled.isdisjoint(way.refs):
            continue
        for a, b in pairwise(way.refs):
            ka, kb = place.get(a), place.get(b)
            if ka is not None and kb is not None and ka != kb and len(holders[ka] & holders[kb]) > 1:
                together.update((ka, kb))
    merges: dict[int, int] = {}
    for k, group in groups.items():
        fixed = [r for r in group if r > 0 or square.nodes[r].tags or r in named]
        if len(fixed) > 1 or k in together or not shore.isdisjoint(group):
            continue
        keep = fixed[0] if fixed else max(group)
        merges.update((r, keep) for r in group if r != keep)
    return merges


def tidy_contours(square: Square, alloc: IdAllocator | None = None) -> TidyContours | None:
    """The command that makes the square's nodes at one place one node -
    ``_doubled`` says which - and mends each contour of its own that comes
    back to itself (``mend``), its loops new ways from ``alloc``; or None
    when there is nothing to do. A way that is no line once laid through the
    kept nodes goes only if it is the square's own (negative) and no relation
    names it."""
    n = len(square.nodes)
    if n < 2:
        return None
    ids = np.fromiter(square.nodes.keys(), dtype=np.int64, count=n)
    lat = np.fromiter((p.lat for p in square.nodes.values()), dtype=np.float64, count=n)
    lon = np.fromiter((p.lon for p in square.nodes.values()), dtype=np.float64, count=n)
    key = (np.rint(lat * 1e7).astype(np.int64) << 32) + np.rint(lon * 1e7).astype(np.int64)
    order = np.argsort(key, kind='stable')
    member_ways = {m.ref for r in square.relations.values() for m in r.members if m.type == 'way'}
    merges = _doubled(square, ids[order], key[order], member_ways)
    # the nodes in metres, by id
    _, s, _, nn = square.bounds
    kx, ky = mend.scale((s + nn) / 2)
    by_id = np.argsort(ids)
    sid, xy = ids[by_id], np.column_stack([lon[by_id] * kx, lat[by_id] * ky])

    def xy_of(refs):
        return xy[np.searchsorted(sid, np.asarray(refs, dtype=np.int64))]
    own = {wid: way for wid, way in square.ways.items()
           if wid < 0 and wid not in member_ways and way.ele is not None and not water_tags(way.tags)
           and not is_coastline(way) and 'danu:fill' not in way.tags
           and all(r in square.nodes for r in way.refs)}
    suspect = mend.suspects(xy_of, [(wid, way.refs, way.closed) for wid, way in own.items()])
    suspect |= {wid for wid, way in own.items() if len(set(way.refs)) < len(way.refs) - way.closed}
    refs, drop, rings, spikes = {}, [], [], 0
    for wid in sorted(square.ways):
        way = square.ways[wid]
        if wid not in suspect and merges.keys().isdisjoint(way.refs):
            continue
        laid = [merges.get(r, r) for r in way.refs]
        laid = [r for i, r in enumerate(laid) if i == 0 or r != laid[i - 1]]
        closed = len(laid) > 1 and laid[0] == laid[-1]
        mine = wid < 0 and wid not in member_ways
        if mine and len(set(laid)) < (3 if closed else 2):
            refs[wid] = laid
            drop.append(wid)
            continue
        if wid in own and (wid in suspect or len(set(laid)) < len(laid) - closed):
            laid, loops, spiked = mend.mended(laid, closed, xy_of)
            spikes += spiked
            for ring in loops:
                if len(set(ring)) >= 3:
                    if alloc is None:
                        alloc = IdAllocator(square)
                    rings.append((alloc.take(), ring, dict(way.tags)))
            closed = len(laid) > 1 and laid[0] == laid[-1]
            if mine and len(set(laid)) < (3 if closed else 2):          # own implies mine; said again
                drop.append(wid)
        if laid != way.refs or wid in drop:
            refs[wid] = laid
    if not (merges or refs or rings):
        return None
    return TidyContours(merges, refs, drop, rings, spikes)


def type_water_relations(square: Square) -> Compound | None:
    """``type=multipolygon`` given to each water relation of outer and inner
    rings without a type: the water import once kept no ``type``, and JOSM
    lists every such relation as one without. None when there are none."""
    cmds = [SetRelationTags(rid, dict(rel.tags), {**rel.tags, 'type': 'multipolygon'})
            for rid, rel in sorted(square.relations.items())
            if water_tags(rel.tags) and 'type' not in rel.tags
            and rel.members and all(m.role in ('outer', 'inner') for m in rel.members)]
    return Compound(cmds, name=f'type {len(cmds)} water relation(s)') if cmds else None


@dataclass
class DropFillLines(Command):
    """Every fill line a square holds taken out, with the nodes nothing else
    holds - lines flattening drew across a lake to hold it flat, ``danu:fill``,
    until the build held a lake at its level itself (#191). One command for a
    square's all, its ways read once: N46E030's sea had 18,000 of them."""
    ids: list[int]
    gone: dict[int, Way] = field(default_factory=dict)
    dropped: dict[int, Node] = field(default_factory=dict)
    # the whole step's count, when it spans squares: the set's history names
    # a step by its first square's command, which would say that square's alone
    total: int | None = None

    def ways(self, square: Square) -> set[int]:
        return set(self.ids)

    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        return set(self.dropped), set(self.ids), set()

    def taken(self, square: Square) -> tuple[dict, dict, dict]:
        return dict(self.dropped), {}, {}

    def apply(self, square: Square) -> None:
        self.gone = {wid: square.ways.pop(wid) for wid in self.ids if wid in square.ways}
        used = {r for w in square.ways.values() for r in w.refs}
        self.dropped = {r: square.nodes.pop(r) for w in self.gone.values() for r in w.refs
                        if r not in used and r in square.nodes}

    def undo(self, square: Square) -> None:
        square.nodes.update(self.dropped)
        square.ways.update(self.gone)
        self.gone, self.dropped = {}, {}

    def describe(self) -> str:
        n = self.total if self.total is not None else len(self.ids)
        return f'remove {n:,} fill line{"s" * (n != 1)}'


def drop_fill_lines(square: Square) -> DropFillLines | None:
    """The command that takes out a square's fill lines, or None when it
    holds none."""
    ids = sorted(wid for wid, w in square.ways.items() if 'danu:fill' in w.tags)
    return DropFillLines(ids) if ids else None


# ---------------------------------------------------------------- split

def split_long_ways(square: Square, alloc: IdAllocator, limit: int = 2000) -> Compound | None:
    """The command that splits every way over ``limit`` nodes into as few
    pieces as keep each within it, all of a size - 2,500 nodes are two of
    1,250, not 2,000 and 501 - consecutive pieces sharing their boundary node, tags
    copied to each, direction kept - exactly as danu.core.split_long_ways does
    to a file, and a test holds the two equal. The first piece keeps the
    way's id; the rest take fresh ones. None when nothing is over the limit.

    On save rather than on every edit: the OSM API refuses a way over 2,000
    nodes, so that is the rule the file has to satisfy, and GDAL drops one
    over 10,000 silently, which is the rule that bites."""
    cmds: list[Command] = []
    for wid in sorted(square.ways):
        way = square.ways[wid]
        n = len(way.refs)
        if n <= limit:
            continue
        pieces = [way.refs[a:b + 1] for a, b in pairwise(even_cuts(n, limit))]
        new_ids = [wid] + [alloc.take() for _ in pieces[1:]]
        cmds.append(_ReplaceWays(wid, way, [(nid, refs, dict(way.tags)) for nid, refs in zip(new_ids, pieces, strict=True)]))
    if not cmds:
        return None
    return Compound(cmds, name=f'split {len(cmds)} long way(s)')


def even_cuts(n: int, limit: int) -> list[int]:
    """Where a way of ``n`` nodes is cut into as few pieces of at most
    ``limit`` as will do, all of a size: the node index each piece begins
    at, and the last node's."""
    k = -(-(n - 1) // (limit - 1))
    return [i * (n - 1) // k for i in range(k + 1)]


@dataclass
class _ReplaceWays(Command):
    """One way replaced by several over the same nodes; the inverse of a split.

    Any relation that named the way is mended as part of the same command: the
    member is replaced by one per piece, in order and with the same role.
    Without that, a split takes a lake's outer ring down to its first two
    thousand nodes and leaves the rest of the ring in the file belonging to
    nothing - a hole in the shape, written on save, and nothing said. The
    whole relation's member list is kept for the undo rather than the one
    member, because restoring a list exactly is the only way to be sure.
    """
    way_id: int
    original: Way
    pieces: list[tuple[int, list[int], dict[str, str]]]
    members: dict[int, list[Member]] = field(default_factory=dict)   # relation -> as it was

    def ways(self, square: Square) -> set[int]:
        return {self.way_id, *(nid for nid, _, _ in self.pieces)}


    def touched(self, square: Square) -> tuple[set[int], set[int], set[int]]:
        return set(), self.ways(square), set(self.members)
    def apply(self, square: Square) -> None:
        del square.ways[self.way_id]
        for nid, refs, tags in self.pieces:
            # the first piece keeps the way's id, and with it its version - see ReplaceWay
            square.ways[nid] = Way(id=nid, refs=list(refs), tags=tags,
                                   version=self.original.version if nid == self.way_id else None)
        self.members = {}
        for rid, rel in square.relations.items():
            if not any(m.type == 'way' and m.ref == self.way_id for m in rel.members):
                continue
            self.members[rid] = list(rel.members)
            mended: list[Member] = []
            for m in rel.members:
                if m.type == 'way' and m.ref == self.way_id:
                    mended += [Member('way', nid, m.role) for nid, _, _ in self.pieces]
                else:
                    mended.append(m)
            rel.members = mended

    def undo(self, square: Square) -> None:
        for nid, _, _ in self.pieces:
            del square.ways[nid]
        square.ways[self.way_id] = self.original
        for rid, was in self.members.items():
            if rid in square.relations:
                # nothing deletes a relation yet - that is G4's - but a
                # command does not get to assume what ran after it
                square.relations[rid].members = list(was)
        self.members = {}

    def describe(self) -> str:
        return f'split way {self.way_id} into {len(self.pieces)}'


# ----------------------------------------------------------------- stack

class UndoStack:
    """The history of one square. ``do`` applies and records; ``undo`` and
    ``redo`` walk it; ``dirty`` says whether the square differs from the last
    ``mark_clean``, which is what a save calls."""

    def __init__(self, square: Square):
        self.square = square
        self.alloc = IdAllocator(square)
        self._done: list[Command] = []
        self._undone: list[Command] = []
        self._clean = None                 # the last command done at the last save

    def do(self, cmd: Command) -> None:
        cmd.apply(self.square)
        self._done.append(cmd)
        self._undone.clear()

    def undo(self) -> Command | None:
        if not self._done:
            return None
        cmd = self._done.pop()
        cmd.undo(self.square)
        self._undone.append(cmd)
        return cmd

    def redo(self) -> Command | None:
        if not self._undone:
            return None
        cmd = self._undone.pop()
        cmd.apply(self.square)
        self._done.append(cmd)
        return cmd

    @property
    def can_undo(self) -> bool:
        return bool(self._done)

    @property
    def can_redo(self) -> bool:
        return bool(self._undone)

    @property
    def dirty(self) -> bool:
        # by which command is last, not how many: saved, undone and something
        # else done is as many commands and not the file
        return (self._done[-1] if self._done else None) is not self._clean

    def mark_clean(self) -> None:
        self._clean = self._done[-1] if self._done else None

    def describe_undo(self) -> str:
        return self._done[-1].describe() if self._done else ''

    def describe_redo(self) -> str:
        return self._undone[-1].describe() if self._undone else ''


class SetUndoStack:
    """One history over every square of a working set - R17 wants one undo
    key, and an edit near an edge touches the neighbour. Each step is a
    command on a square; ``dirty`` is answered per square, since each is
    its own file to save."""

    def __init__(self):
        # each entry is a *step*: the pairs that go and come back together.
        # One pair for an ordinary edit; several where one action touches
        # more than one square, which R40 asks for by name - an import is one
        # undoable step, and an import of a working set lands in up to nine
        # files at once. The answer to a bad one has to be one Ctrl+Z.
        self._done: list[list[tuple[Square, Command]]] = []
        self._undone: list[list[tuple[Square, Command]]] = []
        self._squares: dict[int, Square] = {}      # every square touched, by identity
        self._clean: dict[int, object] = {}        # id(square) -> its last step at the last save
        self._alloc: IdAllocator | None = None
        # what each square's edits have touched since its last save, for the
        # autosave (H4): kind -> id -> [the step it was last touched at,
        # whether the file held it, and the version the file held it at -
        # UNSEEN where the journal never saw it]. The size of the edit, not
        # of the square
        self._journal: dict[int, dict[str, dict[int, list]]] = {}
        self._gen = 0

    def alloc(self, square: Square) -> IdAllocator:
        """The working set's allocator, widened to clear this square too.

        One allocator, not one per square: see IdAllocator. A square joining
        later only lowers the counter, so ids already handed out stay valid.
        """
        if self._alloc is None:
            self._alloc = IdAllocator(square)
        else:
            self._alloc.include(square)
        return self._alloc

    def do(self, square: Square, cmd: Command) -> None:
        self.do_across([(square, cmd)])

    def do_across(self, steps) -> None:
        """One step over several squares - applied in order, undone in
        reverse, and taken off the history together.

        Nothing is not a step. An empty list used to go on the history all the
        same, and the Ctrl+Z that reached it popped it, undid nothing, and
        answered None - which every caller reads as "there was nothing to
        undo", so the keypress was swallowed and the edit before it stayed
        done. The redo stack was cleared for it too.
        """
        steps = list(steps)
        if not steps:
            return
        self._gen += 1
        for square, cmd in steps:
            self._note(square, cmd, before=True)
            cmd.apply(square)
            self._note(square, cmd, before=False)
            self._squares[id(square)] = square
        self._done.append(steps)
        self._undone.clear()

    def undo(self) -> tuple[Square, Command] | None:
        """The last step undone, and the pair it was. A step over several
        squares answers with its first pair, which is what a caller wanting
        one thing to describe is asking for; ``undo_across`` gives all of
        them."""
        step = self.undo_across()
        return step[0] if step else None

    def undo_across(self) -> list | None:
        if not self._done:
            return None
        step = self._done.pop()
        self._gen += 1
        for square, cmd in reversed(step):
            self._note(square, cmd, before=True)
            cmd.undo(square)
            self._note(square, cmd, before=False)
        self._undone.append(step)
        return step

    def redo(self) -> tuple[Square, Command] | None:
        step = self.redo_across()
        return step[0] if step else None

    def redo_across(self) -> list | None:
        if not self._undone:
            return None
        step = self._undone.pop()
        self._gen += 1
        for square, cmd in step:
            self._note(square, cmd, before=True)
            cmd.apply(square)
            self._note(square, cmd, before=False)
        self._done.append(step)
        return step

    @property
    def can_undo(self) -> bool:
        return bool(self._done)

    @property
    def can_redo(self) -> bool:
        return bool(self._undone)

    def describe_undo(self) -> str:
        return self._done[-1][0][1].describe() if self._done else ''

    def describe_redo(self) -> str:
        return self._undone[-1][0][1].describe() if self._undone else ''

    def state(self, square: Square):
        """Where the square's history stands: the last step done that touched
        it, None for none. What a save records, and what ``dirty`` compares
        - by identity, not by count. Counted, a square saved, its edit undone
        and another made was as many steps as the file and read clean, and a
        close would have thrown the new edit away without asking. A step
        undone and redone is the same list, so it reads clean again."""
        for step in reversed(self._done):
            if any(sq is square for sq, _ in step):
                return step
        return None

    def dirty(self, square: Square) -> bool:
        return self.state(square) is not self._clean.get(id(square))

    def dirty_squares(self) -> list[Square]:
        return [sq for sq in self._squares.values() if self.dirty(sq)]

    def mark_clean(self, square: Square, state=..., generation: int | None = None) -> None:
        """The square as saved - as it stands now, or at ``state``, taken from
        ``state`` when the text was, for a write that lands after more edits.
        The journal forgets what was touched up to ``generation``, the
        history's when the text was taken: the file has it now. What an edit
        made during the write touched stays, still read against the file
        before - so a node made before the save and moved during it is
        written as created when the file has it, which a recovery's upsert
        takes the same way."""
        self._squares[id(square)] = square
        self._clean[id(square)] = self.state(square) if state is ... else state
        gen = self._gen if generation is None else generation
        for entries in self._journal.get(id(square), {}).values():
            for i in [i for i, (g, *_) in entries.items() if g <= gen]:
                del entries[i]

    @property
    def generation(self) -> int:
        """A count of the steps done, undone and redone - what a save takes
        with the square's text, to tell the journal what the file has."""
        return self._gen

    def _note(self, square: Square, cmd: Command, before: bool) -> None:
        """What ``cmd`` touches, into the square's journal. The first time an
        id is touched since the save, whether the file has it: asked before
        the command runs, it is whether the square holds it now; an id the
        command names only once it has run - the orphans a deletion takes, a
        relation a split mends - is one it found there, so the file has it."""
        j = self._journal.setdefault(id(square), {'node': {}, 'way': {}, 'relation': {}})
        taken = None
        for k, (kind, holder, ids) in enumerate(zip(('node', 'way', 'relation'),
                                                    (square.nodes, square.ways, square.relations),
                                                    cmd.touched(square), strict=True)):
            entries = j[kind]
            for i in ids:
                e = entries.get(i)
                if e is not None:
                    e[0] = self._gen
                    continue
                # the version the file has it at, which the square still
                # holds the first time an edit touches it - or, named only
                # once the command has taken it out, the command does
                if i in holder:
                    was = holder[i].version
                elif before:
                    was = None                      # the file does not have it
                else:
                    taken = cmd.taken(square) if taken is None else taken
                    was = taken[k][i].version if i in taken[k] else UNSEEN
                entries[i] = [self._gen, (i in holder) if before else True, was]

    def journal(self, square: Square) -> dict[str, dict[int, bool]]:
        """What the square's edits have touched since it was saved: kind ->
        id -> whether its file holds that id."""
        j = self._journal.get(id(square), {})
        return {kind: {i: e[1] for i, e in j.get(kind, {}).items()} for kind in ('node', 'way', 'relation')}

    def versions(self, square: Square) -> dict[str, dict[int, int | None]]:
        """The version the file holds each touched id at: kind -> id ->
        version, None for one with none, and UNSEEN for one the journal
        never saw - which ``taken`` exists to make none."""
        j = self._journal.get(id(square), {})
        return {kind: {i: e[2] for i, e in j.get(kind, {}).items()} for kind in ('node', 'way', 'relation')}


def snapshot(square: Square) -> tuple:
    """Everything about a square that an edit can change, as one comparable
    value - for the test that an edit and its undo leave nothing behind."""
    nodes = tuple(sorted((i, n.lat, n.lon, tuple(sorted(n.tags.items()))) for i, n in square.nodes.items()))
    ways = tuple(sorted((i, tuple(w.refs), tuple(sorted(w.tags.items()))) for i, w in square.ways.items()))
    relations = tuple(sorted(
        (i, tuple((mem.type, mem.ref, mem.role) for mem in r.members), tuple(sorted(r.tags.items())))
        for i, r in square.relations.items()))
    return nodes, ways, relations
