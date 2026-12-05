"""The published ground as a WMS and XYZ tiles (#397): ``danu-wms.service``,
plain WSGI under gunicorn on util, behind nginx at
``data.opengeofiction.net/dem/wms``, as the data drop is.

    GET /?SERVICE=WMS&REQUEST=GetCapabilities
    GET /?SERVICE=WMS&REQUEST=GetMap&LAYERS=relief&...   EPSG:3857 or 4326, PNG
    GET /tiles/<layer>/<z>/<x>/<y>.png                    the same, on the XYZ grid, z0-16

**What is drawn** is the Terrarium pyramid ``danu-build`` keeps under
``PUBROOT/terrarium``: the zoom whose pixels are no larger than the
request's, at most z12, decoded to heights and shaded and coloured by
``danu.surface.wms`` as the editor's Show in JOSM is. So the WMS shows the
same zone joins and edges as the Terrarium tiles, from one resampling, and
needs no overviews of its own. Finer than z12 - about the published DEM's
1 arcsecond - z12's heights are interpolated bicubically to the pixels and
shaded there, so a zoomed-in map is smooth rather than z12's cells as
blocks; the coast stays on z12's cell edges. Three layers:

- ``relief``: shaded relief in the topo tiles' hypsometric ramp;
- ``elevation``: the spectral ramp over ``WMS_ELEVATION`` (lo,hi metres,
  0-6000), stretched by the square root (``_sqrt_stretch``): one fixed
  range so a colour means the same height on every tile, with more of the
  ramp given to the low ground most land is;
- ``slope``: the ground's slope.

Sea and ground no zone covers are clear.

**Caching** is nginx's, on api. Every answer carries
``Cache-Control: public, max-age=3600`` and an ETag of the request and of
``state.json``'s mtime, which an update changes only when some tile did -
anywhere, so a sea tile's ETag moves too, and costs one 200 of a cached
blank. nginx revalidates hourly and is told 304 until then.
"""

from __future__ import annotations

import json
import math
import os
import urllib.parse
from collections import OrderedDict
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from ..surface import shade, terrarium, wms

LAYERS = {
    'relief': ('Relief', wms.Style(mode='shaded relief', ramp='traditional')),
    'elevation': ('Elevation', wms.Style(mode='relief', ramp='spectral')),
    'slope': ('Slope', wms.Style(mode='slope'),
              'The slope of the published DEM, contour steps and all.'),
}
MAX_TILE_Z = 16
URL = 'https://data.opengeofiction.net/dem/wms'
ELEVATION = (0.0, 6000.0)
CACHE = 'public, max-age=3600'
ATTRIBUTION = ('OpenGeofiction contributors, CC BY-NC-SA 3.0', terrarium.COPYRIGHT)
LAND_FLOOR = 0.01                # metres: a land pixel beside the sea stays land
ZFACTOR = 2.0                    # the editor's hillshade
_REASONS = {200: 'OK', 304: 'Not Modified', 400: 'Bad Request', 404: 'Not Found',
            405: 'Method Not Allowed', 503: 'Service Unavailable'}


@dataclass
class Config:
    root: Path                              # PUBROOT/terrarium
    url: str = URL                          # what capabilities name as the service's address
    elevation: tuple[float, float] = ELEVATION
    tiles_held: int = 256                   # decoded tiles a worker keeps, 256 KB each


