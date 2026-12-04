"""Terrarium tiles of the published elevation (#397)."""

import json
import math
import os
import shutil

import numpy as np
import pytest

from danu.core.square import SquareName
from danu.surface import terrarium as t

gdal = pytest.importorskip('osgeo.gdal')
gdal.UseExceptions()

CELL = 1 / 120                            # 30": small DEMs, the same tiles


def test_encode_decode_round_trip_to_the_precision():
    h = np.array([[-32.37, 0.0, 0.04, 0.06, 1.23456, 8848.86, 255.95, 256.0]])
    back = t.decode(t.encode(h))
    assert np.all(np.abs(back - h) <= t.Q / 2 + 1 / 256)
    assert back[0, 1] == 0 and back[0, 2] == 0


def test_terrarium_is_the_published_encoding():
    # Mapzen's: v = h + 32768, R = v // 256, G = v % 256, B = frac * 256
    rgb = t.encode(np.array([[0.0, 1000.5]]))
    assert rgb[:, 0, 0].tolist() == [128, 0, 0]
    assert rgb[:, 0, 1].tolist() == [131, 232, 128]


@pytest.mark.parametrize('lon, lat', [(86, 20), (0, 0), (45, -1), (-180, 60), (179, -85), (90, 84)])
def test_the_tiles_over_a_square_hold_every_pixel_it_holds(lon, lat):
    # 0, 45, 90 and -180 east are tile edges at z12: the case rounding can miss
    over = t.tiles_over(SquareName(lon, lat))
    n = 2 ** t.Z
    near = {(x + dx, y + dy) for x, y in over for dx in (-1, 0, 1) for dy in (-1, 0, 1)
            if 0 <= x + dx < n and 0 <= y + dy < n}
    for x, y in near:
        lons, lats = t.pixel_squares(t.Z, x, y)
        holds = bool(np.any(lons == lon) and np.any(lats == lat))
        if holds:
            assert (x, y) in over, (x, y)
    # and no more than a hair's width over: at most one extra column and row
    xs, ys = {x for x, _ in over}, {y for _, y in over}
    held = {(x, y) for x, y in near if np.any(t.pixel_squares(t.Z, x, y)[0] == lon)
            and np.any(t.pixel_squares(t.Z, x, y)[1] == lat)}
    assert len(xs) - len({x for x, _ in held}) <= 2 and len(ys) - len({y for _, y in held}) <= 2


def test_flat_is_what_encodes_flat():
    for v in (0.0, 0.049, 0.05, -0.05, 0.051, 0.15):
        h = np.full((2, 2), v)
        assert t.flat(h) == (not np.any(t.decode(t.encode(h))))


def test_a_malformed_state_rebuilds_everything(pub):
    t.update(pub, processes=2, report=lambda s: None)
    (pub / t.DIR / t.STATE).write_text('{"version": 1, "zones": {"west": {"dem": [1, 2]}}}')
    assert t.update(pub, processes=2, report=lambda s: None)['mode'] == 'all'


def test_tile_bounds_are_gdals_grid():
    w, s, e, n = t.bounds(12, 3035, 1811)
    assert e - w == pytest.approx(2 * t.HALF / 4096) == pytest.approx(n - s)
    assert w == pytest.approx(-t.HALF + 3035 * (e - w))


def dem(path, lon0, lat0, lon1, lat1, fn):
    nx, ny = round((lon1 - lon0) / CELL), round((lat1 - lat0) / CELL)
    lon = lon0 + (np.arange(nx) + 0.5) * CELL
    lat = lat1 - (np.arange(ny) + 0.5) * CELL
    a = fn(lon[None, :], lat[:, None]) * np.ones((ny, nx))
    path.parent.mkdir(parents=True, exist_ok=True)
    ds = gdal.GetDriverByName('GTiff').Create(str(path), nx, ny, 1, gdal.GDT_Float32)
    ds.SetGeoTransform((lon0, CELL, 0, lat1, 0, -CELL))
    ds.SetProjection('EPSG:4326')
    ds.GetRasterBand(1).WriteArray(a.astype(np.float32))
    ds = None


