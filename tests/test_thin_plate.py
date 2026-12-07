"""isofill's thin plate with the contour lines (#408), as danu drives it: the
lines read from a build's GeoPackage, the library and the binary agreeing to
the bit - in core and out of it - the clamp keeping what the lines moved, and
what the plate is reckoned to cost."""

import dataclasses
import shutil

import numpy as np
import pytest

pytest.importorskip('osgeo')
from osgeo import gdal, ogr

from danu.surface import NODATA, build, isofill_lib, params, plate_lines

gdal.UseExceptions()
ogr.UseExceptions()

# a raster of C x R cells of 1/1200 degree, its top left at (10, 20)
C, R, RES = 120, 90, 1 / 1200
GT = (10.0, RES, 0.0, 20.0, 0.0, -RES)


def _plane(x, y):
    """The ground, x and y in cells: 2.5 m a cell east, 1.5 south."""
    return 100 + 2.5 * x + 1.5 * y


def _contours(path, levels=range(120, 600, 20)):
    """Straight contours of the plane, into a GeoPackage as the build writes
    one: layer contour, ele a string."""
    ds = ogr.GetDriverByName('GPKG').CreateDataSource(str(path))
    lyr = ds.CreateLayer('contour', None, ogr.wkbLineString)
    lyr.CreateField(ogr.FieldDefn('ele', ogr.OFTString))
    for lev in levels:
        # 2.5 x + 1.5 y = lev - 100, across the raster
        pts = []
        for x in np.linspace(-2, C + 2, 9):
            y = (lev - 100 - 2.5 * x) / 1.5
            pts.append((GT[0] + x * RES, GT[3] - y * RES))
        g = ogr.Geometry(ogr.wkbLineString)
        for px, py in pts:
            g.AddPoint_2D(px, py)
        f = ogr.Feature(lyr.GetLayerDefn())
        f.SetField('ele', str(lev))
        f.SetGeometry(g)
        lyr.CreateFeature(f)
    ds = None
    return path


def _burn(gpkg, path):
    """The constraints as the build burns them: Int16, ele, not all touched."""
    ds = gdal.GetDriverByName('GTiff').Create(str(path), C, R, 1, gdal.GDT_Int16)
    ds.SetGeoTransform(GT)
    ds.GetRasterBand(1).SetNoDataValue(NODATA)
    ds.GetRasterBand(1).Fill(NODATA)
    gdal.Rasterize(ds, str(gpkg), options=gdal.RasterizeOptions(layers=['contour'], attribute='ele',
                                                                 allTouched=False))
    a = ds.GetRasterBand(1).ReadAsArray()
    ds = None
    return a


def _write(path, arr, dtype, nodata=None):
    ds = gdal.GetDriverByName('GTiff').Create(str(path), arr.shape[1], arr.shape[0], 1, dtype)
    ds.SetGeoTransform(GT)
    if nodata is not None:
        ds.GetRasterBand(1).SetNoDataValue(nodata)
    ds.GetRasterBand(1).WriteArray(arr)
    ds = None
    return path


def _lib():
    try:
        lib = isofill_lib.Isofill.load()
    except isofill_lib.IsofillError as e:
        pytest.skip(f'no libisofill {isofill_lib.EXPECTED_VERSION}: {e}')
    return lib


def _on(p=None):
    return dataclasses.replace(p or params.load(), plate=True)


def test_the_lines_come_out_in_cells_with_the_burns_levels(tmp_path):
    """Every line part with a number for ele, in the raster's cells, its level
    rounded as GDAL rounds it into the Int16 constraints."""
    path = tmp_path / 't.gpkg'
    ds = ogr.GetDriverByName('GPKG').CreateDataSource(str(path))
    lyr = ds.CreateLayer('contour', None, ogr.wkbUnknown)
    lyr.CreateField(ogr.FieldDefn('ele', ogr.OFTString))
    for ele, wkt in [('100', 'LINESTRING (0 0, 1 1, 2 0)'), ('200.6', 'LINESTRING Z (0 0 5, 3 3 5)'),
                     ('x', 'LINESTRING (0 0, 1 1)'), ('300', 'MULTILINESTRING ((0 0, 1 0), (2 2, 3 3, 4 4))'),
                     ('400', 'POINT (1 1)'), ('500', 'LINESTRING (1 1)')]:
        f = ogr.Feature(lyr.GetLayerDefn())
        f.SetField('ele', ele)
        f.SetGeometry(ogr.CreateGeometryFromWkt(wkt))
        lyr.CreateFeature(f)
    ds = None
    got = plate_lines.read(path, (0, 0.5, 0, 4, 0, -0.5))
    assert got.points.tolist() == [3, 2, 2, 3]
    assert got.level.tolist() == [100, 201, 300, 300]
    assert got.xy.reshape(-1, 2).tolist() == [[0, 8], [2, 6], [4, 8], [0, 8], [6, 2],
                                              [0, 8], [2, 8], [4, 4], [6, 2], [8, 0]]


