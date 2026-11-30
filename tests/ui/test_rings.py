"""Rings round the selection (#207, 3 of 3): circles round a spot height,
outlines round a way, the grid's spacing apart, merged where they meet."""

import math
import time

import numpy as np
import pytest

pytest.importorskip('PySide6')
pytest.importorskip('osgeo.gdal')            # the rings are traced by GDAL; the ui job has none
from PySide6.QtCore import QPointF, QRectF

from danu.core import edits
from danu.core.square import SquareName
from danu.ui import rings as R
from danu.ui.scale import metres_per_scene_unit
from danu.ui.tools import Selection

from .conftest import menu


def traced(lines=(), points=(), radii=(50.0,), region=(0, 0, 400, 400), cell=1.0):
    return R.trace([np.asarray(line, dtype=float) for line in lines], np.asarray(points, dtype=float).reshape(-1, 2),
                   list(radii), QRectF(*region), cell)


def seg_distance(p, a, b):
    p, a, b = (np.asarray(v, dtype=float) for v in (p, a, b))
    d = b - a
    s = np.clip(np.dot(p - a, d) / max(np.dot(d, d), 1e-12), 0, 1)
    return float(np.hypot(*(p - a - s * d)))


def line_distance(p, line):
    return min(seg_distance(p, a, b) for a, b in zip(line, line[1:], strict=False))


def test_a_point_gets_a_circle_at_each_radius():
    rings = traced(points=[(200, 200)], radii=[40.0, 80.0, 120.0])
    assert sorted(k for k, _ in rings) == [1, 2, 3]
    for k, pts in rings:
        r = 40.0 * k
        d = [math.hypot(x - 200, y - 200) for x, y in pts]
        assert min(d) > r - 1.5 and max(d) < r + 1.5, (k, min(d), max(d))
        angles = {round(math.degrees(math.atan2(y - 200, x - 200)) / 30) for x, y in pts}
        assert len(angles) >= 12, 'all the way round'


def test_a_line_gets_outlines_either_side_and_round_its_ends():
    line = [(100, 200), (300, 200), (300, 350)]
    rings = traced(lines=[line], radii=[30.0])
    pts = [p for _, ring in rings for p in ring]
    d = [line_distance(p, line) for p in pts]
    assert min(d) > 28.5 and max(d) < 31.5
    assert any(x < 75 for x, _ in pts) and any(y > 375 for _, y in pts)       # round both ends
    assert any(y < 175 for _, y in pts) and any(y > 225 and x < 280 for x, y in pts)   # either side


def test_where_two_would_cross_they_merge():
    """The distance from the nearer: no part of a ring is inside the other's."""
    rings = traced(points=[(150, 200), (210, 200)], radii=[50.0])
    assert len(rings) == 1
    for x, y in rings[0][1]:
        assert min(math.hypot(x - 150, y - 200), math.hypot(x - 210, y - 200)) > 48.5


def test_a_closed_way_is_ringed_inside_and_out():
    square = [(100, 100), (300, 100), (300, 300), (100, 300), (100, 100)]
    rings = traced(lines=[square], radii=[30.0])
    assert len(rings) == 2
    xs = sorted(min(x for x, _ in ring) for _, ring in rings)
    assert xs[0] == pytest.approx(70, abs=1.5) and xs[1] == pytest.approx(130, abs=1.5)


def test_the_rings_are_in_scene_units_wherever_the_region_is():
    """Cells of any size, a region anywhere: the rings come back where they are."""
    rings = traced(points=[(1e7 + 500, 2e7 + 500)], radii=[200.0], region=(1e7, 2e7, 1000, 1000), cell=4.0)
    d = [math.hypot(x - 1e7 - 500, y - 2e7 - 500) for x, y in rings[0][1]]
    assert min(d) > 195 and max(d) < 205


def test_a_long_winding_way_is_quick():
    """The path union this replaced took 96 s for one ring round 10,000
    vertices, and drawing wide pens 1 to 3 s round 2,000; the field is the
    cells, whatever is ringed."""
    rng = np.random.default_rng(0)
    ang = np.cumsum(rng.normal(0, 0.3, 10000))
    line = np.column_stack([np.cumsum(np.cos(ang)), np.cumsum(np.sin(ang))]) * 2 + 1000
    t0 = time.perf_counter()
    rings = traced(lines=[line], radii=[100, 200, 300, 400, 500], region=(0, 0, 2000, 2000), cell=2.0)
    assert time.perf_counter() - t0 < 5.0 and len(rings) >= 5      # some 0.1 s here; room for a busy runner


