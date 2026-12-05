"""A WMS of a shaded surface, without Qt or a socket: the rendering, the
capabilities and the reading of a GetMap. The editor's loopback WMS (H5,
``danu.ui.wms``) answers with these, and so will the published ground's
(#397), which is why they are here and not beside the editor's server.

**A tile is coloured as the map is**: the surface under the requested
pixels, by a style (``Style``) and over a colour scale (the stretch), so a
tile matches the map beside it. Nothing keeps an array of the surface's
colours (0.88 GB at 1 arcsecond), so each request colours its own: the cells
under the requested pixels, nearest, taken a stride apart where a pixel
spans many, and composed - work in proportion to the pixels asked for, not
to the surface. Slope is worked out on that window of cells, so it is the
slope of the ground and not of the resampling.

Two systems: EPSG:3857, what JOSM's Mercator asks for, under its other
names too, and EPSG:4326, lat-lon in 1.3.0 as that version says.
"""

from __future__ import annotations

import hashlib
import math
import struct
import zlib
from dataclasses import dataclass, field

import numpy as np

from . import difference as surface_difference
from . import shade
from .ramp import RAMPS

LAYER = 'danu'
R = 6378137.0
MAX_PIXELS = 4096 * 4096                     # a GetMap larger than this is refused
MERCATOR = ('EPSG:3857', 'EPSG:900913', 'EPSG:3785', 'EPSG:102100')


@dataclass
class Style:
    """How a surface is coloured: a mode of ``shade.compose``'s, a ramp of
    ``RAMPS``, its scaling, and how strongly the hillshade shows."""
    mode: str = 'shaded relief'
    ramp: str = 'spectral'
    scaling: shade.Scaling = field(default_factory=shade.Scaling)
    shade_strength: float = 1.0


# ------------------------------------------------------------------ render

def _pixel_xy(bbox, width, height, srs: str):
    """Each output pixel's centre in EPSG:3857 metres, as (x, y) arrays."""
    x0, y0, x1, y1 = bbox
    u = x0 + (np.arange(width) + 0.5) * (x1 - x0) / width
    v = y1 - (np.arange(height) + 0.5) * (y1 - y0) / height
    if srs == 'EPSG:4326':
        lon, lat = u, np.clip(v, -85.05112878, 85.05112878)
        return R * np.radians(lon), R * np.log(np.tan(np.pi / 4 + np.radians(lat) / 2))
    return u, v


