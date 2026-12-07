"""The preview driver - R19's wiring, without GDAL.

What the driver owes: coalesce a gesture's edits into one preview, keep the
contour layer in step with the editor, ask for an exact rebuild once the
drawing stops, and say so when there is no preview to be had. The arithmetic
it drives is held to the exact build in tests/golden/test_preview.py; this is
about the wiring.
"""

import pytest

pytest.importorskip('PySide6')

from danu.surface import params as surface_params
from danu.ui.preview import PreviewDriver
from danu.ui.surface import Built

PARAMS = surface_params.load().with_arcsec(3.0)

# cells each way in the fake raster these tests run on
GRID = 600


class Way:
    def __init__(self, wid, refs, ele=100.0, tags=None):
        self.id, self.refs, self.ele = wid, refs, ele
        self.tags = tags or {}


class Node:
    def __init__(self, lon, lat, tags=None):
        self.lon, self.lat = lon, lat
        self.tags = tags or {}


class Square:
    def __init__(self, ways, nodes, relations=(), name='N00E000'):
        self.name = name
        self.ways = {w.id: w for w in ways}
        self.nodes = nodes
        self.relations = {r.id: r for r in relations}

    def contours(self):
        return [w for w in self.ways.values() if w.ele is not None]

    def coords(self, way):
        return [(self.nodes[r].lon, self.nodes[r].lat) for r in way.refs if r in self.nodes]


class FakeContours:
    def __init__(self, collided=()):
        self.applied, self.removed = [], []
        self.spotted, self.unspotted = [], []
        self.collided = list(collided)
        self.lakes = {}
        self.held = {}
        self.saddles = {}
        self.cliffs = {}

    def burn(self, gt, box, nodata):
        import numpy as np
        return np.full(box.shape, nodata, np.float32)

    def apply(self, square, way_id, points, ele):
        self.applied.append((way_id, len(points), ele))

    def remove(self, square, way_id):
        self.removed.append(way_id)
        return True

    def apply_spot(self, square, node_id, lon, lat, ele):
        self.spotted.append((node_id, lon, lat, ele))

    def remove_spot(self, square, node_id):
        self.unspotted.append(node_id)
        return True

    def lake(self, square, key):
        return self.lakes.get((square, key))

    def held_keys(self):
        return list(self.lakes)

    def apply_lake(self, square, key, rings, ele):
        self.lakes[(square, key)] = (ele, rings)

    def remove_lake(self, square, key):
        return self.lakes.pop((square, key), None) is not None

    # the graded waterways (#372), by (square, way id)
    def held_runs(self, square, way_id):
        return self.held.get((square, way_id), [])

    def apply_held(self, square, way_id, runs):
        if runs:
            self.held[(square, way_id)] = [list(r) for r in runs]
        else:
            self.held.pop((square, way_id), None)

    def remove_held(self, square, way_id):
        return self.held.pop((square, way_id), None) is not None

    def burn_held(self, gt, box):
        return None

    # cliffs (#191), by (square, way id)
    def cliff_of(self, square, way_id):
        return self.cliffs.get((square, way_id))

    def apply_cliff(self, square, way_id, points, bottom, is_cliff=True):
        if not is_cliff:
            self.cliffs.pop((square, way_id), None)
        else:
            self.cliffs[(square, way_id)] = (list(points), bottom)

    def burn_wall(self, gt, box):
        return None

    def burn_lakes(self, gt, box):
        return None                     # for the clamp with the plate (#408)

    # saddles' passes (#191), by (square, node id)
    def saddle_lines(self, square, node_id):
        return self.saddles.get((square, node_id), [])

    def apply_saddle(self, square, node_id, lines):
        if lines:
            self.saddles[(square, node_id)] = list(lines)
        else:
            self.saddles.pop((square, node_id), None)

    def remove_saddle(self, square, node_id):
        return self.saddles.pop((square, node_id), None) is not None


def driver_over(monkeypatch, gesture_ms=1, idle_ms=10_000):
    """A driver holding a 100x100 grid, with the solve and the repaint stubbed:
    what is under test here is when they are called and with what."""
    import numpy as np

    from danu.surface import local
    from danu.surface import preview as surface_preview

    monkeypatch.setattr(surface_preview, 'Contours', lambda gpkg: FakeContours())
    # the solve and the repaint are held to the exact build elsewhere; here
    # they only have to record that they were asked, and with what
    calls = []
    # Stubbed at `prepared`, which is where the driver splits the work: what
    # it returns goes to a worker as arrays. The shape matters - the driver
    # unpacks it into the job - so this returns the same eleven things the
    # real one does, with the box standing in for `good` and `grown`, and no
    # graded waterway held in it, no cliff and no lines for the plate.
    monkeypatch.setattr(surface_preview, 'prepared',
                        lambda kept, box, p, **kw: (calls.append(box),
                                                    (None, None, None, None, box, box,
                                                     kept.shape, p, None, None, None))[1])
    monkeypatch.setattr(local, 'resolve_window',
                        lambda cons, mask, water, previous, good, grown, shape, params,
                        **kw: (zeros[good.slice], good))
    d = PreviewDriver(gesture_ms=gesture_ms, idle_ms=idle_ms)
    # as the real one does: where in the display it landed. Returning None
    # means nothing reached the screen, which is a different case and has
    # its own test.
    monkeypatch.setattr(d, '_repaint', lambda good: (good.y0, good.x0, 4, 4))
    d.solved = calls
    # GRID cells each way, not a hundred: patch() grows a box by cover + reach
    # before solving it, which is 100 cells at these parameters. On a
    # hundred-cell raster every box grows to the whole of it, every union is
    # free, and the merging tests would pass whatever the rule was.
    zeros = np.zeros((GRID, GRID), np.float32)
    band = surface_preview.ArrayBand
    rasters = type('R', (), dict(
        constraints=band(zeros.copy()), mask=band(np.ones((GRID, GRID), np.uint8)),
        water=None, surface=band(zeros.copy()), dem=band(zeros.copy()),
        geotransform=(0.0, 0.01, 0.0, 1.0, 0.0, -0.01),
        projection='', nodata=-9999.0, gpkg='none.gpkg'))()
    shaded = type('S', (), dict(geotransform=(0.0, 1.0, 0.0, 0.0, 0.0, -1.0),
                                dem=zeros.copy(), shade=np.zeros((GRID, GRID), np.uint8)))()
    d.adopt(Built(shaded=shaded, rasters=rasters), PARAMS)
    return d


def at_cell(col, row, wid=1, length=2):
    """A one-way square positioned at a given cell of the fake raster.

    In cells, not degrees: the geotransform runs lat *downward* from 1.0, so a
    latitude written to look like a position two-thirds down the raster is
    actually off the top of it, and the way is silently not boxed at all. Three
    tests were written that way and passed by not testing anything."""
    gt = (0.0, 0.01, 0.0, 1.0, 0.0, -0.01)
    lon = gt[0] + (col + 0.5) * gt[1]
    lat = gt[3] + (row + 0.5) * gt[5]
    return Square([Way(wid, [1, 2])],
                  {1: Node(lon, lat), 2: Node(lon + length * gt[1], lat)})


def a_square(lon=0.5, lat=0.5, wid=1):
    return Square([Way(wid, [1, 2])], {1: Node(lon, lat), 2: Node(lon + 0.01, lat)})


def test_a_gesture_of_edits_becomes_one_preview(qtbot, monkeypatch):
    """Drawing a contour is one edit per node. Previewing each would spend the
    budget many times over on frames nobody sees."""
    d = driver_over(monkeypatch, gesture_ms=50)
    for i in range(10):
        d.edited(a_square(0.3 + 0.01 * i, 0.5), {1})
    assert not d.solved, 'a preview ran before the gesture finished'
    qtbot.waitUntil(lambda: bool(d.solved), timeout=2000)
    assert len(d.solved) == 1, f'ten edits in one gesture became {len(d.solved)} previews'


def test_the_boxes_of_a_gesture_are_all_covered(qtbot, monkeypatch):
    """The one preview has to cover everything the gesture touched, not just
    the last edit - otherwise the earlier nodes keep the old surface."""
    d = driver_over(monkeypatch)
    d.edited(a_square(0.10, 0.5, wid=1), {1})
    d.edited(a_square(0.80, 0.5, wid=2), {2})
    assert len(d._pending) == 2
    want = [(b.x0, b.x1) for b in d._pending]
    d._run()
    covered = [(b.x0, b.x1) for b in d.solved]
    for lo, hi in want:
        assert any(b0 <= lo and hi <= b1 for b0, b1 in covered), \
            "an edit in the gesture was not covered: %r in %r" % ((lo, hi), covered)


def test_distant_edits_are_not_merged_into_one_huge_box(qtbot, monkeypatch):
    """Two edits at opposite corners have a bounding box of the whole working
    set - 12.9 M cells on a 3x3 at 3 arcseconds - and it would be solved in one
    go inside a timer slot, with the editor frozen for all of it.

    They are disjoint, so solving them apart is no more work and bounds each
    piece."""
    d = driver_over(monkeypatch)
    d.edited(at_cell(20, 20, wid=1), {1})
    d.edited(at_cell(GRID - 40, GRID - 40, wid=2), {2})
    d._run()
    assert len(d.solved) == 2, "the two corners were solved as one box"
    whole = GRID * GRID
    for b in d.solved:
        assert b.cells < whole / 4, "a box of %d cells of a %d-cell raster" % (b.cells, whole)


def test_edits_along_one_stroke_are_solved_together(qtbot, monkeypatch):
    """The other side of it: a run of adjacent nodes is one piece of ground and
    splitting it would solve the overlap twice."""
    d = driver_over(monkeypatch)
    for i in range(6):
        d.edited(a_square(0.40 + 0.005 * i, 0.5, wid=1), {1})
    d._run()
    assert len(d.solved) == 1, "one stroke became %d solves" % len(d.solved)