def zone(pub, name, squares, extent, fn):
    dem(pub / name / f'dem-{name}.tif', *extent, fn)
    d = pub / 'osm-squares' / name
    d.mkdir(parents=True, exist_ok=True)
    for sq in squares:
        (d / SquareName(*sq).filename()).write_bytes(b'')
    (d / 'EMPTY.osm.xz').write_bytes(b'')


def active(pub, *names):
    (pub / 'active-zones.txt').write_text('# test\n' + ''.join(f'{n}\n' for n in names))


@pytest.fixture
def pub(tmp_path):
    p = tmp_path / 'dem'
    # west owns 10E 0N, east 11E 0N; each DEM reaches half a degree into the
    # other's square with heights of its own, which the cut must not show
    zone(p, 'west', [(10, 0)], (10, 0, 11.5, 1), lambda lon, lat: 100 + 0 * lon)
    zone(p, 'east', [(11, 0)], (10.5, 0, 12, 1), lambda lon, lat: 300 + 50 * (lon - 11))
    active(p, 'west', 'east')
    return p


def at(pub, lon, lat, z=t.Z):
    n = 2 ** z
    fx = (lon + 180) / 360 * n
    fy = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
    x, y = int(fx), int(fy)
    h = t.read_tile(t.tile_path(pub / t.DIR, (z, x, y)))
    if h is None:
        return None
    return h[int((fy - y) * t.TILE), int((fx - x) * t.TILE)]


def tree(pub):
    root = pub / t.DIR
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob('*.png')}


def test_a_pixel_takes_the_zone_whose_square_holds_it(pub):
    t.update(pub, processes=2, report=lambda s: None)
    assert at(pub, 10.75, 0.5) == pytest.approx(100, abs=0.1)
    assert at(pub, 11.25, 0.5) == pytest.approx(312.5, abs=0.3)
    # outside both zones' squares: flat, so not written
    assert at(pub, 12.5, 0.5) is None