def render(shaded, style, stretch, bbox, width: int, height: int, srs: str = 'EPSG:3857',
           fine=()) -> np.ndarray:
    """RGBA uint8 (height, width, 4) for a GetMap: the surface under the
    pixels, coloured as the layer colours it; clear where there is none.

    ``fine`` is the 1 arcsecond view's tiles kept, their shading: drawn over
    the 3 arcsecond surface wherever a pixel is finer than its cells, so JOSM
    is given the ground Danu has at 1 where Danu has it (I3d) - and not where a
    pixel spans many 3 arcsecond cells, which the 1 would only be averaged
    back into."""
    out = np.zeros((height, width, 4), np.uint8)
    if shaded is None:
        return out
    gt = shaded.geotransform
    rows, cols = shaded.dem.shape
    xs, ys = _pixel_xy(bbox, width, height, srs)
    c = np.floor((xs - gt[0]) / gt[1]).astype(np.int64)
    r = np.floor((ys - gt[3]) / gt[5]).astype(np.int64)
    cin, rin = (c >= 0) & (c < cols), (r >= 0) & (r < rows)
    if not cin.any() or not rin.any():
        return out
    # the window of cells the pixels fall in, a stride apart where a pixel
    # spans several - the stride the pixels' own spacing gives, so the work is
    # the pixels', not the surface's
    c0, c1 = int(c[cin].min()), int(c[cin].max()) + 1
    r0, r1 = int(r[rin].min()), int(r[rin].max()) + 1
    k = max(1, int(min((c1 - c0) / max(cin.sum(), 1), (r1 - r0) / max(rin.sum(), 1))))
    # a cell of halo either side for slope's gradient
    a0, a1 = max(r0 - k, 0), min(r1 + k, rows)
    b0, b1 = max(c0 - k, 0), min(c1 + k, cols)
    sl = (slice(a0, a1, k), slice(b0, b1, k))
    wgt = (gt[0] + b0 * gt[1], gt[1] * k, 0.0, gt[3] + a0 * gt[5], 0.0, gt[5] * k)
    window = shade.Shaded(dem=np.ascontiguousarray(shaded.dem[sl]),
                          shade=np.ascontiguousarray(shaded.shade[sl]), geotransform=wgt,
                          metres=shaded.metres * k)
    if style.mode == 'difference':
        diff = shaded.difference[sl] if shaded.difference is not None else None
        rgba = surface_difference.rgba(diff, shaded.difference_span, window.dem.shape)
    else:
        ramp = None if style.mode == 'hillshade' else RAMPS[style.ramp]()
        rgba = shade.compose(window, ramp, style.scaling, style.mode, style.shade_strength,
                             stretch=stretch if ramp is not None else None)
    wr = np.clip((r - a0) // k, 0, rgba.shape[0] - 1)
    wc = np.clip((c - b0) // k, 0, rgba.shape[1] - 1)
    inside = rin[:, None] & cin[None, :]
    out[inside] = rgba[wr[:, None], wc[None, :]][inside]
    if fine and style.mode != 'difference' and k == 1:
        _over(out, fine, style, stretch, xs, ys)
    return out


def _over(out, pieces, style, stretch, xs, ys) -> None:
    """The 1 arcsecond tiles under the pixels, over what is in ``out``."""
    from . import fine as surface_fine
    x0, x1, y0, y1 = xs.min(), xs.max(), ys.min(), ys.max()
    near = []
    for p in pieces:
        g = p.geotransform
        rows, cols = p.dem.shape
        if g[0] <= x1 and g[0] + cols * g[1] >= x0 and g[3] >= y0 and g[3] + rows * g[5] <= y1:
            near.append(p)
    got = surface_fine.mosaic(near)
    if got is None:
        return
    whole, covered = got
    gt = whole.geotransform
    rows, cols = whole.dem.shape
    c = np.floor((xs - gt[0]) / gt[1]).astype(np.int64)
    r = np.floor((ys - gt[3]) / gt[5]).astype(np.int64)
    cin, rin = (c >= 0) & (c < cols), (r >= 0) & (r < rows)
    if not cin.any() or not rin.any():
        return
    ramp = None if style.mode == 'hillshade' else RAMPS[style.ramp]()
    rgba = shade.compose(whole, ramp, style.scaling, style.mode, style.shade_strength,
                         stretch=stretch if ramp is not None else None)
    cc, rr = np.clip(c, 0, cols - 1), np.clip(r, 0, rows - 1)
    take = rin[:, None] & cin[None, :] & covered[rr[:, None], cc[None, :]]
    out[take] = rgba[rr[:, None], cc[None, :]][take]


def png(rgba: np.ndarray) -> bytes:
    """RGBA as a PNG, by zlib - no Qt on the server's thread."""
    h, w = rgba.shape[:2]
    raw = np.zeros((h, w * 4 + 1), np.uint8)
    raw[:, 1:] = rgba.reshape(h, w * 4)            # filter byte 0 on every row

    def chunk(tag, data):
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 6, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw.tobytes(), 6)) + chunk(b'IEND', b''))


# ------------------------------------------------------------- capabilities