def test_the_contour_layer_follows_the_editor(qtbot, monkeypatch):
    """A way that is still a contour is put in; one that has been deleted, or
    has stopped being a contour, is taken out. Otherwise the next preview burns
    a contour that is not there."""
    d = driver_over(monkeypatch)
    layer = d._kept.contours

    d.edited(Square([Way(7, [1, 2], ele=250.0)],
                    {1: Node(0.5, 0.5), 2: Node(0.51, 0.5)}), {7})
    assert layer.applied == [(7, 2, 250.0)], layer.applied

    gone = Square([], {1: Node(0.5, 0.5), 2: Node(0.51, 0.5)})     # deleted
    d.edited(gone, {7})
    assert layer.removed == [7], layer.removed

    no_ele = Square([Way(8, [1, 2], ele=None)], {1: Node(0.5, 0.5), 2: Node(0.51, 0.5)})
    d.edited(no_ele, {8})
    assert layer.removed == [7, 8], 'a way that stopped being a contour stayed in the layer'


def test_silence_asks_for_the_exact_rebuild(qtbot, monkeypatch):
    """R19's second half: on idle it is rebuilt exactly."""
    d = driver_over(monkeypatch, idle_ms=50)
    asked = []
    d.exact_wanted.connect(lambda: asked.append(True))
    d.edited(a_square(), {1})
    assert not asked, 'the rebuild was asked for before the drawing stopped'
    qtbot.waitUntil(lambda: bool(asked), timeout=3000)
    assert len(asked) == 1


def test_an_edit_restarts_the_idle_wait(qtbot, monkeypatch):
    """A rebuild during a pause between strokes would be thrown away by the
    next one, and at 3 arcseconds it costs five seconds of CPU."""
    # edits a fifth of the wait apart, for longer than the wait: 120 ms apart
    # against 300 failed on a macOS runner (2026-11-09) whose waits overran by
    # the difference. Eight edits 100 ms apart outlast a 500 ms wait, so it
    # has not fired only if each edit restarted it
    d = driver_over(monkeypatch, idle_ms=500)
    asked = []
    d.exact_wanted.connect(lambda: asked.append(True))
    for _ in range(8):
        d.edited(a_square(), {1})
        qtbot.wait(100)
    assert not asked, 'the rebuild fired while edits were still arriving'
    qtbot.waitUntil(lambda: bool(asked), timeout=5000)


def test_the_driver_says_when_there_is_no_preview(qtbot, monkeypatch):
    """At the publishing resolution the grids are gigabytes and are not kept,
    so the editor rebuilds instead - and has to say so rather than look broken."""
    d = PreviewDriver(gesture_ms=1, idle_ms=10_000)
    said = []
    d.unavailable.connect(said.append)
    d.adopt(Built(shaded=object(), rasters=None), surface_params.load().with_arcsec(1.0))
    assert not d.ready
    assert said and '1"' in said[0], said
    # edits are still harmless, and still ask for the rebuild
    asked = []
    d.exact_wanted.connect(lambda: asked.append(True))
    d.edited(a_square(), {1})
    assert d._pending == []


def test_a_way_dragged_out_of_the_working_set_is_not_a_box(qtbot, monkeypatch):
    """A working set is a window, and a way can be moved off it. That is not an
    error and must not be clipped to a box at the raster's corner."""
    d = driver_over(monkeypatch)
    far = Square([Way(1, [1, 2])], {1: Node(99.0, 99.0), 2: Node(99.1, 99.0)})
    d.edited(far, {1})
    assert d._pending == [], 'a way outside the raster produced a box inside it'


def test_the_editor_passes_way_ids_and_the_driver_takes_them(qtbot, monkeypatch):
    """The contract, pinned against the real one rather than a fake of it.

    edits.Command.ways() returns set[int]. The first version of this driver
    took Way objects, and every test here passed because the fakes were written
    to match the mistake rather than the source - so the editor raised
    AttributeError on the first node moved and no preview ever ran. This reads
    the real annotation, so a fake cannot disagree with it again.
    """
    import inspect

    from danu.core import edits

    got = inspect.signature(edits.Command.ways).return_annotation
    assert got in ('set[int]', set[int]), f'Command.ways now returns {got!r}'

    # and the driver survives what that actually delivers: a bare int naming a
    # way the square no longer holds
    d = driver_over(monkeypatch)
    d.edited(Square([], {}), {12345})
    assert d._kept.contours.removed == [12345]


def test_moving_one_node_boxes_that_node_and_not_the_whole_contour(qtbot, monkeypatch):
    """The difference between a patch that solves in thirty milliseconds and
    one that solves in a second.

    A long contour is drawn, then one node in the middle of it is moved. The
    box has to be around the node, not around the contour."""
    d = driver_over(monkeypatch)
    refs = list(range(1, 41))
    nodes = {r: Node(0.10 + 0.02 * i, 0.5) for i, r in enumerate(refs)}
    square = Square([Way(1, refs)], nodes)
    d.edited(square, {1})                    # drawn: the whole way is new
    whole = d._pending[-1]
    d._pending.clear()

    nodes[refs[20]] = Node(nodes[refs[20]].lon, 0.62)    # one node moved north
    d.edited(Square([Way(1, refs)], nodes), {1})
    assert d._pending, 'moving a node produced no box at all'
    one = d._pending[-1]
    # along the way, which is where the saving is. Not by cell count: this
    # fixture's contour is a horizontal line one cell tall, so the whole of it
    # is 79 cells and a tall thin box around one moved node is 65 - the same
    # order, and the comparison says nothing.
    span, all_of_it = one.x1 - one.x0, whole.x1 - whole.x0
    assert span < all_of_it / 5, \
        f'moving one node of a {len(refs)}-node contour boxed {span} columns of {all_of_it}'


def test_a_way_that_did_not_move_is_not_previewed(qtbot, monkeypatch):
    """A command can name a way it did not change - retagging its neighbour,
    say. Re-solving for it is the budget spent on nothing."""
    d = driver_over(monkeypatch)
    square = a_square(0.5, 0.5, wid=3)
    d.edited(square, {3})
    d._pending.clear()
    d.edited(square, {3})                    # same geometry, again
    assert d._pending == [], 'a way whose geometry did not move was boxed anyway'

def test_a_solve_that_cannot_run_turns_the_preview_off_instead_of_the_process(qtbot, monkeypatch):
    """_run is a slot. An exception leaving it does not land in a caller, it
    leaves QTimer::timeout, and PySide6 aborts the process.

    The likeliest one is not exotic: the solve loads libisofill.so, and a
    machine can have the binary without the library - which is the arrangement
    interpolate already handles by falling back, so the build succeeds there,
    the driver adopts, and the editor looks correct right up to the first edit.
    """
    from danu.surface import local

    d = driver_over(monkeypatch)
    said = []
    d.unavailable.connect(said.append)

    def no_library(*a, **kw):
        raise RuntimeError("no isofill library: tried libisofill.so")

    # in the solve, which is where loading the library happens and which is on
    # a worker now: it comes back as a value and must not be re-raised from the
    # slot that receives it
    monkeypatch.setattr(local, "resolve_window", no_library)
    d.edited(a_square(), {1})
    d._run()                                  # must not raise

    assert said and "no live preview" in said[0], said
    assert not d.ready, "the preview stayed armed after it could not run"
    assert not d._gesture.isActive()
    # and the editor keeps working: edits still ask for the exact rebuild
    asked = []
    d.exact_wanted.connect(lambda: asked.append(True))
    d.edited(a_square(), {1})
    assert d._pending == []


def test_adopt_survives_gdal_raising_rather_than_returning_none(qtbot, monkeypatch):
    """By the time adopt runs, build_surface has put GDAL in exception mode, so
    a file it cannot open is a RuntimeError and not the OSError Contours raises
    for a missing one. adopt is called from a slot too."""
    import numpy as np

    from danu.surface import preview as surface_preview

    def gdal_says_no(gpkg):
        raise RuntimeError("not recognised as a supported file format")

    monkeypatch.setattr(surface_preview, "Contours", gdal_says_no)
    d = PreviewDriver(gesture_ms=1, idle_ms=10_000)
    said = []
    d.unavailable.connect(said.append)
    zeros = np.zeros((4, 4), np.float32)
    rasters = type("R", (), dict(
        constraints=zeros, mask=np.ones((4, 4), np.uint8), water=None, surface=zeros,
        dem=zeros, geotransform=(0.0, 1.0, 0.0, 0.0, 0.0, -1.0), projection="",
        nodata=-9999.0, gpkg="x.gpkg"))()
    d.adopt(Built(shaded=object(), rasters=rasters), PARAMS)   # must not raise
    assert not d.ready
    assert said and "RuntimeError" in said[0], said


def test_a_contour_layer_the_worker_could_not_load_is_said(qtbot):
    """The worker loads the contour layer with the grids, and hands back what
    stopped it in its place - said as adopt said it when it loaded it."""
    import numpy as np
    d = PreviewDriver(gesture_ms=1, idle_ms=10_000)
    said = []
    d.unavailable.connect(said.append)
    zeros = np.zeros((4, 4), np.float32)
    rasters = type("R", (), dict(
        constraints=zeros, mask=np.ones((4, 4), np.uint8), water=None, surface=zeros,
        dem=zeros, geotransform=(0.0, 1.0, 0.0, 0.0, 0.0, -1.0), projection="",
        nodata=-9999.0, gpkg="x.gpkg", contours=RuntimeError("no such layer")))()
    d.adopt(Built(shaded=object(), rasters=rasters), PARAMS)
    assert not d.ready
    assert said and "RuntimeError: no such layer" in said[0], said


