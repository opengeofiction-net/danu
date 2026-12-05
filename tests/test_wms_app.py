"""danu-wms: the published ground as a WMS and XYZ tiles (#397)."""

import os
from xml.etree import ElementTree

import numpy as np
import pytest

from danu.surface import terrarium as t
from danu.wms import app as A
from tests.test_terrarium import active, zone

gdal = pytest.importorskip('osgeo.gdal')


@pytest.fixture
def pub(tmp_path):
    p = tmp_path / 'dem'
    # a ridge rising east, in 10E 0N; the sea beside it
    zone(p, 'west', [(10, 0)], (10, 0, 11, 1), lambda lon, lat: 50 + 900 * (lon - 10))
    active(p, 'west')
    t.update(p, processes=2, report=lambda s: None)
    return p


@pytest.fixture
def app(pub):
    return A.WmsApp(A.Config(pub / t.DIR))


def get(app, path, query='', **headers):
    environ = {'REQUEST_METHOD': 'GET', 'PATH_INFO': path, 'QUERY_STRING': query,
               **{f'HTTP_{k.upper()}': v for k, v in headers.items()}}
    got = {}

    def start(status, hdrs):
        got['status'], got['headers'] = int(status.split()[0]), dict(hdrs)
    body = b''.join(app(environ, start))
    return got['status'], got['headers'], body


def rgba(body):
    gdal.FileFromMemBuffer('/vsimem/t.png', body)
    try:
        return np.moveaxis(gdal.Open('/vsimem/t.png').ReadAsArray(), 0, -1)
    finally:
        gdal.Unlink('/vsimem/t.png')


def merc(lon, lat):
    return t.R * np.radians(lon), t._merc_y(lat)


def getmap(app, layer, w, s, e, n, size=64, **headers):
    x0, y0 = merc(w, s)
    x1, y1 = merc(e, n)
    q = (f'SERVICE=WMS&VERSION=1.1.1&REQUEST=GetMap&LAYERS={layer}&STYLES=&FORMAT=image/png'
         f'&SRS=EPSG:3857&WIDTH={size}&HEIGHT={size}&BBOX={x0},{y0},{x1},{y1}')
    return get(app, '/', q, **headers)


def test_capabilities_name_the_three_layers_over_the_zones(app):
    code, headers, body = get(app, '/', 'SERVICE=WMS&REQUEST=GetCapabilities')
    assert code == 200 and headers['Content-Type'] == 'application/vnd.ogc.wms_xml'
    root = ElementTree.fromstring(body)
    assert [e.text for e in root.iter('Name')][1:] == ['relief', 'elevation', 'slope']
    box = next(root.iter('LatLonBoundingBox')).attrib
    assert (float(box['minx']), float(box['maxx'])) == (10, 11)
    assert A.URL in body.decode()
    slope = next(e for e in root.iter('Layer') if e.findtext('Name') == 'slope')
    assert 'contour steps' in slope.findtext('Abstract')
    assert next(e for e in root.iter('Layer') if e.findtext('Name') == 'relief').find('Abstract') is None
    credit = next(root.iter('Attribution'))
    assert credit.find('Title').text == 'OpenGeofiction contributors, CC BY-NC-SA 3.0'
    href = credit.find('OnlineResource').get('{http://www.w3.org/1999/xlink}href')
    assert href == 'https://wiki.opengeofiction.net/index.php/OpenGeofiction:Copyright'


@pytest.mark.parametrize('layer', list(A.LAYERS))
def test_each_layer_draws_the_land_and_leaves_the_sea_clear(app, layer):
    code, headers, body = getmap(app, layer, 10.2, 0.2, 10.8, 0.8)
    assert code == 200 and headers['Content-Type'] == 'image/png'
    land = rgba(body)
    assert land[..., 3].min() > 0
    sea = rgba(getmap(app, layer, 12.2, 0.2, 12.8, 0.8)[2])
    assert not sea[..., 3].any()


def test_elevation_is_coloured_over_one_fixed_range(app):
    # the same height is the same colour whatever else is in the request
    a = rgba(getmap(app, 'elevation', 10.40, 0.4, 10.45, 0.45)[2])
    b = rgba(getmap(app, 'elevation', 10.0, 0.0, 11.0, 1.0, size=256)[2])
    # the pixel centred near 10.425E in each
    ca = a[32, 32, :3].astype(int)
    col = int((10.425 - 10.0) / 1.0 * 256)
    cb = b[128, col, :3].astype(int)
    assert np.abs(ca - cb).max() <= 12