def test_parents_are_the_mean_of_their_children(pub):
    t.update(pub, processes=2, report=lambda s: None)
    root = pub / t.DIR
    z12 = sorted(t.existing(root))
    x, y = next((x, y) for x, y in z12 if x % 2 == 0 and y % 2 == 0)
    kids = np.zeros((512, 512))
    for dx in (0, 1):
        for dy in (0, 1):
            c = t.read_tile(t.tile_path(root, (12, x + dx, y + dy)))
            if c is not None:
                kids[dy * 256:(dy + 1) * 256, dx * 256:(dx + 1) * 256] = c
    mean = kids.reshape(256, 2, 256, 2).mean(axis=(1, 3))
    got = t.read_tile(t.tile_path(root, (11, x // 2, y // 2)))
    assert np.abs(got - mean).max() <= t.Q / 2 + 1 / 256
    assert t.tile_path(root, (0, 0, 0)).exists()


def test_published_beside_it_flat_png_and_tilejson(pub):
    t.update(pub, processes=2, report=lambda s: None)
    assert np.all(t.read_tile(pub / t.DIR / t.FLAT) == 0)
    tj = json.loads((pub / t.TILEJSON).read_text())
    assert tj['encoding'] == 'terrarium' and tj['maxzoom'] == 12 and tj['tiles'] == [t.URL]
    assert tj['bounds'] == [10, 0, 12, 1]
    assert tj['attribution'] == ('© <a href="https://wiki.opengeofiction.net/index.php/'
                                 'OpenGeofiction:Copyright">OpenGeofiction contributors, CC BY-NC-SA 3.0</a>')


def test_incremental_is_the_same_as_everything(pub, tmp_path):
    t.update(pub, processes=2, report=lambda s: None)
    zone(pub, 'east', [(11, 0)], (10.5, 0, 12, 1), lambda lon, lat: 500 + 0 * lon)
    st = (pub / 'east' / 'dem-east.tif').stat()
    os.utime(pub / 'east' / 'dem-east.tif', ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
    counts = t.update(pub, processes=2, report=lambda s: None)
    assert counts['mode'] == 'incremental'
    assert at(pub, 11.25, 0.5) == pytest.approx(500, abs=0.1)
    again = tmp_path / 'again'
    shutil.copytree(pub, again)
    shutil.rmtree(again / t.DIR)
    t.update(again, processes=2, report=lambda s: None)
    assert tree(pub) == tree(again)


def test_a_tile_that_has_not_changed_is_not_rewritten(pub):
    t.update(pub, processes=2, report=lambda s: None)
    p = next((pub / t.DIR / '12').rglob('*.png'))
    before = p.stat().st_mtime_ns
    counts = t.update(pub, everything=True, processes=2, report=lambda s: None)
    assert p.stat().st_mtime_ns == before
    assert set(counts['levels'][12]) <= {'same', 'flat', 'seconds'}


def test_a_zone_gone_inactive_leaves_its_ground_flat(pub):
    t.update(pub, processes=2, report=lambda s: None)
    active(pub, 'west')
    counts = t.update(pub, processes=2, report=lambda s: None)
    assert counts['levels'][12].get('removed')
    assert at(pub, 11.25, 0.5) is None
    assert at(pub, 10.75, 0.5) == pytest.approx(100, abs=0.1)
    assert json.loads((pub / t.TILEJSON).read_text())['bounds'] == [10, 0, 11, 1]


def test_all_removes_a_stale_tile_at_any_level(pub):
    t.update(pub, processes=2, report=lambda s: None)
    # as a crash might leave: a z11 tile with no children under it
    x, y = next(iter(t.existing(pub / t.DIR, 11)))
    stale = t.tile_path(pub / t.DIR, (11, 0, 0))     # far from both zones
    stale.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(t.tile_path(pub / t.DIR, (11, x, y)), stale)
    counts = t.update(pub, everything=True, processes=2, report=lambda s: None)
    assert not stale.exists() and counts['levels'][11].get('removed') == 1


def test_nothing_changed_nothing_done(pub):
    t.update(pub, processes=2, report=lambda s: None)
    files = [pub / t.DIR / t.STATE, pub / t.TILEJSON, pub / t.DIR / t.FLAT]
    before = [p.stat().st_mtime_ns for p in files]
    counts = t.update(pub, processes=2, report=lambda s: None)
    assert counts['levels'] == {}
    assert [p.stat().st_mtime_ns for p in files] == before


def test_the_command_line(pub):
    assert t.main(['update', str(pub), '--processes', '2']) == 0
    assert (pub / t.DIR / t.STATE).exists()


def test_a_failed_update_keeps_the_state_so_the_next_run_retries(pub):
    t.update(pub, processes=2, report=lambda s: None)
    state = (pub / t.DIR / t.STATE).read_text()
    good = (pub / 'east' / 'dem-east.tif').read_bytes()
    (pub / 'east' / 'dem-east.tif').write_bytes(b'not a tiff')
    with pytest.raises(RuntimeError):
        t.update(pub, processes=2, report=lambda s: None)
    assert (pub / t.DIR / t.STATE).read_text() == state
    (pub / 'east' / 'dem-east.tif').write_bytes(good)
    counts = t.update(pub, processes=2, report=lambda s: None)
    assert counts['mode'] == 'incremental' and counts['levels']


def test_danu_build_updates_the_tiles_after_the_active_zones_and_before_publishing():
    from pathlib import Path
    text = (Path(__file__).parents[1] / 'server' / 'bin' / 'danu-build').read_text()
    # the zones are built, and danu-build-zone installs each DEM into PUB, in
    # the loop that runs it; the tiles must read those, not the last run's
    built = text.index('built+=("${zone}")')
    active = text.index('} > ${PUB}/active-zones.txt')
    update = text.index('${PYTHON} -m danu.surface.terrarium update ${PUB}')
    published = text.index('progress "# finished')
    assert built < active < update < published
    assert 'install -m 644 ${DEM}' in (Path(__file__).parents[1] / 'server' / 'bin' / 'danu-build-zone').read_text()
