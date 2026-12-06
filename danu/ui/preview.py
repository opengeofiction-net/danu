"""An edit to a repainted patch - R19's first half.

*While drawing, the surface updates locally and immediately. On idle it is
rebuilt exactly. The two states are distinguishable at a glance.*

This is the wiring. The parts it joins were each measured on their own before
being put together, and the budget is the phase's own fifty milliseconds:

    burn the constraints for the box      2.3 - 5.2 ms
    solve it against the held rim        10   - 18   ms
    clamp it                             numpy, on the box
    smooth, warp and hillshade it        14.4 - 19.8 ms
                                         ---------------
                                         27   - 43   ms

Two timers. A short one coalesces the edits of a single gesture - drawing a
contour is one edit per node, and previewing each would spend the budget many
times over for frames nobody sees. A long one asks for the exact rebuild once
the drawing stops, through the queue F4 built, which is where the preview's
approximations are settled: the rim, the eleven cells of the sea decision, and
a newly drawn contour's side of a tie.

What the preview is *not* is a different surface. It is the same isofill, the
same clamp arithmetic, the same box filter and hillshade, over a box instead of
a raster. Where it differs from the rebuild it differs by the approximations
above and by nothing else, and each of those is measured in
``tests/golden/test_preview.py``.
"""

from __future__ import annotations

import math
import threading
import time

from PySide6.QtCore import QObject, QRunnable, QTimer, Signal

from ..core.square import flat_tags, parse_ele
from ..surface import cliff, held, local, preview, saddle, shade
from ..surface.params import Params
from . import trace as _tracing
from .trace import grid as _grid
from .trace import trace as _trace

# One gesture's worth of edits, coalesced. A contour is drawn a node at a time
# and each is an edit; at 30 ms a fast hand's run of them becomes one preview
# and the frame is still inside a fifth of a second.
GESTURE_MS = 30

# How long the drawing has to stop before the exact rebuild is asked for.
#
# A minute. Ten seconds was a build in every pause to think: on roantra's 3x3
# a build every minute or so, running 30 to 50% of the time, half of them stale
# as they landed (2026-11-07), and all of it a CPU taken from the drawing and
# the 1" view. The preview shows each edit meanwhile.
#
# Ten seconds, not the second and a half it was. The two costs are wildly
# asymmetric and the timer was set as though they were not. Waiting is nearly
# free: over twenty-one successive edits measured against a rebuild at each,
# seventeen previews were already right to 0.013 m, so the surface on screen is
# usually the surface the rebuild would produce. Firing is expensive: a whole
# working set is 5.6 seconds at 3 arcseconds and about two minutes at 1, all of
# it a core, and an edit arriving during it makes the answer stale before it
# lands.
#
# A second and a half is shorter than an ordinary pause in drawing - reading
# the ground, moving the mouse, deciding where the next node goes - so it fired
# mid-gesture and was superseded, repeatedly, which is what "it kicks in too
# soon" is.
#
# This is a timer standing in for a condition. The rebuild is really needed for
# two things, neither of which a clock can detect: ground outside the drawn
# envelope, which a preview cannot show at all, and the occasional edit where
# the preview is metres out. Those are F5c's, and when they exist this becomes
# the backstop it is now only approximating.
IDLE_MS = 60_000

# Pieces one gesture may be solved as. Each costs a whole solve on the UI
# thread, so past a handful the preview is worse than not previewing: the
# gesture is skipped and the idle rebuild settles it.
#
# Eight is a "not absurdly many" bound and not a latency one, and the
# difference matters to anyone reading it as a budget: at the measured worst
# case of 64.7 ms a solve, eight of them is 518 ms of frozen editor against a
# 50 ms target. A latency bound would be two or three. It is set here for the
# case that does not arise today - a command names a handful of ways - and the
# latency itself is F5c's, where the margin that makes a solve cost 40 ms is
# the thing being changed.
MAX_PIECES = 8


class _SolveSignals(QObject):
    done = Signal(int, object, object, object)   # serial, patch, good, error


class _SolveJob(QRunnable):
    """``local.resolve_window`` off the UI thread.

    This is the whole of what a preview costs. Measured on the gobras set at 1
    arcsecond, over a 604 by 604 window: the first pass is 1.7 to 2.2 s and the
    second is 17 ms, against 5 to 7 ms to burn the constraints and under 10 to
    read the windows. A window manager offers to kill an application that has
    not drawn for a fraction of that, which is what *python3 is not
    responding* was.

    It takes arrays and nothing else. Everything that touches the contour
    layer, the datasets or the display stays on the UI thread, because the
    editor goes on taking edits while this runs: the OGR layer is mutated by
    every keystroke, and the two rasters a preview writes - the kept surface,
    spliced when a solve lands, and the kept DEM, written by the repaint - are
    written from the thread that owns them. What is handed over is already a
    copy.
    """

    def __init__(self, serial, cons, mask, water, previous, good, grown, shape,
                 params, held, wall, lines, nodata, signals):
        super().__init__()
        self.serial, self.signals = serial, signals
        self.args = (cons, mask, water, previous, good, grown, shape, params, held, wall, lines, nodata)
        # set when run() returns, however it returns - see SurfaceLayer.cleanup
        # for why the Event and not the signal is what makes it safe to go
        self.done = threading.Event()

    def run(self):
        cons, mask, water, previous, good, grown, shape, params, held, wall, lines, nodata = self.args
        patch = at = error = None
        try:
            patch, at = local.resolve_window(cons, mask, water, previous, good, grown,
                                             shape, params, nodata=nodata, held=held, wall=wall,
                                             lines=lines)
        except Exception as e:      # noqa: BLE001 - reported on the UI thread
            # not raised here: this is a worker, and the driver's own handling
            # of a solve that cannot run - say so once, fall back to rebuilding
            # on idle - is written for the UI thread
            error = e
        try:
            # outside the guard above, so that a failing emit cannot be caught
            # and answered with a second emit that fails the same way, leaving
            # the exception to escape run() on a thread with nobody to take it
            self.signals.done.emit(self.serial, patch, at, error)
        finally:
            self.done.set()


