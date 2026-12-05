"""Terrarium tiles of the published elevation (#397): a MapLibre
``raster-dem`` source, z0-12, built on util at the end of ``danu-build`` and
published with the zone DEMs.

``python3 -m danu.surface.terrarium update PUB [--all]``

What is built, from ``PUB``, the build's publish directory:

- **Source:** each active zone's ``PUB/<zone>/dem-<zone>.tif``, the clamped
  1" DEM, zones from ``PUB/active-zones.txt``. Raw, not the hillshade's
  smoothed copy: in MapLibre the raw DEM shows no banding at the contours,
  and the smoothed one is visibly soft (#397, step 0).
- **Zone cut:** a pixel takes the zone whose square holds its centre, the
  squares from ``PUB/osm-squares/<zone>/``. Sea, squares in no active zone
  and blank squares are height 0. The cut is made after the warp, so a pixel
  on a square's edge averages the fraction of a 1" cell beyond it, from the
  zone's own DEM: its half-cell margin, or whatever that DEM holds there.
- **Encoding:** Terrarium, ``v = h + 32768``, ``R = floor(v / 256)``,
  ``G = floor(v) mod 256``, ``B = floor(frac(v) * 256)``, heights first
  rounded to 0.1 m. 256 px PNGs in EPSG:3857.
- **z12** is warped from the DEMs with ``average``, each parent is the 2x2
  mean of its four children, up to z0.
- **Flat tiles:** a tile with no height anywhere isn't written. nginx
  answers a missing tile with ``flat.png``, so clients always get a tile.

**Incremental.** ``terrarium/state.json`` holds each active zone's DEM size
and mtime and its squares as of the last update. The z12 tiles under the old
and new squares of every zone that changed, came, went, or was renamed are
rebuilt, then their parents. ``--all`` rebuilds everything, and the first
update (no ``state.json``) does that too. A tile is replaced only when its
bytes change, written to a temporary name and renamed into place, so rsync
sends only what really changed. A tile that has become flat is removed.

``terrarium.json`` beside the tree is a TileJSON 3.0 file, so a MapLibre
source is one ``url``.
"""

from __future__ import annotations

import argparse
import json
import math
import multiprocessing
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..core.square import SquareName

Z = 12
TILE = 256
Q = 0.1                                  # metres: heights are rounded to this before encoding
R = 6378137.0
HALF = math.pi * R
DIR = 'terrarium'
STATE = 'state.json'
FLAT = 'flat.png'
TILEJSON = 'terrarium.json'
URL = 'https://data.opengeofiction.net/dem/terrarium/{z}/{x}/{y}.png'
COPYRIGHT = 'https://wiki.opengeofiction.net/index.php/OpenGeofiction:Copyright'
ATTRIBUTION = f'© <a href="{COPYRIGHT}">OpenGeofiction contributors, CC BY-NC-SA 3.0</a>'
STATE_VERSION = 1

Tile = tuple[int, int, int]               # z, x, y


# ------------------------------------------------------------------ encoding
def encode(h: np.ndarray) -> np.ndarray:
    """Heights in metres -> (3, rows, cols) uint8 Terrarium, rounded to ``Q``."""
    v = np.round(np.asarray(h, np.float64) / Q) * Q + 32768.0
    v = np.clip(v, 0.0, 65535.99)
    whole = np.floor(v)
    return np.stack([np.floor(whole / 256), whole % 256, np.floor((v - whole) * 256)]).astype(np.uint8)


def decode(rgb: np.ndarray) -> np.ndarray:
    """(3, rows, cols) Terrarium -> heights in metres."""
    r, g, b = (rgb[i].astype(np.float64) for i in range(3))
    return r * 256 + g + b / 256 - 32768.0


def flat(h: np.ndarray) -> bool:
    """Whether ``encode(h)`` decodes to zero everywhere: ``encode`` keeps
    ``round(h / Q)`` steps, so this is that being zero throughout.
    ``test_flat_is_what_encodes_flat`` holds the two together."""
    return not np.any(np.round(np.asarray(h, np.float64) / Q))


# ---------------------------------------------------------------- tile maths
def bounds(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    """A tile's EPSG:3857 bounds: west, south, east, north."""
    size = 2 * HALF / 2 ** z
    return -HALF + x * size, HALF - (y + 1) * size, -HALF + (x + 1) * size, HALF - y * size


def _merc_y(lat: float) -> float:
    lat = max(-85.0511287798, min(85.0511287798, lat))
    return R * math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))


def _lat(y):
    return np.degrees(2 * np.arctan(np.exp(np.asarray(y) / R)) - math.pi / 2)