def test_the_spacing_is_the_bars_length_where_the_ringed_thing_is():
    src = R.Sources(points=[(1e6, 4e7)])
    step = R.step_for(1000, src)
    from danu.ui import mercator as m
    lat = m.scene_to_lonlat(1e6, 4e7)[1]
    assert step * metres_per_scene_unit(lat) == pytest.approx(1000)
    assert R.step_for(1000, R.Sources()) is None


# ------------------------------------------------------------- the window
def traced_and_grabbed(w, qtbot):
    """The view, once the rings a paint asks for have come back from the
    worker and been drawn."""
    w.map.viewport().repaint()
    qtbot.waitUntil(lambda: w.rings.settled and w.rings._traced is not None, timeout=5000)
    return w.map.viewport().grab().toImage()


@pytest.fixture
def ringing(window):
    window.edit_actions['view.rings'].setChecked(True)
    return window


def spot(w):
    """A spot height in the ten-metre square, made and selected."""
    sq = w.working_set.squares[SquareName(126, -24)]
    nid = edits.IdAllocator(sq).take()
    w.editor.do(sq, edits.AddNode(nid, (126.5, -23.55), {'ele': '120', 'natural': 'peak'}))
    w.editor.selection = Selection(sq, None, nid)
    return sq, nid


def test_view_rings_is_in_the_menu_on_its_key_and_off_at_first(window):
    from danu.ui.settings import DEFAULT_KEYS
    a = window.edit_actions['view.rings']
    assert a in menu(window.menuBar(), 'View').actions() and a.isCheckable() and not a.isChecked()
    assert DEFAULT_KEYS['view.rings'] == 'Ctrl+Shift+G'
    spot(window)
    window.update_rings()
    assert not window.rings.shown


def test_a_spot_height_selected_is_ringed_at_the_bars_length_and_drawn(ringing, qtbot):
    w = ringing
    w.map.center_on_lonlat(126.5, -23.55)
    spot(w)
    qtbot.waitUntil(lambda: w.rings.shown, timeout=2000)
    assert w.rings.metres == w.scale_bar.metres and len(w.rings.sources.points) == 1
    # on screen: the first ring the bar's length in pixels from the peak, in every direction
    img = traced_and_grabbed(w, qtbot)
    c = w.map.mapFromScene(QPointF(*w.rings.sources.points[0]))
    px = w.scale_bar.px

    def ink(x, y):
        col = img.pixelColor(int(round(x)), int(round(y)))
        return col.red() > 150 and col.blue() < 120 and col.green() < 170

    hits = sum(any(ink(c.x() + (px + e) * math.cos(a), c.y() + (px + e) * math.sin(a)) for e in (-2, -1, 0, 1, 2))
               for a in np.linspace(0, 2 * math.pi, 24, endpoint=False))
    assert hits >= 20, hits
    assert not ink(c.x() + px / 2, c.y()), 'nothing between the peak and its first ring'


def test_a_way_selected_is_ringed_and_nothing_selected_is_not(ringing, qtbot):
    w = ringing
    sq = w.working_set.squares[SquareName(126, -24)]
    way = next(v for v in sq.ways.values() if v.tags.get('ele') == '30')
    w.editor.selection = Selection(sq, way)
    qtbot.waitUntil(lambda: w.rings.shown and len(w.rings.sources.lines) == 1, timeout=2000)
    w.editor.selection = None
    qtbot.waitUntil(lambda: not w.rings.shown, timeout=2000)


