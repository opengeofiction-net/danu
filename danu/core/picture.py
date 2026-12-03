"""Where a picture lies on the map (#389): a sketch fitted in JOSM's
PicLayer or QGIS, shown read-only under the contours.

A placement is a GDAL-ordered affine ``(c, a, b, f, d, e)`` from a pixel's
corner coordinates - (0, 0) the image's top-left corner, (w, h) its
bottom-right - to EPSG:3857 metres: ``E = c + a u + b v``,
``N = f + d u + e v``. Corners, not pixel centres, because that is what a
painter draws an image from.

Pure arithmetic and text, no Qt and no GDAL: a GeoTIFF's placement comes
from GDAL in the editor, but a ``.cal`` and a world file are read here.
"""

from __future__ import annotations

import math
from pathlib import Path

A = 6378137.0                       # the Web Mercator sphere, as JOSM's WGS84.a
HALF = math.pi * A                  # the 3857 world's half width, in metres

Placement = tuple[float, float, float, float, float, float]

# looked for beside a picture, first found wins: PicLayer looks for its own
# .cal before a world file, and so does Danu
WORLD_EXTS = {
    '.png': ('.pgw', '.pngw', '.wld'),
    '.jpg': ('.jgw', '.jpgw', '.wld'),
    '.jpeg': ('.jgw', '.jpegw', '.jpgw', '.wld'),
    '.tif': ('.tfw', '.tifw', '.wld'),
    '.tiff': ('.tfw', '.tiffw', '.tifw', '.wld'),
}


class PictureError(ValueError):
    """Why a picture cannot be placed, in words for the mapper."""


def calibration(path: Path) -> Path | None:
    """The calibration beside a picture: ``sketch.png.cal`` first, then a
    world file - ``sketch.pgw`` and the like - or None."""
    cal = path.with_name(path.name + '.cal')
    if cal.is_file():
        return cal
    for ext in WORLD_EXTS.get(path.suffix.lower(), ('.wld',)):
        for p in (path.with_suffix(ext), path.with_suffix(ext.upper())):
            if p.is_file():
                return p
    return None


def watched(path: Path) -> list[Path]:
    """Every file whose change moves or redraws the picture: itself and each
    calibration it could take, present or not, so one saved later is seen."""
    out = [path, path.with_name(path.name + '.cal')]
    for ext in WORLD_EXTS.get(path.suffix.lower(), ('.wld',)):
        out += [path.with_suffix(ext), path.with_suffix(ext.upper())]
    return out


def _lat(n: float) -> float:
    return math.degrees(2 * math.atan(math.exp(n / A)) - math.pi / 2)