def tiles_over(square: SquareName, z: int = Z) -> set[tuple[int, int]]:
    """The (x, y) of the zoom-``z`` tiles a degree square touches - those whose
    pixels' centres could fall in it."""
    n = 2 ** z
    size = 2 * HALF / n
    x0, x1 = R * math.radians(square.lon), R * math.radians(square.lon + 1)
    y0, y1 = _merc_y(square.lat), _merc_y(square.lat + 1)
    # widened by a hair each way: a square edge on a tile edge (every 45
    # degrees of longitude at z12) may round either way, and a tile too many
    # is harmless where one too few leaves a hole
    eps = 1e-9
    tx0, tx1 = math.floor((x0 + HALF) / size - eps), math.floor((x1 + HALF) / size + eps)
    ty0, ty1 = math.floor((HALF - y1) / size - eps), math.floor((HALF - y0) / size + eps)
    return {(x, y) for x in range(max(0, tx0), min(n - 1, tx1) + 1)
            for y in range(max(0, ty0), min(n - 1, ty1) + 1)}


def parent(t: Tile) -> Tile:
    z, x, y = t
    return z - 1, x // 2, y // 2


def pixel_squares(z: int, x: int, y: int) -> tuple[np.ndarray, np.ndarray]:
    """The degree square of each pixel's centre: (lon of each column, lat of
    each row), whole degrees, south-west corners. Half-open: a centre on a
    degree line is in the square east or north of it, as ``floor`` says."""
    w, s, e, n = bounds(z, x, y)
    step = (e - w) / TILE
    centres = w + (np.arange(TILE) + 0.5) * step
    lons = np.floor(np.degrees(centres / R)).astype(int)
    rows = n - (np.arange(TILE) + 0.5) * step
    lats = np.floor(_lat(rows)).astype(int)
    return lons, lats


# ------------------------------------------------------------------- zones
@dataclass(frozen=True)
class Zone:
    name: str
    dem: str
    signature: tuple[int, int]            # the DEM's size and mtime_ns
    squares: frozenset[tuple[int, int]]   # (lon, lat) south-west corners

    def state(self) -> dict:
        return {'dem': list(self.signature), 'squares': sorted([list(s) for s in self.squares])}


def active_zones(pub: Path) -> dict[str, Zone]:
    """The zones the renderers load, as ``danu-build`` last listed them, with
    their DEMs and squares. ``danu-build`` lists only zones with a DEM; one
    listed without is left out, so its tiles are removed as if it had gone
    inactive, and come back on the run after its DEM does."""
    try:
        names = [s.strip() for s in (pub / 'active-zones.txt').read_text().splitlines()]
    except OSError:
        return {}
    out = {}
    for name in names:
        if not name or name.startswith('#'):
            continue
        dem = pub / name / f'dem-{name}.tif'
        try:
            st = dem.stat()
        except OSError:
            continue
        squares = set()
        for f in (pub / 'osm-squares' / name).glob('*.osm.xz'):
            try:
                sq = SquareName.from_filename(f.name)
            except ValueError:
                continue                  # EMPTY.osm.xz and the like
            squares.add((sq.lon, sq.lat))
        out[name] = Zone(name, str(dem), (st.st_size, st.st_mtime_ns), frozenset(squares))
    return out


def owners(zones: dict[str, Zone]) -> dict[tuple[int, int], str]:
    """Each square's zone. Nothing here checks for a square in two zones:
    the drop and ``danu.core.zones`` refuse one, and were one to slip
    through by hand, the first zone by name takes it, the same every run."""
    out: dict[tuple[int, int], str] = {}
    for name in sorted(zones):
        for sq in zones[name].squares:
            out.setdefault(sq, name)
    return out


def _squares_tiles(squares) -> set[tuple[int, int]]:
    out = set()
    for lon, lat in squares:
        out |= tiles_over(SquareName(lon, lat))
    return out


def dirty_z12(old: dict, zones: dict[str, Zone]) -> set[tuple[int, int]]:
    """The z12 tiles to rebuild: under the old and the new squares of each
    zone whose DEM or squares changed, which became active, or went."""
    out = set()
    for name in set(old) | set(zones):
        now = zones[name].state() if name in zones else None
        if old.get(name) == now:
            continue
        for st in (old.get(name), now):
            if st:
                out |= _squares_tiles(tuple(s) for s in st['squares'])
    return out


# ------------------------------------------------------------ the workers
_W: dict = {}


def _gdal():
    """GDAL, raising: imported here, so the tile maths needs no GDAL."""
    from osgeo import gdal
    gdal.UseExceptions()
    return gdal


def _init(zones: dict[str, Zone], root: str, comp: int) -> None:
    gdal = _gdal()
    gdal.SetCacheMax(64 << 20)            # per worker; a tile reads a few blocks
    _W.update(zones=zones, owners=owners(zones), root=root, comp=comp, dems={})


