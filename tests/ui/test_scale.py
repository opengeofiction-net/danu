"""The scale bar and the kilometre grid (#207): how big things are on the
ground, measured as the profile measures it."""

import math

import pytest

pytest.importorskip('PySide6')
from PySide6.QtCore import QRectF

from danu.core.profile import seg_lengths
from danu.ui import mercator as m
from danu.ui import scale
from danu.ui.mapview import MapView


def ground(a, b):
    """Metres between two scene points, by the profile's measure."""
    return float(seg_lengths([m.scene_to_lonlat(*a), m.scene_to_lonlat(*b)])[0])


@pytest.mark.parametrize('per_px, want', [(10.0, 1000), (3.0, 200), (4.0, 500), (0.15, 20), (0.001, 1),
                                          (700.0, 50000), (14.0, 1000), (16.0, 2000)])
def test_the_length_is_one_two_or_five_and_nearest_a_hundred_pixels(per_px, want):
    assert scale.nice_metres(per_px) == want


def test_a_length_reads_in_metres_then_kilometres():
    assert [scale.label(d) for d in (5, 500, 1000, 2000, 50000, 1000000)] == \
        ['5 m', '500 m', '1 km', '2 km', '50 km', '1,000 km']


@pytest.fixture
def view(qtbot):
    v = MapView()
    v.resize(900, 600)
    qtbot.addWidget(v)
    v.show()
    qtbot.waitExposed(v)
    grid = scale.KmGrid()
    v.scene().addItem(grid)
    bar = scale.ScaleBar(v, grid)
    return v, grid, bar


@pytest.mark.parametrize('lat', [0.0, -23.6, 45.3, 64.8])
def test_the_bar_is_as_long_on_the_ground_as_it_says(view, lat):
    v, _, bar = view
    v.set_zoom(13)
    v.center_on_lonlat(126.4, lat)
    bar.follow()
    scale_ = v.transform().m11()
    c = v.mapToScene(v.viewport().rect().center())
    a, b = (c.x() - bar.px / 2 / scale_, c.y()), (c.x() + bar.px / 2 / scale_, c.y())
    assert abs(ground(a, b) / bar.metres - 1) < 0.001, (lat, bar.metres, ground(a, b))
    assert 60 < bar.px < 170
    assert bar.text == scale.label(bar.metres)


def test_the_bar_follows_the_zoom_and_sits_bottom_left(view):
    v, _, bar = view
    v.center_on_lonlat(126.4, -23.6)
    lengths = []
    for z in (9, 11, 13, 15, 17):
        v.set_zoom(z)
        lengths.append(bar.metres)
    assert lengths == sorted(lengths, reverse=True) and len(set(lengths)) == 5
    vp = v.viewport().geometry()
    assert bar.isVisible() and vp.contains(bar.geometry())
    assert bar.geometry().left() - vp.left() == scale.MARGIN
    assert vp.bottom() - bar.geometry().bottom() == scale.MARGIN
    v.resize(700, 400)
    vp2 = v.viewport().geometry()
    assert vp.bottom() != vp2.bottom() and vp2.contains(bar.geometry())
    assert vp2.bottom() - bar.geometry().bottom() == scale.MARGIN


def test_the_grid_is_off_until_asked_for(view):
    v, grid, bar = view
    v.set_zoom(12)
    v.center_on_lonlat(126.4, -23.6)
    assert not grid.isVisible() and not bar.text.startswith('grid')


def test_the_grid_is_laid_from_the_squares_corner_at_the_bars_length(view):
    """Lines through the south-west corner of the square under the middle of
    the map, each the bar's length on the ground from the next - measured
    across the square's middle, where it is true."""
    v, grid, bar = view
    v.set_zoom(12)
    v.center_on_lonlat(126.4, -23.6)
    grid.set_wanted(True)
    bar.follow()
    assert grid.isVisible() and bar.text == f'grid {scale.label(bar.metres)}'
    assert grid.spacing_m == bar.metres
    corner = m.lonlat_to_scene(126, -24)
    xs, ys = grid.lines(QRectF(corner[0] - 10, corner[1] - 5e5, 5e5, 5e5 + 10))
    assert any(abs(x - corner[0]) < 1e-6 for x in xs) and any(abs(y - corner[1]) < 1e-6 for y in ys)
    _, mid_y = m.lonlat_to_scene(126.5, -23.5)
    assert abs(ground((xs[0], mid_y), (xs[1], mid_y)) / grid.spacing_m - 1) < 0.001
    mid_x, _ = m.lonlat_to_scene(126.5, -23.5)
    ys = sorted(y for y in ys if abs(y - mid_y) < 3 * grid.step)
    assert abs(ground((mid_x, ys[0]), (mid_x, ys[1])) / grid.spacing_m - 1) < 0.01