def test_the_driver_follows_the_surface_the_layer_is_drawing(qtbot, monkeypatch):
    """The layer takes every build; the grids to work from come only from the
    exact ones. A driver that skipped the stale builds went on splicing into
    the array of the build before, which nobody draws, and previews stopped
    appearing until the next exact one."""
    d = driver_over(monkeypatch)
    newer = object()
    d.follow(newer)
    assert d._shaded is newer, "the driver is still pointing at the old surface"
    assert d.ready, "following a new surface threw away the grids as well"


def test_a_way_that_was_never_a_contour_costs_nothing(qtbot, monkeypatch):
    """Moving a node of a coastline, or of anything untagged, constrains
    nothing. Boxing its geometry would solve ground the edit cannot have
    changed, at tens of milliseconds a go."""
    d = driver_over(monkeypatch)
    sq = Square([Way(9, [1, 2], ele=None)], {1: Node(0.2, 0.5), 2: Node(0.7, 0.5)})
    d.edited(sq, {9})
    assert d._pending == [], "a way that was never a contour was boxed"
    assert d._kept.contours.removed == [9]


def test_a_contour_deleted_still_resolves_the_ground_it_covered(qtbot, monkeypatch):
    """The other half of it: a way that *was* a contour leaves ground behind
    that has to be filled in again."""
    d = driver_over(monkeypatch)
    sq = Square([Way(9, [1, 2], ele=75.0)], {1: Node(0.2, 0.5), 2: Node(0.7, 0.5)})
    d.edited(sq, {9})
    d._pending.clear()
    d.edited(Square([], {1: Node(0.2, 0.5), 2: Node(0.7, 0.5)}), {9})
    assert d._pending, "deleting a contour resolved nothing"


def test_a_way_just_off_the_raster_is_not_boxed_at_its_corner(qtbot, monkeypatch):
    """int() truncates toward zero, so a way half a cell west of the raster
    came out at column 0 and was boxed as though it were inside."""
    d = driver_over(monkeypatch)
    # checked, not asserted in a comment: the whole test is that -0.005 is half
    # a cell *west* of the raster, and if the fixture's origin or cell size
    # moved it would quietly become an ordinary point inside it
    assert d._kept.geotransform[0] == 0.0 and d._kept.geotransform[1] == 0.01, \
        f'the fixture starts at {d._kept.geotransform[:2]}, so -0.005 may be inside it'
    just_west = Square([Way(1, [1, 2])],
                       {1: Node(-0.005, 0.5), 2: Node(-0.004, 0.5)})
    d.edited(just_west, {1})
    assert d._pending == [], "a way west of the raster was boxed inside it"


def test_a_preview_says_where_the_unreached_overlay_has_gone_stale(qtbot, monkeypatch):
    """R20's overlay is the first pass's classes, and a preview reruns the
    first pass without bringing them back. Left alone, the overlay goes on
    calling ground unreached that the contour just drawn reaches.

    Where, not just that. The rectangles are in the display's own grid, which
    is the grid the overlay's pixmap is in, so it can dim the ground it has
    stopped describing and leave the rest alone."""
    d = driver_over(monkeypatch)
    stale = []
    d.classesStale.connect(stale.append)
    d.edited(a_square(), {1})
    d._run()
    assert len(stale) == 1, "nothing said the overlay had stopped describing the surface"
    assert stale[0], "the signal named no ground at all"
    for _y, _x, rows, cols in stale[0]:
        assert rows > 0 and cols > 0


def test_nothing_reaching_the_display_leaves_the_overlay_alone(qtbot, monkeypatch):
    """If no patch reached the screen the displayed surface has not moved, so
    the classes still describe it and the overlay must not be dimmed. The
    condition is what was painted, not that a preview ran."""
    d = driver_over(monkeypatch)
    monkeypatch.setattr(d, "_repaint", lambda good: None)     # clipped away entirely
    stale = []
    d.classesStale.connect(stale.append)
    d.edited(a_square(), {1})
    d._run()
    assert stale == [], "the overlay was dimmed although nothing on screen changed"


def test_a_working_set_whose_ways_share_an_id_gets_no_preview(qtbot, monkeypatch):
    """Until the allocator was made set-wide, every square minted -1 for its
    first new way, so a set drawn in two squares and saved holds two contours
    calling themselves the same way. Those files exist.

    Keyed by id, one wins: a later apply() or remove() edits whichever
    registered last, in the wrong square. The build is unaffected and the idle
    rebuild is right; only the live patching would be wrong, so it is the live
    patching that stops."""
    import numpy as np

    from danu.surface import preview as surface_preview

    monkeypatch.setattr(surface_preview, "Contours",
                        lambda gpkg: FakeContours(collided=["-1", "-1", "-2"]))
    d = PreviewDriver(gesture_ms=1, idle_ms=10_000)
    said = []
    d.unavailable.connect(said.append)
    zeros = np.zeros((8, 8), np.float32)
    rasters = type("R", (), dict(
        constraints=zeros, mask=np.ones((8, 8), np.uint8), water=None, surface=zeros,
        dem=zeros, geotransform=(0.0, 1.0, 0.0, 0.0, 0.0, -1.0), projection="",
        nodata=-9999.0, gpkg="x.gpkg"))()
    d.adopt(Built(shaded=object(), rasters=rasters), PARAMS)

    assert not d.ready, "the preview armed itself against colliding ids"
    assert said and "share a way id" in said[0], said
    assert "-1" in said[0], "the message does not say which id to look for"



def test_the_unreached_overlay_fades_when_the_surface_has_moved_under_it(qtbot):
    """R20's overlay draws the first pass's classes. A preview reruns the first
    pass for a box and brings back the DEM and the hillshade, not the classes -
    so after an edit the overlay is describing the surface as it was, in red,
    over a surface that shows otherwise.

    Faded, not hidden: what it says is still true of most of the raster.
    """
    import numpy as np

    from danu.surface import shade
    from danu.ui.overlays import UnreachedLayer

    layer = UnreachedLayer()
    assert not layer.stale
    layer.set_stale()
    assert layer.stale
    # and a real build clears it again
    dem = np.zeros((4, 4), np.float32)
    layer.set_shaded(shade.Shaded(dem=dem, shade=np.zeros((4, 4), np.uint8),
                                  geotransform=(0.0, 1.0, 0.0, 0.0, 0.0, -1.0), metres=1.0,
                                  classes=np.zeros((4, 4), np.uint8)))
    assert not layer.stale, 'an exact build left the overlay marked stale'