class Ground:
    """The pyramid's heights, a decoded tile kept until its file changes."""

    def __init__(self, root: Path, held: int = 256):
        self.root = Path(root)
        self.held = held
        self._tiles: OrderedDict = OrderedDict()

    def version(self) -> int | None:
        """The last update's: ``state.json``'s mtime, which every update writes."""
        try:
            return (self.root / terrarium.STATE).stat().st_mtime_ns
        except OSError:
            return None

    def bounds(self) -> tuple[float, float, float, float] | None:
        try:
            b = json.loads((self.root.parent / terrarium.TILEJSON).read_text())['bounds']
            return tuple(float(v) for v in b)
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def tile(self, z: int, x: int, y: int) -> np.ndarray | None:
        path = terrarium.tile_path(self.root, (z, x, y))
        try:
            key = (z, x, y, path.stat().st_mtime_ns)
        except OSError:
            return None                     # flat
        h = self._tiles.get(key)
        if h is None:
            h = terrarium.read_tile(path)
            if h is None:
                return None
            h = h.astype(np.float32)
            self._tiles[key] = h
            while len(self._tiles) > self.held:
                self._tiles.popitem(last=False)
        else:
            self._tiles.move_to_end(key)
        return h

    def shaded(self, bbox3857, pixel: float) -> shade.Shaded | None:
        """The heights under a box, from the zoom whose pixels are no larger
        than ``pixel`` metres (at most z12), with a pixel of ground around it
        for the hillshade, and their hillshade: None where all is flat. Asked
        finer than z12, z12's heights interpolated to the pixels (``_finer``)."""
        z = max(0, min(terrarium.Z, math.ceil(math.log2(2 * terrarium.HALF / (terrarium.TILE * pixel)) - 1e-9)))
        n = 2 ** z
        size = 2 * terrarium.HALF / n
        cell = size / terrarium.TILE
        f = 2 ** max(0, min(MAX_TILE_Z - terrarium.Z, math.ceil(math.log2(cell / pixel) - 1e-9)))
        halo = cell if f == 1 else 2 * cell      # the cubic takes two cells either side
        x0, y0, x1, y1 = bbox3857
        tx0 = max(0, int(math.floor((x0 - halo + terrarium.HALF) / size)))
        tx1 = min(n - 1, int(math.floor((x1 + halo + terrarium.HALF) / size)))
        ty0 = max(0, int(math.floor((terrarium.HALF - y1 - halo) / size)))
        ty1 = min(n - 1, int(math.floor((terrarium.HALF - y0 + halo) / size)))
        if tx1 < tx0 or ty1 < ty0:
            return None
        t = terrarium.TILE
        dem = np.zeros(((ty1 - ty0 + 1) * t, (tx1 - tx0 + 1) * t), np.float32)
        any_ground = False
        for ty in range(ty0, ty1 + 1):
            for tx in range(tx0, tx1 + 1):
                h = self.tile(z, tx, ty)
                if h is not None:
                    any_ground = True
                    dem[(ty - ty0) * t:(ty - ty0 + 1) * t, (tx - tx0) * t:(tx - tx0 + 1) * t] = h
        if not any_ground:
            return None
        gt = (-terrarium.HALF + tx0 * size, cell, 0.0, terrarium.HALF - ty0 * size, 0.0, -cell)
        if f > 1:
            dem, gt = _finer(dem, gt, bbox3857, f)
        return shade.Shaded(dem=dem, shade=_hillshade(dem, gt), geotransform=gt, metres=gt[1])


def _finer(dem: np.ndarray, gt: tuple, bbox3857, f: int) -> tuple[np.ndarray, tuple]:
    """z12's heights under a box asked finer than z12, ``f`` pixels to a
    cell, bicubic (Keys, a = -0.5) between the cells' centres: nearest would
    draw each cell as a flat block and its hillshade as steps, and bilinear
    leaves a kink at every cell edge that the hillshade draws as streaks.
    Each pixel is held within the 2x2 cells round it, so the cubic's
    overshoot cannot ring at a cliff. The coast stays where z12 has it - a
    pixel in a sea cell keeps the sea's height, and one in a land cell stays
    land. Cropped to the box and two cells round it first, so the work is
    the box's at ``f``; the caller fetches two cells round the box."""
    cell = gt[1]
    x0, y0, x1, y1 = bbox3857
    rows, cols = dem.shape
    c0 = max(0, int(math.floor((x0 - gt[0]) / cell)) - 2)
    c1 = min(cols, int(math.floor((x1 - gt[0]) / cell)) + 3)
    r0 = max(0, int(math.floor((gt[3] - y1) / cell)) - 2)
    r1 = min(rows, int(math.floor((gt[3] - y0) / cell)) + 3)
    dem = dem[r0:r1, c0:c1].astype(np.float32)

    def axis(n):
        """The four cells each fine pixel takes along one axis, clamped at
        the ends, and their weights."""
        s = (np.arange(n * f) + 0.5) / f - 0.5
        i = np.floor(s).astype(np.int64)
        u = (s - i).astype(np.float32)
        idx = np.clip(i[:, None] + np.arange(-1, 3)[None, :], 0, n - 1)
        w = np.stack([((-0.5 * u + 1.0) * u - 0.5) * u,
                      (1.5 * u - 2.5) * u * u + 1.0,
                      ((-1.5 * u + 2.0) * u + 0.5) * u,
                      (0.5 * u - 0.5) * u * u], axis=1)
        return idx, w
    ri, rw = axis(dem.shape[0])
    ci, cw = axis(dem.shape[1])
    across = np.einsum('rck,ck->rc', dem[:, ci], cw)            # (rows, cols * f)
    fine = np.einsum('rkc,rk->rc', across[ri], rw)              # (rows * f, cols * f)
    lo = np.minimum.reduce([dem[ri[:, j]][:, ci[:, k]] for j in (1, 2) for k in (1, 2)])
    hi = np.maximum.reduce([dem[ri[:, j]][:, ci[:, k]] for j in (1, 2) for k in (1, 2)])
    fine = np.clip(fine, lo, hi)
    near = np.repeat(np.repeat(dem, f, axis=0), f, axis=1)
    land = near > 0
    fine = np.where(land, np.maximum(fine, LAND_FLOOR), near).astype(np.float32)
    return fine, (gt[0] + c0 * cell, cell / f, 0.0, gt[3] - r0 * cell, 0.0, -cell / f)