def test_no_layer_is_no_lines(tmp_path):
    path = tmp_path / 'e.gpkg'
    ds = ogr.GetDriverByName('GPKG').CreateDataSource(str(path))
    ds.CreateLayer('spot', None, ogr.wkbPoint)
    ds = None
    assert len(plate_lines.read(path, GT)) == 0


def test_the_band_is_metres_as_the_radius_is():
    p = params.load()
    assert p.with_arcsec(1).plate_band == 8
    assert p.with_arcsec(3).plate_band == 3


def test_the_lines_take_the_staircase_out_of_a_plane(tmp_path):
    """A plane burned as contours: the plate alone keeps every contour cell
    at its level, half a cell off the line; with the lines it comes near the
    plane."""
    lib = _lib()
    gpkg = _contours(tmp_path / 'c.gpkg')
    cons = _burn(gpkg, tmp_path / 'c.tif').astype(np.float32)
    p = params.load().with_arcsec(3)
    plate = isofill_lib.Plate.of(_on(p))
    lines = plate_lines.read(gpkg, GT)
    bare, _ = lib.run(cons, p, nodata=NODATA, edge_void=False, plate=plate)
    lined, _ = lib.run(cons, p, nodata=NODATA, edge_void=False, plate=plate, lines=lines)
    ys, xs = np.mgrid[0:R, 0:C]
    truth = _plane(xs + 0.5, ys + 0.5)
    inner = (slice(10, R - 10), slice(10, C - 10))
    rms = lambda s: float(np.sqrt(np.mean((s[inner] - truth[inner]) ** 2)))  # noqa: E731
    assert rms(lined) < 0.3 * rms(bare), (rms(bare), rms(lined))


@pytest.mark.skipif(shutil.which('isofill') is None, reason='isofill not on PATH')
@pytest.mark.parametrize('budget', [4096, 0.01], ids=['in core', 'out of core'])
def test_the_library_and_the_binary_agree_with_the_plate_and_its_lines(tmp_path, budget):
    """The binary reads the lines from the GeoPackage itself; the library is
    handed them by plate_lines. The same surface, to the bit - and from the
    binary above its budget too, where the second pass and the plate keep
    their arrays in files (isofill 0.17.0; before, it refused the plate)."""
    lib = _lib()
    if isofill_lib.binary_version('isofill') != lib.version:
        pytest.skip('the isofill on PATH is not the library\'s version')
    gpkg = _contours(tmp_path / 'c.gpkg')
    cons_tif = tmp_path / 'c.tif'
    cons = _burn(gpkg, cons_tif)
    _write(cons_tif, cons, gdal.GDT_Int16, NODATA)
    mask = _write(tmp_path / 'm.tif', np.ones((R, C), np.uint8), gdal.GDT_Byte)
    p = _on(params.load().with_arcsec(3))
    ds = gdal.Open(str(cons_tif))
    via_lib = build._interpolate_library(lib, ds, cons_tif, mask, None, p, tmp_path / 'lib.tif',
                                         lambda *a: None, lines=gpkg)
    logged = []
    via_bin = build._interpolate_binary(cons_tif, mask, None, p, tmp_path / 'bin.tif', 'isofill',
                                        log=logged.append, budget=budget, lines=gpkg)
    assert any('thin plate' in m for m in logged)
    a = gdal.Open(str(via_lib)).ReadAsArray()
    b = gdal.Open(str(via_bin)).ReadAsArray()
    assert np.array_equal(a, b)
    # and the plate did something: not the plain fill
    plain = build._interpolate_library(lib, gdal.Open(str(cons_tif)), cons_tif, mask, None,
                                       params.load().with_arcsec(3), tmp_path / 'plain.tif', lambda *a: None)
    assert not np.array_equal(a, gdal.Open(str(plain)).ReadAsArray())


