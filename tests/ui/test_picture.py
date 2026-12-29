"""Pictures under the contours (#389): read, placed, drawn, watched and
remembered - read-only, no clicks taken."""

import os

import numpy as np
import pytest

pytest.importorskip('PySide6')
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage

from danu.core import picture as pc
from danu.ui import mercator as m
from danu.ui import picture as ui_picture
from danu.ui import session
from danu.ui.picture import Pictures, PicturesChooser

from .conftest import menu

CAL = 'POSITION_X={x}\nPOSITION_Y={y}\nINITIAL_SCALE=1000\n'


def sketch(tmp_path, name='sketch.png', w=200, h=100, colour=(200, 30, 30), at=(14_000_000, -2_800_000)):
    """A plain picture with a .cal beside it: 10 ground metres a pixel, centred on ``at``."""
    image = QImage(w, h, QImage.Format.Format_RGB32)
    image.fill(QColor(*colour))
    path = tmp_path / name
    assert image.save(str(path))
    (tmp_path / (name + '.cal')).write_text(CAL.format(x=at[0], y=at[1]))
    return path


@pytest.fixture
def pictures(qapp, qtbot):
    from PySide6.QtWidgets import QGraphicsScene
    scene = QGraphicsScene()
    p = Pictures(scene)
    p.runner = lambda job: job.run()
    yield p
    p.release()


def test_a_picture_is_drawn_where_its_calibration_puts_it(pictures, tmp_path):
    path = sketch(tmp_path)
    pictures.open(path)
    (item,) = pictures.items
    loaded = item.loaded
    assert loaded.calibration.name == 'sketch.png.cal'
    for u, v in ((0, 0), (200, 100), (50, 70)):
        lon, lat = pc.lonlat(*pc.corner(loaded.placement, u, v))
        x, y = m.lonlat_to_scene(lon, lat)
        got = item.mapToScene(QPointF(u, v))
        assert (got.x(), got.y()) == pytest.approx((x, y), abs=1e-3)


def test_it_lies_over_the_tiles_and_under_the_surface_and_takes_no_clicks(pictures, tmp_path):
    pictures.open(sketch(tmp_path))
    (item,) = pictures.items
    assert 0 < item.zValue() < 50                  # the tiles from 0, the surface at 50
    assert item.acceptedMouseButtons() == Qt.MouseButton.NoButton


def test_one_without_a_calibration_is_refused_in_words(pictures, tmp_path, qtbot):
    path = sketch(tmp_path)
    (tmp_path / 'sketch.png.cal').unlink()
    with qtbot.waitSignal(pictures.failed) as said:
        pictures.open(path, asked=True)
    assert 'no calibration' in said.args[0] and said.args[1] is True
    assert pictures.items == []