def _hillshade(dem: np.ndarray, gt: tuple) -> np.ndarray:
    """gdaldem's hillshade of a Mercator array, as the build's ``hillshade``."""
    gdal = terrarium._gdal()
    src = gdal.GetDriverByName('MEM').Create('', dem.shape[1], dem.shape[0], 1, gdal.GDT_Float32)
    src.SetGeoTransform(gt)
    src.GetRasterBand(1).WriteArray(dem)
    out = gdal.DEMProcessing('', src, 'hillshade', options=gdal.DEMProcessingOptions(
        format='MEM', zFactor=ZFACTOR, computeEdges=True))
    return out.GetRasterBand(1).ReadAsArray().astype(np.uint8)


def _sqrt_stretch(shaded: shade.Shaded, elevation) -> shade.Shaded:
    """The heights as where on the elevation ramp they fall, 0-1: the
    square root of how far up ``elevation`` (lo, hi) each is. Half of OGF's
    land is under 200 m and a twentieth over 1650 m, so a linear ramp over
    the mountains leaves most zones one colour; by the root, 1500 m of 6000
    is half way. Sea stays sea (the layer is clear at 0 and below) and land
    stays land, however near lo."""
    lo, hi = elevation
    h = shaded.dem
    pos = np.sqrt(np.clip((h - lo) / (hi - lo), 0.0, 1.0))
    pos = np.where(h > 0, np.maximum(pos, 1e-6), h).astype(np.float32)
    return replace(shaded, dem=pos)


def _to_3857(bbox, srs: str):
    if srs != 'EPSG:4326':
        return bbox
    w, s, e, n = bbox
    return (terrarium.R * math.radians(w), terrarium._merc_y(s),
            terrarium.R * math.radians(e), terrarium._merc_y(n))


