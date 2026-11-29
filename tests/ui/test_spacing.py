"""Contour spacing (#207, 2 of 3): while drawing, how far the cursor is from
the contours a rung either side of the level being drawn, and the slope that
makes; and slope's legend read as contour spacing."""

import math
import re

import numpy as np
import pytest

pytest.importorskip('PySide6')

from danu.core import geometry
from danu.core.profile import M_PER_DEG
from danu.core.square import SquareName
from danu.surface import shade
from danu.ui import mercator as m
from danu.ui import scale
from danu.ui.elevation import ElevationControl
from danu.ui.legend import Legend
from danu.ui.mapview import MapView
from danu.ui.settings import Settings
from danu.ui.surface import SurfaceLayer, SurfacePanel

from .conftest import cursor_to
from .test_surface import synthetic


def test_the_numbers():
    assert scale.apart_m(10, 5) == pytest.approx(114.3, abs=0.05)          # the issue's own example
    assert scale.slope_degrees(10, scale.apart_m(10, 5)) == pytest.approx(5)
    assert scale.spacing_part('↓', 430, 62.0, 10) == '↓ 430 m: 62 m (9.2°)'
    assert scale.spacing_part('↑', 450, 140.0, 10) == '↑ 450 m: 140 m (4.1°)'
    assert scale.spacing_part('↑', 12.5, None, 2.5) == '↑ 12.5 m: none within 5 km'
    assert scale.spacing_part('↓', 430, 0.2, 10) == scale.spacing_part('↓', 430, 0.5, 10) == '↓ 430 m: on it'


def brute(layer, x, y, ele):
    """The nearest contour at a level by every segment there is."""
    keep = (np.abs(layer._seg_ele - ele) < 1e-6) & ~np.isnan(layer._seg_a[:, 0])
    if not keep.any():
        return math.inf
    _t, d = geometry.nearest_point_on_segments((x, y), layer._seg_a[keep], layer._seg_b[keep])
    return float(d.min())


def test_the_nearest_at_a_level_is_the_nearest_of_every_segment(window):
    """By the grid in rings outward, against a scan of them all - near
    contours and far, levels drawn and not, every radius."""
    layer = window.contours
    layer._ensure_arrays()
    levels = sorted(set(layer._seg_ele.tolist()))
    assert len(levels) > 5
    rng = np.random.default_rng(207)
    for _ in range(60):
        lon, lat = 125 + rng.random(), -24 + rng.random()
        x, y = m.lonlat_to_scene(lon, lat)
        ele = float(rng.choice(levels + [7.0]))           # 7 m: a level nothing is drawn at
        for radius in (500.0, 5000.0, 40000.0, math.inf):
            want = brute(layer, x, y, ele)
            got = layer.nearest_at_level(x, y, ele, radius)
            if want > radius:
                assert got is None, (lon, lat, ele, radius, want, got)
            else:
                assert got == pytest.approx(want, rel=1e-9), (lon, lat, ele, radius)


def test_the_nearest_is_exact_from_the_edge_of_a_cell(window):
    """The search stops once what it found is no further than the cells it
    has not looked in can be - which from a point on the far edge of its
    own cell is exactly ``k`` cells after ring ``k``. Points on the edges
    and corners of cells, against every segment."""
    layer = window.contours
    layer._ensure_arrays()
    g = layer.GRID
    levels = sorted(set(layer._seg_ele.tolist()))
    x0, y0 = m.lonlat_to_scene(125.1, -23.1)
    for i in range(40):
        cx, cy = math.floor(x0 / g) + 3 * i, math.floor(y0 / g) + 2 * i
        for fx, fy in ((0.0, 0.0), (1 - 1e-9, 0.5), (0.5, 1 - 1e-9), (1 - 1e-9, 1 - 1e-9)):
            x, y = (cx + fx) * g, (cy + fy) * g
            ele = levels[i % len(levels)]
            want = brute(layer, x, y, ele)
            got = layer.nearest_at_level(x, y, ele, 1e5)
            assert (got is None and want > 1e5) or got == pytest.approx(want, rel=1e-9), (i, fx, fy)