def _dem(name: str):
    gdal = _gdal()
    ds = _W['dems'].get(name)
    if ds is None:
        ds = _W['dems'][name] = gdal.Open(_W['zones'][name].dem)
    return ds


def render_z12(x: int, y: int) -> np.ndarray:
    """A z12 tile's heights: each pixel from the zone whose square holds its centre."""
    gdal = _gdal()
    lons, lats = pixel_squares(Z, x, y)
    h = np.zeros((TILE, TILE))
    by_zone: dict[str, list[tuple[int, int]]] = {}
    for lon in np.unique(lons):
        for lat in np.unique(lats):
            name = _W['owners'].get((int(lon), int(lat)))
            if name is not None:
                by_zone.setdefault(name, []).append((int(lon), int(lat)))
    for name, squares in by_zone.items():
        # no nodata named: the DEMs have none, and a nodata of 0 has GDAL
        # warn of every height that rounds to it
        w = gdal.Warp('', _dem(name), format='MEM', dstSRS='EPSG:3857', outputBounds=bounds(Z, x, y),
                      width=TILE, height=TILE, resampleAlg='average', multithread=False)
        a = w.ReadAsArray().astype(np.float64)
        w = None
        a[~np.isfinite(a)] = 0
        mask = np.zeros((TILE, TILE), bool)
        for lon, lat in squares:
            mask |= (lats == lat)[:, None] & (lons == lon)[None, :]
        h[mask] = a[mask]
    return h


def png_bytes(rgb: np.ndarray, level: int = 9) -> bytes:
    gdal = _gdal()
    mem = gdal.GetDriverByName('MEM').Create('', rgb.shape[2], rgb.shape[1], 3, gdal.GDT_Byte)
    for i in range(3):
        mem.GetRasterBand(i + 1).WriteArray(rgb[i])
    name = f'/vsimem/terrarium-{os.getpid()}.png'
    gdal.GetDriverByName('PNG').CreateCopy(name, mem, options=[f'ZLEVEL={level}'])
    try:
        return bytes(gdal.VSIGetMemFileBuffer_unsafe(name))
    finally:
        gdal.Unlink(name)


def read_tile(path: Path) -> np.ndarray | None:
    gdal = _gdal()
    if not path.exists():
        return None
    return decode(gdal.Open(str(path)).ReadAsArray())


def tile_path(root: Path, t: Tile) -> Path:
    z, x, y = t
    return root / str(z) / str(x) / f'{y}.png'


def put(path: Path, h: np.ndarray, comp: int = 9) -> str:
    """Write ``h`` to ``path`` if it changed: 'new', 'changed', 'same',
    'removed' (now flat) or 'flat' (flat, and was not there)."""
    if flat(h):
        if path.exists():
            path.unlink()
            return 'removed'
        return 'flat'
    data = png_bytes(encode(h), comp)
    try:
        if path.read_bytes() == data:
            return 'same'
        was = 'changed'
    except OSError:
        was = 'new'
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.{os.getpid()}')
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return was


def _z12_job(xy: tuple[int, int]) -> str:
    x, y = xy
    return put(tile_path(Path(_W['root']), (Z, x, y)), render_z12(x, y), _W['comp'])


def _parent_job(t: Tile) -> str:
    z, x, y = t
    root = Path(_W['root'])
    h = np.zeros((2 * TILE, 2 * TILE))         # a child not there is flat: 0
    for dx in (0, 1):
        for dy in (0, 1):
            c = read_tile(tile_path(root, (z + 1, 2 * x + dx, 2 * y + dy)))
            if c is not None:
                h[dy * TILE:(dy + 1) * TILE, dx * TILE:(dx + 1) * TILE] = c
    return put(tile_path(root, t), h.reshape(TILE, 2, TILE, 2).mean(axis=(1, 3)), _W['comp'])


# ------------------------------------------------------------------ update
def existing(root: Path, z: int = Z) -> set[tuple[int, int]]:
    """The tiles of level ``z`` there now, as (x, y)."""
    out = set()
    for d in (root / str(z)).glob('*'):
        if d.is_dir() and d.name.isdigit():
            out |= {(int(d.name), int(f.stem)) for f in d.glob('*.png') if f.stem.isdigit()}
    return out