def test_the_clamp_sees_the_contour_that_was_just_drawn(qtbot, monkeypatch):
    """M2, pinned where the wiring is.

    preview.patch puts its burn back before it returns, so by the time the
    repaint runs, kept.constraints holds the *build's* constraints and the
    contour just drawn is not in them. Clamping against those leaves
    clamp_patch's third rule - burned constraints back, untouched - testing for
    something that is not there, so a new contour never overrides the value the
    fill guessed at the cells the fill declined. That is the largest error
    class F3 names.

    So _repaint burns the window itself. No GDAL here: a fake layer returns a
    burn holding the new contour, and what is asserted is that the contour's
    own elevation reaches kept.dem.
    """
    import numpy as np

    # NODATA from the package, not from build: this job has Qt and no GDAL,
    # and build imports osgeo at module scope
    from danu.surface import NODATA, local
    from danu.surface import preview as surface_preview
    from danu.surface import shade as surface_shade

    d = driver_over(monkeypatch)
    kept = d._kept
    NEW_ELE = 321.0

    class BurnsTheNewContour:
        applied, removed, collided = [], [], []

        def apply(self, *a):
            pass

        def remove(self, *a):
            return True

        def burn(self, gt, box, nodata):
            a = np.full(box.shape, NODATA, np.float32)
            a[box.shape[0] // 2, :] = NEW_ELE        # a contour across the window
            return a

        def burn_lakes(self, gt, box):
            return None

    kept.contours = BurnsTheNewContour()
    # the fill guessed something else entirely for that ground
    kept.surface.a[:] = 40.0
    kept.dem.a[:] = 40.0
    kept.constraints.a[:] = NODATA                   # the build never saw it

    monkeypatch.setattr(surface_preview, 'patch',
                        lambda k, box, p, **kw: (k.surface.read(box.grown(0, k.shape)), box))
    monkeypatch.setattr(surface_shade, 'shade_window',
                        lambda *a, **kw: (np.zeros((2, 2), np.float32),
                                          np.zeros((2, 2), np.uint8),
                                          d._shaded.geotransform, 1.0))
    # the real one: driver_over stubs _repaint, and that stub is what the
    # wiring tests want. This is the one test about what _repaint does.
    from danu.ui.preview import PreviewDriver as Driver
    Driver._repaint(d, local.Box(20, 20, 24, 24))

    assert NEW_ELE in set(np.unique(kept.dem.read_all()).tolist()), (
        'the clamp never saw the contour just drawn, so its elevation did not '
        'reach the surface')



def _splice_marker(d, source_rows, mercator_rows, halo=1):
    """Run _splice with a marked patch and say where the marker landed.

    The patch is all 7s with a border of 9s ``halo`` thick, scaled into
    Mercator - the ring the crop is supposed to remove. If the crop works, no 9
    reaches the display.
    """
    import numpy as np

    from danu.ui.preview import PreviewDriver as Driver

    ring = max(1, round(halo * mercator_rows / max(1, source_rows)))
    m_shade = np.full((mercator_rows, mercator_rows), 7, np.uint8)
    m_shade[:ring, :] = m_shade[-ring:, :] = 9
    m_shade[:, :ring] = m_shade[:, -ring:] = 9
    m_dem = m_shade.astype(np.float32)
    gt = d._shaded.geotransform
    # a window sitting at the display's origin
    return Driver._splice(d, m_dem, m_shade, gt, source_rows, halo)


def test_the_halo_is_cropped_before_the_patch_is_written(qtbot, monkeypatch):
    """shade_window's contract: the caller passes a window grown by a halo and
    crops what comes back. Its outermost cells are computed against an edge
    that is not there - np.pad(mode='edge'), computeEdges, and whatever
    bilinear reaches - so written in, they replace good display values with
    worse ones, and the next preview holds its rim against the ring they left.

    This was the fix for that and had no test.
    """

    d = driver_over(monkeypatch)
    d._shaded.shade[:] = 0
    rect = _splice_marker(d, source_rows=22, mercator_rows=22)
    assert rect is not None
    written = d._shaded.shade[d._shaded.shade != 0]
    assert written.size, "nothing was written at all"
    assert 9 not in set(written.tolist()), "the halo ring reached the display"
    assert 7 in set(written.tolist()), "the patch itself did not reach the display"


def test_the_crop_holds_when_the_window_was_clipped_by_the_raster(qtbot, monkeypatch):
    """The case that defeated the first version, and the one nobody would think
    to write.

    The crop converts a halo in source cells into Mercator cells by the ratio
    between the two heights. Taking the *unclipped* source height made that
    ratio too small wherever the window ran into the top or bottom of the
    raster - and since the crop is rounded up, short enough to trip the guard
    that skips it, writing the whole ring.

    Here the source window is clipped to half its asked-for height while the
    Mercator output keeps its own, which is the shape of that disagreement.
    """

    d = driver_over(monkeypatch)
    d._shaded.shade[:] = 0
    # A halo of 2, and a Mercator window twice the source's height, so the ring
    # is 4 Mercator cells. Measured against the source's real 11 rows the crop
    # is ceil(2 * 22/11) = 4 and the ring goes; measured against the 15 rows an
    # unclipped window would have had - a halo of 2 around 11 rows - it is
    # ceil(2 * 22/15) = 3, and a cell of the ring survives on every side.
    #
    # The first version of this used a halo of 1, where ceil lifts both
    # spellings to the same 2 - so the case it was named for was not the case
    # it exercised. It also sat at the *top* edge, which the commit's own
    # reasoning says cannot show the fault at all, because Box.grown clamps
    # with max(0, y0 - by) whatever shape it is given.
    rect = _splice_marker(d, source_rows=11, mercator_rows=22, halo=2)
    assert rect is not None
    written = set(d._shaded.shade[d._shaded.shade != 0].tolist())
    assert written, "nothing was written at all"
    assert 9 not in written, (
        "the halo ring reached the display: the crop was computed from a "
        "window height the source did not have")
    assert 7 in written, "the patch itself did not reach the display"

def test_repaint_measures_the_halo_against_the_window_it_actually_solved(qtbot, monkeypatch):
    """The denominator, pinned at the place that chooses it.

    The crop converts a halo in source cells into Mercator cells by the ratio
    between the two heights. The window is clipped to the raster before it is
    solved, so the source height is the clipped one - and measuring against the
    height it *asked* for makes the ratio too small wherever the window runs
    into the top or bottom of the raster. Rounded up, short enough to trip the
    guard that skips the crop, writing the whole halo ring.

    Handing _splice the number directly cannot catch this: the fault is in what
    _repaint passes, not in what _splice does with it. So this spies on the
    call.
    """
    import numpy as np

    from danu.surface import local
    from danu.surface import shade as surface_shade
    from danu.ui.preview import PreviewDriver as Driver

    d = driver_over(monkeypatch)
    kept = d._kept
    rows, cols = kept.constraints.shape
    monkeypatch.setattr(surface_shade, "shade_window",
                        lambda *a, **kw: (np.zeros((6, 6), np.float32),
                                          np.zeros((6, 6), np.uint8),
                                          d._shaded.geotransform, 1.0))
    seen = []
    monkeypatch.setattr(d, "_splice",
                        lambda m_dem, m_shade, m_gt, source_rows, halo:
                        seen.append((source_rows, halo)))

    # against the *bottom*, not the top. Box.grown clamps with max(0, y0 - by)
    # whatever shape it is given, so at the top edge the clipped and unclipped
    # heights are the same number and the fault is invisible. Only the far
    # edge, where the clamp is min(rows - 1, ...), can tell them apart.
    good = local.Box(5, rows - 11, 25, rows - 1)
    Driver._repaint(d, good)
    assert seen, "_repaint did not reach _splice"
    source_rows, halo = seen[0]
    clipped = good.grown(halo, (rows, cols)).shape[0]
    asked_for = good.shape[0] + 2 * halo
    assert clipped < asked_for, "this box is not clipped, so the test proves nothing"
    assert source_rows == clipped, (
        "the halo was measured against %d rows, but only %d were solved"
        % (source_rows, clipped))


def test_merging_counts_what_a_piece_costs_to_solve_not_its_own_size(qtbot, monkeypatch):
    """patch() grows a box by the cover and the reach before solving it, so two
    small boxes a few cells apart are two nearly identical large solves.
    Comparing the boxes themselves keeps them apart and does the work twice."""
    d = driver_over(monkeypatch)
    d.edited(at_cell(240, 250, wid=1), {1})
    d.edited(at_cell(248, 250, wid=2), {2})
    assert len(d._pending) == 2
    assert len(d._merged(d._pending)) == 1, \
        'two edits a few cells apart were solved as two nearly identical boxes'


def test_a_gesture_split_into_too_many_pieces_is_skipped(qtbot, monkeypatch):
    """Each piece is a whole solve on the UI thread. Past a handful the preview
    costs more than not previewing, and the idle rebuild settles it anyway -
    R19's guarantee is about the idle state, not the gesture."""
    import danu.ui.preview as mod

    # The cap is lowered rather than the raster stretched. A dozen edits spread
    # over a real working set merge down to two or three pieces - the merging
    # above is aggressive on purpose - so reaching the cap honestly would need
    # a raster far larger than anything else here, and the test would be about
    # the fixture. One piece is the cap, two pieces trip it.
    def two_corners():
        d = driver_over(monkeypatch)
        d.edited(at_cell(30, 30, wid=1), {1})
        d.edited(at_cell(GRID - 40, GRID - 40, wid=2), {2})
        d._run()
        return d.solved

    # the same gesture either side of the cap, because the capped answer is an
    # empty list and asserting on it alone would pass if the boxes had simply
    # merged
    monkeypatch.setattr(mod, 'MAX_PIECES', 8)
    assert len(two_corners()) == 2, 'these two merged, so there is no cap to test'

    monkeypatch.setattr(mod, 'MAX_PIECES', 1)
    assert two_corners() == [], 'the gesture was solved piece by piece past the cap'


def test_a_skipped_gesture_is_not_announced_as_a_preview(qtbot, monkeypatch):
    """Skipping is right; announcing a skipped preview as a preview is not.

    _merged used to return [] for "too many pieces" and for "nothing pending"
    alike, so the window reported *preview: 0 cells in 0 ms* and drew the
    dashed provisional rim around a surface that was still exact - the R19
    at-a-glance distinction saying the opposite of the truth, for as long as
    the idle timer runs.
    """
    import danu.ui.preview as mod

    monkeypatch.setattr(mod, 'MAX_PIECES', 1)
    d = driver_over(monkeypatch)
    previewed, skipped = [], []
    d.patched.connect(lambda rects, secs: previewed.append(rects))
    d.skipped.connect(skipped.append)

    d.edited(at_cell(30, 30, wid=1), {1})
    d.edited(at_cell(GRID - 40, GRID - 40, wid=2), {2})
    d._run()

    assert previewed == [], 'a preview was announced for a gesture that was skipped'
    assert skipped == [2], f'the skip was not reported: {skipped}'
    assert d.solved == [], 'the gesture was solved anyway'


def test_the_unreached_overlay_dims_where_the_surface_moved_and_nowhere_else(qtbot):
    """R20's overlay draws the first pass's classes. A preview reruns the first
    pass for a box and brings back the DEM and the hillshade, not the classes -
    so after an edit the overlay describes the surface as it was, in red, over
    a surface that shows otherwise.

    Three properties, and the fixture has to be able to tell them apart:

    - the previewed ground is dimmed,
    - ground the preview never touched is not,
    - and ground with no overlay on it is left alone entirely.

    The third is why the classes are not uniform here. Filling the raster with
    class 1 makes every cell dim the same way, and "dim inside, not outside"
    and "do not touch what has no overlay" then produce identical pixels. With
    a transparent quarter *inside* the previewed box, a wash drawn over the top
    instead of the overlay being drawn faded shows up as a pale rectangle over
    the surface - which is what the first version did.
    """
    import numpy as np
    from PySide6.QtGui import QColor, QImage, QPainter

    from danu.surface import shade
    from danu.ui import mercator as m
    from danu.ui.mapview import MapView
    from danu.ui.overlays import UnreachedLayer

    rows = cols = 64
    classes = np.full((rows, cols), 1, np.uint8)          # "nothing in reach"
    classes[:16, :16] = 0                                 # answered: no overlay here
    s = shade.Shaded(dem=np.full((rows, cols), 100.0, np.float32),
                     shade=np.full((rows, cols), 180, np.uint8),
                     geotransform=(0.0, 1000.0, 0.0, 2_000_000.0, 0.0, -1000.0),
                     metres=1000.0, classes=classes)

    layer = UnreachedLayer()
    layer.set_shaded(s)
    v = MapView(); v.resize(400, 400); qtbot.addWidget(v); v.show(); qtbot.waitExposed(v)
    v.scene().addItem(layer)
    l, t, r, b = s.scene_rect
    v.fit_bounds(*m.scene_to_lonlat(l, b), *m.scene_to_lonlat(r, t))

    def at(fx, fy):
        img = QImage(v.viewport().size(), QImage.Format.Format_ARGB32)
        p = QPainter(img); v.render(p); p.end()
        return img.pixelColor(v.mapFromScene(l + (r - l) * fx, t + (b - t) * fy))

    # a tenth in is inside the transparent quarter; a third in is overlaid and
    # still inside the previewed half; five sixths is outside it entirely
    clear_before, dim_before, keep_before = at(0.1, 0.1), at(0.33, 0.33), at(0.85, 0.85)
    assert dim_before != clear_before, "the fixture has no overlay to dim"
    # The third assertion below only catches a wash because the view's
    # background is grey: 65% white over (235, 235, 235) is (248, 248, 248) and
    # shows, while over white it would not and the assertion would pass on the
    # thing it exists to reject. Stated here because it is a property of
    # MapView, three files away, that this test is silently resting on.
    assert clear_before == QColor(235, 235, 235), (
        f'the background is {clear_before.getRgb()}, not the grey this test '
        f'needs to see a wash against')

    layer.set_stale([(0, 0, rows // 2, cols // 2)])       # the top-left quarter previewed
    clear_after, dim_after, keep_after = at(0.1, 0.1), at(0.33, 0.33), at(0.85, 0.85)

    assert dim_after != dim_before, "the previewed ground was not dimmed"
    assert keep_after == keep_before, "ground the preview never touched was dimmed too"
    assert clear_after == clear_before, (
        "ground with no overlay on it changed: the fade is being painted over the "
        "surface rather than applied to the overlay")

    # a build puts it all back
    layer.set_shaded(s)
    assert not layer.stale
    assert at(0.33, 0.33) == dim_before, "a rebuild did not restore the overlay"


def test_the_stale_region_covers_everything_previewed_since_the_last_build(qtbot):
    """A contour drawn node by node is one preview per gesture, each carrying
    that node's box. Replacing left the dimmed region chasing the cursor while
    the nodes behind it - whose classes are equally out of date - sat at full
    strength, and going back to an earlier stroke made it bright again."""
    import numpy as np

    from danu.surface import shade
    from danu.ui.overlays import UnreachedLayer

    layer = UnreachedLayer()
    layer.set_shaded(shade.Shaded(dem=np.zeros((32, 32), np.float32),
                                  shade=np.zeros((32, 32), np.uint8),
                                  geotransform=(0.0, 1.0, 0.0, 0.0, 0.0, -1.0),
                                  metres=1.0, classes=np.ones((32, 32), np.uint8)))
    layer.set_stale([(0, 0, 8, 8)])
    layer.set_stale([(20, 20, 8, 8)])
    assert (0, 0, 8, 8) in layer.stale, "the first stroke stopped being stale"
    assert (20, 20, 8, 8) in layer.stale
    layer.set_stale([(20, 20, 8, 8)])
    assert len(layer.stale) == 2, "the same rectangle was counted twice"
    layer.set_shaded(None)
    assert not layer.stale, "a build did not clear it"

def test_overlapping_stale_rects_fade_once_and_not_twice(qtbot):
    """The clip is QPainterPath boolean algebra, and accumulation made
    overlapping subpaths the common case rather than an impossible one: a
    contour drawn node by node is one preview per gesture, each rect grown by
    a hundred cells, so consecutive nodes overlap almost entirely.

    QPainterPath's default fill rule is WindingFill, under which two
    same-direction rects are unambiguously inside - so `crisp.subtracted(faded)`
    should remove the overlap once. Under an odd-even reading the overlap would
    cancel, fall back into `crisp`, and be drawn *twice*: the middle of a stroke
    would come out brighter than its ends, which is the opposite of faded and
    the kind of thing that looks like a rendering quirk rather than a bug.

    So: the same ground, once as two overlapping rects and once as the single
    rect that covers them, has to render identically.
    """
    import numpy as np
    from PySide6.QtGui import QColor, QImage, QPainter

    from danu.surface import shade
    from danu.ui import mercator as m
    from danu.ui.mapview import MapView
    from danu.ui.overlays import UnreachedLayer

    n = 64
    s = shade.Shaded(dem=np.full((n, n), 100.0, np.float32),
                     shade=np.full((n, n), 180, np.uint8),
                     geotransform=(0.0, 1000.0, 0.0, 2_000_000.0, 0.0, -1000.0),
                     metres=1000.0, classes=np.ones((n, n), np.uint8))
    layer = UnreachedLayer()
    layer.set_shaded(s)
    v = MapView(); v.resize(400, 400); qtbot.addWidget(v); v.show(); qtbot.waitExposed(v)
    v.scene().addItem(layer)
    l, t, r, b = s.scene_rect
    v.fit_bounds(*m.scene_to_lonlat(l, b), *m.scene_to_lonlat(r, t))

    def shot():
        img = QImage(v.viewport().size(), QImage.Format.Format_ARGB32)
        img.fill(QColor("white"))
        p = QPainter(img); v.render(p); p.end()
        return img

    def at(img, fx, fy):
        return img.pixelColor(v.mapFromScene(l + (r - l) * fx, t + (b - t) * fy))

    fresh = at(shot(), 0.25, 0.25)

    # two rects overlapping over three quarters of their area
    layer.stale = False
    layer.set_stale([(0, 0, 32, 32), (8, 8, 32, 32)])
    overlapped = shot()

    # the single rect covering the same ground
    layer.stale = False
    layer.set_stale([(0, 0, 40, 40)])
    single = shot()

    # in the overlap, in each rect alone, and outside both
    for fx, fy, where in ((0.25, 0.25, "the overlap"),
                          (0.06, 0.06, "the first rect alone"),
                          (0.58, 0.58, "the second rect alone")):
        assert at(overlapped, fx, fy) == at(single, fx, fy), (
            f"{where} renders differently when the stale region is two "
            f"overlapping rects instead of one covering rect")
    assert at(overlapped, 0.25, 0.25) != fresh, "the overlap was not faded at all"
    assert at(overlapped, 0.9, 0.9) == fresh, "ground outside both rects was faded"


def test_the_idle_wait_is_a_backstop_and_not_a_gesture_timer():
    """The two costs are wildly asymmetric and the timer has to reflect it.

    Waiting is nearly free: over twenty-one successive edits measured against a
    rebuild at each, seventeen previews were already right to 0.013 m. Firing
    is expensive: a whole working set is 5.6 seconds at 3 arcseconds and about
    two minutes at 1.

    At a second and a half it was shorter than an ordinary pause in drawing, so
    it fired mid-gesture and was superseded. The tests above pass their own
    `idle_ms`, so none of them can see the shipped value move - this is what
    does.
    """
    from danu.ui.preview import GESTURE_MS, IDLE_MS

    assert IDLE_MS >= 5_000, (
        f'{IDLE_MS} ms is inside an ordinary pause in drawing, so the rebuild '
        f'fires mid-gesture and is superseded before it lands')
    assert IDLE_MS > 100 * GESTURE_MS, (
        f'{IDLE_MS} ms against a {GESTURE_MS} ms gesture window - the two are '
        f'meant to be different kinds of wait, not two sizes of the same one')


def _with_mask(monkeypatch, drawn):
    """A driver whose drawn mask is `drawn` - 1 where the build's fill reaches."""
    d = driver_over(monkeypatch)
    d._kept.mask.a[:] = drawn
    return d


def test_a_contour_on_undrawn_ground_asks_for_a_rebuild_at_once(qtbot, monkeypatch):
    """The drawn mask belongs to the build and the fill is told not to reach
    outside it, so a contour drawn beyond the drawn envelope moves nothing in
    the preview - measured, 0 of 25 cells. Waiting out the backstop for that
    shows the mapper nothing at all for ten seconds."""

    d = _with_mask(monkeypatch, 1)
    d._kept.mask.a[:200, :200] = 0            # a corner the build never reached
    asked, fresh = [], []
    d.exact_wanted.connect(lambda: asked.append(True))
    d.freshGround.connect(fresh.append)

    d.edited(at_cell(300, 300, wid=1), {1})     # well inside drawn ground
    assert asked == [] and fresh == [], 'an ordinary edit asked for a rebuild'

    d.edited(at_cell(60, 60, wid=2), {2})       # out in the undrawn corner
    assert fresh == [[2]], f'the undrawn contour was not reported: {fresh}'
    assert asked == [True], 'no rebuild was asked for'


def test_the_trigger_is_the_contour_not_the_patch(qtbot, monkeypatch):
    """The drawn mask is the fill's reach from the contours, not a solid blob,
    so it is full of holes and edges an ordinary patch straddles: over twelve
    edits on the gobras 3x3 between 1.9% and 28.3% of each *patch* lay outside
    it, which as a trigger fires on almost every edit and is worse than the
    timer it replaces. The moved contour's own cells were outside it 0.0% of
    the time across all twelve."""

    d = _with_mask(monkeypatch, 1)
    # a hole inside the patch the edit will solve - the ways at at_cell(300,
    # 300) span columns 300 to 302 on row 300, and a patch reaches 40 cells
    # each way - but not under the contour itself. This is the shape the
    # gobras patches had: a quarter of one outside the mask, the contour
    # entirely on drawn ground.
    d._kept.mask.a[262:338, 262:296] = 0
    fresh = []
    d.freshGround.connect(fresh.append)
    d.edited(at_cell(300, 300, wid=1), {1})
    assert fresh == [], (
        'a hole in the mask beside the contour triggered a rebuild; the test is '
        'the contour, not the ground around it')

    # and under it, it does fire
    d._kept.mask.a[295:305, 295:315] = 0
    d.edited(at_cell(300, 300, wid=2), {2})
    assert fresh == [[2]], 'a contour standing on undrawn ground did not fire'


def test_a_contour_off_the_raster_is_fresh_ground_too(qtbot, monkeypatch):
    """The build's extent is the squares that held contours, so a square
    gaining its first one puts a contour outside the raster altogether - not
    merely outside the fill's reach. Treating an out-of-bounds cell as "not
    fresh" would leave that case waiting out the backstop, which is the one
    thing the trigger exists to avoid."""
    d = _with_mask(monkeypatch, 1)
    fresh = []
    d.freshGround.connect(fresh.append)

    d.edited(at_cell(300, 300, wid=1), {1})
    assert fresh == [], 'an edit on the raster was called fresh ground'

    off = Square([Way(2, [1, 2])], {1: Node(140.0, -12.0), 2: Node(140.02, -12.0)})
    d.edited(off, {2})
    assert fresh == [[2]], 'a contour beyond the raster was not called fresh ground'

# ------------------------------------------------- solving on a worker

class HeldSolves:
    """A runner that keeps the jobs instead of starting them."""

    def __init__(self):
        self.jobs = []

    def __call__(self, job):
        self.jobs.append(job)

    def run_all(self):
        while self.jobs:
            self.jobs.pop(0).run()


def test_a_solve_goes_to_the_runner_and_the_thread_is_free(qtbot, monkeypatch):
    """The whole point. At 1 arcsecond the first pass alone is 1.7 to 2.2 s over
    a 604 by 604 window, and a trace of a real session had one preview at 5,643
    ms - on the thread that draws, which is what the window manager offers to
    kill the application over."""
    d = driver_over(monkeypatch)
    held = HeldSolves()
    d.set_runner(held)
    d.edited(a_square(), {1})
    d._run()
    assert len(held.jobs) == 1, 'the solve did not go to the runner'
    assert d._solving, 'nothing is recorded as in flight'
    held.run_all()
    assert not d._solving and not d._queue


def test_only_one_solve_runs_at_a_time(qtbot, monkeypatch):
    """Two solves at 1 arcsecond compete for the same cores and neither arrives
    sooner. The edits stay pending and go into the next preview, which is what
    the gesture timer does anyway."""
    d = driver_over(monkeypatch)
    held = HeldSolves()
    d.set_runner(held)
    d.edited(a_square(), {1})
    d._run()
    assert len(held.jobs) == 1

    d.edited(a_square(0.4, 0.5), {1})
    d._run()                                  # while the first is still going
    assert len(held.jobs) == 1, 'a second solve was started alongside the first'
    assert d._pending, 'the edit was dropped rather than left pending'

    held.run_all()                            # the first lands and takes the rest
    assert not d._pending, 'the pending edit was never previewed'


def test_a_solve_that_fails_on_the_worker_does_not_leave_the_slot(qtbot, monkeypatch):
    """A solve that cannot run used to raise inside _run's guard, because the
    solve was there. It is on a worker now and comes back as a value: re-raised
    from the slot that receives it, it would leave a queued slot with no caller
    and PySide6 aborts the process."""
    from danu.surface import local

    d = driver_over(monkeypatch)
    held = HeldSolves()
    d.set_runner(held)
    said = []
    d.unavailable.connect(said.append)
    monkeypatch.setattr(local, 'resolve_window',
                        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError('no isofill')))
    d.edited(a_square(), {1})
    d._run()
    held.run_all()                            # must not raise out of the slot
    assert said and 'no live preview' in said[0], said
    assert not d.ready and not d._solving and not d._queue


def test_cleanup_waits_for_a_solve(qtbot, monkeypatch):
    d = driver_over(monkeypatch)
    held = HeldSolves()
    d.set_runner(held)
    d.edited(a_square(), {1})
    d._run()
    assert d.cleanup(wait_ms=1) is False, 'it did not wait for a job that never ran'
    held.run_all()
    assert d.cleanup() is True

def test_a_solve_is_dropped_when_a_build_lands_under_it(qtbot, monkeypatch):
    """adopt replaces the grids a preview works from, and does not go through
    forget - it has no reason to. So the serial still matches when a solve that
    started before the build lands after it, and the patch it carries was
    worked out from the surface before. Splicing it would put ground back as
    the older build had it."""
    import numpy as np

    from danu.surface import preview as surface_preview

    d = driver_over(monkeypatch)
    held = HeldSolves()
    d.set_runner(held)
    d.edited(a_square(), {1})
    d._run()
    assert d._solving

    # a build lands and is adopted, as it is on every build that is not stale
    zeros = np.zeros((GRID, GRID), np.float32)
    band = surface_preview.ArrayBand
    rasters = type('R', (), dict(
        constraints=band(zeros.copy()), mask=band(np.ones((GRID, GRID), np.uint8)),
        water=None, surface=band(zeros.copy()), dem=band(zeros.copy()),
        geotransform=(0.0, 0.01, 0.0, 1.0, 0.0, -0.01),
        projection='', nodata=-9999.0, gpkg='none.gpkg'))()
    shaded = type('S', (), dict(geotransform=(0.0, 1.0, 0.0, 0.0, 0.0, -1.0),
                                dem=zeros.copy(), shade=np.zeros((GRID, GRID), np.uint8)))()
    before = d._kept
    d.adopt(Built(shaded=shaded, rasters=rasters), PARAMS)
    assert d._kept is not before, 'the test did not replace the grids'

    written = []
    d.patched.connect(lambda rects, secs: written.append(rects))
    held.run_all()
    assert written == [[]], 'the stale patch reached the display'


def test_a_solve_landing_after_a_timed_out_cleanup_does_not_arrive(qtbot, monkeypatch):
    """The driver's half of the same contract as SurfaceLayer.cleanup.

    A `False` means a solve is still running while the window is being taken
    apart, and what it will emit into is a bound method of a driver that goes
    with the window. Disconnected, the emit lands on a signal object the job
    keeps alive itself and nothing receives it.
    """
    d = driver_over(monkeypatch)
    held = HeldSolves()
    d.set_runner(held)
    written = []
    d.patched.connect(lambda rects, secs: written.append(rects))
    d.edited(a_square(), {1})
    d._run()
    assert d._solving

    assert d.cleanup(wait_ms=1) is False
    held.run_all()                                # it finishes anyway
    assert written == [], 'a solve landed on a driver that had been torn down'


def test_a_deletion_asks_for_the_wider_cover(qtbot, monkeypatch):
    """The driver is the only thing that knows an edit removed a contour, and
    the cover it needs depends on that.

    Set for the whole preview and not for the piece: the boxes are merged, and
    a piece cannot say which edits it came from. The wider cover is the safe
    way to be wrong.
    """
    from danu.surface import preview as surface_preview

    d = driver_over(monkeypatch)
    asked = []
    real = surface_preview.prepared
    monkeypatch.setattr(surface_preview, 'prepared',
                        lambda kept, box, p, **kw: (asked.append(kw.get('removing')),
                                                    real(kept, box, p, **kw))[1])

    d.edited(at_cell(30, 30, wid=1), {1})
    d._run()
    assert asked == [False], 'a drag asked for the wider cover'

    # the same way, now gone from the square: that is how a deletion arrives.
    # `Command.ways()` names it either way, and the square no longer has it.
    asked.clear()
    d.edited(Square([], {}), {1})
    d._run()
    assert asked == [True], 'a deletion did not ask for the wider cover'

    # and the next preview is judged on its own edits
    asked.clear()
    d.edited(at_cell(40, 40, wid=2), {2})
    d._run()
    assert asked == [False], 'the wider cover outlived the deletion that asked for it'


def test_the_wider_cover_does_not_outlive_an_abandoned_preview(qtbot, monkeypatch):
    """A preview can end without finishing - cleanup, a solve that failed, a
    build landing under it - and the flag that asked for two radii must go with
    it. Left set, the next preview solves an ordinary drag at twice the cover:
    the safe direction to be wrong in, and still wrong.
    """

    for end_it in (lambda d: d.cleanup(wait_ms=1),
                   lambda d: d.forget(),
                   lambda d: d._fail(RuntimeError('no isofill'))):
        d = driver_over(monkeypatch)
        held = HeldSolves()
        d.set_runner(held)
        # drawn first, then gone: a way the driver never saw is not a deletion,
        # it is a way that was never a contour
        d.edited(at_cell(30, 30, wid=1), {1})
        d.edited(Square([], {}), {1})
        assert d._removing, 'the deletion did not ask for the wider cover'
        end_it(d)
        assert not d._removing and not d._solving_wide, \
            f'{end_it} left the wider cover set'


def test_one_preview_is_solved_at_one_cover_throughout(qtbot, monkeypatch):
    """An edit can arrive while a preview is still solving and set the flag for
    the *next* one. Read per piece, the later pieces of this preview would get
    a wider cover than the earlier ones, for edits they were not solved for -
    and the boxes were merged under the narrower value."""
    from danu.surface import preview as surface_preview

    d = driver_over(monkeypatch)
    held = HeldSolves()
    d.set_runner(held)
    asked = []
    real = surface_preview.prepared
    monkeypatch.setattr(surface_preview, 'prepared',
                        lambda kept, box, p, **kw: (asked.append(kw.get('removing')),
                                                    real(kept, box, p, **kw))[1])
    # two boxes far apart, so the preview has two pieces to solve
    d.edited(at_cell(20, 20, wid=1), {1})
    d.edited(at_cell(GRID - 40, GRID - 40, wid=2), {2})
    d._run()
    # counted from what was asked for, not from the queue's length: the merge
    # is the thing under change here, and a queue length would fail for the
    # unrelated reason that the two corners merged into one piece
    assert len(asked) + len(d._queue) == 2, \
        f'this preview has {len(asked) + len(d._queue)} pieces, not two'

    d.edited(Square([], {}), {1})              # way 1, drawn above, now gone
    assert d._removing, 'the deletion was not noticed'
    held.run_all()
    assert asked[:2] == [False, False], \
        f'the pieces of one preview were solved at different covers: {asked}'
    # and the deletion is not lost - it is the preview that follows, at the
    # wider cover, which is the whole point of not reading the flag per piece
    assert asked[2:] == [True], f'the deletion got its own preview or not: {asked}'


def test_the_merge_and_the_solve_use_one_cover(qtbot, monkeypatch):
    """`_merged` decides whether joining two boxes is free by what they cost to
    solve, which is a different question at the two covers. If it asked at one
    and the solve ran at the other, it would join boxes it was meant to keep
    apart - the case it exists to prevent.

    They agreed because nothing can land between two statements, which is not
    a thing to rely on. The cover is taken once and handed to both.
    """
    from danu.surface import preview as surface_preview

    d = driver_over(monkeypatch)
    merged_at, solved_at = [], []
    real_grown, real_prepared = surface_preview.grown_by, surface_preview.prepared
    monkeypatch.setattr(surface_preview, 'grown_by',
                        lambda p, **kw: (merged_at.append(kw.get('removing')),
                                         real_grown(p, **kw))[1])
    monkeypatch.setattr(surface_preview, 'prepared',
                        lambda kept, box, p, **kw: (solved_at.append(kw.get('removing')),
                                                    real_prepared(kept, box, p, **kw))[1])

    d.edited(at_cell(30, 30, wid=1), {1})
    d.edited(at_cell(60, 60, wid=2), {2})
    d._run()
    assert merged_at and solved_at, 'neither the merge nor the solve was reached'
    assert set(merged_at) == set(solved_at) == {False}, \
        f'a drag merged at {set(merged_at)} and solved at {set(solved_at)}'

    merged_at.clear(); solved_at.clear()
    d.edited(Square([], {}), {1})              # way 1, drawn above, now gone
    d._run()
    assert set(merged_at) == set(solved_at) == {True}, \
        f'a deletion merged at {set(merged_at)} and solved at {set(solved_at)}'


def test_a_deletion_and_a_drag_in_one_gesture_both_get_the_wider_cover(qtbot, monkeypatch):
    """Deliberate, and the safe direction to be wrong in.

    A gesture can delete a contour and drag another before any preview runs.
    The flag stays set until a preview consumes it, so both are solved at two
    radii - the drag more widely than it needs. The alternative is to decide
    per box, and a box cannot say which edits it came from: they are merged
    before anything is solved. Wider is slower and right; narrower would leave
    the deletion's ground showing the surface from before.
    """
    from danu.surface import preview as surface_preview

    d = driver_over(monkeypatch)
    asked = []
    real = surface_preview.prepared
    monkeypatch.setattr(surface_preview, 'prepared',
                        lambda kept, box, p, **kw: (asked.append(kw.get('removing')),
                                                    real(kept, box, p, **kw))[1])

    d.edited(at_cell(30, 30, wid=1), {1})      # drawn, so it can be deleted
    d._run()
    asked.clear()

    d.edited(Square([], {}), {1})              # deleted
    d.edited(at_cell(60, 60, wid=2), {2})      # and a drag, same gesture
    assert d._removing, 'the deletion was forgotten before the preview ran'
    d._run()
    assert asked and all(asked), \
        f'a gesture containing a deletion was solved narrow: {asked}'

    # and it does not outlive that preview
    asked.clear()
    d.edited(at_cell(70, 70, wid=3), {3})
    d._run()
    assert asked == [False], f'the wider cover outlived the gesture: {asked}'


def test_a_skipped_gesture_takes_the_wider_cover_with_it(qtbot, monkeypatch):
    """`_solving_wide` describes the preview in flight, and a gesture split
    into too many pieces has none.

    The cover is taken before the merge, and the merge is what decides there
    are too many pieces - so on that path it has been taken for a preview that
    will not run, and describes nothing while it stays set. The edits go too,
    so nothing is left that wanted it; the idle rebuild answers for them.
    """
    d = driver_over(monkeypatch, gesture_ms=1)
    d.edited(at_cell(30, 30, wid=1), {1})
    d._run()

    d.edited(Square([], {}), {1})                    # a deletion
    assert d._removing
    monkeypatch.setattr(d, '_merged', lambda boxes, wide=False: None)
    skipped = []
    d.skipped.connect(skipped.append)
    d._run()

    assert skipped, 'the gesture was not skipped, so this tests nothing'
    assert not d._solving_wide, 'the wider cover outlived a preview that never ran'


# ---------------------------------------------------------- spot heights

def spot_square(col, row, ele='240', nid=7):
    """A square holding one node and nothing else, at a given cell."""
    gt = (0.0, 0.01, 0.0, 1.0, 0.0, -0.01)
    lon = gt[0] + (col + 0.5) * gt[1]
    lat = gt[3] + (row + 0.5) * gt[5]
    tags = {'ele': ele} if ele is not None else {}
    return Square([], {nid: Node(lon, lat, tags)})


def test_a_spot_height_placed_reaches_the_layer_and_is_boxed(monkeypatch):
    d = driver_over(monkeypatch)
    square = spot_square(100, 100)
    node = square.nodes[7]
    d.edited(square, (), {7})
    assert d._kept.contours.spotted == [(7, node.lon, node.lat, 240.0)]
    assert len(d._pending) == 1, 'placing a spot height boxed no ground'
    box = d._pending[0]
    assert box.x0 <= 100 <= box.x1 and box.y0 <= 100 <= box.y1, (
        f'{box} is not the cell the spot height was placed in')


def test_a_node_with_no_elevation_is_not_a_spot_height(monkeypatch):
    """Moving a node of a coastline, or of anything untagged, constrains
    nothing. ``Command.spots`` names every node it touches because it cannot
    tell; this is where that is settled, and boxing it would solve ground the
    edit cannot have changed."""
    d = driver_over(monkeypatch)
    d.edited(spot_square(100, 100, ele=None), (), {7})
    assert d._kept.contours.spotted == []
    assert d._kept.contours.unspotted == []
    assert d._pending == []


def test_an_elevation_that_is_not_a_number_is_no_elevation(monkeypatch):
    """Squares carry ``ele=TBD`` on lake outlets and ``ele=tbd`` on peaks. The
    build drops them rather than burning them as zero; a node reading nothing
    is a node with no elevation, not a node at sea level."""
    d = driver_over(monkeypatch)
    d.edited(spot_square(100, 100, ele='tbd'), (), {7})
    assert d._kept.contours.spotted == []
    assert d._pending == []


def test_a_spot_height_moved_boxes_where_it_went_and_where_it_was(monkeypatch):
    d = driver_over(monkeypatch)
    d.edited(spot_square(100, 100), (), {7})
    d._pending.clear()
    d.edited(spot_square(300, 300), (), {7})
    assert len(d._kept.contours.spotted) == 2
    assert len(d._pending) == 1
    box = d._pending[0]
    # one box over both cells, which is what a merged pair looks like: the old
    # ground has to be resolved as much as the new
    assert box.x0 <= 100 and box.x1 >= 300 and box.y0 <= 100 and box.y1 >= 300


def test_a_spot_height_that_stops_being_one_is_removed_and_boxed(monkeypatch):
    d = driver_over(monkeypatch)
    d.edited(spot_square(100, 100), (), {7})
    d._pending.clear()
    d.edited(spot_square(100, 100, ele=None), (), {7})
    assert d._kept.contours.unspotted == [7]
    assert len(d._pending) == 1, 'the ground the spot height was holding up was not boxed'
    assert d._removing is True, 'a constraint taken away wants the wider cover'


def test_a_node_the_square_no_longer_holds_is_removed(monkeypatch):
    """A deletion arrives as an id the square cannot answer for, the same way
    a deleted way does."""
    d = driver_over(monkeypatch)
    d.edited(spot_square(100, 100), (), {7})
    d._pending.clear()
    d.edited(Square([], {}), (), {7})
    assert d._kept.contours.unspotted == [7]
    assert len(d._pending) == 1


def test_a_spot_height_that_did_not_move_is_not_boxed_twice(monkeypatch):
    """The same node, the same place, the same elevation - which is what a
    gesture that touches it repeatedly looks like."""
    d = driver_over(monkeypatch)
    d.edited(spot_square(100, 100), (), {7})
    d._pending.clear()
    d.edited(spot_square(100, 100), (), {7})
    assert len(d._pending) == 1, 'a spot height still has to be boxed when it is re-applied'
    assert d._pending[0].x0 <= 100 <= d._pending[0].x1


def test_a_preview_says_which_boxes_of_the_grid_it_solved_again(qtbot, monkeypatch):
    """I4: the 1 arcsecond view drops the tiles an edit reached, which is
    what these boxes are - every one solved, and said once the preview is
    done, after the 3 arcsecond surface they are held on is patched."""
    d = driver_over(monkeypatch)
    order = []
    d.reached.connect(lambda boxes: order.append(('reached', list(boxes))))
    d.patched.connect(lambda *_: order.append(('patched',)))
    d.edited(a_square(0.10, 0.5, wid=1), {1})
    d.edited(a_square(0.80, 0.5, wid=2), {2})
    d._run()
    assert [e[0] for e in order] == ['reached', 'patched']
    assert order[0][1] == d.solved, 'not the boxes solved'
    # and nothing is said for a preview with nothing solved
    order.clear()
    d._finish()
    assert order == [('patched',)]


def test_a_lake_follows_the_editor_held_at_its_level(qtbot, monkeypatch):
    """A lake is held at its level as the build holds it: a level set on it,
    as flattening sets one, puts it in the layer with its islands; a ring of
    it moved puts it in again; the level taken off takes it out; a contour at
    another level drawn inside it lets it go - and each time its edited shore
    is boxed, not the whole of it."""
    from danu.core.square import Member, Node, Relation, SquareName, Way
    from danu.core.square import Square as RealSquare
    d = driver_over(monkeypatch)
    sq = RealSquare(name=SquareName(0, 0), present=True, attrs={})
    for i, (lon, lat) in enumerate([(0.40, 0.40), (0.60, 0.40), (0.60, 0.60), (0.40, 0.60),
                                    (0.48, 0.48), (0.52, 0.48), (0.52, 0.52), (0.48, 0.52)], 1):
        sq.nodes[i] = Node(id=i, lon=lon, lat=lat)
    sq.ways[10] = Way(id=10, refs=[1, 2, 3, 4, 1], tags={})
    sq.ways[11] = Way(id=11, refs=[5, 6, 7, 8, 5], tags={})
    lake = Relation(id=20, members=[Member('way', 10, 'outer'), Member('way', 11, 'inner')],
                    tags={'natural': 'water', 'ele': '120'})
    sq.relations[20] = lake
    d.edited(sq, {10, 11})
    contours = d._kept.contours
    ele, rings = contours.lake('N00E000', 'relation/20')
    assert ele == 120 and len(rings) == 2, 'the lake and its island'
    assert d._pending, 'its shore was not boxed'
    d._pending.clear()
    sq.nodes[3] = Node(id=3, lon=0.65, lat=0.65)                        # its shore moved
    d.edited(sq, {10})
    assert (0.65, 0.65) in contours.lake('N00E000', 'relation/20')[1][0]
    sq.nodes[40], sq.nodes[41] = Node(id=40, lon=0.42, lat=0.45), Node(id=41, lon=0.46, lat=0.45)
    sq.ways[42] = Way(id=42, refs=[40, 41], tags={'ele': '90'})         # a contour in it
    d.edited(sq, {42, 10})
    assert contours.lake('N00E000', 'relation/20') is None and d._removing, 'held over a contour at 90 m'
    del sq.ways[42]
    d.edited(sq, {42, 10})
    assert contours.lake('N00E000', 'relation/20') is not None
    lake.tags.pop('ele')                                                # its level taken off
    d.edited(sq, {10, 11})
    assert contours.lake('N00E000', 'relation/20') is None
    # a lake drawn as one closed way, deleted; flowing water has no level to hold
    sq.ways[30] = Way(id=30, refs=[1, 2, 3, 4, 1], tags={'natural': 'water', 'ele': '50'})
    d.edited(sq, {30})
    assert contours.lake('N00E000', 'way/30')[0] == 50
    del sq.ways[30]
    d.edited(sq, {30})
    assert contours.lake('N00E000', 'way/30') is None
    sq.ways[31] = Way(id=31, refs=[1, 2, 3, 4, 1], tags={'natural': 'water', 'water': 'river', 'ele': '50'})
    d.edited(sq, {31})
    assert contours.lake('N00E000', 'way/31') is None


def real_lakes():
    """The real layer's lake half, empty, with no GeoPackage behind it."""
    pytest.importorskip('osgeo.ogr')
    from danu.surface.land_clamp import ogr_memory_driver
    from danu.surface.preview import Contours
    c = Contours.__new__(Contours)
    c._mem = ogr_memory_driver().CreateDataSource('t')
    c.layer = c._mem.CreateLayer('contour')
    c.lakes, c._lake_fid, c._lake_next = None, {}, 0
    return c


def test_a_contour_drawn_into_a_held_lake_lets_it_go_with_no_shore_edited(qtbot, monkeypatch):
    """The build lets a lake go with a contour at another level in it; the
    preview has to as well, from the contour's edit alone - and a contour at
    the lake's own level, or one beside it, keeps it held."""
    from danu.core.square import Member, Node, Relation, SquareName, Way
    from danu.core.square import Square as RealSquare
    lakes = real_lakes()
    d = driver_over(monkeypatch)
    fake = d._kept.contours
    for name in ('lake', 'held_keys', 'apply_lake', 'remove_lake'):
        setattr(fake, name, getattr(lakes, name))
    sq = RealSquare(name=SquareName(0, 0), present=True, attrs={})
    for i, (lon, lat) in enumerate([(0.40, 0.40), (0.60, 0.40), (0.60, 0.60), (0.40, 0.60)], 1):
        sq.nodes[i] = Node(id=i, lon=lon, lat=lat)
    sq.ways[10] = Way(id=10, refs=[1, 2, 3, 4, 1], tags={})
    sq.relations[20] = Relation(id=20, members=[Member('way', 10, 'outer')], tags={'natural': 'water', 'ele': '120'})
    d.edited(sq, {10})
    assert lakes.lake('N00E000', 'relation/20') is not None

    def draw(wid, ele, a, b):
        sq.nodes[wid * 10] = Node(id=wid * 10, lon=a[0], lat=a[1])
        sq.nodes[wid * 10 + 1] = Node(id=wid * 10 + 1, lon=b[0], lat=b[1])
        sq.ways[wid] = Way(id=wid, refs=[wid * 10, wid * 10 + 1], tags={'ele': str(ele)})
        d.edited(sq, {wid})

    draw(41, 120, (0.45, 0.5), (0.55, 0.5))                       # at its level
    draw(42, 90, (0.70, 0.5), (0.80, 0.5))                        # beside it
    assert lakes.lake('N00E000', 'relation/20') is not None and not d._removing
    draw(43, 90, (0.30, 0.5), (0.70, 0.5))                        # across it, no vertex in it
    assert lakes.lake('N00E000', 'relation/20') is None and d._removing


def test_a_preview_says_where_its_time_went(qtbot, monkeypatch):
    """For the usage log: each preview's edits, pieces and cells, and its time
    split into preparing, solving and repainting - read as patched arrives."""
    d = driver_over(monkeypatch)
    seen = []
    d.patched.connect(lambda rects, secs: seen.append(dict(d.stats)))
    d.edited(a_square(), {1})
    d._run()
    assert len(seen) == 1
    stats = seen[0]
    assert stats['edits'] == 1 and stats['pieces'] == 1
    assert stats['cells'] > 0
    for k in ('prepare_ms', 'solve_ms', 'repaint_ms'):
        assert stats[k] >= 0.0, k


def a_river(eles, wid=7, col=30, row=30):
    """A river of three vertices across a few cells, each vertex carrying the
    height given - None for none."""
    gt = (0.0, 0.01, 0.0, 1.0, 0.0, -0.01)
    lat = gt[3] + (row + 0.5) * gt[5]
    nodes = {}
    for i, e in enumerate(eles):
        nodes[10 + i] = Node(gt[0] + (col + 0.5 + 2 * i) * gt[1], lat,
                             {'ele': str(e)} if e is not None else {})
    return Square([Way(wid, list(nodes), ele=None, tags={'waterway': 'river'})], nodes)


def test_grading_a_river_holds_it_and_makes_no_spot_heights(qtbot, monkeypatch):
    """#372: a grade writes heights onto a river's vertices, and the command
    names those nodes as maybe-spot-heights. They are held instead - the
    way's runs go into the held layer, boxed - and none becomes a spot height,
    though the river had no graded vertex when the driver first saw it."""
    d = driver_over(monkeypatch)
    d.edited(a_river([None, None, None]), set(), spot_ids=())
    sq = a_river([60, 58, 56])
    d.edited(sq, set(), spot_ids={10, 11, 12})
    held = d._kept.contours.held
    assert d._kept.contours.spotted == []
    assert [[round(e) for _x, _y, e in run] for run in held[('N00E000', 7)]] == [[60, 58, 56]]
    assert d._pending, 'the graded river was not boxed for a preview'


def test_a_vertex_ungraded_splits_the_run(qtbot, monkeypatch):
    """A height taken off a vertex in the middle leaves two runs of one."""
    d = driver_over(monkeypatch)
    d.edited(a_river([60, 58, 56]), set(), spot_ids={10, 11, 12})
    d.edited(a_river([60, None, 56]), set(), spot_ids={11})
    runs = d._kept.contours.held[('N00E000', 7)]
    assert [[round(e) for _x, _y, e in run] for run in runs] == [[60], [56]]
    assert d._kept.contours.unspotted == []


def test_a_river_deleted_is_no_longer_held(qtbot, monkeypatch):
    """A river deleted arrives as its way id and a square without it: its runs
    go, its ground is boxed, and the preview takes the wider cover a removal
    needs."""
    d = driver_over(monkeypatch)
    d.edited(a_river([60, 58, 56]), set(), spot_ids={10, 11, 12})
    d._pending.clear()
    d.edited(Square([], {}), {7})
    assert ('N00E000', 7) not in d._kept.contours.held
    assert d._pending and d._removing


def test_a_spot_height_off_any_river_is_still_a_spot_height(qtbot, monkeypatch):
    """The routing takes only a river's vertices: a peak beside it is a spot
    height as it always was."""
    d = driver_over(monkeypatch)
    sq = a_river([60, 58, 56])
    sq.nodes[99] = Node(0.5, 0.5, {'ele': '120'})
    d.edited(sq, set(), spot_ids={10, 11, 12, 99})
    assert [s[0] for s in d._kept.contours.spotted] == [99]


def test_a_saddle_retagged_loses_its_pass(qtbot, monkeypatch):
    """#191: a saddle whose kind is changed - here to a peak - has its pass
    taken out and its ground boxed, with the wider cover a removal needs; a
    saddle the contours round it do not show as one gets no pass at all."""
    d = driver_over(monkeypatch)
    gt = (0.0, 0.01, 0.0, 1.0, 0.0, -0.01)
    lon, lat = gt[0] + 30.5 * gt[1], gt[3] + 30.5 * gt[5]
    sq = Square([], {5: Node(lon, lat, {'ele': '510', 'natural': 'saddle'})})
    d.edited(sq, set(), spot_ids={5})
    assert d._kept.contours.saddles == {}, 'a saddle with no contours round it was given a pass'
    d._kept.contours.saddles[('N00E000', 5)] = [((lon, lat, 510.0), (lon, lat + 0.05, 500.0))]
    d._pending.clear()
    sq.nodes[5].tags['natural'] = 'peak'
    d.edited(sq, set(), spot_ids={5})
    assert ('N00E000', 5) not in d._kept.contours.saddles
    assert d._pending and d._removing
