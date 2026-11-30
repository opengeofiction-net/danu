"""Labels (#207): the distance from the last node, written by the pointer
while drawing point by point; and, for it, the rings' distances and the
contours' elevations, a size and a box behind the text in Preferences."""

import math

import pytest

pytest.importorskip('PySide6')
from PySide6.QtCore import QEvent, QPoint, Qt

from danu.core.profile import M_PER_DEG
from danu.ui import labels
from danu.ui import mercator as m
from danu.ui.settings import Settings

from .test_tools import click, mouse


def move_by(w, dx, dy):
    """The pointer moved from the middle of the view, no button down."""
    pos = w.map.viewport().rect().center() + QPoint(dx, dy)
    w.map.mouseMoveEvent(mouse(w, QEvent.Type.MouseMove, pos, Qt.MouseButton.NoButton, Qt.MouseButton.NoButton))
    return pos


def region(w, box):
    """The drawing distance's box, in the viewport's pixels."""
    t = w.map.viewportTransform()
    return t.mapRect(box).toAlignedRect()


def dark(img, rect):
    n = 0
    for y in range(max(rect.top(), 0), min(rect.bottom(), img.height() - 1) + 1):
        for x in range(max(rect.left(), 0), min(rect.right(), img.width() - 1) + 1):
            c = img.pixelColor(x, y)
            n += c.red() < 90 and c.green() < 90 and c.blue() < 90
    return n


# ------------------------------------------------------------- settings
def test_each_kind_has_a_default_and_is_kept(tmp_path):
    s = Settings(tmp_path / 'danu.ini')
    assert s.label_style('contours') == labels.LabelStyle(9, False)
    assert s.label_style('rings') == labels.LabelStyle(8, False)
    assert s.label_style('distance') == labels.LabelStyle(9, True)
    s.set_label_style('rings', labels.LabelStyle(14, True))
    again = Settings(tmp_path / 'danu.ini')
    assert again.label_style('rings') == labels.LabelStyle(14, True)
    again.q.setValue('labels/contours_pt', 200)
    again.q.setValue('labels/distance_pt', 'big')
    assert again.label_style('contours').pt == labels.PT_MAX
    assert again.label_style('distance').pt == 9, 'nonsense: the default'


def test_the_preferences_labels_tab_writes_them_and_the_window_uses_them(window):
    from danu.ui.preferences import PreferencesDialog
    w = window
    dlg = PreferencesDialog(w.settings, w.action_labels(), w)
    assert [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())] == ['General', 'Keys', 'Labels', 'Servers']
    pt, box = dlg.label_rows['contours']
    pt.setValue(13)
    box.setChecked(True)
    dlg.label_rows['distance'][1].setChecked(False)
    dlg.accept()
    w.apply_settings()
    assert w.contours.label_style == labels.LabelStyle(13, True)
    assert w.editor.distance_style == labels.LabelStyle(9, False)
    assert w.rings.label_style == labels.LabelStyle(8, False)


def test_the_window_starts_with_them(qtbot, tmp_path):
    from danu.ui.app import MainWindow
    from danu.ui.config import load_layers
    s = Settings(tmp_path / 'danu.ini')
    s.set_label_style('rings', labels.LabelStyle(11, True))
    w = MainWindow(load_layers(), cache_dir=None, settings=s)
    qtbot.addWidget(w)
    w.prompt_on_close = False
    assert w.rings.label_style == labels.LabelStyle(11, True)


# ------------------------------------------------------------- drawing
def test_drawing_point_by_point_says_how_far_from_the_last_node(window):
    w = window
    w.edit_actions['tool.draw'].trigger()
    assert w.editor.drawing_distance() is None, 'nothing placed yet'
    click(w, 126.5, -23.85)
    move_by(w, 0, 0)
    text, _ = w.editor.drawing_distance()
    assert text == '0 m'
    move_by(w, 0, 40)                                  # forty pixels south
    text, (x, y) = w.editor.drawing_distance()
    _, lat = m.scene_to_lonlat(x, y)
    _, lat0 = m.scene_to_lonlat(*w.editor._anchor())   # where the click landed: a pixel is some 35 m
    want = (lat0 - lat) * M_PER_DEG
    got = float(text.replace(',', '').split()[0]) * (1000 if text.endswith('km') else 1)
    assert got == pytest.approx(want, rel=0.01, abs=1), (text, want)
    w.edit_actions['tool.select'].trigger()
    assert w.editor.drawing_distance() is None