def test_elevation_is_stretched_by_the_square_root(app):
    # 1500 m of 0-6000 is half way up the ramp; sea stays clear, relief unchanged
    from danu.surface.ramp import RAMPS
    dem = np.array([[0.0, 1500.0, 6000.0, -5.0, 0.5]], np.float32)
    sh = A.shade.Shaded(dem=dem, shade=np.full(dem.shape, 180, np.uint8),
                        geotransform=(0, 1, 0, 0, 0, -1), metres=1.0)
    pos = A._sqrt_stretch(sh, (0.0, 6000.0)).dem
    assert pos[0, 1] == pytest.approx(0.5) and pos[0, 2] == pytest.approx(1.0)
    assert pos[0, 0] <= 0 and pos[0, 3] <= 0 and pos[0, 4] > 0
    ramp = RAMPS['spectral']().rescaled(0.0, 1.0)
    want = ramp.rgba(np.array([[0.5]], np.float32))[0, 0, :3].astype(int)
    got = A.shade.compose(A._sqrt_stretch(sh, (0.0, 6000.0)), RAMPS['spectral'](), None, 'relief',
                          stretch=(0.0, 1.0))
    assert np.abs(got[0, 1, :3].astype(int) - want).max() <= 1
    assert got[0, 0, 3] == 0 and got[0, 3, 3] == 0 and got[0, 4, 3] == 255
    assert sh.dem[0, 1] == 1500                 # the layer's own copy; relief's heights untouched


def test_the_zoom_drawn_matches_the_request(app, monkeypatch):
    asked = []
    real = A.Ground.tile
    monkeypatch.setattr(A.Ground, 'tile', lambda self, z, x, y: asked.append(z) or real(self, z, x, y))
    getmap(app, 'relief', 10.0, 0.0, 11.0, 1.0, size=64)     # ~1.7 km pixels
    assert set(asked) == {7}                                  # 1.2 km: z6's 2.4 km is coarser
    asked.clear()
    getmap(app, 'relief', 10.40, 0.4, 10.41, 0.41, size=256)  # ~4 m pixels: z12 at most
    assert set(asked) == {12}


def tile_at(lon, lat, z=12):
    n = 2 ** z
    x0, y0 = merc(lon, lat)
    return int((x0 + t.HALF) / (2 * t.HALF) * n), int((t.HALF - y0) / (2 * t.HALF) * n)


TILE = '/tiles/relief/12/{}/{}.png'.format(*tile_at(10.5, 0.5))


def test_xyz_tiles(app):
    code, headers, body = get(app, TILE)
    assert code == 200 and rgba(body).shape == (256, 256, 4) and rgba(body)[..., 3].min() > 0
    assert get(app, '/tiles/relief/17/0/0.png')[0] == 404
    assert get(app, '/tiles/nope/1/0/0.png')[0] == 404
    assert get(app, '/tiles/relief/1/2/0.png')[0] == 404
    assert get(app, '/tiles/relief/1/0/x.png')[0] == 404


