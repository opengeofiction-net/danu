"""The contour lines for isofill's thin plate (#408), from a build's GeoPackage.

The plate holds each contour cell at its line's level carried to the cell's
centre, and for that isofill needs the lines themselves, in cells: the burn
keeps only which cells a line crossed, half a cell either way. Read through
GDAL's Arrow stream and the WKB taken apart in numpy - a feature at a time
through OGR's Python objects was 0.48 s on ellarca's 4,814 lines, the stream
0.08 s - with no package beyond numpy and GDAL, which is all danu ships.

Levels are what the burn wrote: ``ele`` rounded to whole metres, as GDAL puts
a double into the Int16 constraints. isofill matches a line to a cell by its
level exactly, so a line rounded otherwise would correct nothing.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from osgeo import ogr

from .isofill_lib import Lines

LAYER = 'contour'


def _dim(t: int) -> int:
    """Coordinates a point, from a WKB type: ISO's thousands (Z, M, ZM) or
    EWKB's high bits."""
    iso = (t & 0x0FFFFFFF) // 1000
    return 2 + (iso in (1, 2)) + 2 * (iso == 3) + bool(t & 0x80000000) + bool(t & 0x40000000)


def _parts(b: memoryview, out_xy: list, out_n: list) -> int:
    """The linestrings in one WKB geometry, appended; how many. Points, and
    anything not a line, are no lines."""
    bo = '<' if b[0] == 1 else '>'
    t = int(np.frombuffer(b, bo + 'u4', 1, 1)[0])
    base = (t & 0x0FFFFFFF) % 1000
    dim = _dim(t)
    if base == 2:                                      # LineString
        n = int(np.frombuffer(b, bo + 'u4', 1, 5)[0])
        if n >= 2:
            a = np.frombuffer(b, bo + 'f8', n * dim, 9).reshape(n, dim)[:, :2]
            out_xy.append(a); out_n.append(n)
            return 1
        return 0
    if base in (5, 7):                                 # MultiLineString, GeometryCollection
        parts = int(np.frombuffer(b, bo + 'u4', 1, 5)[0])
        off, got = 9, 0
        for _ in range(parts):
            sub = b[off:]
            got += _parts(sub, out_xy, out_n)
            off += _wkb_size(sub)
        return got
    return 0


def _wkb_size(b: memoryview) -> int:
    """The bytes one WKB geometry takes, for walking a collection."""
    bo = '<' if b[0] == 1 else '>'
    t = int(np.frombuffer(b, bo + 'u4', 1, 1)[0])
    base = (t & 0x0FFFFFFF) % 1000
    dim = _dim(t)
    if base == 1:
        return 5 + 8 * dim
    if base == 2:
        return 9 + 8 * dim * int(np.frombuffer(b, bo + 'u4', 1, 5)[0])
    if base == 3:
        off = 9
        for _ in range(int(np.frombuffer(b, bo + 'u4', 1, 5)[0])):
            off += 4 + 8 * dim * int(np.frombuffer(b, bo + 'u4', 1, off)[0])
        return off
    off = 9
    for _ in range(int(np.frombuffer(b, bo + 'u4', 1, 5)[0])):
        off += _wkb_size(b[off:])
    return off


def _level(e) -> float | None:
    if e is None:
        return None
    if isinstance(e, bytes):
        e = e.decode('utf-8', 'replace')
    try:
        v = float(e)
    except (TypeError, ValueError):
        return None
    return float(np.floor(v + 0.5)) if np.isfinite(v) else None


def read(gpkg: Path, gt: tuple, layer: str = LAYER) -> Lines:
    """Every line of ``layer`` with a numeric ``ele``, in the cells of the
    raster whose geotransform is ``gt``."""
    ds = ogr.Open(str(gpkg))
    lyr = ds.GetLayerByName(layer) if ds is not None else None
    try:
        return read_layer(lyr, gt)
    finally:
        lyr = ds = None


def read_layer(lyr, gt: tuple) -> Lines:
    """``read`` for an open layer - the editor's contours in memory, under
    whatever spatial filter the caller has set."""
    xy: list = []
    n: list = []
    lev: list = []
    if lyr is not None:
        # a GeoPackage names it; an in-memory layer leaves it to the
        # stream, which says wkb_geometry
        gname = lyr.GetGeometryColumn() or 'wkb_geometry'
        stream = lyr.GetArrowStreamAsNumPy(options=['INCLUDE_FID=NO', 'USE_MASKED_ARRAYS=NO'])
        for batch in stream:
            if gname not in batch:
                gname = next(k for k in batch if k != 'ele' and batch[k].dtype.kind in 'OV')
            for e, g in zip(batch['ele'], batch[gname], strict=True):
                v = _level(e)
                if v is None or g is None:
                    continue
                # bytes each, or, where every geometry of the batch is the
                # same size, one fixed-width void array (GDAL's choice)
                got = _parts(memoryview(g.tobytes() if isinstance(g, np.void) else g), xy, n)
                lev += [v] * got
    if not n:
        return Lines(np.zeros(0, np.int32), np.zeros(0, np.float64), np.zeros(0, np.float32))
    a = np.concatenate(xy)
    a[:, 0] = (a[:, 0] - gt[0]) / gt[1]
    a[:, 1] = (a[:, 1] - gt[3]) / gt[5]
    return Lines(np.asarray(n, np.int32), np.ascontiguousarray(a.ravel()), np.asarray(lev, np.float32))