def test_the_distance_is_written_beside_the_pointer(window, qtbot):
    w = window
    w.edit_actions['tool.draw'].trigger()
    click(w, 126.5, -23.85)
    move_by(w, 60, 30)
    written = w.editor.drawing_distance()
    box = w.editor.overlay._distance_box(written, w.map.transform().m11())
    r = region(w, box)
    w.map.viewport().repaint()
    img = w.map.viewport().grab().toImage()
    assert dark(img, r) > 15, 'the text is drawn where its box says'
    pointer = w.map.viewport().rect().center() + QPoint(60, 30)
    assert r.left() > pointer.x() and r.top() > pointer.y(), 'below and to the right of the pointer'


def test_the_box_behind_the_distance_follows_the_setting(window):
    w = window
    w.edit_actions['tool.draw'].trigger()
    click(w, 126.5, -23.85)
    move_by(w, 60, 30)
    box = w.editor.overlay._distance_box(w.editor.drawing_distance(), w.map.transform().m11())
    r = region(w, box)
    shots = {}
    for on in (True, False):
        w.editor.distance_style = labels.LabelStyle(9, on)
        w.map.viewport().repaint()
        shots[on] = w.map.viewport().grab().toImage().copy(r)
    assert shots[True] != shots[False]


def test_a_bigger_distance_takes_more_room(window):
    w = window
    w.edit_actions['tool.draw'].trigger()
    click(w, 126.5, -23.85)
    move_by(w, 60, 30)
    written = w.editor.drawing_distance()
    scale = w.map.transform().m11()
    small = w.editor.overlay._distance_box(written, scale)
    w.editor.distance_style = labels.LabelStyle(18, True)
    big = w.editor.overlay._distance_box(written, scale)
    # twice the points; less than twice the room, by the fixed padding and the
    # platform's font metrics - macOS gave 1.6 wide where Linux gives 1.8
    assert big.width() > 1.3 * small.width() and big.height() > 1.3 * small.height()


# ------------------------------------------------------------- the others
def test_contour_labels_take_the_size_and_the_box(window):
    """The ten-metre square at z14, where its labels are written: a box
    and a bigger size each change what is drawn."""
    w = window
    w.map.set_zoom(14)
    w.map.center_on_lonlat(126.5, -23.7)
    shots = []
    for style in (labels.LabelStyle(9, False), labels.LabelStyle(9, True), labels.LabelStyle(16, False)):
        w.contours.label_style = style
        w.map.viewport().repaint()
        shots.append(w.map.viewport().grab().toImage())
    assert w.contours.drawn_labels > 0
    assert shots[0] != shots[1] and shots[0] != shots[2]


def test_ring_labels_take_the_size(window, qtbot):
    pytest.importorskip('osgeo.gdal')            # the rings are traced by GDAL; the ui job has none
    from danu.core import edits
    from danu.core.square import SquareName
    from danu.ui.tools import Selection
    w = window
    w.edit_actions['view.rings'].setChecked(True)
    w.map.center_on_lonlat(126.5, -23.55)
    sq = w.working_set.squares[SquareName(126, -24)]
    nid = edits.IdAllocator(sq).take()
    w.editor.do(sq, edits.AddNode(nid, (126.5, -23.55), {'ele': '120', 'natural': 'peak'}))
    w.editor.selection = Selection(sq, None, nid)
    qtbot.waitUntil(lambda: w.rings.shown, timeout=2000)
    w.map.viewport().repaint()
    qtbot.waitUntil(lambda: w.rings.settled and w.rings._traced is not None, timeout=5000)
    shots = []
    for style in (labels.LabelStyle(8, False), labels.LabelStyle(8, True), labels.LabelStyle(16, False)):
        w.rings.label_style = style
        w.map.viewport().repaint()
        shots.append(w.map.viewport().grab().toImage())
    assert shots[0] != shots[1] and shots[0] != shots[2]


def test_the_metres_are_written_as_measure_writes_them():
    from danu.ui import measure
    assert measure.metres is labels.metres
    assert labels.metres(430.4) == '430 m' and labels.metres(1250) == '1.25 km'
    assert math.isclose(float(labels.metres(12345).split()[0].replace(',', '')), 12.35)