def test_an_etag_until_the_ground_changes(app, pub):
    code, headers, _ = get(app, TILE)
    tag = headers['ETag']
    assert headers['Cache-Control'] == 'public, max-age=3600'
    code, _, body = get(app, TILE, if_none_match=tag)
    assert code == 304 and body == b''
    # an update that changes nothing leaves the ETag as it was
    t.update(pub, processes=2, report=lambda s: None)
    assert get(app, TILE, if_none_match=tag)[0] == 304
    # one that changes the ground does not
    zone(pub, 'west', [(10, 0)], (10, 0, 11, 1), lambda lon, lat: 500 + 0 * lon)
    st = (pub / 'west' / 'dem-west.tif').stat()
    os.utime(pub / 'west' / 'dem-west.tif', ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
    t.update(pub, processes=2, report=lambda s: None)
    code, headers, _ = get(app, TILE, if_none_match=tag)
    assert code == 200 and headers['ETag'] != tag


@pytest.mark.parametrize('query, says', [
    ('REQUEST=GetMap&LAYERS=relief&WIDTH=1&HEIGHT=1', 'BBOX'),
    ('REQUEST=GetMap&LAYERS=nope&WIDTH=1&HEIGHT=1&BBOX=0,0,1,1', 'relief'),
    ('REQUEST=GetMap&LAYERS=relief,slope&WIDTH=1&HEIGHT=1&BBOX=0,0,1,1', 'relief'),
    ('REQUEST=GetFeatureInfo', 'GetCapabilities'),
])
def test_refusals(app, query, says):
    code, headers, body = get(app, '/', query)
    assert code == 400 and says in body.decode()


def test_4326(app):
    q = ('SERVICE=WMS&VERSION=1.3.0&REQUEST=GetMap&LAYERS=relief&CRS=EPSG:4326'
         '&WIDTH=32&HEIGHT=32&BBOX=0.2,10.2,0.8,10.8')
    code, _, body = get(app, '/', q)
    assert code == 200 and rgba(body)[..., 3].min() > 0


def test_nothing_published_is_503(tmp_path):
    assert get(A.WmsApp(A.Config(tmp_path / 'terrarium')), '/tiles/relief/0/0/0.png')[0] == 503


def test_head_and_post(app):
    environ = {'REQUEST_METHOD': 'HEAD', 'PATH_INFO': '/tiles/relief/0/0/0.png', 'QUERY_STRING': ''}
    seen = {}
    body = b''.join(app(environ, lambda s, h: seen.update(status=s, headers=dict(h))))
    assert body == b'' and seen['status'].startswith('200') and int(seen['headers']['Content-Length']) > 0
    environ['REQUEST_METHOD'] = 'POST'
    app(environ, lambda s, h: seen.update(status=s))
    assert seen['status'].startswith('405')


def test_create_reads_the_environment(monkeypatch, pub):
    monkeypatch.setenv('PUBROOT', str(pub))
    monkeypatch.setenv('WMS_ELEVATION', '-100,2500')
    a = A.create()
    assert a.config.root == pub / t.DIR and a.config.elevation == (-100.0, 2500.0)


def tile_heights(app, z, x, y):
    """The heights a z/x/y tile is drawn from, on its own pixels."""
    w, s, e, n = t.bounds(z, x, y)
    sh = app.ground.shaded((w, s, e, n), (e - w) / t.TILE)
    gt = sh.geotransform
    c0, r0 = round((w - gt[0]) / gt[1]), round((gt[3] - n) / -gt[5])
    return sh, sh.dem[r0:r0 + t.TILE, c0:c0 + t.TILE]


def test_finer_than_z12_the_heights_are_smooth_not_blocks(app):
    x, y = tile_at(10.5, 0.5, 14)
    sh, h = tile_heights(app, 14, x, y)
    assert sh.metres == pytest.approx(2 * t.HALF / 2 ** 14 / t.TILE)
    blocks_ = blocks(app, x, y)
    # the ridge rises east in steps between cells; the cubic spreads each step
    # over the pixels between the cells' centres instead of one jump
    step = np.abs(np.diff(blocks_, axis=1)).max()
    assert step > 0
    assert np.abs(np.diff(h, axis=1)).max() <= step / 2
    assert np.abs(h - blocks_).max() <= step


def blocks(app, x, y):
    """The z12 cells under a z14 tile, each as its 4x4 pixels: what nearest drew."""
    z12 = app.ground.tile(12, x // 4, y // 4)
    q = t.TILE // 4
    cells = z12[(y % 4) * q:(y % 4 + 1) * q, (x % 4) * q:(x % 4 + 1) * q]
    return np.repeat(np.repeat(cells, 4, axis=0), 4, axis=1)


def test_finer_than_z12_the_coast_stays_on_z12s_cell_edges(app):
    x, y = tile_at(11.0, 0.5, 14)           # the zone ends at 11E, sea beyond
    _, h = tile_heights(app, 14, x, y)
    near = blocks(app, x, y)
    assert np.any(near > 0) and np.any(near <= 0)
    assert np.array_equal(h > 0, near > 0)


def test_finer_than_z12_neighbouring_tiles_meet_without_a_seam(app):
    x, y = tile_at(10.5, 0.5, 14)
    _, a = tile_heights(app, 14, x, y)
    _, b = tile_heights(app, 14, x + 1, y)
    step = np.median(np.diff(a, axis=1))
    assert np.abs(b[:, 0] - a[:, -1] - step).max() < 0.05 * abs(step) + 1e-3


def test_finer_than_z12_the_slope_has_no_kink_at_cell_edges(app, monkeypatch):
    # a bowl curving in x, in a z12 tile of its own: the heights' second
    # difference is even across the pixels, where bilinear's is nothing
    # inside a cell and all at its edges - the streaks a hillshade drew
    def bowl(self, z, x, y):
        col = np.arange(t.TILE, dtype=np.float32) + x * t.TILE
        return np.tile(200 + 0.02 * (col - (2 ** z) * t.TILE / 2 - 0.3) ** 2, (t.TILE, 1))
    monkeypatch.setattr(A.Ground, 'tile', bowl)
    xt, yt = tile_at(0.05, 0.5, 14)
    _, h = tile_heights(app, 14, xt, yt)
    d2 = np.diff(h[128].astype(np.float64), 2)
    assert np.abs(d2 - np.median(d2)).max() < 0.25 * abs(np.median(d2))


def test_finer_than_z12_a_cliff_does_not_ring(app, monkeypatch):
    # a cubic overshoots at a step; held within the cells round it, it may not
    def cliff(self, z, x, y):
        col = np.arange(t.TILE) + x * t.TILE
        return np.tile(np.where(col % 64 < 32, 10.0, 900.0).astype(np.float32), (t.TILE, 1))
    monkeypatch.setattr(A.Ground, 'tile', cliff)
    _, h = tile_heights(app, 14, *tile_at(10.5, 0.5, 14))
    assert h.min() >= 10 and h.max() <= 900


def test_z12_and_coarser_draw_z12s_cells_as_they_are(app):
    x, y = tile_at(10.5, 0.5)
    sh, h = tile_heights(app, 12, x, y)
    assert sh.metres == pytest.approx(2 * t.HALF / 2 ** 12 / t.TILE)
    assert np.array_equal(h, app.ground.tile(12, x, y))