def test_it_is_read_again_when_its_calibration_changes(pictures, tmp_path):
    path = sketch(tmp_path)
    pictures.open(path)
    (item,) = pictures.items
    before = item.mapToScene(QPointF(0, 0))
    cal = tmp_path / 'sketch.png.cal'
    cal.write_text(CAL.format(x=14_010_000, y=-2_800_000))
    st = cal.stat()
    os.utime(cal, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    pictures.recheck()
    assert pictures.items == [item]
    assert item.mapToScene(QPointF(0, 0)).x() > before.x()


def test_a_picture_saved_over_is_read_again_and_unchanged_is_not(pictures, tmp_path):
    path = sketch(tmp_path)
    pictures.open(path)
    (item,) = pictures.items
    first = item.loaded
    pictures.recheck()
    assert item.loaded is first
    sketch(tmp_path, w=300)
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    pictures.recheck()
    assert item.loaded is not first and item.boundingRect().width() == 300


def test_a_big_picture_is_read_smaller_in_the_same_place(pictures, tmp_path, monkeypatch):
    monkeypatch.setattr(ui_picture, 'MAX_PIXELS', 50 * 25)
    pictures.open(sketch(tmp_path))
    (item,) = pictures.items
    assert item.boundingRect().width() == 50
    corner = item.mapToScene(QPointF(50, 25))
    lon, lat = pc.lonlat(*pc.corner(pc.from_cal(CAL.format(x=14_000_000, y=-2_800_000), 200, 100), 200, 100))
    assert (corner.x(), corner.y()) == pytest.approx(m.lonlat_to_scene(lon, lat), abs=1e-3)


def test_a_big_picture_placed_by_a_world_file_is_read_smaller_in_the_same_place(pictures, tmp_path, monkeypatch):
    monkeypatch.setattr(ui_picture, 'MAX_PIXELS', 50 * 25)
    path = sketch(tmp_path)
    (tmp_path / 'sketch.png.cal').unlink()
    (tmp_path / 'sketch.pgw').write_text('10\n0\n0\n-10\n14000005\n-2800005\n')
    pictures.open(path)
    (item,) = pictures.items
    assert item.boundingRect().width() == 50
    for u, v in ((0, 0), (50, 25)):
        got = item.mapToScene(QPointF(u, v))
        lon, lat = pc.lonlat(14_000_000 + 40 * u, -2_800_000 - 40 * v)      # 4 file pixels to one read
        assert (got.x(), got.y()) == pytest.approx(m.lonlat_to_scene(lon, lat), abs=1e-3)


def test_a_png_past_qts_allocation_limit_is_still_read_smaller(pictures, tmp_path, monkeypatch):
    """Qt decodes a PNG whole before scaling it, and refuses one over its
    allocation limit: a 19,139 x 13,825 sketch failed with "Unable to read
    image data"."""
    pytest.importorskip('osgeo')
    from PySide6.QtGui import QImageReader
    monkeypatch.setattr(ui_picture, 'MAX_PIXELS', 1024 * 1024)
    path = tmp_path / 'big.png'
    image = QImage(6000, 6000, QImage.Format.Format_RGB32)      # 137 MB decoded
    image.fill(QColor(200, 40, 40))
    assert image.save(str(path))
    path.with_suffix('.pgw').write_text('10\n0\n0\n-10\n14400005\n-3000005\n')
    before = QImageReader.allocationLimit()
    QImageReader.setAllocationLimit(64)
    try:
        loaded = ui_picture.read(path)
    finally:
        QImageReader.setAllocationLimit(before)
    top = loaded.levels[0]
    assert (top.width(), top.height()) == (1024, 1024)
    assert QColor(top.pixel(500, 500)).red() == 200
    assert pc.corner(loaded.placement, top.width(), top.height()) == pytest.approx((14460000, -3060000))


def test_an_upper_case_world_file_is_watched(tmp_path):
    path = tmp_path / 'sketch.png'
    assert tmp_path / 'sketch.PGW' in pc.watched(path)


def test_halvings_down_to_the_smallest(pictures, tmp_path):
    pictures.open(sketch(tmp_path, w=1100, h=300))
    sizes = [(i.width(), i.height()) for i in pictures.items[0].loaded.levels]
    assert sizes == [(1100, 300), (550, 150), (275, 75), (137, 37)]


def test_the_rows_show_hide_set_the_opacity_and_close(pictures, tmp_path):
    chooser = PicturesChooser(pictures)
    pictures.open(sketch(tmp_path))
    pictures.open(sketch(tmp_path, 'other.png'))
    assert [r[1].text() for r in chooser.rows] == ['sketch.png', 'other.png']
    item, box, slider, _pct, close = chooser.rows[0]
    box.setChecked(False)
    assert not item.isVisible()
    slider.setValue(25)
    assert item.opacity() == pytest.approx(0.25)
    close.click()
    assert [r[1].text() for r in chooser.rows] == ['other.png']
    assert item.scene() is None


def test_their_state_round_trips(pictures, tmp_path, qapp):
    pictures.open(sketch(tmp_path))
    pictures.set_opacity(pictures.items[0], 30)
    pictures.set_shown(pictures.items[0], False)
    state = pictures.state()
    from PySide6.QtWidgets import QGraphicsScene
    again = Pictures(QGraphicsScene())
    again.runner = lambda job: job.run()
    again.restore(state + [{'path': str(tmp_path / 'gone.png')}, {'nonsense': 1}])
    (item,) = again.items
    assert not item.isVisible() and item.opacity() == pytest.approx(0.3)


def test_the_window_opens_one_remembers_it_and_moves_to_it(window, tmp_path, qtbot):
    window.pictures.runner = lambda job: job.run()
    path = sketch(tmp_path)
    window.open_picture(path)
    (item,) = window.pictures.items
    view = window.map.mapToScene(window.map.viewport().rect()).boundingRect()
    assert view.contains(item.scene_centre())
    assert session.capture(window)['pictures'] == [{'path': str(path.resolve()), 'shown': True, 'opacity': 60}]
    # drawn: the map's middle is the picture's colour, a little of the map through it
    grab = window.map.viewport().grab().toImage()
    c = grab.pixelColor(grab.width() // 2, grab.height() // 2)
    assert c.red() > c.green() + 40


def test_the_layers_popup_grows_for_the_rows(window, tmp_path):
    window.pictures.runner = lambda job: job.run()
    controls = window.controls
    menu = controls.layers.menu()
    menu.aboutToShow.emit()
    before = window.pictures_chooser.sizeHint().height()
    window.open_picture(sketch(tmp_path))
    menu.aboutToShow.emit()
    assert window.pictures_chooser.sizeHint().height() > before
    assert menu.actions()[-1] is controls.pictures_held


def test_closing_a_picture_with_the_layers_popup_open_leaves_the_other_rows_shown(window, tmp_path, qtbot):
    window.pictures.runner = lambda job: job.run()
    window.show()
    menu = window.controls.layers.menu()
    for name in ('one.png', 'two.png', 'three.png'):
        window.open_picture(sketch(tmp_path, name))
    menu.popup(window.mapToGlobal(window.rect().center()))
    qtbot.waitUntil(menu.isVisible)
    chooser = window.pictures_chooser
    chooser.rows[0][4].click()
    qtbot.wait(50)
    assert menu.isVisible()
    assert [r[0].name for r in chooser.rows] == ['two.png', 'three.png']
    assert chooser.height() == chooser.sizeHint().height()
    for _, box, _, _, close in chooser.rows:
        assert box.isVisible() and close.isVisible()
        assert chooser.rect().contains(close.geometry())
    # and the last one closed leaves the hint, the menu no taller than it needs
    tall = menu.height()
    chooser.rows[0][4].click()
    chooser.rows[0][4].click()
    qtbot.wait(50)
    assert not chooser.rows and menu.height() < tall
    assert chooser.height() == chooser.sizeHint().height()
    menu.close()


def geotiff(tmp_path, epsg, gt, w=40, h=20, dtype='Byte'):
    gdal = pytest.importorskip('osgeo.gdal')
    from osgeo import osr
    gdal.UseExceptions()
    path = tmp_path / 'map.tif'
    ds = gdal.GetDriverByName('GTiff').Create(str(path), w, h, 3, getattr(gdal, f'GDT_{dtype}'))
    ds.SetGeoTransform(gt)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    ds.SetSpatialRef(srs)
    for i, v in enumerate((10, 200, 30)):
        ds.GetRasterBand(i + 1).WriteArray(np.full((h, w), v))
    ds = None
    return path


def test_a_geotiff_in_degrees_is_warped_onto_the_map(pictures, tmp_path):
    path = geotiff(tmp_path, 4326, (126.0, 0.01, 0, -23.0, 0, -0.01))
    pictures.open(path)
    (item,) = pictures.items
    assert item.loaded.calibration is None
    tl = item.mapToScene(item.boundingRect().topLeft())
    br = item.mapToScene(item.boundingRect().bottomRight())
    assert (tl.x(), tl.y()) == pytest.approx(m.lonlat_to_scene(126.0, -23.0), rel=1e-6)
    # the warp picks its own pixel size, square: the far corner within one of them
    pixel = item.transform().m11()
    assert (br.x(), br.y()) == pytest.approx(m.lonlat_to_scene(126.4, -23.2), abs=pixel)
    px = item.loaded.levels[0].pixelColor(20, 10)
    assert (px.red(), px.green(), px.blue(), px.alpha()) == (10, 200, 30, 255)


def test_a_geotiff_of_heights_is_refused(pictures, tmp_path, qtbot):
    path = geotiff(tmp_path, 3857, (14e6, 10, 0, -2.8e6, 0, -10), dtype='Float32')
    with qtbot.waitSignal(pictures.failed) as said:
        pictures.open(path)
    assert 'not an 8-bit picture' in said.args[0]


def test_open_picture_is_in_the_file_menu_and_its_refusal_said(window, tmp_path, monkeypatch):
    from danu.ui import app
    assert window.open_picture_action in menu(window.menuBar(), 'File').actions()
    said = []
    monkeypatch.setattr(app.QMessageBox, 'warning', lambda parent, title, text: said.append(text))
    window.pictures.runner = lambda job: job.run()
    bare = tmp_path / 'bare.png'
    QImage(4, 4, QImage.Format.Format_RGB32).save(str(bare))
    window.open_picture(bare)
    assert len(said) == 1 and 'no calibration' in said[0]
    # from the menu, the dialog's answer opened
    from PySide6.QtWidgets import QFileDialog
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a: (str(sketch(tmp_path)), ''))
    window.open_picture_action.trigger()
    assert [i.name for i in window.pictures.items] == ['sketch.png']


def test_the_open_picture_dialog_starts_in_the_folder_last_opened_from(window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    window.pictures.runner = lambda job: job.run()
    where = tmp_path / 'notes'
    where.mkdir()
    started = []

    def ask(parent, title, start, *a):
        started.append(start)
        return str(sketch(where)), ''
    monkeypatch.setattr(QFileDialog, 'getOpenFileName', ask)
    window.open_picture_action.trigger()
    assert started[-1] != str(where)
    # no picture left open, as after another square is opened: the folder is still the start
    window.pictures.clear()
    assert not window.pictures.items
    window.open_picture_action.trigger()
    assert started[-1] == str(where)
    # a folder since removed is not offered
    window.settings.picture_dir = tmp_path / 'gone'
    assert window.settings.picture_dir is None


def test_a_geotiff_placed_by_control_points_without_a_projection_is_refused(pictures, tmp_path, qtbot):
    gdal = pytest.importorskip('osgeo.gdal')
    gdal.UseExceptions()
    path = tmp_path / 'gcps.tif'
    ds = gdal.GetDriverByName('GTiff').Create(str(path), 10, 10, 3, gdal.GDT_Byte)
    ds.SetGCPs([gdal.GCP(126.0, -23.0, 0, 0, 0), gdal.GCP(126.1, -23.0, 0, 10, 0),
                gdal.GCP(126.0, -23.1, 0, 0, 10)], None)
    ds = None
    with qtbot.waitSignal(pictures.failed) as said:
        pictures.open(path)
    assert 'name no projection' in said.args[0]