class WmsApp:
    def __init__(self, config: Config):
        self.config = config
        self.ground = Ground(config.root, config.tiles_held)
        self._blank: dict = {}

    def __call__(self, environ, start):
        if environ['REQUEST_METHOD'] not in ('GET', 'HEAD'):
            return self._send(start, 405, {'Content-Type': 'text/plain', 'Allow': 'GET, HEAD'}, b'GET only\n')
        path = environ.get('PATH_INFO', '/')
        etag_asked = environ.get('HTTP_IF_NONE_MATCH')
        if path.startswith('/tiles/'):
            code, headers, body = self.xyz(path, etag_asked)
        elif path in ('', '/'):
            q = {k.upper(): v[-1] for k, v in
                 urllib.parse.parse_qs(environ.get('QUERY_STRING', ''), keep_blank_values=True).items()}
            code, headers, body = self.wms(q, etag_asked)
        else:
            code, headers, body = 404, {'Content-Type': 'text/plain'}, b'not here: / or /tiles/\n'
        if environ['REQUEST_METHOD'] == 'HEAD':
            headers = {**headers, 'Content-Length': str(len(body))}
            body = b''
        return self._send(start, code, headers, body)

    @staticmethod
    def _send(start, code, headers, body):
        headers = {'Content-Length': str(len(body)), **headers}
        start(f'{code} {_REASONS.get(code, "")}'.rstrip(), list(headers.items()))
        return [body]

    def wms(self, q: dict, etag_asked):
        req = q.get('REQUEST', '').lower()
        xml = {'Content-Type': 'application/vnd.ogc.se_xml'}
        if req == 'getcapabilities':
            body = wms.capabilities(self.config.url, None,
                                    layers=[(name, title, *about) for name, (title, _, *about) in LAYERS.items()],
                                    bounds=self.ground.bounds(),
                                    title='OpenGeofiction elevation', group='OpenGeofiction elevation',
                                    attribution=ATTRIBUTION)
            return 200, {'Content-Type': 'application/vnd.ogc.wms_xml', 'Cache-Control': CACHE}, body.encode()
        if req != 'getmap':
            return 400, xml, wms.exception('REQUEST is GetCapabilities or GetMap')
        try:
            g = wms.getmap(q)
        except wms.WmsError as e:
            return 400, xml, wms.exception(str(e))
        if len(g.layers) != 1 or g.layers[0] not in LAYERS:
            return 400, xml, wms.exception(f'LAYERS is one of {", ".join(LAYERS)}')
        return self.map(g.layers[0], g.bbox, g.width, g.height, g.srs, etag_asked)

    def xyz(self, path: str, etag_asked):
        parts = path.strip('/').split('/')
        try:
            _, layer, z, x, y = parts
            if not y.endswith('.png'):
                raise ValueError
            z, x, y = int(z), int(x), int(y[:-4])
        except ValueError:
            return 404, {'Content-Type': 'text/plain'}, b'/tiles/<layer>/<z>/<x>/<y>.png\n'
        if layer not in LAYERS or not 0 <= z <= MAX_TILE_Z or not (0 <= x < 2 ** z and 0 <= y < 2 ** z):
            return 404, {'Content-Type': 'text/plain'}, b'no such tile\n'
        w, s, e, n = terrarium.bounds(z, x, y)
        return self.map(layer, (w, s, e, n), terrarium.TILE, terrarium.TILE, 'EPSG:3857', etag_asked)

    def map(self, layer, bbox, width, height, srs, etag_asked):
        version = self.ground.version()
        if version is None:
            return 503, {'Content-Type': 'text/plain', 'Retry-After': '3600'}, b'no elevation published yet\n'
        tag = wms.etag((version, layer, tuple(bbox), width, height, srs, self.config.elevation))
        headers = {'ETag': tag, 'Cache-Control': CACHE}
        if etag_asked == tag:
            return 304, headers, b''
        b3857 = _to_3857(bbox, srs)
        shaded = self.ground.shaded(b3857, (b3857[2] - b3857[0]) / width)
        if shaded is None:
            body = self._blank.get((width, height))
            if body is None:
                body = self._blank[(width, height)] = wms.png(np.zeros((height, width, 4), np.uint8))
        else:
            style = LAYERS[layer][1]
            stretch = None
            if layer == 'elevation':
                shaded, stretch = _sqrt_stretch(shaded, self.config.elevation), (0.0, 1.0)
            body = wms.png(wms.render(shaded, style, stretch, bbox, width, height, srs))
        return 200, {**headers, 'Content-Type': 'image/png'}, body


def create() -> WmsApp:
    """The app as gunicorn runs it, configured from the environment that
    ``/etc/danu/danu.conf`` gives the unit: PUBROOT as danu-build has it,
    WMS_URL and WMS_ELEVATION."""
    env = os.environ
    lo, hi = (float(v) for v in env.get('WMS_ELEVATION', f'{ELEVATION[0]:g},{ELEVATION[1]:g}').split(','))
    return WmsApp(Config(Path(env.get('PUBROOT', '/var/lib/danu/publish')) / terrarium.DIR,
                         env.get('WMS_URL', URL), (lo, hi)))