def test_across_a_square_the_grid_is_within_a_couple_of_percent(view):
    """Laid at the square's middle, its top and bottom are where it is furthest out."""
    v, grid, bar = view
    v.set_zoom(12)
    v.center_on_lonlat(10.5, 60.5)           # high, where Mercator stretches most of anywhere mapped
    grid.set_wanted(True)
    bar.follow()
    for lat in (60.0, 61.0):
        _, y = m.lonlat_to_scene(10.5, lat)
        off = ground((m.lonlat_to_scene(10.5, lat)[0], y), (m.lonlat_to_scene(10.5, lat)[0] + grid.step, y))
        assert abs(off / grid.spacing_m - 1) < 0.02, (lat, off)


def test_the_grid_moves_to_the_square_the_map_is_centred_in(view):
    v, grid, bar = view
    v.set_zoom(12)
    v.center_on_lonlat(126.4, -23.6)
    grid.set_wanted(True)
    bar.follow()
    assert grid.origin == m.lonlat_to_scene(126, -24)
    v.center_on_lonlat(127.2, -22.4)
    assert grid.origin == m.lonlat_to_scene(127, -23)


def test_zoomed_out_the_grid_goes_and_the_bar_says_why(view):
    v, grid, bar = view
    v.center_on_lonlat(126.4, -23.6)
    grid.set_wanted(True)
    v.set_zoom(12)
    assert grid.isVisible()
    v.set_zoom(7)
    assert not grid.isVisible() and not bar.text.startswith('grid')
    assert 'grid' in bar.toolTip()
    v.set_zoom(12)
    assert grid.isVisible() and bar.text.startswith('grid')


def test_narrowed_past_the_limit_at_one_zoom_the_grid_comes_back(view, qtbot):
    """Crossing 4° with nothing else changing - not the length, not the
    square - shows and hides the grid, and the bar says so, both ways."""
    v, grid, bar = view
    v.set_zoom(8)                   # 1,400 px is 7.7° across here, 600 px 3.3°
    v.center_on_lonlat(126.5, -23.5)
    grid.set_wanted(True)
    v.resize(1400, 600)
    qtbot.waitUntil(lambda: bar.wide(), timeout=2000)
    bar.follow()
    assert not grid.isVisible() and not bar.text.startswith('grid')
    length, origin = bar.metres, grid.origin
    v.resize(600, 600)
    qtbot.waitUntil(lambda: not bar.wide(), timeout=2000)
    v.center_on_lonlat(126.5, -23.5)
    bar.follow()
    assert (bar.metres, grid.origin) == (length, origin), 'the test is of visibility alone'
    assert grid.isVisible() and bar.text.startswith('grid') and 'south-west' in bar.toolTip()
    v.resize(1400, 600)
    qtbot.waitUntil(lambda: bar.wide(), timeout=2000)
    v.center_on_lonlat(126.5, -23.5)
    bar.follow()
    assert not grid.isVisible() and not bar.text.startswith('grid') and 'grid' in bar.toolTip()


def test_a_grid_too_fine_to_draw_is_not_drawn(view):
    v, grid, _ = view
    grid.step = 1e-3
    grid.origin = (0.0, 0.0)
    xs, ys = grid.lines(QRectF(0, 0, 10, 10))
    assert len(xs) > 2000           # what paint() refuses to draw rather than hang over


def test_view_grid_in_the_window_and_on_its_key(window, qtbot):
    from danu.ui.settings import DEFAULT_KEYS

    from .conftest import menu
    a = window.edit_actions['view.grid']
    assert a in menu(window.menuBar(), 'View').actions() and a.isCheckable() and not a.isChecked()
    assert DEFAULT_KEYS['view.grid'] == 'Ctrl+G' and a.shortcut().toString() == 'Ctrl+G'
    window.map.center_on_lonlat(125.5, -23.5)
    a.trigger()
    assert window.km_grid.isVisible() and window.scale_bar.text.startswith('grid')
    a.trigger()
    assert not window.km_grid.isVisible() and not window.scale_bar.text.startswith('grid')
    assert math.isclose(window.scale_bar.metres, scale.nice_metres(
        scale.metres_per_scene_unit(window.map.center_lonlat()[1]) / window.map.transform().m11()))