def _great_circle(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """JOSM's ``ILatLon.greatCircleDistance``, haversine on WGS84.a."""
    shl = math.sin(math.radians(lat2 - lat1) / 2)
    sho = math.sin(math.radians(lon2 - lon1) / 2)
    return 2 * A * math.asin(math.sqrt(
        shl * shl + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * sho * sho))


def metres_per_unit(e: float, n: float, d: float = 1.0) -> tuple[float, float]:
    """Ground metres to one 3857 metre east and north at (e, n), measured as
    PicLayer's ``getMetersPerEasting`` and ``getMetersPerNorthing`` do. Near
    enough cos(latitude) both ways."""
    lon = lambda x: math.degrees(x / A)                       # noqa: E731
    east = _great_circle(_lat(n), lon(e - d), _lat(n), lon(e + d)) / d / 2
    north = _great_circle(_lat(n - d), lon(e), _lat(n + d), lon(e)) / d / 2
    return east, north


def _properties(text: str) -> dict[str, str]:
    """A Java properties file as PicLayer writes one: ``KEY=value`` lines,
    ``#`` comments. Continuations and escapes never occur in one."""
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line[0] in '#!':
            continue
        for sep in ('=', ':'):
            if sep in line:
                k, v = line.split(sep, 1)
                out[k.strip()] = v.strip()
                break
    return out


def from_cal(text: str, width: int, height: int) -> Placement:
    """A PicLayer ``.cal``, for a ``width`` x ``height`` picture.

    PicLayer draws the picture centred on ``POSITION`` (in the projection's
    units, which for JOSM's default EPSG:3857 are metres), through the
    affine ``M`` in picture pixels, scaled by ``INITIAL_SCALE`` - metres per
    100 pixels when the picture was opened - over the ground metres in a
    projection metre there (``PicLayerAbstract.paint``). The centre is the
    integer half width and height, Java's ``-width / 2``."""
    p = _properties(text)

    def num(key: str, default: float | None = None) -> float:
        if key not in p:
            if default is None:
                raise PictureError(f'the calibration has no {key}')
            return default
        try:
            v = float(p[key].replace(',', '.'))
        except ValueError:
            raise PictureError(f'the calibration\'s {key} is not a number: {p[key]!r}') from None
        if not math.isfinite(v):
            raise PictureError(f'the calibration\'s {key} is {p[key]}')
        return v

    if 'SCALEX' in p:
        raise PictureError('the calibration is in PicLayer\'s old format; '
                           'open the picture in JOSM and save its calibration again')
    x0, y0 = num('POSITION_X'), num('POSITION_Y')
    if abs(x0) > HALF or abs(y0) > HALF:
        raise PictureError('the calibration\'s position is outside the Web Mercator world - '
                           'was JOSM in a projection other than EPSG:3857?')
    scale = num('INITIAL_SCALE')
    m00, m01, m02 = num('M00', 1.0), num('M01', 0.0), num('M02', 0.0)
    m10, m11, m12 = num('M10', 0.0), num('M11', 1.0), num('M12', 0.0)
    me, mn = metres_per_unit(x0, y0)
    kx, ky = scale / me / 100, scale / mn / 100
    cx, cy = width // 2, height // 2
    # pixel corner (u, v) -> q = M (u - cx, v - cy) + (m02, m12); E = x0 + kx qx,
    # N = y0 - ky qy (the picture's y runs down, north up)
    placement = (x0 + kx * (m02 - m00 * cx - m01 * cy), kx * m00, kx * m01,
                 y0 - ky * (m12 - m10 * cx - m11 * cy), -ky * m10, -ky * m11)
    _check(placement)
    return placement


def from_world(text: str) -> Placement:
    """A world file: six numbers, ``A D B E C F``, with (C, F) the centre of
    the top-left pixel - as GDAL and QGIS read and write them - in EPSG:3857.

    PicLayer writes its world files from the picture's corner, half a pixel
    from where GDAL reads them; read here as GDAL does, one PicLayer saved
    lies half a pixel up and left of where JOSM draws it. Its ``.cal`` is
    exact."""
    lines = [s.strip() for s in text.splitlines() if s.strip()]
    if len(lines) < 6:
        raise PictureError(f'a world file holds six numbers, this has {len(lines)}')
    try:
        a, d, b, e, c, f = (float(s.replace(',', '.')) for s in lines[:6])
    except ValueError:
        raise PictureError('the world file\'s six lines are not all numbers') from None
    placement = (c - a / 2 - b / 2, a, b, f - d / 2 - e / 2, d, e)
    _check(placement)
    return placement


def _check(p: Placement) -> None:
    if not all(math.isfinite(v) for v in p):
        raise PictureError('the calibration does not place the picture anywhere')
    if abs(p[1] * p[5] - p[2] * p[4]) < 1e-12:
        raise PictureError('the calibration squashes the picture flat')


def corner(p: Placement, u: float, v: float) -> tuple[float, float]:
    """The 3857 point of picture corner coordinates (u, v)."""
    return p[0] + p[1] * u + p[2] * v, p[3] + p[4] * u + p[5] * v


def lonlat(e: float, n: float) -> tuple[float, float]:
    return math.degrees(e / A), _lat(n)


def to_scene(p: Placement, world: float) -> tuple[float, float, float, float, float, float]:
    """The placement onto the scene, Web Mercator ``world`` units square
    with y down: ``x = (E + HALF) k``, ``y = (HALF - N) k``. Returned as
    ``(m11, m12, m21, m22, dx, dy)``, QTransform's order, so that
    ``x = m11 u + m21 v + dx`` and ``y = m12 u + m22 v + dy``."""
    k = world / (2 * HALF)
    c, a, b, f, d, e = p
    return a * k, -d * k, b * k, -e * k, (c + HALF) * k, (HALF - f) * k