def test_the_nearest_follows_an_edit(window):
    """The grid is kept as edited: a 30 m contour drawn nearer is found."""
    from danu.core import edits
    layer = window.contours
    x, y = m.lonlat_to_scene(126.5, -23.72)
    before = layer.nearest_at_level(x, y, 30, 1e6)
    sq = window.working_set.squares[SquareName(126, -24)]
    alloc = edits.IdAllocator(sq)
    window.editor.do(sq, edits.AddWay(alloc.take(), [alloc.take(), alloc.take()],
                                      [(126.2, -23.715), (126.8, -23.715)], {'ele': '30'}))
    after = layer.nearest_at_level(x, y, 30, 1e6)
    assert after == pytest.approx(brute(layer, x, y, 30), rel=1e-9)
    assert after < before / 3


def status(w):
    return w._status.text()


def test_drawing_the_status_line_says_how_far_the_rungs_either_side_are(window):
    """The ten-metre square: contours at 10 to 50 m along lines of latitude
    0.1° apart. Drawing at 20 m with the cursor 0.02° south of the 30 m line,
    the 30 m is some 2.2 km off and the 10 m, 0.18° away, past 5 km."""
    w = window
    cursor_to(w, 126.5, -23.72)
    w.elevation.set(20)
    assert '↓' not in status(w), 'not drawing: nothing said'
    w.edit_actions['tool.draw'].trigger()
    text = status(w)
    assert '↓ 10 m: none within 5 km' in text, text
    got = re.search(r'↑ 30 m: ([\d,]+) m \(([\d.]+)°\)', text)
    assert got, text
    metres, deg = float(got.group(1).replace(',', '')), float(got.group(2))
    lat = w._last_cursor[1]                      # where the cursor landed: a pixel is some 35 m at z12
    assert metres == pytest.approx((-23.7 - lat) * M_PER_DEG, rel=0.002)
    assert deg == pytest.approx(math.degrees(math.atan2(10, metres)), abs=0.05)
    w.edit_actions['tool.select'].trigger()
    assert '↑' not in status(w)


def test_the_rungs_follow_the_level_being_drawn(window):
    w = window
    cursor_to(w, 126.5, -23.72)
    w.edit_actions['tool.draw'].trigger()
    w.elevation.set(40)
    text = status(w)
    assert '↓ 30 m: ' in text and '↑ 50 m: none within 5 km' in text, text
    assert 'none' not in text.split('·')[0], text       # the 30 m is near


# ------------------------------------------------------------- the legend
@pytest.fixture
def slope_legend(qtbot, tmp_path):
    view = MapView(); view.resize(600, 700); qtbot.addWidget(view); view.show(); qtbot.waitExposed(view)
    layer = SurfaceLayer(); layer.set_shaded(synthetic()); view.scene().addItem(layer)
    panel = SurfacePanel(layer); qtbot.addWidget(panel)
    elevation = ElevationControl(Settings(tmp_path / 'danu.ini'))
    legend = Legend(view, layer, panel, elevation)
    panel.mode.setCurrentText('slope')
    return legend, elevation, panel


def test_slope_reads_as_contour_spacing_at_the_ladders_step(slope_legend):
    legend, elevation, _ = slope_legend
    step = elevation.ladder.interval
    assert step and legend.step() == step
    ticks = legend.spacing_ticks()
    degs = [d for d, _, _ in ticks]
    assert degs == sorted(degs) and set(degs) <= {2.0, 5.0, 10.0, 20.0, 30.0} and max(degs) < shade.SLOPE_MAX
    assert len(ticks) >= 3
    for deg, y, text in ticks:
        assert text == f'{deg:g}° {step / math.tan(math.radians(deg)):,.0f} m'
        assert legend.y_for(deg) == y
    ys = [y for _, y, _ in ticks]
    assert all(a - b >= 14 for a, b in zip(ys, ys[1:], strict=False)), 'labels on top of each other'
    assert 'apart' in legend.toolTip()
    img = legend.grab().toImage()
    assert not img.isNull()


def test_the_spacing_follows_the_ladder(slope_legend):
    from danu.core import ladder as L
    legend, elevation, _ = slope_legend
    elevation._set_ladder(L.regular_ladder(25.0, 0.0, 1000.0))
    assert legend.step() == 25.0
    assert dict((d, s) for d, _, s in legend.spacing_ticks())[5.0] == f'5° {25 / math.tan(math.radians(5)):,.0f} m'


def test_only_slope_has_the_second_scale(slope_legend):
    legend, _, panel = slope_legend
    panel.mode.setCurrentText('relief')
    assert legend.spacing_ticks() == [] and 'apart' not in legend.toolTip()