def capabilities(base: str, shaded, layers=((LAYER, 'Danu surface'),), bounds=None,
                 title: str = 'Danu surface', group: str = 'Danu', attribution=None) -> str:
    """GetCapabilities, 1.1.1: ``layers`` as (name, title) or (name, title,
    abstract), over ``bounds``
    (west, south, east, north in degrees), or else the surface's extent, or
    else the world. ``attribution``, a (title, url), is the group layer's,
    which its layers inherit."""
    if bounds is not None:
        w, s, e, n = bounds
    elif shaded is not None:
        left, top = shaded.geotransform[0], shaded.geotransform[3]
        rows, cols = shaded.dem.shape
        right = left + cols * shaded.geotransform[1]
        bottom = top + rows * shaded.geotransform[5]
        w, e = math.degrees(left / R), math.degrees(right / R)
        s = math.degrees(2 * math.atan(math.exp(bottom / R)) - math.pi / 2)
        n = math.degrees(2 * math.atan(math.exp(top / R)) - math.pi / 2)
    else:
        w, s, e, n = -180.0, -85.0, 180.0, 85.0
    box = f"<LatLonBoundingBox minx='{w:.6f}' miny='{s:.6f}' maxx='{e:.6f}' maxy='{n:.6f}'/>"
    def about(layer):
        return f'<Abstract>{layer[2]}</Abstract>' if len(layer) > 2 else ''
    inner = ''.join(f"""
      <Layer queryable='0' opaque='0'>
        <Name>{layer[0]}</Name><Title>{layer[1]}</Title>{about(layer)}
        <SRS>EPSG:3857</SRS><SRS>EPSG:4326</SRS>
        {box}
      </Layer>""" for layer in layers)
    credit = ''
    if attribution is not None:
        credit = (f"\n      <Attribution><Title>{attribution[0]}</Title><OnlineResource xlink:type='simple'"
                  f" xlink:href='{attribution[1]}' xmlns:xlink='http://www.w3.org/1999/xlink'/></Attribution>")
    return f"""<?xml version='1.0' encoding='UTF-8'?>
<WMT_MS_Capabilities version='1.1.1'>
  <Service><Name>OGC:WMS</Name><Title>{title}</Title></Service>
  <Capability>
    <Request>
      <GetCapabilities><Format>application/vnd.ogc.wms_xml</Format>
        <DCPType><HTTP><Get><OnlineResource xlink:href='{base}' xmlns:xlink='http://www.w3.org/1999/xlink'/></Get></HTTP></DCPType>
      </GetCapabilities>
      <GetMap><Format>image/png</Format>
        <DCPType><HTTP><Get><OnlineResource xlink:href='{base}' xmlns:xlink='http://www.w3.org/1999/xlink'/></Get></HTTP></DCPType>
      </GetMap>
    </Request>
    <Exception><Format>application/vnd.ogc.se_xml</Format></Exception>
    <Layer>
      <Title>{group}</Title>
      <SRS>EPSG:3857</SRS><SRS>EPSG:4326</SRS>{credit}{inner}
    </Layer>
  </Capability>
</WMT_MS_Capabilities>
"""


def exception(text: str) -> bytes:
    """A WMS 1.1.1 ServiceExceptionReport."""
    return (f"<?xml version='1.0' encoding='UTF-8'?>\n<ServiceExceptionReport version='1.1.1'>"
            f"<ServiceException>{text}</ServiceException></ServiceExceptionReport>\n").encode()


# ------------------------------------------------------------------ GetMap

class WmsError(ValueError):
    """A request the WMS refuses: the text goes in the exception report."""


@dataclass(frozen=True)
class GetMap:
    bbox: tuple[float, float, float, float]   # in srs; 4326 as lon, lat whatever the version
    width: int
    height: int
    srs: str                                  # EPSG:3857 or EPSG:4326
    layers: tuple[str, ...]


def getmap(params: dict[str, str]) -> GetMap:
    """The GetMap ``params`` asks for, or WmsError saying why not. WMS names
    are not case sensitive, so neither are these keys. The query string is
    the caller's to read: the build names no networking module (test_build_offline)."""
    q = {k.upper(): v for k, v in params.items()}
    try:
        width, height = int(q['WIDTH']), int(q['HEIGHT'])
        bbox = [float(v) for v in q['BBOX'].split(',')]
        srs = (q.get('SRS') or q.get('CRS') or 'EPSG:3857').upper()
    except (KeyError, ValueError):
        raise WmsError('WIDTH, HEIGHT and BBOX are needed') from None
    if srs in MERCATOR:
        srs = 'EPSG:3857'
    if srs not in ('EPSG:3857', 'EPSG:4326'):
        raise WmsError(f'{srs} is not served: EPSG:3857 or EPSG:4326')
    if len(bbox) != 4 or width <= 0 or height <= 0 or width * height > MAX_PIXELS:
        raise WmsError('a BBOX of four and a size within 4096 square')
    if srs == 'EPSG:4326' and q.get('VERSION') == '1.3.0':
        bbox = [bbox[1], bbox[0], bbox[3], bbox[2]]          # 1.3.0's 4326 is lat, lon
    layers = tuple(n for n in q.get('LAYERS', '').split(',') if n)
    return GetMap(tuple(bbox), width, height, srs, layers)


def etag(key) -> str:
    """A strong ETag of ``key``'s repr: whatever says what is drawn and how."""
    return '"' + hashlib.sha1(repr(key).encode()).hexdigest()[:16] + '"'