def test_the_plate_is_reckoned_for_the_tiles_it_can_write(tmp_path):
    """Six floats a cell only within two tiles of a value: a raster of 20 by
    10 tiles with one contour cell is reckoned 25 tiles of vectors, not 200 -
    and every tile, without the scan, where that fits the budget anyway."""
    lib = _lib()
    t = isofill_lib.PLATE_TILE
    cols, rows = 20 * t, 10 * t
    cons = np.full((rows, cols), NODATA, np.int16)
    cons[4 * t + 10, 7 * t + 3] = 120
    path = _write(tmp_path / 'c.tif', cons, gdal.GDT_Int16, NODATA)
    ds = gdal.Open(str(path))
    every = lib.plate_mb(cols, rows)
    base = cols * rows * (1 + 8 / 3) / (1024 * 1024)
    assert every == pytest.approx(base + cols * rows * 24 / (1024 * 1024))
    one = base + 25 * t * t * 24 / (1024 * 1024)
    assert build._plate_mb(lib, ds, None) == pytest.approx(one)
    # a held value counts as a constraint does: a second patch of 9 at the corner
    held = np.full((rows, cols), np.nan, np.float32)
    held[1, 1] = 50.0
    hp = _write(tmp_path / 'h.tif', held, gdal.GDT_Float32, None)
    assert build._plate_mb(lib, ds, hp) == pytest.approx(base + (25 + 9) * t * t * 24 / (1024 * 1024))
    # what the library is charged: isofill's peak, the cache, the margin; the
    # plate's every tile where it fits, its scanned tiles where it does not
    layers = isofill_lib.MB_MASK | isofill_lib.MB_WATER
    cache = gdal.GetCacheMax() / (1024 * 1024)
    whole = (lib.core_mb(cols, rows, layers, every) + cache) * isofill_lib.MB_MARGIN
    scanned = (lib.core_mb(cols, rows, layers, one) + cache) * isofill_lib.MB_MARGIN
    plain = (lib.core_mb(cols, rows, layers) + cache) * isofill_lib.MB_MARGIN
    assert build._core_mb(lib, ds, layers, None, False, 0) == pytest.approx(plain)
    assert build._core_mb(lib, ds, layers, None, True, whole) == pytest.approx(whole)
    assert build._core_mb(lib, ds, layers, None, True, whole - 1) == pytest.approx(scanned)


def test_the_clamp_keeps_what_the_lines_moved_and_puts_back_zero_and_lakes(tmp_path):
    """With the plate, a contour cell's value is the plate's - its level
    carried to the cell's centre - and the clamp leaves it. A contour at zero
    goes back to zero, a burned cell inside a lake to the lake's level, and
    one the surface holds further from its level than the lines move a cell
    to its level.
    Without the plate every burned cell goes back, as it always has."""
    from danu.surface.land_clamp import clamp
    rows, cols = 6, 6
    surface = np.full((rows, cols), 50, np.float32)
    cons = np.full((rows, cols), NODATA, np.int16)
    cons[1, 1], surface[1, 1] = 40, 41.5          # moved by its line
    cons[2, 2], surface[2, 2] = 0, 0.3            # a 0 m line: never moved, but the clamp lifts it to 1
    cons[3, 3], surface[3, 3] = 30, 28.0          # a lake's shore, inside the lake
    cons[5, 0], surface[5, 0] = 60, 90.0          # further than any line moves a cell
    lake = np.full((rows, cols), NODATA, np.int16)
    lake[3:5, 3:5] = 30
    gt = (10.0, 1 / 1200, 0, 20.0, 0, -1 / 1200)

    def write(name, arr, dtype, nodata=None):
        path = str(tmp_path / name)
        ds = gdal.GetDriverByName('GTiff').Create(path, cols, rows, 1, dtype)
        ds.SetGeoTransform(gt)
        if nodata is not None:
            ds.GetRasterBand(1).SetNoDataValue(nodata)
        ds.GetRasterBand(1).WriteArray(arr)
        ds = None
        return path

    s = write('rounded.tif', surface, gdal.GDT_Float32)
    c = write('cont.tif', cons, gdal.GDT_Int16, NODATA)
    lk = write('lake.tif', lake, gdal.GDT_Int16, NODATA)
    clamp(s, c, str(tmp_path / 'plate.tif'), plate=True, lake_path=lk)
    clamp(s, c, str(tmp_path / 'plain.tif'))
    got = gdal.Open(str(tmp_path / 'plate.tif')).ReadAsArray()
    was = gdal.Open(str(tmp_path / 'plain.tif')).ReadAsArray()
    assert got[1, 1] == pytest.approx(41.5, abs=0.06)
    assert got[2, 2] == 0 and got[3, 3] == 30 and got[5, 0] == 60
    assert was[1, 1] == 40 and was[2, 2] == 0 and was[3, 3] == 30


def test_the_box_clamp_follows_the_whole_clamps_rules_with_the_plate():
    """``preview.clamp_patch``, the clamp for one box, keeps what the lines
    moved and puts back zero and lakes, as ``land_clamp.clamp`` does."""
    from danu.surface.preview import clamp_patch
    surface = np.full((4, 4), 50, np.float32)
    cons = np.full((4, 4), NODATA, np.float32)
    cons[0, 0], surface[0, 0] = 40, 41.5
    cons[1, 1], surface[1, 1] = 0, 0.3
    cons[2, 2], surface[2, 2] = 30, 28.0
    lakes = np.zeros((4, 4), bool)
    lakes[2, 2] = True
    land = np.ones((4, 4), np.float32)
    got = clamp_patch(surface, cons, land, plate=True, lakes=lakes)
    assert got[0, 0] == np.float32(41.5) and got[1, 1] == 0 and got[2, 2] == 30
    was = clamp_patch(surface, cons, land)
    assert was[0, 0] == 40 and was[1, 1] == 0 and was[2, 2] == 30