def read_state(root: Path) -> dict | None:
    try:
        data = json.loads((root / STATE).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get('version') != STATE_VERSION:
        return None
    zones = data.get('zones')
    # anything not as written is a reason to rebuild everything, not to guess
    if not isinstance(zones, dict) or not all(
            isinstance(z, dict) and isinstance(z.get('dem'), list) and isinstance(z.get('squares'), list)
            and all(isinstance(q, list) and len(q) == 2 for q in z['squares']) for z in zones.values()):
        return None
    return zones


def write_json(path: Path, data: dict) -> None:
    """Written whole and renamed into place, and only if it changed: so its
    mtime says when the tiles last did, and rsync leaves it alone."""
    text = json.dumps(data, indent=1, sort_keys=True) + '\n'
    try:
        if path.read_text() == text:
            return
    except OSError:
        pass
    tmp = path.with_name(f'.{path.name}.{os.getpid()}')
    tmp.write_text(text)
    os.replace(tmp, path)


def tilejson(zones: dict[str, Zone], url: str = URL) -> dict:
    sq = [s for z in zones.values() for s in z.squares]
    if sq:
        b = [min(s[0] for s in sq), min(s[1] for s in sq), max(s[0] for s in sq) + 1, max(s[1] for s in sq) + 1]
    else:
        b = [-180, -85.0511, 180, 85.0511]
    return {'tilejson': '3.0.0', 'name': 'OpenGeofiction elevation', 'tiles': [url],
            'encoding': 'terrarium', 'minzoom': 0, 'maxzoom': Z, 'tileSize': TILE,
            'bounds': [max(-180, b[0]), max(-85.0511, b[1]), min(180, b[2]), min(85.0511, b[3])],
            'attribution': ATTRIBUTION}


def update(pub: Path, everything: bool = False, processes: int | None = None, url: str = URL,
           comp: int = 9, report=print) -> dict:
    """Bring ``pub/terrarium`` up to date with the active zones. Returns the
    counts of what each level did."""
    pub = Path(pub)
    root = pub / DIR
    root.mkdir(parents=True, exist_ok=True)
    zones = active_zones(pub)
    old = None if everything else read_state(root)
    started = time.time()
    if old is None:
        # everything: every tile the zones cover and every z12 tile there now;
        # each level below adds every tile there now at that level. So one no
        # zone covers any more is found flat and removed, at any level
        todo = _squares_tiles(s for z in zones.values() for s in z.squares) | existing(root)
        how = 'all'
    else:
        todo = dirty_z12(old, zones)
        how = 'incremental'
    counts: dict = {'mode': how, 'zones': len(zones), 'levels': {}}
    processes = processes or max(1, min(os.cpu_count() or 1, 20))
    if todo:
        ctx = multiprocessing.get_context('spawn')      # see sea_mask: fork and GDAL's locks
        with ctx.Pool(processes, _init, (zones, str(root), comp)) as pool:
            level = Z
            tiles = sorted(todo)
            jobs: list = tiles
            fn = _z12_job
            while True:
                t = time.time()
                done: dict = {}
                for result in pool.imap_unordered(fn, jobs, chunksize=8):
                    done[result] = done.get(result, 0) + 1
                done['seconds'] = round(time.time() - t, 1)
                counts['levels'][level] = done
                report(f'terrarium z{level}: {len(jobs)} tiles, '
                       + ', '.join(f'{k} {v}' for k, v in done.items() if k != 'seconds') + f' in {done["seconds"]} s')
                if level == 0:
                    break
                level -= 1
                if fn is _z12_job:
                    tiles = sorted({parent((Z, x, y)) for x, y in tiles})
                else:
                    tiles = sorted({parent(t) for t in tiles})
                if how == 'all':
                    tiles = sorted(set(tiles) | {(level, x, y) for x, y in existing(root, level)})
                jobs, fn = tiles, _parent_job
    flat_png = root / FLAT
    data = png_bytes(encode(np.zeros((TILE, TILE))), comp)
    if not flat_png.exists() or flat_png.read_bytes() != data:
        tmp = flat_png.with_name(f'.{FLAT}.{os.getpid()}')
        tmp.write_bytes(data)
        os.replace(tmp, flat_png)
    write_json(pub / TILEJSON, tilejson(zones, url))
    write_json(root / STATE, {'version': STATE_VERSION,
                              'zones': {n: z.state() for n, z in sorted(zones.items())}})
    counts['seconds'] = round(time.time() - started, 1)
    report(f'terrarium {how}: {len(zones)} zones, {len(todo)} z12 tiles considered in {counts["seconds"]} s')
    return counts


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog='python3 -m danu.surface.terrarium',
                                 description='Terrarium tiles of the published elevation (#397).')
    sub = ap.add_subparsers(dest='command', required=True)
    up = sub.add_parser('update', help='bring PUB/terrarium up to date with the active zones')
    up.add_argument('pub', type=Path, help="the build's publish directory, holding active-zones.txt")
    up.add_argument('--all', action='store_true', help='rebuild every tile, not only those whose zones changed')
    up.add_argument('--processes', type=int, default=None, help='workers (default: the CPUs, at most 20)')
    up.add_argument('--url', default=URL, help='the tile address terrarium.json names')
    a = ap.parse_args(argv)
    update(a.pub, everything=a.all, processes=a.processes, url=a.url)
    return 0


if __name__ == '__main__':
    sys.exit(main())