def test_the_rings_follow_the_zoom_and_an_edit(ringing, qtbot):
    w = ringing
    w.map.center_on_lonlat(126.5, -23.55)
    sq, nid = spot(w)
    qtbot.waitUntil(lambda: w.rings.shown, timeout=2000)
    before = w.rings.metres
    w.map.set_zoom(w.map.zoom - 2)             # one may keep the bar's length: 5 km at z11 and z12 here
    qtbot.waitUntil(lambda: w.rings.metres == w.scale_bar.metres != before, timeout=2000)
    n = sq.nodes[nid]
    w.editor.do(sq, edits.MoveNode(nid, (n.lon, n.lat), (n.lon + 0.05, n.lat)))
    from danu.ui import mercator as m
    want = m.lonlat_to_scene(n.lon, n.lat)
    qtbot.waitUntil(lambda: w.rings.sources.points and w.rings.sources.points[0] == pytest.approx(want), timeout=2000)


def test_picked_spot_heights_get_circles_and_picked_nodes_their_ways(ringing):
    w = ringing
    sq, nid = spot(w)
    way = next(v for v in sq.ways.values() if v.tags.get('ele') == '30')
    w.editor.set_picked({sq.name: {nid, way.refs[0]}})
    src = R.sources_of(w.editor)
    assert len(src.points) == 1 and len(src.lines) == 1 and len(src.lines[0]) == len(way.refs)


def test_too_much_selected_is_not_ringed_and_says_so(ringing, monkeypatch):
    w = ringing
    monkeypatch.setattr(R, 'MOST', 0)
    spot(w)
    w.update_rings()
    assert not w.rings.shown and 'not ringed' in w.statusBar().currentMessage()


def test_the_rings_are_kept_in_the_session(ringing):
    from danu.ui import session
    assert session.capture(ringing)['rings'] is True


def test_without_gdal_the_rings_say_why(ringing, monkeypatch):
    monkeypatch.setattr(R, 'available', lambda: False)
    spot(ringing)
    ringing.update_rings()
    assert not ringing.rings.shown and 'GDAL' in ringing.statusBar().currentMessage()


def test_the_rings_are_traced_off_the_windows_thread(ringing, qtbot, monkeypatch):
    """A paint asks for the rings and returns: the trace is the worker's,
    and the map moves meanwhile."""
    import threading
    w = ringing
    w.map.center_on_lonlat(126.5, -23.55)
    go, where = threading.Event(), []
    real = R.trace

    def held(*a, **k):
        where.append(threading.current_thread())
        go.wait(5)
        return real(*a, **k)
    monkeypatch.setattr(R, 'trace', held)
    spot(w)
    qtbot.waitUntil(lambda: w.rings.shown, timeout=2000)
    w.map.viewport().repaint()
    qtbot.waitUntil(lambda: bool(where), timeout=2000)
    assert where[0] is not threading.main_thread()
    assert not w.rings.settled, 'still on its way, and the paint did not wait for it'
    go.set()
    qtbot.waitUntil(lambda: w.rings.settled and w.rings._traced is not None, timeout=5000)
    assert w.rings._traced[2], 'and drawn when it came'


def test_a_trace_for_what_was_selected_before_is_dropped(ringing, qtbot, monkeypatch):
    import threading
    w = ringing
    w.map.center_on_lonlat(126.5, -23.55)
    go = threading.Event()
    real = R.trace
    monkeypatch.setattr(R, 'trace', lambda *a, **k: (go.wait(5), real(*a, **k))[1])
    sq, nid = spot(w)
    qtbot.waitUntil(lambda: w.rings.shown, timeout=2000)
    w.map.viewport().repaint()
    qtbot.waitUntil(lambda: not w.rings.settled, timeout=2000)
    w.editor.selection = None
    qtbot.waitUntil(lambda: not w.rings.shown, timeout=2000)
    go.set()
    time.sleep(0.3)
    qtbot.wait(100)
    assert w.rings._traced is None, 'the old selection\'s rings were not taken'


def test_a_traced_ring_is_thinned_to_half_a_pixel(ringing, qtbot):
    w = ringing
    w.map.center_on_lonlat(126.5, -23.55)
    spot(w)
    qtbot.waitUntil(lambda: w.rings.shown, timeout=2000)
    traced_and_grabbed(w, qtbot)
    scale, _area, rings = w.rings._traced
    px = w.scale_bar.px
    for k, _poly, pts in rings:
        # a circle k bar-lengths round, thinned to half a pixel: a few dozen points, not a point a cell
        assert len(pts) < 2 * math.pi * k * px / R.CELL_PX / 2, (k, len(pts))