class PreviewDriver(QObject):
    """Turns edits into patched surface, and silence into an exact rebuild."""

    patched = Signal(object, float)     # the display rects written, and how long it took
    reached = Signal(object)            # the boxes of the build's grid it solved again (I4)
    classesStale = Signal(object)       # where R20's overlay stopped describing the surface
    skipped = Signal(int)               # edits in a gesture too broken up to preview
    freshGround = Signal(object)        # an edit the preview cannot show at all
    exact_wanted = Signal()
    unavailable = Signal(str)           # why there is no preview, once per reason

    def __init__(self, parent=None, gesture_ms: int = GESTURE_MS, idle_ms: int = IDLE_MS):
        super().__init__(parent)
        self._kept: preview.Kept | None = None
        # which build each half is of. `follow` runs for every build and
        # `adopt` only for the ones that are not stale, so the surface a
        # preview splices into and the grids it works *from* can be different
        # builds - and clamp_patch reads the sea decision off the grids. If a
        # preview is re-zeroing ground a later build raised, these two numbers
        # are where it shows.
        self._kept_gen = 0
        self._shaded_gen = 0
        # None composes on the calling thread, which is what every test wants
        # and what a 3 arcsecond solve does not notice. The window installs a
        # runner: at 1 arcsecond a solve is seconds, on the thread that draws.
        self._runner = None
        self._solve_serial = 0
        self._solving = 0           # the serial in flight, or 0
        self._solving_gen = 0       # the Kept it was prepared from
        self._queue: list = []      # boxes of this preview not yet solved
        # whether anything in the pending edits took a contour away, which is
        # the case that needs the wider cover - see preview.radii
        self._removing = False
        self._solving_wide = False  # what the preview in flight was started with
        self._written: list = []    # where its patches reached the display
        self._goods: list = []      # and the boxes of the build's grid it solved
        self._started = 0.0
        self._prepared_ms = 0.0
        self._handed_at = 0.0
        self.stats: dict = {}            # the last preview's, for the usage log
        self._solve_signals = _SolveSignals()
        self._solve_signals.done.connect(self._solved)
        self._job = None
        self._shaded: shade.Shaded | None = None
        self._params: Params | None = None
        self._projection = ''
        self._pending: list = []        # boxes of ways edited since the last preview
        # by (square, id), as the contour layer keys them: an id is unique
        # within its square and no further
        self._drawn: dict = {}          # each way's geometry as last burned
        self._spots: dict = {}          # each spot height's position, likewise
        # each square's graded waterways by their nodes, node id -> way ids:
        # a node edited on one is held, not a spot height (#372). Made the
        # first time a square is edited and kept in step with its ways
        self._graded: dict = {}
        self._said = ''
        self._gesture = QTimer(self)
        self._gesture.setSingleShot(True)
        self._gesture.setInterval(gesture_ms)
        self._gesture.timeout.connect(self._run)
        self._idle = QTimer(self)
        self._idle.setSingleShot(True)
        self._idle.setInterval(idle_ms)
        self._idle.timeout.connect(self.exact_wanted)

    @property
    def ready(self) -> bool:
        return self._kept is not None

    @property
    def contours(self):
        """The contour layer the editor keeps in step, or None - the 1
        arcsecond view burns from the same one."""
        return self._kept.contours if self._kept is not None else None

    def forget(self):
        """Drop the rasters - a new working set, or a build that gave none."""
        _trace('preview forget', kept_gen=self._kept_gen, shaded_gen=self._shaded_gen,
               solving=self._solving, queued=len(self._queue))
        # a solve in flight keeps running - numpy cannot be stopped mid-array -
        # but its serial goes, so its answer is dropped rather than spliced
        # into a Kept that is no longer there
        self._solving, self._queue, self._written, self._goods = 0, [], [], []
        self._removing = self._solving_wide = False
        self._kept, self._shaded, self._params = None, None, None
        self._pending.clear()
        self._drawn.clear()
        self._spots.clear()
        self._graded.clear()
        self._gesture.stop()
        self._idle.stop()

    def stop_waiting(self) -> None:
        """No rebuild asked for once the drawing stops: the window's
        automatic rebuilds turned off (#239)."""
        self._idle.stop()

    def follow(self, shaded):
        """Point at the surface the layer is drawing.

        Called for every build, stale or not, because the layer takes every
        build. A driver still holding the one before splices into an array
        nobody draws, and the previews simply stop appearing - which an idle
        rebuild, an edit landing while it runs, and another edit inside the
        gesture window is enough to reach."""
        self._shaded_gen += 1
        _trace('preview follow', gen=self._shaded_gen, of=_grid(shaded),
               kept_gen=self._kept_gen)
        self._shaded = shaded

    def adopt(self, built, params: Params):
        """Take the exact build's grids as the ground the next preview works
        from. Called on every build, so the approximations do not compound:
        each preview starts from an answer, not from another preview."""
        if built.rasters is None:
            self.forget()
            self._say(f'no live preview at {params.arcsec:g}" - the grids it works '
                      f'from are gigabytes here; edits rebuild instead')
            return
        r = built.rasters
        # loaded on the build's worker, as the grids are opened there
        contours = getattr(r, 'contours', None)
        try:
            if isinstance(contours, Exception):
                raise contours
            if contours is None:
                contours = preview.Contours(r.gpkg)
        except Exception as e:      # noqa: BLE001 - see _run
            # not OSError alone: by now build_surface has put GDAL in
            # exception mode, so a file it cannot open is a RuntimeError
            self.forget()
            self._say(f'no live preview: {type(e).__name__}: {e}')
            return
        if contours.collided:
            # not a preview we can trust: apply() and remove() on a colliding
            # id reach whichever feature registered last, which is in another
            # square. The build is unaffected and the rebuild on idle is
            # right; only the live patching would be wrong.
            self.forget()
            ids = ', '.join(sorted(set(contours.collided))[:4])
            self._say(f'no live preview: {len(contours.collided)} contours share a way id '
                      f'({ids}) - squares saved before ids were made unique across the set; '
                      f'edits rebuild on idle instead')
            return
        self._kept = preview.Kept(constraints=r.constraints, mask=r.mask, water=r.water,
                                  surface=r.surface, geotransform=r.geotransform,
                                  nodata=r.nodata, contours=contours, dem=r.dem)
        self._kept_gen += 1
        _trace('preview adopt', gen=self._kept_gen, of=_grid(built.shaded),
               arcsec=f'{params.arcsec:g}', shaded_gen=self._shaded_gen + 1)
        self._shaded = built.shaded
        self._params = params
        # the layer is the build's again, so what it holds for each way is the
        # build's geometry and not the last preview's - and the same for each
        # spot height, which the build burned where the build found it
        self._drawn.clear()
        self._spots.clear()
        self._projection = r.projection
        self._said = ''

    def _say(self, why: str):
        if why != self._said:
            self._said = why
            self.unavailable.emit(why)

    # ------------------------------------------------------------- edits

    def edited(self, square, way_ids, spot_ids=()):
        """One editor command's worth of change: the ids of the ways it
        touched, and of the nodes whose standing as a spot height it may have
        changed, in the square it touched them in.

        Ids, not ways: ``Command.ways()`` returns ``set[int]``, and it is asked
        before apply and after undo alike, so a way it names may not be in the
        square at all. That is how a deletion arrives. ``Command.spots()`` says
        *may* for the same reason and one more: a command that moves a node
        does not know whether that node carries an elevation, so the question
        is settled here, against the square.
        """
        self._idle.start()
        if not self.ready:
            return
        fresh: list = []
        sq = str(square.name)
        # the graded waterways first: a way edited can make a node a vertex of
        # one, or stop it being one, and which it is decides where it goes
        regraded = self._graded_ways(square, set(way_ids))
        for nid in spot_ids:
            # the index already has this edit's ways in it, from just above:
            # a node a way took up or let go in this same command is routed
            # by what the way is now
            ways = self._graded_index(square)[0].get(nid)
            if ways and held.stays_spot(square.nodes.get(nid)):
                # a peak or a saddle on a ridge: held, and a spot height too
                regraded |= ways
                self._spot_edited(square, nid)
                self._saddle_edited(square, nid)
            elif ways:
                # a vertex of a held waterway, graded or not: never a spot
                # height - the build drops one from the spot layer - and the
                # ways it is on are held again as they now are
                if self._spots.pop((sq, nid), None) is not None:
                    self._kept.contours.remove_spot(sq, nid)
                regraded |= ways
            else:
                self._spot_edited(square, nid)
                self._saddle_edited(square, nid)
        self._held_edited(square, regraded)
        for wid in way_ids:
            key = (sq, wid)
            way = square.ways.get(wid)
            points = ([(square.nodes[r].lon, square.nodes[r].lat)
                       for r in way.refs if r in square.nodes] if way is not None else [])
            ele = getattr(way, 'ele', None) if way is not None else None
            if ele is not None and len(points) > 1:
                self._mark(key, points)
                if self._on_fresh_ground(points):
                    fresh.append(wid)
                self._kept.contours.apply(sq, wid, points, ele)
                self._drawn[key] = points
            elif key in self._drawn:
                # it was a contour and is not one now - deleted, or retagged.
                # The ground it used to cover has to be resolved, so its *old*
                # geometry is what is boxed
                self._mark(key, self._drawn.pop(key))
                self._kept.contours.remove(sq, wid)
                # the one kind of edit measured to need two radii of cover.
                # Set for the whole preview and not for the piece, because the
                # boxes are merged and a piece cannot say which edits it came
                # from - and the wider cover is the safe way to be wrong.
                self._removing = True
            else:
                # it was never a contour. Moving a node of a coastline, or of
                # anything untagged, constrains nothing and there is nothing to
                # resolve - boxing its geometry would solve ground the edit
                # cannot have changed, at tens of milliseconds a go
                self._kept.contours.remove(sq, wid)
        self._cliffs_edited(square, set(way_ids))
        self._lakes_edited(square, set(way_ids))
        if fresh:
            # nothing local can show this, so there is no sense waiting out the
            # backstop for it - see _on_fresh_ground
            self.freshGround.emit(fresh)
            self.exact_wanted.emit()
        if self._pending:
            self._gesture.start()

    def _cliffs_edited(self, square, way_ids: set) -> None:
        """The cliffs an edit touched: each put in again as the square has it
        - its foot beside its top, where it has a top and a height - or taken
        out, and its foot boxed where it was and where it is (#191). Its top
        is a contour, and moves with the contours."""
        sq = str(square.name)
        for wid in way_ids:
            way = square.ways.get(wid)
            was = self._kept.contours.cliff_of(sq, wid)
            is_cliff = way is not None and cliff.is_cliff(way)
            if was is None and not is_cliff:
                continue
            got = cliff.levels(way) if is_cliff else None
            pts = square.coords(way) if is_cliff else []
            self._kept.contours.apply_cliff(sq, wid, pts, got[1] if got else None, is_cliff)
            moved = pts + (was[0] if was else [])
            if moved:
                self._mark_points(moved)
            if was is not None and not is_cliff:
                self._removing = True

    def _graded_index(self, square) -> tuple[dict, dict]:
        """The square's waterways of the kinds that are held, as node id ->
        the ways it is a vertex of, and way id -> its vertices - whether the
        vertex carries a height yet or not, so that grading a river for the
        first time finds its nodes here. ``held.graded_way``'s rule, so the
        preview and the build agree which nodes are held."""
        sq = str(square.name)
        index = self._graded.get(sq)
        if index is None:
            by_node: dict = {}
            by_way: dict = {}
            for wid, way in square.ways.items():
                if held.graded_way(way):
                    by_way[wid] = set(way.refs)
                    for nid in way.refs:
                        by_node.setdefault(nid, set()).add(wid)
            index = self._graded[sq] = (by_node, by_way)
        return index

    def _graded_ways(self, square, way_ids: set) -> set:
        """Bring the index up to date for the ways an edit named, and return
        those that are or were held waterways."""
        by_node, by_way = self._graded_index(square)
        out = set()
        for wid in way_ids:
            was = by_way.pop(wid, set())
            way = square.ways.get(wid)
            now = set(way.refs) if way is not None and held.graded_way(way) else set()
            for n in was - now:
                by_node[n].discard(wid)
                if not by_node[n]:
                    del by_node[n]
            for n in now - was:
                by_node.setdefault(n, set()).add(wid)
            if now:
                by_way[wid] = now
            if was or now or self._kept.contours.held_runs(str(square.name), wid):
                out.add(wid)
        return out

    def _held_edited(self, square, way_ids) -> None:
        """Hold each way's runs again as the square has them now -
        ``held.runs`` - and box where they were and where they are."""
        sq = str(square.name)
        for wid in way_ids:
            before = self._kept.contours.held_runs(sq, wid)
            runs = held.runs(square, square.ways[wid]) if wid in square.ways else []
            if runs == [[tuple(p) for p in r] for r in before]:
                continue
            self._kept.contours.apply_held(sq, wid, runs)
            points = [(lon, lat) for r in before + runs for lon, lat, *_ in r]
            if points:
                self._mark_points(points)
            if before and not runs:
                self._removing = True

    def _lakes_edited(self, square, way_ids: set) -> None:
        """The lakes an edit touched, held at their level as the build holds
        them (``checks.inside.held``): each water body one of the ways is, or
        is a ring of, put in again or taken out. A level set on a lake arrives
        here too - SetRelationTags names its member ways.

        Boxed at the edited ways, not the whole lake: the shore is where the
        surface meets it, and a sea's interior is the idle rebuild's to settle.
        """
        sq = str(square.name)
        keys = {f'relation/{r.id}' for r in getattr(square, 'relations', {}).values()
                if flat_tags(r.tags)
                and any(m.type == 'way' and m.ref in way_ids for m in r.members)}
        keys |= {f'way/{wid}' for wid in way_ids
                 if ((w := square.ways.get(wid)) is not None and flat_tags(w.tags))
                 or self._kept.contours.lake(sq, f'way/{wid}') is not None}   # one held, now not water
        # a contour edited into a held lake, at another level, with no shore
        # edited: the build lets that lake go, and the preview has to, or it
        # flattens ground the build will not. Only the held lakes whose box
        # it reaches are asked; one let go that a contour has left is the idle
        # rebuild's to take back, which costs a lag and not a wrong surface
        changed = self._lakes_crossed(square, way_ids, {(sq, k) for k in keys})
        if not keys:
            if changed:
                self._mark_ways(square, way_ids)
            return
        from ..checks.inside import held
        lakes, _ = held(square)
        for key in keys:
            if key in lakes:
                ele, rings = lakes[key]
                self._kept.contours.apply_lake(sq, key, rings, ele)
            elif self._kept.contours.remove_lake(sq, key):
                self._removing = True
            else:
                continue
            changed = True
        if changed:
            self._mark_ways(square, way_ids)

    def _mark_ways(self, square, way_ids) -> None:
        for wid in way_ids:
            w = square.ways.get(wid)
            if w is not None:
                self._mark_points([(square.nodes[n].lon, square.nodes[n].lat)
                                   for n in w.refs if n in square.nodes])

    def _lakes_crossed(self, square, way_ids, asked) -> bool:
        """Take out of the preview the held lakes an edited contour now lies
        in or across at another level - those not ``asked`` already. Whether
        any went."""
        import numpy as np

        from ..checks.inside import crosses, inside
        lakes = self._kept.contours
        gone = False
        for wid in way_ids:
            w = square.ways.get(wid)
            if w is None or w.ele is None or 'natural' in w.tags or 'danu:fill' in w.tags:
                continue
            pts = [(square.nodes[n].lon, square.nodes[n].lat) for n in w.refs if n in square.nodes]
            if len(pts) < 2:
                continue
            X, Y = np.array([p[0] for p in pts]), np.array([p[1] for p in pts])
            box = (X.min(), Y.min(), X.max(), Y.max())
            # a lake from a GeoPackage that did not name squares is held as
            # (None, key), and is the edit's own if its key was asked
            mine = {k for _sq, k in asked}
            for held_sq, key in [k for k in lakes.held_keys()
                                 if k not in asked and not (k[0] is None and k[1] in mine)]:
                ele, poly = lakes.lake(held_sq, key)
                x0, x1, y0, y1 = poly.GetEnvelope()
                if box[0] > x1 or box[2] < x0 or box[1] > y1 or box[3] < y0 or abs(ele - w.ele) < 1e-6:
                    continue
                rings = [np.array(poly.GetGeometryRef(i).GetPoints())[:, :2] for i in range(poly.GetGeometryCount())]
                rings = [(r[:, 0], r[:, 1]) for r in rings]
                if inside(X, Y, rings).any() or crosses(X, Y, rings, (x0, y0, x1, y1)):
                    lakes.remove_lake(held_sq, key)
                    self._removing = gone = True
        return gone

    def _spot_edited(self, square, node_id) -> None:
        """A node that is, or was, a spot height.

        The same three cases a way has, decided the same way. It carries an
        elevation now: put it in the layer and box it, and the cells it used to
        be at as well, since a spot height moved leaves ground behind it. It
        carried one and does not now - deleted, or re-tagged - take it out and
        box where it was. It never did: nothing to do, and no box, because a
        node with no elevation constrains nothing and boxing it would solve
        ground the edit cannot have changed.
        """
        node = square.nodes.get(node_id)
        # ele=TBD on a lake outlet, ele=tbd on a peak, inf, the odd typo: the
        # build drops these rather than burning them as zero and so does this,
        # by the one function that decides what a tag's elevation is. A node
        # reading nothing is a node with no elevation, not one at sea level
        ele = parse_ele(node.tags.get('ele')) if node is not None else None
        sq = str(square.name)
        was = self._spots.get((sq, node_id))
        if ele is None:
            if was is None:
                return
            self._kept.contours.remove_spot(sq, node_id)
            del self._spots[(sq, node_id)]
            self._mark_points([was])
            # as for a contour taken away: whatever it was holding up has to be
            # resolved over the wider cover, and the boxes are merged so it is
            # set for the preview rather than for the piece
            self._removing = True
            return
        now = (node.lon, node.lat)
        self._kept.contours.apply_spot(sq, node_id, now[0], now[1], ele)
        moved = [now] if was is None or was == now else [now, was]
        self._spots[(sq, node_id)] = now
        self._mark_points(moved)

    def _saddle_edited(self, square, node_id) -> None:
        """A node that is, or was, a saddle: its pass worked out again from
        the square's contours as they are now - ``saddle.lines``, the build's
        rule - and boxed where it was and where it is (#191). A contour edited
        near a saddle without the saddle leaves its pass as it was until the
        rebuild on idle."""
        sq = str(square.name)
        node = square.nodes.get(node_id)
        ele = parse_ele(node.tags.get('ele')) if node is not None else None
        before = self._kept.contours.saddle_lines(sq, node_id)
        lines = None
        if node is not None and ele is not None and saddle.is_saddle(node):
            from ..checks.spots import _Segments
            lines = saddle.lines(_Segments(square).arrays(), node.lon, node.lat, ele)
        if not before and not lines:
            return
        self._kept.contours.apply_saddle(sq, node_id, lines)
        points = [(p[0], p[1]) for a, b in before + (lines or []) for p in (a, b)]
        self._mark_points(points)
        if before and not lines:
            self._removing = True

    def _mark_points(self, points) -> None:
        """Box a handful of lon/lat points. ``_mark`` is for a way, whose box
        is the part of it that moved; a spot height is one point and there is
        no part of it."""
        box = self._box(points, self._kept.geotransform, self._kept.shape)
        if box is not None:
            self._pending.append(box)

    def _on_fresh_ground(self, points) -> bool:
        """Is this contour on ground the build's drawn mask does not cover?

        The mask and the extent belong to the build; `preview.patch` passes the
        mask straight through, and the fill is told not to reach outside it. A
        contour drawn beyond the drawn envelope therefore moves **nothing** in
        the preview - measured, 0 of 25 cells - so extending coverage into new
        ground shows a mapper nothing at all until a rebuild lands. Waiting out
        a ten-second backstop for that is the wrong behaviour; it is the one
        case where the rebuild is the only thing that can answer.

        The way's *own* cells, not the patch's. The drawn mask is the fill's
        reach from the contours rather than a solid blob, so it is full of
        holes and edges that an ordinary patch straddles: over twelve edits on
        the gobras 3x3, between 1.9% and 28.3% of each patch lay outside it,
        which as a trigger would fire on almost every edit and be worse than
        the timer. The moved contour's own cells were outside it 0.0% of the
        time across all twelve, because a contour moved within drawn ground is
        by definition on drawn ground.
        """
        gt = self._kept.geotransform
        rows, cols = self._kept.mask.shape
        for lon, lat in points:
            x = math.floor((lon - gt[0]) / gt[1])
            y = math.floor((lat - gt[3]) / gt[5])
            if not (0 <= y < rows and 0 <= x < cols):
                # off the raster entirely, which is the same answer for a
                # stronger reason: the build's extent is the squares that held
                # contours, so a contour beyond it is on ground the surface
                # does not merely fail to reach but does not describe at all.
                # Reachable when a square that had none gains its first.
                return True
            if not self._kept.mask.at(y, x):
                return True
        return False

    def _mark(self, key, points):
        """Box the part of a way whose burn actually changed.

        Not the whole way. Moving one node of a five-hundred-node contour
        changes the surface around that node, and a box around the whole way is
        the whole contour - which is the difference between a patch that solves
        in thirty milliseconds and one that solves in a second. So the previous
        geometry is kept and compared: only the points that moved, with their
        neighbours, since it is the segments either side of a moved node whose
        cells are burned differently.

        A way with no previous geometry - newly drawn, or the first edit after
        a rebuild - is marked whole, because all of it is new.
        """
        gt = self._kept.geotransform
        shape = self._kept.shape
        # the caller's, not the dict's: on the deletion path the entry has
        # already been popped and what arrives as `points` *is* the old
        # geometry. Reading self._drawn here would find nothing and work only
        # by the order the arguments happen to be evaluated in.
        before = self._drawn.get(key)
        changed = points
        if before is not None and points:
            n = max(len(before), len(points))
            at = [i for i in range(n)
                  if i >= len(before) or i >= len(points) or before[i] != points[i]]
            if not at:
                return                       # nothing about this way moved
            near = {i for j in at for i in (j - 1, j, j + 1)}
            changed = [points[i] for i in sorted(near) if 0 <= i < len(points)]
            # the cells the way used to cover there have to be resolved too
            changed += [before[i] for i in sorted(near) if 0 <= i < len(before)]
        box = self._box(changed, gt, shape)
        if box is not None:
            self._pending.append(box)

    @staticmethod
    def _box(points, gt, shape) -> local.Box | None:
        """The cells a way's nodes fall in, clipped to the raster. None when
        the way lies outside it entirely - which is not an error: a working set
        is a window, and a way can be dragged out of it."""
        if not points:
            return None
        rows, cols = shape
        # floor, not int: int(-0.5) is 0, so a way half a cell west of the
        # raster came out at column 0 and was boxed as if it were inside
        xs = [math.floor((lon - gt[0]) / gt[1]) for lon, _ in points]
        ys = [math.floor((lat - gt[3]) / gt[5]) for _, lat in points]
        if max(xs) < 0 or min(xs) >= cols or max(ys) < 0 or min(ys) >= rows:
            return None
        return local.Box(max(0, min(xs)), max(0, min(ys)),
                         min(cols - 1, max(xs)), min(rows - 1, max(ys)))

    def _run(self):
        """One preview, over everything edited since the last.

        Everything here is inside the guard below, because this is a slot: an
        exception leaving it does not land in a caller, it leaves
        QTimer::timeout, and PySide6 aborts the process rather than printing
        it. The likeliest one is not exotic - the solve loads `libisofill.so`,
        and a machine can have the binary without the library, which is the
        arrangement `interpolate` already handles by falling back. The build
        succeeds there, so the driver adopts, looks live, and dies on the first
        edit.
        """
        try:
            self._preview_once()
        except Exception as e:      # noqa: BLE001
            self._fail(e)

    def _fail(self, e: Exception):
        """Turn the preview off, once, and say why.

        Reached from two places and it matters that it is not a `raise` in one
        of them. A solve that cannot run used to raise inside `_run`'s guard,
        because the solve was here; it happens on a worker now and comes back
        as a value. Re-raising it from `_solved` would leave a slot - queued
        from another thread, with no caller - and PySide6 aborts the process
        rather than printing it, which is the failure this handling exists to
        prevent.
        """
        self._gesture.stop()
        self._pending.clear()
        self._queue, self._written, self._goods, self._solving = [], [], [], 0
        self._removing = self._solving_wide = False
        self._kept = None
        # off, said once, and quiet after that. The exact rebuild on idle still
        # runs, so the editor keeps working - slower, and honest about it
        self._say(f'no live preview: {type(e).__name__}: {e} - '
                  f'edits rebuild on idle instead')

    def set_runner(self, runner) -> None:
        """Solve through ``runner`` - ``QThreadPool.start`` in the window -
        instead of on the calling thread.

        Opt in, as ``SurfaceLayer`` is: the default keeps every test
        deterministic, and a 3 arcsecond solve is tens of milliseconds and does
        not need a thread. The window opts in, and a test says so.
        """
        self._runner = runner

    def cleanup(self, wait_ms: int = 5000) -> bool:
        """Wait for a solve in flight, so a closing window does not leave one
        emitting into a deleted signal object.

        The same bargain as SurfaceBuilder.cleanup and SurfaceLayer.cleanup:
        the job's own Event, because what makes it safe to go is that the job
        has stopped - not that a signal was delivered, which is queued to this
        thread and arrives later or never.
        """
        job = self._job
        self._queue = []
        self._removing = self._solving_wide = False
        if job is None:
            self._solving = 0
            return True
        if not job.done.wait(wait_ms / 1000.0):
            # It is still solving and this is teardown, so the answer must not
            # be able to arrive: disconnected, the emit it will make lands on a
            # signal object the job itself keeps alive and nothing receives it.
            # Reporting alone left `closeEvent` carrying on while a live job
            # still had a bound method of a driver that goes with the window.
            # The driver is not to be used again after this.
            self._solve_signals.done.disconnect(self._solved)
            return False
        self._job = None
        self._solving = 0
        return True

    def _preview_once(self):
        if not self.ready or not self._pending:
            return
        if self._solving:
            # one solve at a time. The edits stay pending and are merged into
            # the next preview, which is what the gesture timer does anyway -
            # at 1 arcsecond a solve is seconds, and starting a second one
            # alongside would have two of them competing for the same cores
            # and neither arriving sooner.
            return
        pending, self._pending = self._pending, []
        # Taken before the merge, and handed to it. Both the merge test and
        # the solve have to use one cover - the merge decides whether two
        # boxes are worth joining by what they *cost to solve*, and that is a
        # different question at the two sizes - and the two were agreeing only
        # because nothing can land between two statements. Passed, so a
        # reordering cannot quietly separate them.
        self._solving_wide = self._removing
        self._removing = False
        boxes = self._merged(pending, self._solving_wide)
        if boxes is None:
            # too many pieces to solve between two keystrokes. Nothing is
            # drawn and nothing is claimed: the surface on screen is still the
            # exact one, so it must not be marked provisional.
            # the pending boxes, which is edits and not pieces: pieces are
            # what MAX_PIECES counts, post-merge, and "nine pieces" means
            # nothing to a mapper who made twenty edits
            # and the cover with them: `_solving_wide` was taken for a
            # preview that is not going to run, and describes nothing while it
            # stays set. The edits go too, so there is nothing left that wanted
            # the wider cover - the idle rebuild is what answers for them now.
            self._solving_wide = False
            self.skipped.emit(len(pending))
            return
        self._started = time.perf_counter()
        self._written = []
        self._goods = []
        self._queue = list(boxes)
        # where this preview's time goes, for the usage log: read as patched
        # is emitted. Solve is the worker's, from handing a piece over to its
        # answer arriving, so a busy pool shows in it
        grow = preview.grown_by(self._params, removing=self._solving_wide)
        self.stats = {'edits': len(pending), 'pieces': len(boxes),
                      'cells': sum(b.grown(grow, self._kept.shape).cells for b in boxes),
                      'prepare_ms': 0.0, 'solve_ms': 0.0, 'repaint_ms': 0.0}
        # `_solving_wide` is taken once, above, and not read again per piece.
        # An edit can arrive while this preview is still solving and set
        # `_removing` for the *next* one; reading it per piece would give the
        # later pieces of this preview a wider cover than the earlier ones,
        # for edits they were not solved for.
        self._solve_next()

    def _solve_next(self):
        """Solve the next box of this preview, or finish.

        One box at a time and not all of them handed over together, because
        each box's solve reads the surface *after* the box before it was
        spliced in: two overlapping boxes solved from the same snapshot would
        have the second not see the first. That was true when this ran here
        and it stays true.
        """
        if not self._queue:
            self._finish()
            return
        box = self._queue.pop(0)
        kept, p = self._kept, self._params
        # everything that touches the contour layer, the datasets or Qt is
        # done here and handed over as arrays. The editor goes on taking edits
        # while the solve runs, and every one of them mutates the OGR layer.
        at = time.perf_counter()
        args = preview.prepared(kept, box, p, removing=self._solving_wide)
        self._solve_serial += 1
        self._solving = self._solve_serial
        self._solving_gen = self._kept_gen
        self._prepared_ms = (time.perf_counter() - at) * 1000
        self.stats['prepare_ms'] += self._prepared_ms
        self._handed_at = time.perf_counter()
        self._job = _SolveJob(self._solve_serial, *args, kept.nodata,
                              self._solve_signals)
        self._job.setAutoDelete(False)       # Python owns it; see loader.py
        if self._runner is None:
            self._job.run()
        else:
            self._runner(self._job)

    def _solved(self, serial, patch, good, error):
        """A worker's answer, on the UI thread.

        `_solving` is cleared before `_solve_next` runs, and that is what holds
        the one-at-a-time rule while this re-enters the queue from inside the
        delivery of a job's own signal.
        """
        if serial != self._solving:
            return          # superseded, or the driver has been told to stop
        self._solving = 0
        if self._solving_gen != self._kept_gen:
            # a build landed while this was solving and `adopt` put its grids
            # in. The serial still matches, because adopt does not go through
            # `forget` and has no reason to - but this patch was worked out
            # from the surface before it, and splicing it into the new one
            # would put ground back as an older build had it. The exact build
            # that just arrived already describes this ground.
            _trace('preview dropped', reason='the Kept changed under it',
                   was=self._solving_gen, now=self._kept_gen)
            self._queue = []
            self._finish()
            return
        self._job = None
        if error is not None:
            self._fail(error)
            return
        solved = time.perf_counter()
        self.stats['solve_ms'] += (solved - self._handed_at) * 1000
        # the kept surface carries the edit forward, so the next preview holds
        # its rim at what is on screen and not at a surface two edits old
        self._kept.surface.write(good, patch)
        rect = self._repaint(good)
        self._goods.append(good)
        self.stats['repaint_ms'] += (time.perf_counter() - solved) * 1000
        _trace('preview piece', box=f'{good.shape[0]}x{good.shape[1]}',
               prepare_ms=f'{self._prepared_ms:.0f}',
               repaint_ms=f'{(time.perf_counter() - solved) * 1000:.0f}',
               kept_gen=self._kept_gen, shaded_gen=self._shaded_gen,
               left=len(self._queue), reached_screen=rect is not None)
        if rect is not None:
            self._written.append(rect)
        self._solve_next()

    def _finish(self):
        written = self._written
        self._written = []
        goods, self._goods = self._goods, []
        if written:
            # R20's overlay is the first pass's classes, and a preview reruns
            # the first pass without bringing them back: shade_window returns
            # dem and hillshade only. So the overlay now describes the surface
            # as it was - it will call ground unreached that the contour just
            # drawn reaches - and saying nothing would leave red over ground
            # the mapper has just described.
            self.classesStale.emit(written)
        if goods:
            self.reached.emit(goods)
        self.patched.emit(written, time.perf_counter() - self._started)
        if self._pending:
            # edits arrived while that one was solving and were left pending
            # rather than started alongside. They go now, merged into one
            # preview, which is what the gesture timer would have done.
            self._run()

    def _merged(self, boxes: list, wide: bool = False) -> list:
        """The gesture's boxes, joined where joining is cheaper than not.

        Not one box around all of them. Two edits at opposite corners of a
        three by three have a bounding box of the whole working set - 12.9 M
        cells at 3 arcseconds - solved in one go inside a timer slot, with the
        editor frozen for it. The boxes are disjoint by construction, so
        solving them apart costs no more work and bounds each piece; they are
        joined only where their union is no bigger than solving them
        separately would be, which is what a gesture's run of adjacent nodes
        looks like.
        """
        shape = self._kept.shape
        grow = preview.grown_by(self._params, removing=wide)

        def solved(b):
            # what a piece actually costs: patch() grows a box by the cover and
            # the reach before solving it, so two small boxes a few cells apart
            # are two nearly-identical large solves. Comparing the boxes
            # themselves would keep them apart and do the work twice.
            return b.grown(grow, shape).cells

        out: list = []
        for box in sorted(boxes, key=lambda b: (b.y0, b.x0)):
            for i, have in enumerate(out):
                union = local.Box(min(have.x0, box.x0), min(have.y0, box.y0),
                                  max(have.x1, box.x1), max(have.y1, box.y1))
                if solved(union) <= solved(have) + solved(box):
                    out[i] = union
                    break
            else:
                out.append(box)
        if len(out) > MAX_PIECES:
            # None, not []: a caller has to tell "there was nothing to do" from
            # "there was too much". Returning an empty list for both had the
            # window report a preview of zero cells and draw the provisional
            # rim around a surface that was still exact - announcing a skipped
            # preview as a preview, which is the opposite of what skipping is
            # for.
            #
            # Nothing reaches this today - a command names a handful of ways -
            # but the cap exists to be the backstop for when something does,
            # and a backstop that reports the wrong thing is not one. Each
            # piece is a whole solve on the UI thread: at the measured 64.7 ms
            # worst case, eight of them is 518 ms frozen. Eight is a "not
            # absurdly many" bound, not a latency one; F5c is where the
            # latency itself is addressed.
            return None
        return out

    def _repaint(self, good: local.Box):
        """The patch through the clamp and the shading, and into the arrays the
        layer draws."""
        kept, p = self._kept, self._params
        gt = kept.geotransform
        shape = kept.shape
        # a halo, because the box filter and the hillshade both read their
        # neighbours and the warp reads whatever bilinear touches
        halo = p.smooth_cells + 4
        win = good.grown(halo, shape)
        # the constraints as they are *after* the edit, burned rather than
        # read: what is on disk is the build's, and the contour just drawn is
        # not in it - which would leave clamp_patch's third rule testing for a
        # constraint that is not there and never putting the new contour's own
        # elevation back over the fill's guess
        fresh = kept.contours.burn(gt, win, kept.nodata)
        surface_win, dem_win = kept.surface.read(win), kept.dem.read(win)
        clamped = preview.clamp_patch(surface_win, fresh, dem_win, plate=p.plate,
                                      lakes=kept.contours.burn_lakes(gt, win) if p.plate else None)
        if _tracing.TRACE:
            # Counted only when the trace is on: two sums over the window on
            # every preview is not a thing to pay for when nobody is reading.
            #
            # The hypothesis this exists to settle. clamp_patch does
            # `d[kept_dem == 0] = 0`: it reads the sea/land decision off the
            # last exact build's DEM rather than recomputing it, because
            # deciding which zero cells are sea is a global question. `adopt`
            # runs only for builds that are not stale, so that DEM can be
            # older than the surface being drawn - and if a later build raised
            # ground the older one called sea, every preview puts it back to
            # zero. A DEM of zero composes to alpha zero, which is
            # transparent, which is a surface that has disappeared.
            sea = dem_win == 0
            _trace('preview clamp', win=f'{win.shape[0]}x{win.shape[1]}',
                   called_sea=int(sea.sum()),
                   raised_then_sunk=int((sea & (surface_win > 0)).sum()),
                   kept_gen=self._kept_gen, shaded_gen=self._shaded_gen)
        kept.dem.write(win, clamped)
        sub_gt = (gt[0] + win.x0 * gt[1], gt[1], 0.0, gt[3] + win.y0 * gt[5], 0.0, gt[5])
        m_dem, m_shade, m_gt, _metres = shade.shade_window(
            clamped, sub_gt, self._projection, p, align_to=self._shaded.geotransform)
        return self._splice(m_dem, m_shade, m_gt, win.shape[0], halo)

    def _splice(self, m_dem, m_shade, m_gt, source_rows, halo):
        """Write the patch into the displayed arrays, at the cell it belongs
        to. ``shade_window`` was told the display's grid, so this is whole
        cells and not a resample.

        The halo is cropped off first, which is what ``shade_window`` says its
        caller must do: its outermost cells are computed against an edge that
        is not there - ``np.pad(mode='edge')`` for the box filter,
        ``computeEdges`` for the hillshade, and whatever bilinear reaches for
        the warp. Written in, they replace good display values with worse ones,
        and the next preview holds its rim against the ring they left.
        """
        whole = self._shaded
        x = int(round((m_gt[0] - whole.geotransform[0]) / whole.geotransform[1]))
        y = int(round((m_gt[3] - whole.geotransform[3]) / whole.geotransform[5]))
        rows, cols = m_shade.shape
        # the halo in Mercator cells: the warp is from lat/lon, so a cell of
        # one is not a cell of the other, and the ratio is what converts it.
        # Rounded up, since cropping a cell too many costs a cell of staleness
        # and cropping one too few writes the artefact this exists to avoid.
        if source_rows and halo:
            # the source window's own height, clipped as it actually was. Taking
            # the unclipped height instead made `scale` too small wherever the
            # window ran into the top or bottom of the raster, so `crop` came
            # out short - and since it is rounded up, short enough to trip the
            # guard below and skip the crop altogether, writing the whole ring
            # this exists to keep out.
            scale = rows / max(1, source_rows)
            crop = int(math.ceil(halo * scale))
            if 2 * crop < rows and 2 * crop < cols:
                m_dem = m_dem[crop:rows - crop, crop:cols - crop]
                m_shade = m_shade[crop:rows - crop, crop:cols - crop]
                x, y = x + crop, y + crop
                rows, cols = m_shade.shape
        # clipped, because a window at the raster's own edge warps to a
        # Mercator box that can reach past the display's
        sy0, sx0 = max(0, y), max(0, x)
        sy1 = min(whole.shade.shape[0], y + rows)
        sx1 = min(whole.shade.shape[1], x + cols)
        if sy1 <= sy0 or sx1 <= sx0:
            return None
        dy0, dx0 = sy0 - y, sx0 - x
        whole.dem[sy0:sy1, sx0:sx1] = m_dem[dy0:dy0 + sy1 - sy0, dx0:dx0 + sx1 - sx0]
        whole.shade[sy0:sy1, sx0:sx1] = m_shade[dy0:dy0 + sy1 - sy0, dx0:dx0 + sx1 - sx0]
        # where it landed, so the layer can recolour that and nothing else
        return sy0, sx0, sy1 - sy0, sx1 - sx0
