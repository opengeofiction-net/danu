"""The spot heights a paint draws are found by array, not by walking every
one of them: roantra's 40,000 were 20 ms of each paint. The same ones, in the
same order, and the arrays made again when the spot heights change."""

import numpy as np
import pytest

pytest.importorskip('PySide6')
from PySide6.QtCore import QRectF

from danu.ui import contours as C


def spot(i, x, y):
    return C.Spot(None, i, 10.0, x, y)


def brute(spots, r):
    return [s for s in spots.values() if r.left() <= s.x <= r.right() and r.top() <= s.y <= r.bottom()]


def test_the_cull_finds_what_a_scan_does_edges_included_in_order():
    layer = C.ContourLayer()
    rng = np.random.default_rng(7)
    for i, (x, y) in enumerate(rng.uniform(0, 1000, (3000, 2))):
        layer.spots[('sq', i)] = spot(i, float(x), float(y))
    layer.spots[('sq', -1)] = spot(-1, 100.0, 200.0)          # on a corner of the first
    for r in (QRectF(100, 200, 300, 150), QRectF(0, 0, 1000, 1000), QRectF(-50, -50, 10, 10)):
        assert layer._spots_in('spots', r) == brute(layer.spots, r)


def test_a_spot_height_added_moved_or_gone_is_culled_as_it_now_is():
    layer = C.ContourLayer()
    r = QRectF(0, 0, 100, 100)
    layer.spots[('sq', 1)] = spot(1, 50, 50)
    assert [s.node_id for s in layer._spots_in('spots', r)] == [1]
    layer.spots[('sq', 2)] = spot(2, 60, 60)
    layer.spots[('sq', 1)] = spot(1, 500, 500)
    assert [s.node_id for s in layer._spots_in('spots', r)] == [2]
    layer.spots.pop(('sq', 2))
    assert layer._spots_in('spots', r) == []


def test_a_new_set_of_spot_heights_is_culled_afresh():
    """``set_working_set`` makes new dicts, whose counts start again: the
    arrays go by the dict as well as its count."""
    layer = C.ContourLayer()
    r = QRectF(0, 0, 100, 100)
    layer.spots[('sq', 1)] = spot(1, 50, 50)
    assert len(layer._spots_in('spots', r)) == 1
    layer.spots = C._Counted()
    layer.spots[('sq', 9)] = spot(9, 500, 500)                # the same count as the last
    assert layer._spots_in('spots', r) == []
    layer.bare_spots[('sq', 3)] = spot(3, 10, 10)
    assert [s.node_id for s in layer._spots_in('bare_spots', r)] == [3]
