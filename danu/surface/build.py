"""From contour squares to a DEM: extent, collect, rasterise, drawn area,
water, interpolate, clamp.

There is one implementation of these stages and this is it. The editor calls
the functions; ``danu-build-zone`` calls ``python -m danu.surface.build`` and
carries on from the DEM with the stages that only a publisher needs - smoothing
for the hillshade, the Mercator copies, the contour extract, the ``.hgt``
archive. Until phase 4 the shell had its own copy of everything above the DEM
and the golden test held the two to the same reference cell for cell; the copy
is gone, and the reasoning that lived in its comments is in the docstrings here.

Parameters come through ``danu.surface.params`` from the shared file
``danu/params/elevation.toml``, with no defaults. The resolution is taken as an
argument rather than from the file, because the golden reference is built at 3
arcseconds so it stays committable, and the shell passes ``--arcsec`` for the
same reason.

The golden test still runs the whole shell script against that reference, so
the surface is still pinned cell for cell. What it no longer does is hold two
implementations to each other, because there are not two.

Where the two callers legitimately differ: the shell builds a *zone*, every
square in the directory, and the editor builds a *working set*. For a square in
the middle of a drawn zone the editor's surface near the set's edge will differ
from the zone build's, because the zone had the neighbours' contours to look at
and the set does not. That is expected, and it is why the golden fixture is a
single square: there the two are the same job.
"""

from __future__ import annotations

import hashlib
import json
import lzma
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, replace
from importlib import resources
from pathlib import Path
from typing import Callable, Iterable

import numpy as np
from osgeo import gdal, ogr

from ..core.save import STAGE_MARKER
from ..core.square import (
    FLAT_KINDS,
    SquareName,
    has_constraints,
    has_elevation,
    list_squares,
    loose_squares,
    parse_ele,
    read_square,
)
from . import NODATA, cliff, drawn_mask, held, isofill_lib, land_clamp, plate_lines, saddle, sea_mask
from .params import Params

gdal.UseExceptions()
# The first pass, kept beside the surface for the overlay to read, with the
# geotransform of the raster it was filled from. Named here because three
# places have to agree about it - the fill writes it, the build clears the last
# one, and first_pass_classes looks for it - and a convention they each spell
# out separately is one that can quietly stop holding.
#
# What travels with it is what the reader has to agree with to be reading its
# own fill. The geotransform, because a shape is not a grid - a working set
# moved one square over has the same pixel dimensions and different ground
# under them. And the values the first pass was run with, because
# first_pass_classes is handed params of its own and would otherwise ignore
# them entirely whenever a kept pass existed.
#
# What is not covered is a different mask over the same grid with the same
# parameters: the mask shapes the fill and is not hashed here. Nothing produces
# one - the drawn mask is derived from the constraints - and hashing 8.6 million
# bytes on every edit to catch it is not a trade worth making.
PASS1 = 'pass1.npz'


def _pass1_file(work: Path) -> Path:
    return Path(work) / PASS1


# the shell's own test for "ele is a number", in the GeoPackage's SQLite
NONNUM = ("NOT ((ele GLOB '[0-9]*' OR ele GLOB '-[0-9]*') "
          "AND ele NOT GLOB '*[^-0-9.]*')")
CREATE = ['TILED=YES', 'COMPRESS=DEFLATE']
# the lakes burned at their levels, NODATA beyond: rasterise() makes it, the
# clamp reads it
LAKE_CELLS = 'lake-cells.tif'
HELD = 'held'                    # the graded waterways' layer, and their raster's stem
SADDLE = 'saddle'                # each saddle's pass, as lines burned with the constraints
CLIFF = 'cliff'                  # each cliff with a top and a height, whose foot is burned
Log = Callable[[str], None]


def _quiet(_: str) -> None:
    pass


# How much of a machine the fill may take. What is compared with it is
# isofill's honest peak with GDAL's block cache, and a fifth more (isofill
# 0.17.0); it was half the machine while the reckoning was half the peak. Three
# quarters leaves a quarter for everything else the mapper has open, and lets
# util (36 GB, 24 of it guaranteed) use the file's 22000.
MEM_SHARE = 0.75


def machine_mb() -> float | None:
    """How much memory this machine has, in megabytes, or None where it cannot
    be told.

    ``max_mem_mb`` in elevation.toml is 22000, which keeps the peak near
    util's guaranteed 24 GB. It is the server's number, and the editor was
    using it too, on whatever a mapper happens to have.

    What this asks for is the machine's *total*, not what is free at the
    moment. Free memory moves while the editor is open, and a budget taken from
    it would decide to band a raster on Tuesday that it held whole on Monday -
    so the same mapper would get two different surfaces from the same contours
    depending on what else they had running. A machine's size does not change,
    so this decides the same way twice."""
    try:                                      # Linux
        with open('/proc/meminfo', encoding='utf-8') as fh:
            for line in fh:
                if line.startswith('MemTotal:'):
                    return float(line.split()[1]) / 1024
    except OSError:
        pass
    try:                                      # other POSIX
        return (os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES')) / (1024 * 1024)
    except (AttributeError, ValueError, OSError):
        pass
    if sys.platform == 'win32':
        import ctypes

        class _Status(ctypes.Structure):
            _fields_ = [('dwLength', ctypes.c_ulong), ('dwMemoryLoad', ctypes.c_ulong),
                        ('ullTotalPhys', ctypes.c_ulonglong), ('ullAvailPhys', ctypes.c_ulonglong),
                        ('ullTotalPageFile', ctypes.c_ulonglong),
                        ('ullAvailPageFile', ctypes.c_ulonglong),
                        ('ullTotalVirtual', ctypes.c_ulonglong),
                        ('ullAvailVirtual', ctypes.c_ulonglong),
                        ('ullAvailExtendedVirtual', ctypes.c_ulonglong)]

        status = _Status()
        status.dwLength = ctypes.sizeof(_Status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return status.ullTotalPhys / (1024 * 1024)
    return None


def memory_budget(params: Params, log: Log = _quiet) -> int:
    """What the fill may hold: the file's budget, or this machine's share of
    itself, whichever is less.

    The file's number is a ceiling rather than a target. Lowering it does not
    change what the surface should be - it changes which path computes it,
    since the binary bands a raster it cannot hold whole and a banded second
    pass is an approximation.

    That is a real cost and worth naming: a machine too small to hold the
    raster gets a surface the server would not have produced. There is no
    alternative on that machine - the whole raster does not fit - so the choice
    is between an approximation and a failure, and it is taken deliberately.
    What is avoided by asking for the machine's size rather than its free
    memory is the worse version, where the same machine answers differently
    from one day to the next."""
    budget = int(params.max_mem_mb)
    here_total = machine_mb()
    if here_total is None:
        return budget
    here = int(here_total * MEM_SHARE)
    if here < budget:
        log(f'  {here} MB is this machine\'s share of itself, below the {budget} MB the '
            f'parameters allow: taking the lower, so a raster above it is banded '
            f'rather than held')
        return here
    return budget


def _fill_identity(params: Params, nodata: float | None) -> np.ndarray:
    """What the first pass was run with, as numbers a kept pass can carry:
    the nodata that decides which cells are constraints, and the three values
    that reach it. ``nan`` for no nodata, compared with ``equal_nan``.

    Those three are all of them. ``isofill_lib.run`` sets radius, barrier and
    pass 2 on the C params and leaves grad_min at the library's default, and of
    those only radius and barrier shape the first pass - pass 2 is the step
    after it. grad_min is carried because the file's value is held equal to
    that default by two tests in tests/golden/test_editor_surface.py - one
    reading the binary's usage text, one the library's own defaults - and a
    change to either would change the fill.
    ``threads`` does not change an answer. So this is the whole of what a kept
    pass has to have been filled with, not a sample of it; if another Params
    field ever reaches pass 1, it belongs here."""
    return np.array([np.nan if nodata is None else float(nodata),
                     float(params.fill_cells), float(params.barrier_cells),
                     float(params.grad_min)], dtype=float)


# ------------------------------------------------------------------ grid

@dataclass(frozen=True)
class Grid:
    """The raster every stage shares: whole degrees, with half a cell added on
    every side so cell centres sit on the degree lines.

    SRTM is grid registered - pixel centres on whole arcseconds - so the raster
    corner sits half a pixel outside the degree line. The master and the 3
    arcsecond products each need that offset at their own spacing: using one for
    the other leaves a fractional sample count per degree, and SRTMHGT takes
    1201 or 3601 samples square and nothing in between, so it then refuses every
    slice. ``te_at`` takes the spacing for that reason."""

    west: int
    east: int
    south: int
    north: int
    arcsec: float

    @property
    def res(self) -> float:
        return self.arcsec / 3600

    def te_at(self, arcsec: float) -> tuple[float, float, float, float]:
        """gdal's -te at some other spacing: minx miny maxx maxy. Formatted to
        nine places and read back, as the shell wrote it, so that a grid origin
        is the same number whoever computed it."""
        half = arcsec / 7200
        raw = (self.west - half, self.south - half, self.east + half, self.north + half)
        return tuple(float(f'{v:.9f}') for v in raw)

    @property
    def te(self) -> tuple[float, float, float, float]:
        return self.te_at(self.arcsec)

    @property
    def size(self) -> tuple[int, int]:
        w, s, e, n = self.te
        return round((e - w) / self.res), round((n - s) / self.res)


def squares_with_constraints(zone_dir: Path, names: Iterable[SquareName] | None = None,
                             log: Log = _quiet,
                             listing: dict[SquareName, Path] | None = None) -> dict[SquareName, Path]:
    """The squares that hold any ``ele``, by name; the rest are templates.

    A zone's directory carries the blank templates handed out to mappers - one
    frame way, no contours - alongside the squares which have been filled in,
    and building over the blanks costs pixels for nothing: a third of them on
    zone-roantra, plus a published ``.hgt`` of pure zeroes for each. Which
    squares hold something is decided by reading the files rather than by taking
    the extent of the collected geometry: a square is cut out of its DEM on
    pixel boundaries, so lines clipped at its edge overhang by half a cell, and
    a square starting at 26 degrees yields geometry from 25.9996 - which floors
    to the wrong degree. Any tolerance that fixes that is wide enough to discard
    a genuine sliver of data, whereas the filename says exactly which degree
    square a file describes.

    ``listing`` is that directory listing, where the caller has already made
    one and would otherwise be walking the directory twice."""
    staged = is_staging(zone_dir)
    found = (list_squares(zone_dir, compressed_only=not staged) if listing is None
             else dict(listing))
    if names is not None:
        wanted = set(names)
        found = {n: p for n, p in found.items() if n in wanted}
    elif not staged:
        # a bare .osm here is a drop nobody packed, and the zone would be built
        # without that mapper's work in it. In a staging directory it is meant
        loose = loose_squares(zone_dir)
        if loose:
            log(f'  WARNING: not read, being uncompressed: {" ".join(f.name for f in loose)}')
            log('  the squares are held as .osm.xz - xz these and remove the .osm')
    return {n: p for n, p in found.items() if has_constraints(str(p))}


def is_staging(zone_dir: Path) -> bool:
    """Whether this directory is one ``danu.core.save.stage_zone`` made.

    It decides one thing: whether a bare ``.osm`` beside the squares is meant.
    In a zone directory it is a drop somebody never packed, and reading it
    would build a zone from a file nobody else can see; in a staging directory
    it is how the editor hands over the square it has in memory, uncompressed
    because the build is about to expand it anyway."""
    return (Path(zone_dir) / STAGE_MARKER).exists()


def grid_for(names: Iterable[SquareName], arcsec: float) -> Grid:
    """The bounding whole degrees of the squares that hold constraints."""
    names = list(names)
    if not names:
        raise ValueError('no squares with constraints: nothing to build')
    return Grid(west=min(n.lon for n in names), east=max(n.lon for n in names) + 1,
                south=min(n.lat for n in names), north=max(n.lat for n in names) + 1,
                arcsec=float(arcsec))


# --------------------------------------------------------------- collect

def lines_osmconf(work: Path) -> Path:
    """GDAL's OSM config with closed ways read as lines.

    This is the difference between a coastline being a constraint and not being
    one. A coastline is drawn closed and tagged ``natural=coastline``, ``natural``
    is on GDAL's list of area keys, so the driver calls the way an area and files
    it under ``multipolygons`` - a layer the collect reads nothing from, and which
    does not carry ``ele`` anyway. The contours survive only because they are
    tagged with nothing but ``ele``.

    Silently, and the sea then has nothing holding it down: the fill runs its
    whole radius out from the lowest contour it can see and the zero line lands
    there instead of on the shore. On zone-axian that put 99% of the published
    ele=0 vertices more than 500 m out to sea, a median of 1,693 m.

    Derived from the packaged ``osmconf.ini``, with ``closed_ways_are_polygons``
    emptied and the rest as it is, rather than kept as a second copy."""
    text = resources.files('danu.surface').joinpath('osmconf.ini').read_text(encoding='utf-8')
    text = re.sub(r'^closed_ways_are_polygons=.*$', 'closed_ways_are_polygons=', text, flags=re.M)
    out = work / 'osmconf-lines.ini'
    out.write_text(text, encoding='utf-8')
    return out


def lake_rings(path: Path, name: SquareName | None = None) -> tuple[list, int]:
    """The lakes a square holds at a level, as (key, ele, rings of (lon, lat)),
    islands among the rings - ``checks.inside.held``, which the editor's
    preview asks too: each body of ``natural=water`` with a numeric ``ele`` of
    its own and no contour at another level inside it, a relation by its
    members whatever its ``type`` (the OSM driver assembles only one typed
    multipolygon, and an imported one keeps none). And how many with a level
    were not held. The key, ``way/<id>`` or ``relation/<id>``, is what the
    preview keeps each by."""
    from ..checks.inside import held_of
    if not _holds_water(path):
        return [], 0
    lakes, spanned = held_of(_read(path, name))
    return [(key, ele, rings) for key, (ele, rings) in lakes.items()], spanned


def backwards_coasts(path: Path, name: SquareName | None = None) -> list[str]:
    """The coastline rings a square draws clockwise round land -
    ``checks.inside.backwards_coasts`` - said, since the water from the
    coastline's direction reads what each holds as sea. Sangria's island
    built that way with everything below about 200 m at 0 m."""
    from ..checks.inside import backwards_of
    if not _holds(path, (b"'coastline'", b'"coastline"')):
        return []
    return [f.text for f in backwards_of(_read(path, name))]


_last_parsed: tuple = (None, None, None)

# What each square said the last times it was read - its way counts, its held
# lakes, its backwards coasts - by its name and its file's contents. Those
# three are the build's own Python reading of the XML, and in the editor they
# were 12 s of a 31 s build on roantra's 3x3: every square read again for
# every build, though an edit changes one. Pure Python, so they also held the
# GIL the whole time, and a mapper drawing beside a build felt it - batches of
# GIL-releasing calls on another thread ran up to 30 times their idle time
# during collect and not at all in the stages GDAL and isofill run.
#
# By contents, not by path and time: a clean square is staged as a link to
# its .osm.xz and expanded to the same scratch file every build, and an edited
# one is written afresh each build whether or not it changed since.
_FACTS: dict = {}
_FACTS_KEEP = 64


def _digest(path: Path) -> str:
    h = hashlib.blake2b(digest_size=16)
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _facts_key(name, digest: str) -> tuple:
    """The key a square's reading is kept by: its name and its contents' digest
    - of the file as staged, the archive for a clean square: the same bytes are
    the same square, and it is the smaller file to hash (hashlib lets go of the
    GIL as it does). And the reading functions, so a test that replaces one is
    answered by it."""
    return (str(name), digest, lake_rings, backwards_coasts)


def graded_runs(path: Path, name: SquareName | None = None) -> tuple[list, set]:
    """The square's graded waterways - ``held.graded`` - as (way id, run) for
    each run, and the ids of the nodes in them, which are not spot heights
    (#372)."""
    if not _holds(path, held.WORDS):
        return [], set()
    by_way, nodes = held.graded(_parsed(path, name))
    return [(wid, run) for wid, rs in sorted(by_way.items()) for run in rs], nodes


def saddle_lines(path: Path, name: SquareName | None = None) -> tuple[list, int]:
    """Each saddle's pass, as (node id, lines) - ``saddle.lines`` against the
    square's own contours - and how many saddles the contours round them did
    not show as one, which stay spot heights alone (#191)."""
    if not _holds(path, saddle.WORDS):
        return [], 0
    from ..checks.spots import _Segments
    square = _parsed(path, name)
    segments = None
    out, unread = [], 0
    for nid, node in sorted(square.nodes.items()):
        if not saddle.is_saddle(node):
            continue
        ele = parse_ele(node.tags.get('ele'))
        if ele is None:
            continue
        if segments is None:
            segments = _Segments(square).arrays()
        got = saddle.lines(segments, node.lon, node.lat, ele)
        if got:
            out.append((nid, got))
        else:
            unread += 1
    return out, unread


def cliff_lines(path: Path, name: SquareName | None = None) -> list:
    """The square's cliffs as (way id, points, foot level): every one, a wall
    whatever it carries, the foot level ``cliff.levels``'s where it has a top
    and a height and None where not (#191)."""
    if not _holds(path, cliff.WORDS):
        return []
    square = _parsed(path, name)
    out = []
    for wid, way in sorted(square.ways.items()):
        if not cliff.is_cliff(way):
            continue
        got = cliff.levels(way)
        pts = square.coords(way)
        if len(pts) >= 2:
            out.append((wid, pts, got[1] if got else None))
    return out


def _square_facts(key: tuple, source: Path, name) -> tuple:
    """(way counts, (held lakes, lakes not held), backwards coasts, (graded
    runs, their nodes), (saddles' passes, saddles not read)) for the square,
    read from ``source`` - its expanded copy - unless the same contents were
    read before."""
    got = _FACTS.get(key)
    if got is None:
        got = (_way_counts(source), lake_rings(source, name), backwards_coasts(source, name),
               graded_runs(source, name), saddle_lines(source, name), cliff_lines(source, name))
        _FACTS[key] = got
        while len(_FACTS) > _FACTS_KEEP:
            del _FACTS[next(iter(_FACTS))]
    return got


def _piece(cache: Path, name, digest: str, source: Path) -> Path:
    """A square's constraints alone, as ``collect`` would translate them from
    it - its ``contour`` and ``spot`` layers - kept in ``cache`` by its name and
    contents. GDAL's reading of the OSM file, twice a square, was 2.9 s of every
    build of roantra's 3x3 though an edit changes one square; appending from
    this is a GeoPackage copy. The square's earlier pieces go, so the cache
    holds one a square."""
    piece = cache / f'{name}-{digest}.gpkg'
    if piece.exists():
        return piece
    cache.mkdir(parents=True, exist_ok=True)
    for old in cache.glob(f'{name}-*.gpkg'):
        if old.name.endswith('.part.gpkg'):
            # another process's, being written - unless it is an hour old,
            # left by a build that died halfway
            try:
                if time.time() - old.stat().st_mtime > 3600:
                    old.unlink(missing_ok=True)
            except OSError:
                pass
            continue
        try:
            old.unlink(missing_ok=True)
        except OSError:
            # Windows: another window's build has it open. It goes the
            # next time this square's piece is made
            pass
    # this process's and thread's own: the cache outlives a session and two
    # windows may translate the same square at once
    part = cache / f'{name}-{digest}.{os.getpid()}-{threading.get_ident()}.part.gpkg'
    part.unlink(missing_ok=True)
    gdal.VectorTranslate(str(part), str(source), options=gdal.VectorTranslateOptions(
        format='GPKG', layers=['lines'], where='ele IS NOT NULL', layerName='contour',
        geometryType='LINESTRING'))
    gdal.VectorTranslate(str(part), str(source), options=gdal.VectorTranslateOptions(
        format='GPKG', layers=['points'], where='ele IS NOT NULL', layerName='spot',
        accessMode='append'))
    try:
        part.replace(piece)          # whole or not at all: a build stopped halfway leaves none
    except OSError:
        # Windows: another window made the same piece and has it open. It
        # was whole as it was put there, and of the same digest
        part.unlink(missing_ok=True)
    return piece


def _parsed(path: Path, name: SquareName | None):
    """The square read, once for the lakes and the coast both: the last one
    asked is kept, by its path, size and time, so a square read for one is
    not read again for the other."""
    global _last_parsed
    st = path.stat()
    key = (str(path), st.st_size, st.st_mtime_ns, name)
    if _last_parsed[0] != key:
        _last_parsed = (key, read_square(path, name), None)
    return _last_parsed[1]


def _read(path: Path, name: SquareName | None):
    """``checks.inside``'s reading of the square - its contours by their
    boxes, its bodies, its coasts - made once for the lakes and the coast
    both, as the square is parsed once. Made twice, it was the side votes
    twice: half of what an edited coastal square cost every build."""
    global _last_parsed
    from ..checks.inside import _Square
    square = _parsed(path, name)
    if _last_parsed[2] is None:
        _last_parsed = (_last_parsed[0], square, _Square(square))
    return _last_parsed[2]


def _holds_water(path: Path) -> bool:
    """Whether a square says anything held flat: still water, a dry lake, a
    plateau (``flat_tags``)."""
    return _holds(path, tuple(q + k.encode() + q for k in FLAT_KINDS for q in (b"'", b'"')))


def _holds(path: Path, words, chunk: int = 1 << 20) -> bool:
    """Whether a square names a tag value at all, quoted either way - read a
    chunk at a time, as the long-way guard is, and not parsed: most squares
    away from a coast name neither water nor a coastline."""
    tail = b''
    with (lzma.open(path, 'rb') if path.suffix == '.xz' else open(path, 'rb')) as fh:
        while block := fh.read(chunk):
            text = tail + block
            if any(w in text for w in words):
                return True
            tail = text[-16:]                # longer than any word asked, 'coastline' quoted the longest
    return False


def lake_polygon(rings):
    """A lake as one polygon, every ring of it a ring - burned even-odd, so an
    island is a hole whichever ring it is, and whichever order they come in.

    The ring of widest extent is added first, so that the polygon's envelope
    is the whole lake's: OGR takes a polygon's envelope from its first ring,
    and the preview's burn finds the lakes in a box by their envelopes. Roantra's inland sea came with a 26-point island first, and
    every view but that island's had no sea in it - the 1" ground at z15 ran
    out over the water the 3" build held at 0 m."""
    def extent(ring):
        xs, ys = [x for x, _ in ring], [y for _, y in ring]
        return (max(xs) - min(xs)) * (max(ys) - min(ys)) if ring else 0.0
    poly = ogr.Geometry(ogr.wkbPolygon)
    for ring in sorted(rings, key=extent, reverse=True):
        r = ogr.Geometry(ogr.wkbLinearRing)
        for x, y in ring:
            r.AddPoint_2D(x, y)
        poly.AddGeometry(r)
    return poly


# The tokens the long-way guard counts, and an overlap longer than the longest
# of them so one split across a read boundary is still seen whole
_SCAN = re.compile(rb"""<way\b|</way>|<nd\b|k=["']ele["']""")
_SCAN_OVERLAP = 16


def _way_counts(path: Path, chunk: int = 1 << 20) -> tuple[int, int, int, int, int]:
    """(ways over 2,000 nodes, ways over 10,000, the longest, ways tagged ele,
    ``ele`` tags that are not inside a ``way`` element), by scanning the XML
    rather than parsing it.

    Scanned, because this runs on every square of every zone every night and on
    every working set the editor opens. Parsing a square into objects to count
    its ``nd`` elements costs the whole file's geometry for four integers - on
    the largest squares, tens of seconds and a few hundred MB - which is what the
    shell's one streaming ``awk`` pass was avoiding.

    Unlike that ``awk``, an ``ele`` is only credited to a way when it is inside
    one: the old pass counted a tag anywhere, so an ``ele`` on a node before a
    way made that way look tagged.

    The last count is the other half of that distinction, which used to be
    thrown away: an ``ele`` outside a way is a spot height, and the guard wants
    to know a square has some before deciding that finding none is normal.

    It is *outside a way* rather than *on a node*, because telling those apart
    means matching ``<node`` too and there are two and a half million of them
    in the largest square - the whole reason this scans rather than parses. Two
    things fall on the loose side of that and both are harmless here. A node
    that a contour way goes on to reference is written before the way, so its
    ``ele`` lands in this count as well - which is right for the guard, since
    such a node is reported in the points layer too and contributes. And a
    relation tagged ``ele`` would be counted, which these squares do not hold;
    what it would cost is a warning that need not have been printed, which is
    why the guard warns rather than stops."""
    over = drop = longest = ele_ways = ele_loose = 0
    nodes = 0
    in_way = has_ele = False
    carry = b''
    with open(path, 'rb') as f:
        while True:
            block = f.read(chunk)
            buf = carry + block
            # a token starting in the last few bytes may not be complete yet, so
            # it waits for the next block rather than being half-read here. A
            # short block is the last, and so is an empty one: a file whose size
            # is a whole number of blocks ends on a full one, and what that
            # block held back is read here, not dropped
            last = len(block) < chunk
            limit = len(buf) if last else len(buf) - _SCAN_OVERLAP
            for m in _SCAN.finditer(buf):
                if m.start() >= limit:
                    break
                token = m.group()
                if token == b'<way':
                    in_way, nodes, has_ele = True, 0, False
                elif token == b'<nd':
                    nodes += in_way
                elif token == b'</way>':
                    over += nodes > 2000
                    drop += nodes > 10000
                    longest = max(longest, nodes)
                    ele_ways += has_ele
                    in_way = False
                elif in_way:
                    has_ele = True
                else:
                    ele_loose += 1
            if last:
                break
            carry = buf[max(limit, 0):]
    return over, drop, longest, ele_ways, ele_loose


def check_long_ways(square_path: Path, log: Log, name: str | None = None,
                    counts: tuple | None = None) -> tuple[int, int]:
    """How many ways in the square carry an ``ele``, and how many ``ele`` tags
    sit outside its ``way`` elements, having refused the square if any way is
    too long for GDAL to read. Takes the expanded square, which
    ``collect`` has written out for GDAL anyway, and ``name`` for the messages -
    the expanded file is called square.osm and saying so would tell an operator
    nothing about which square to go and fix.

    GDAL's OSM driver drops any way over 10,000 nodes. It says so once per node
    beyond the limit, so one 45,000 node contour buries the message under 35,000
    identical lines and GDAL's own 1,000 error cap hides the rest - which is how
    ten contours between 101 m and 171 m went missing from S37E147_Madison_City,
    45% of that square's contour length, and came back as voids nobody could
    account for. A blank square is better than a quietly wrong one, so this
    stops. The warning threshold is the OSM API's own limit, which these files
    would have to satisfy to be uploaded; ``danu.core.split_long_ways`` fixes
    both.

    ``counts`` is ``_way_counts`` of the square already taken - by collect,
    from the square's last reading when its contents have not changed - and
    the file is then not scanned again."""
    name = name or square_path.name
    over, drop, longest, ele_ways, ele_loose = counts if counts is not None else _way_counts(square_path)
    if drop:
        raise ValueError(f'{name} has {drop} way(s) over 10,000 nodes (longest {longest}); '
                         f'GDAL drops these silently. Run danu.core.split_long_ways')
    if over:
        log(f'  WARNING: {name} has {over} way(s) over 2,000 nodes (longest {longest}), '
            f'which the OSM API would reject on upload')
    return ele_ways, ele_loose


def collect(squares: dict[SquareName, Path], work: Path, log: Log = _quiet,
            lined: set | None = None, cache: Path | None = None,
            water: dict[SquareName, Path] | None = None) -> Path | None:
    """Every square's constraints into one GeoPackage: the ways with a numeric
    ``ele`` as ``contour``, the nodes with one as ``spot``. None when there are
    neither. ``lined``, given, gets the names of the squares that brought a
    way - the ones the grid is taken over.

    Every way carrying a numeric ``ele`` is a constraint: contours, and the
    water edges at ele 0. Ways without one - the frame, stray tagging - are
    ignored.

    So is every node carrying one - R36, a spot height, the only thing that
    can say how high a hill goes, since contours can only bracket it. Reading
    them is new: the packaged ``osmconf.ini`` had ``ele`` among ``[points]``'s
    ``unsignificant`` keys, which is GDAL's own default, and a node tagged with
    nothing else is then not reported in the points layer at all. Nothing in
    this pipeline had ever seen one.

    A zone's squares are held compressed; a staging directory's edited ones are
    not. Either is read, and an expanded one is read where it lies.

    ``cache``, given, keeps each square's translated constraints (``_piece``)
    from one build to the next - the editor's, building the same squares again
    for every edit. A square whose contents were translated and read before is
    then not expanded at all.

    ``water``, given, is squares read for their held lakes alone - the
    editor's squares read alongside a working set, holding water that
    reaches into it (#279): roantra's inland sea is held in N46E030 and
    reaches N44E027's set. Their contours and spot heights are not the
    set's, and do not widen its grid."""
    gpkg = work / 'contours.gpkg'
    if gpkg.exists():
        gpkg.unlink()
    conf = lines_osmconf(work)
    square = work / 'square.osm'
    first = True
    before = 0
    lakes, spanned, backwards = [], 0, []
    graded: list[tuple[str, int, list]] = []
    saddles: list[tuple[str, int, list]] = []
    cliffs: list[tuple[str, int, list, float]] = []
    saddles_unread = 0
    # where each square's rows begin in the contour and spot layers: the
    # fids past each are that square's, written as ``square`` at the end
    starts: list[tuple[str, int, int]] = []
    global _last_parsed
    _last_parsed = (None, None, None)            # nor one held from a build that stopped partway
    with gdal.config_options({'OSM_CONFIG_FILE': str(conf), 'OSM_USE_CUSTOM_INDEXING': 'NO',
                              # A square whose in-memory database exceeds
                              # OSM_MAX_TMPFILE_SIZE (100 MB) spills to disk.
                              # Without this GDAL writes the spill relative to
                              # the current directory, which under systemd is /
                              # and unwritable: the copy fails and the driver
                              # returns the square as zero features, silently,
                              # with a non-zero exit code nowhere
                              'CPL_TMPDIR': str(work)}):
        # sorted by name, so a zone build reads its squares in the same order every run
        for name, path in sorted(squares.items()):
            # GDAL has no VSI handler for xz - there is one for zip, gzip and
            # 7z, but not this - so a compressed square is expanded into the
            # working directory, read, and dropped again. One at a time, so the
            # cost is the largest square rather than the whole zone. A square
            # that is already expanded, which is how the editor stages the one
            # it is holding, is read where it lies.
            #
            # Whether an expanded square should be here at all was decided by
            # squares_with_constraints, which reads the staging marker: outside
            # a staging directory a bare .osm is reported and never reaches
            # this dict. This step takes the files it is given.
            expanded = path.suffix != '.xz'
            digest = _digest(path)
            key = _facts_key(name, digest)
            piece = cache / f'{name}-{digest}.gpkg' if cache is not None else None
            source = path
            if not expanded and (key not in _FACTS or piece is None or not piece.exists()):
                with lzma.open(path, 'rb') as src, open(square, 'wb') as dst:
                    shutil.copyfileobj(src, dst)
                source = square
            # the guard reads the expanded file, not the archive: a square
            # read or translated afresh is decompressed for it once a build,
            # and one whose reading and piece are both kept is not at all
            counts, (held_lakes, n), coasts, (runs, graded_nodes), (passes, unread), cliffs_here = \
                _square_facts(key, source, name)
            ele_ways, ele_loose = check_long_ways(source, log, name=path.name, counts=counts)
            if piece is not None:
                piece = _piece(cache, name, digest, source)
            lakes += [(str(name), *lake) for lake in held_lakes]
            spanned += n
            graded += [(str(name), wid, run) for wid, run in runs]
            saddles += [(str(name), nid, ls) for nid, ls in passes]
            cliffs += [(str(name), wid, pts, bottom) for wid, pts, bottom in cliffs_here]
            saddles_unread += unread
            backwards += [f'{name}: {text}' for text in coasts]
            spots_before = _feature_count(gpkg, 'spot')
            top = _last_line(gpkg)
            starts.append((str(name), top, _top_fid(gpkg, 'spot')))
            # from the square's piece where one is kept, the where applied in
            # it already, and from the square itself where not
            frm = piece if piece is not None else source
            opts = (dict(format='GPKG', layers=['contour'], layerName='contour') if piece is not None else
                    dict(format='GPKG', layers=['lines'], where='ele IS NOT NULL', layerName='contour'))
            if first:
                opts['geometryType'] = 'LINESTRING'
            else:
                opts['accessMode'] = 'append'
            gdal.VectorTranslate(str(gpkg), str(frm), options=gdal.VectorTranslateOptions(**opts))
            first = False
            # The same square again for its points, because one VectorTranslate
            # writes one layer. Unconditionally, for every square: one with no
            # spot heights writes no features and costs a second parse of a
            # file GDAL has just read, which against the fill is not a cost
            # worth arranging around - and it is what makes the layer exist
            # from the first square on, empty, exactly as the lines translate
            # above makes an empty contour layer.
            #
            # Always an append, and no geometryType: the layer comes out typed
            # Point from the OSM driver's own points layer. A POINT hint here
            # was tried and taken out again, because removing it changed no
            # test - it looked like the thing that made the layer and was not.
            spot_opts = (dict(format='GPKG', layers=['spot'], layerName='spot', accessMode='append')
                         if piece is not None else
                         dict(format='GPKG', layers=['points'], where='ele IS NOT NULL',
                              layerName='spot', accessMode='append'))
            gdal.VectorTranslate(str(gpkg), str(frm),
                                 options=gdal.VectorTranslateOptions(**spot_opts))
            spots_now = _feature_count(gpkg, 'spot')
            if graded_nodes:
                # a graded waterway's vertices are held, not spot heights:
                # out of this square's rows of the layer, by the node ids
                # the translate wrote as osm_id
                _drop_spots(gpkg, starts[-1][2], graded_nodes)
            # the same silent loss the lines guard below is for - GDAL handing
            # back an empty layer rather than an error - said rather than
            # raised: the count is of ele tags outside a way, so a relation
            # carrying one would make this print for nothing, and a zone build
            # stopped by a false alarm is worse than a line in a log.
            #
            # It does not cover a spot height whose ele is not a number. That
            # one is translated, counted here, and deleted afterwards by the
            # cleanup, which says so in a line of its own - without naming the
            # square, because by then the squares are one GeoPackage
            if ele_loose and spots_now == spots_before:
                log(f'  WARNING: {path.name} has {ele_loose} ele tag(s) outside its way '
                    f'elements - a spot height, or a contour node that also carries '
                    f'one - and contributed no spot height')
            if source == square:
                square.unlink()
            # A square can convert to nothing and still succeed: the OSM driver
            # spills to disk over OSM_MAX_TMPFILE_SIZE, and if that write fails
            # it hands back an empty layer rather than an error. That cost
            # liberian 16,555 of its 20,472 constraint lines - 81% of the zone -
            # across every build until CPL_TMPDIR was set above, and nothing in
            # the run said so. The count at the end cannot see it, because the
            # other squares carry the total past zero
            now = _feature_count(gpkg)
            if ele_ways and now == before:
                raise ValueError(
                    f'{path.name} has {ele_ways} way(s) tagged ele but converted to none. '
                    f'Check the run for "Cannot create" - the OSM driver loses a square '
                    f'silently when its temporary file cannot be written')
            # by a numeric ele, which the cleanup below keeps: the main map's
            # Kettle Lake, ele=1,853 Ft, is a way that converts and is then
            # dropped, and counted it put N19E085 in the gobras grid
            if lined is not None and _numeric_lines(gpkg, top):
                lined.add(name)
            before = now
        alongside = 0
        for name, path in sorted((water or {}).items()):
            digest = _digest(path)
            key = _facts_key(name, digest)
            source = path
            if path.suffix == '.xz' and key not in _FACTS:
                with lzma.open(path, 'rb') as src, open(square, 'wb') as dst:
                    shutil.copyfileobj(src, dst)
                source = square
            _counts, (held_lakes, _n), _coasts, _graded, _saddles, _cliffs = _square_facts(key, source, name)
            lakes += [(str(name), *lake) for lake in held_lakes]
            alongside += len(held_lakes)
            if source == square:
                square.unlink()
    if not gpkg.exists():
        return None
    ds = ogr.Open(str(gpkg), update=1)
    # ele is a string, and not every string is a height. Squares carry ele=TBD
    # on lake outlines nobody has surveyed yet, ele=tbd on peaks, the odd
    # ele=169s typo - and rasterising -a ele coerces each of them to 0, planting
    # a sea level constraint across whatever the way runs over. Worse than no
    # constraint, since the fill then drags the ground around it down to meet
    # the line. Cleaned here rather than filtered on the way in: the where above
    # goes to the OSM driver, whose OGR SQL has no pattern test this needs, and
    # the GeoPackage is SQLite and does
    for table, what in (('contour', 'ways'), ('spot', 'nodes')):
        if ds.GetLayerByName(table) is None:
            continue
        dropped = ds.ExecuteSQL(f'SELECT DISTINCT ele FROM {table} WHERE {NONNUM}', dialect='SQLite')
        bad = [f.GetField(0) for f in dropped]
        ds.ReleaseResultSet(dropped)
        if bad:
            log(f'  ignoring {what} whose ele is not a number: {" ".join(map(str, bad))}')
            ds.ExecuteSQL(f'DELETE FROM {table} WHERE {NONNUM}', dialect='SQLite')
    # always, empty or not, as the spot layer is: the preview reads it
    out = ds.CreateLayer('lake', ds.GetLayer('contour').GetSpatialRef(), ogr.wkbPolygon)
    out.CreateField(ogr.FieldDefn('ele', ogr.OFTReal))
    out.CreateField(ogr.FieldDefn('osm_id', ogr.OFTString))
    out.CreateField(ogr.FieldDefn('square', ogr.OFTString))
    for name, key, ele, rings in lakes:
        f = ogr.Feature(out.GetLayerDefn())
        f.SetGeometry(lake_polygon(rings))
        f.SetField('ele', float(ele))
        f.SetField('osm_id', key)
        f.SetField('square', name)
        out.CreateFeature(f)
    out = None
    # and the graded waterways, as lines with their heights for Z - a run of
    # one as a point - always, empty or not, as the lake layer is. Burned
    # into a raster of their own by rasterise, which isofill holds by its
    # second pass and the first never reads (#372)
    out = ds.CreateLayer(HELD, ds.GetLayer('contour').GetSpatialRef(), ogr.wkbUnknown)
    out.CreateField(ogr.FieldDefn('osm_id', ogr.OFTString))
    out.CreateField(ogr.FieldDefn('square', ogr.OFTString))
    for name, wid, run in graded:
        out.CreateFeature(held.feature(out.GetLayerDefn(), run, wid, name))
    out = None
    # and each saddle's pass, two lines falling from it to the nearest contour
    # on each side, burned with the constraints - always, empty or not (#191)
    out = ds.CreateLayer(SADDLE, ds.GetLayer('contour').GetSpatialRef(), ogr.wkbLineString25D)
    out.CreateField(ogr.FieldDefn('osm_id', ogr.OFTString))
    out.CreateField(ogr.FieldDefn('square', ogr.OFTString))
    for name, nid, ls in saddles:
        for f in saddle.features(out.GetLayerDefn(), ls, nid, name):
            out.CreateFeature(f)
    out = None
    # and the cliffs with a top and a height: their top is the contour their
    # ele makes them, and their foot is burned beside it (#191)
    out = ds.CreateLayer(CLIFF, ds.GetLayer('contour').GetSpatialRef(), ogr.wkbLineString)
    out.CreateField(ogr.FieldDefn('osm_id', ogr.OFTString))
    out.CreateField(ogr.FieldDefn('square', ogr.OFTString))
    out.CreateField(ogr.FieldDefn('bottom', ogr.OFTReal))
    for name, wid, pts, bottom in cliffs:
        out.CreateFeature(cliff.feature(out.GetLayerDefn(), pts, wid, bottom, name))
    out = None
    _name_squares(ds, starts)
    _last_parsed = (None, None, None)            # not a square held past the read
    if lakes or spanned:
        log(f'  {len(lakes)} lakes held at their level'
            + (f', {alongside} of them from squares alongside' if alongside else '')
            + (f'; {spanned} not, with contours at other levels inside them' if spanned else ''))
    for text in backwards:
        log(f'  WARNING: {text} - land is on a coastline\'s left, so what it holds will read as sea')
    spots = _layer_count(ds, 'spot')
    layer = ds.GetLayer('contour')
    features = layer.GetFeatureCount()
    layer.SetAttributeFilter('ele = 0')
    zeros = layer.GetFeatureCount()
    layer.SetAttributeFilter(None)
    layer = None                # before the datasource, not by refcount luck
    ds = None
    if features == 0 and spots == 0:
        # Not a failure. A zone's directory holds the blank templates handed out
        # to mappers - one frame way, no contours - and a zone which is all
        # templates has nothing to build yet rather than something wrong with it
        log('  no constraints in any square, nothing to build yet')
        return None
    log(f'  {features} constraint lines')
    if spots:
        log(f'  {spots} spot heights')
    if graded:
        log(f'  {sum(len(r) for _s, _w, r in graded)} graded waterway vertices held by the second pass, '
            f'{len({(s_, w) for s_, w, _r in graded})} ways')
    if cliffs:
        footed = sum(1 for c in cliffs if c[3] is not None)
        log(f'  {len(cliffs)} cliffs, walls the fill does not cross'
            + (f'; {footed} with a top and a height, their feet burned beside them' if footed else ''))
    if saddles or saddles_unread:
        log(f'  {len(saddles)} saddles read as passes'
            + (f'; {saddles_unread} not, the contours round them not a saddle\'s' if saddles_unread else ''))
    # Water with nothing holding it at sea level is the largest error this
    # pipeline can produce - 46 m RMS over the water in the one roantra square
    # its old water file did not reach - and it is silent, because the result
    # looks like plausible terrain. A zone with no zero constraint anywhere either has
    # no sea, which is fine, or has sea nobody has drawn a coastline for
    log(f'  {zeros} of them at ele 0, holding sea level')
    if zeros == 0:
        log('  WARNING: no ele 0 constraint anywhere. If this ground has sea, its squares need '
            'coastline, or the water will interpolate upward')
    return gpkg


def _drop_spots(gpkg: Path, after: int, ids: set) -> None:
    """Delete from the spot layer the rows past fid ``after`` whose osm_id is
    one of ``ids``."""
    ds = ogr.Open(str(gpkg), update=1)
    ids = sorted(str(int(i)) for i in ids)
    for i in range(0, len(ids), 500):
        listed = ','.join(f"'{x}'" for x in ids[i:i + 500])
        ds.ExecuteSQL(f'DELETE FROM spot WHERE fid > {int(after)} AND osm_id IN ({listed})',
                      dialect='SQLite')
    ds = None


def _layer_count(ds, layer_name: str) -> int:
    """A layer's feature count on an open datasource, or 0 where it is not
    there - which is a GeoPackage no square contributed that layer to."""
    layer = ds.GetLayerByName(layer_name)
    n = layer.GetFeatureCount() if layer is not None else 0
    layer = None
    return int(n)


def _last_line(gpkg: Path) -> int:
    """The highest fid in the contour layer, 0 where there is none yet: an
    append numbers on from it, so what one square brought is the rows past."""
    return _contour_sql(gpkg, 'SELECT COALESCE(MAX(fid), 0) FROM contour')


def _top_fid(gpkg: Path, table: str) -> int:
    """The highest fid in ``table``, 0 where the file or the layer is not
    there yet."""
    if not gpkg.exists():
        return 0
    ds = ogr.Open(str(gpkg))
    if ds is None or ds.GetLayerByName(table) is None:
        return 0
    found = ds.ExecuteSQL(f'SELECT COALESCE(MAX(fid), 0) FROM {table}', dialect='SQLite')
    n = found.GetNextFeature().GetField(0)
    ds.ReleaseResultSet(found)
    return int(n or 0)


def _name_squares(ds, starts: list[tuple[str, int, int]]) -> None:
    """Each contour and spot height's square, as ``square``.

    A way id is unique within its square's file and no further: the editor
    mints new ids below the lowest in the squares it has open, and two working
    sets that share some squares and not others mint the same ones elsewhere.
    roantra had 973 ids in more than one square, and the preview, keying each
    contour by id alone, refused the whole set. The square and the id together
    are unique. Each square's rows follow the fid its append began after, so
    the column is written by range rather than carried through the translate.
    """
    for table, at in (('contour', 1), ('spot', 2)):
        lyr = ds.GetLayerByName(table)
        if lyr is None:
            continue
        if lyr.GetLayerDefn().GetFieldIndex('square') < 0:
            lyr.CreateField(ogr.FieldDefn('square', ogr.OFTString))
        lyr = None
        for i, entry in enumerate(starts):
            lo = entry[at]
            hi = starts[i + 1][at] if i + 1 < len(starts) else None
            name = entry[0].replace("'", "''")
            where = f'fid > {int(lo)}' + (f' AND fid <= {int(hi)}' if hi is not None else '')
            ds.ExecuteSQL(f"UPDATE {table} SET square = '{name}' WHERE {where}")


def _numeric_lines(gpkg: Path, since: int) -> int:
    """How many contour features past fid ``since`` carry an ele that is a
    number - the ones the cleanup keeps."""
    return _contour_sql(gpkg, f'SELECT COUNT(*) FROM contour WHERE fid > {int(since)} AND NOT ({NONNUM})')


def _contour_sql(gpkg: Path, sql: str) -> int:
    if not gpkg.exists():
        return 0
    ds = ogr.Open(str(gpkg))
    if ds is None or ds.GetLayerByName('contour') is None:
        return 0
    found = ds.ExecuteSQL(sql, dialect='SQLite')
    n = found.GetNextFeature().GetField(0)
    ds.ReleaseResultSet(found)
    ds = None
    return int(n)


def _feature_count(gpkg: Path, layer_name: str = 'contour') -> int:
    """A layer's feature count, or 0 where the file or the layer is not there
    yet - which is the state a square that converted to nothing leaves."""
    if not gpkg.exists():
        return 0
    ds = ogr.Open(str(gpkg))
    if ds is None:
        return 0
    n = _layer_count(ds, layer_name)
    ds = None
    return n


# ------------------------------------------------------------- rasterise

def rasterise(gpkg: Path, grid: Grid, work: Path) -> Path:
    """The constraints as an Int16 raster of metres, nodata where none - and,
    taken from it between the contours and the spot heights, ``drawn.geojson``,
    the envelope ``drawn_area`` masks to.

    Int16, not Int32: elevations fit with room to spare and so does the nodata,
    and at 1 arcsecond the wider type costs 1.7 GB of the clamp's working set.

    The cells a line runs through, not every cell it touches. A thin line
    leaves diagonal gaps, which the fill's sight test would thread - a ray
    reaching the ground behind a coastline without crossing it - but isofill's
    ``--barrier`` widens every constraint for the sight test alone, and that
    closes them. Burned all touched, as it was until October 2026, every cell
    a line so much as clipped was held at the line's level: a strip two to four
    cells wide at each contour, 16% of steep ground, flat. The hillshade drew
    each strip as a band - roantra at 50 m terraced at every contour - and the
    10 m zones as a fine stair texture. The sea is unaffected: the land
    clamp's flood is 4-connected, which a diagonal step stops, and sea_mask
    steps clear of a line either way.

    The lakes go in after the contours, each body of water with a level of
    its own burned whole at it, islands left out: a lake is flat, which its
    shore alone could not hold - isofill declines a cell that sees one level
    all round, as it does a hilltop, and Lake Kinser came out 125 to 150 m with
    8% of it at its level. So a lake wins a cell from a contour crossing it,
    which R33 reports. Fill lines drawn across the water did this job until
    now, and only where a mapper had flattened.

    The spot heights go in last - one Rasterize call each layer, in that
    order - so a spot height standing on a contour, or in a lake, wins the cell. That is
    the right way round: a contour says the ground reaches this height
    somewhere along here, a spot height says the ground is exactly this high at
    this point, and where they disagree the point is the more specific
    statement. It is also the case R37 exists for -
    a summit inside the top ring is higher than the ring, and a contour burned
    over it would flatten the thing the spot height is there to raise.

    A cliff's foot goes in after the lakes - a line a cell and a half to the
    right of its top, at its top less its height; the top is a contour already
    (#191).

    Each saddle's pass goes in after the lakes and before the spot heights -
    two lines falling from it, each cell along them at the line's height (-3d)
    - so the saddle itself, a spot height, still wins its own cell (#191).

    The envelope is the contour lines' alone. A spot height constrains the
    ground inside it and never stretches it: the main map's peaks, imported
    over a working set, stand beyond the contours as often as among them, and
    each one out there widened the surface to ground nothing describes - 29
    in gobras's drawn squares, and 20 more in four squares holding no contour.
    """
    out = work / 'cont.tif'
    ds = ogr.Open(str(gpkg))
    layers = [name for name in ('contour', 'lake', CLIFF, SADDLE, 'spot')
              if ds.GetLayerByName(name) is not None]
    ds = None
    if not layers:
        # a GeoPackage with a contour layer and no spot layer is the ordinary
        # case and burns fine; one with neither is not something collect()
        # produces, since it returns None rather than an empty GeoPackage. Said
        # here because the loop below would otherwise write no raster at all
        # and hand the caller a path to a file that does not exist - a failure
        # several stages downstream of the thing that was wrong
        raise ValueError(f'{gpkg} holds neither a contour nor a spot layer')
    # One call per layer, in order, rather than one call with a layer list.
    # The first creates the raster and the rest add to it, and the first is the
    # contour layer whenever collect() made this file: both translates run for
    # every square and each makes its layer on the first one, holding no
    # features if no square had any. A set of nothing but spot heights still
    # arrives here as ['contour', 'spot'], and so does one with no spot heights
    # at all.
    #
    # The second call passes no initValues, no noData, no bounds, no resolution
    # and no type, and every one of those omissions is the point: it writes
    # into the raster the first call made, on that grid, adding to it. Give it
    # initValues and the contours vanish and the spot heights alone remain -
    # which has a test, because it is the half of this a later edit would break
    # while the order went on looking right.
    #
    # The order is the whole of the rule above, and a list argument leaves it
    # to whether GDAL iterates the list or the datasource - which would decide
    # it by the GeoPackage's internal layer order, and differently between
    # versions. The preview burns layer by layer in a Python loop for the same
    # reason, and the two paths disagreeing about which constraint wins a cell
    # is the failure the whole preview architecture is built to avoid.
    #
    # Burned into a plain striped file and compressed once at the end. Burned
    # into the tiled, compressed one directly, GDAL works tile by tile per
    # feature: on roantra's 3x3 the 40,680 spot heights took 7.4 s and the
    # contours 2.5, and the same burns into a striped file 0.12 s together,
    # identical cell for cell. On disk rather than in memory, since the server
    # builds whole zones.
    raw = work / 'cont-raw.tif'
    (work / LAKE_CELLS).unlink(missing_ok=True)
    # quietly: a level of 37.5 m goes into the Int16 metres as 38, rounded
    # as it always was, and GDAL from 3.12 says so on the terminal - once a
    # build, of a lake's or a spot height's half metre. A failure still raises
    with gdal.quiet_errors():
        _burn(layers, raw, gpkg, grid, work)
    try:
        gdal.Translate(str(out), str(raw), creationOptions=CREATE)
    finally:
        raw.unlink(missing_ok=True)
    return out


def _burn(layers: list[str], raw: Path, gpkg: Path, grid: Grid, work: Path) -> None:
    """``rasterise``'s burns, each layer over the last, into ``raw``."""
    for i, name in enumerate(layers):
        if i == 0:
            ds = gdal.Rasterize(str(raw), str(gpkg), options=gdal.RasterizeOptions(
                format='GTiff', allTouched=False, attribute='ele', noData=NODATA,
                initValues=[NODATA], layers=[name],
                outputType=gdal.GDT_Int16, xRes=grid.res, yRes=grid.res,
                outputBounds=list(grid.te)))
            ds.FlushCache()
            ds = None
            if name == 'contour':
                drawn_mask.envelopes(str(raw), str(work / 'drawn.geojson'))
            continue
        into = gdal.Open(str(raw), gdal.GA_Update)
        if name == CLIFF:
            # a cliff's foot, made for this grid beside its top
            src = ogr.Open(str(gpkg))
            cliff.burn_feet(into, src.GetLayerByName(CLIFF), grid.res)
            src = None
            into.FlushCache()
            into = None
            continue
        if name == 'lake':
            # burned once, on a raster of their own laid over this one: the
            # clamp reads the same raster for where the lakes are (#408)
            _burn_lakes(into, gpkg, work / LAKE_CELLS)
            into.FlushCache()
            into = None
            continue
        # a saddle's pass falls along it, its height the line's Z (-3d)
        by = dict(useZ=True) if name == SADDLE else dict(attribute='ele')
        gdal.Rasterize(into, str(gpkg), options=gdal.RasterizeOptions(
            allTouched=False, layers=[name], **by))
        into.FlushCache()
        into = None


def _burn_lakes(into, gpkg: Path, path: Path) -> None:
    """The lakes at their levels into ``into``, as a Rasterize call into it
    burns them, cell for cell - by way of ``path``, an Int16 raster of them
    alone, NODATA beyond, kept for the clamp. A lake of many vertices is most
    of a burn's time: roantra's inland sea took 0.27 s a 3x3 set, and the
    clamp burned it again."""
    cols, rows = into.RasterXSize, into.RasterYSize
    lk = gdal.GetDriverByName('GTiff').Create(str(path), cols, rows, 1, gdal.GDT_Int16)
    lk.SetGeoTransform(into.GetGeoTransform())
    lk.SetProjection(into.GetProjection())
    lb = lk.GetRasterBand(1)
    lb.SetNoDataValue(NODATA)
    lb.Fill(NODATA)
    gdal.Rasterize(lk, str(gpkg), options=gdal.RasterizeOptions(
        allTouched=False, layers=['lake'], attribute='ele'))
    band = into.GetRasterBand(1)
    step = max(1, (64 << 20) // (2 * cols))   # strips of 64 MB
    for y in range(0, rows, step):
        h = min(step, rows - y)
        lake = lb.ReadAsArray(0, y, cols, h)
        on = lake != NODATA
        if on.any():
            c = band.ReadAsArray(0, y, cols, h)
            c[on] = lake[on]
            band.WriteArray(c, 0, y)
    lk = None


def rasterise_held(gpkg: Path, grid: Grid, work: Path) -> Path | None:
    """The graded waterways as a Float32 raster on the constraints' grid: each
    run's height interpolated along it between its vertices, NO_ELEV where
    none - what isofill's ``--held`` reads (#372). None where the GeoPackage
    has none, so that a build without them is the build it always was.

    Float, not the constraints' Int16: a graded river falls a few metres
    between contours, and its heights in between are the point. The cells a
    line runs through, as the constraints are burned, and GDAL's ``-3d``
    interpolates the Z along each segment."""
    ds = ogr.Open(str(gpkg))
    lyr = ds.GetLayerByName(HELD)
    n = lyr.GetFeatureCount() if lyr is not None else 0
    lyr = ds = None
    out = work / f'{HELD}.tif'
    out.unlink(missing_ok=True)
    if not n:
        return None
    raw = work / f'{HELD}-raw.tif'
    try:
        ds = gdal.Rasterize(str(raw), str(gpkg), options=gdal.RasterizeOptions(
            format='GTiff', allTouched=False, useZ=True, noData=isofill_lib.NO_ELEV,
            initValues=[isofill_lib.NO_ELEV], layers=[HELD], outputType=gdal.GDT_Float32,
            xRes=grid.res, yRes=grid.res, outputBounds=list(grid.te)))
        ds.FlushCache()
        ds = None
        gdal.Translate(str(out), str(raw), creationOptions=CREATE + ['PREDICTOR=3'])
    finally:
        raw.unlink(missing_ok=True)
    return out


def rasterise_wall(gpkg: Path, grid: Grid, work: Path) -> Path | None:
    """Every cliff's line as a byte raster on the constraints' grid, 1 a wall
    - isofill's ``--wall`` (0.16.0): the fill does not see past a cliff or
    diffuse across it (#191). None where the GeoPackage has none, so that a
    build without them is the build it always was. The cells a line runs
    through, as the constraints are burned; isofill widens them by its
    barrier for the sight test, as it widens a contour."""
    ds = ogr.Open(str(gpkg))
    lyr = ds.GetLayerByName(CLIFF)
    n = lyr.GetFeatureCount() if lyr is not None else 0
    lyr = ds = None
    out = work / 'wall.tif'
    out.unlink(missing_ok=True)
    if not n:
        return None
    raw = work / 'wall-raw.tif'
    try:
        ds = gdal.Rasterize(str(raw), str(gpkg), options=gdal.RasterizeOptions(
            format='GTiff', allTouched=False, burnValues=[1], initValues=[0],
            layers=[CLIFF], outputType=gdal.GDT_Byte,
            xRes=grid.res, yRes=grid.res, outputBounds=list(grid.te)))
        ds.FlushCache()
        ds = None
        gdal.Translate(str(out), str(raw), creationOptions=CREATE)
    finally:
        raw.unlink(missing_ok=True)
    return out


def drawn_area(grid: Grid, work: Path, log: Log = _quiet) -> Path:
    """Where the contours describe ground, as a byte mask on the same grid.

    The zone raster is the bounding box of the squares holding contours, and a
    bounding box is not the shape they describe: zone-gobras is five drawn
    squares in a four by four box, and even within those five only 37% of the
    area has contours near it.

    Unmasked, the second pass carries values across the undescribed ground in
    streaks the length of whatever it is allowed to cross - every row is
    anchored at zero only beyond its ends, so across an empty region there is
    nothing in between to stop it. Measured on ellarca, the blocks smeared right
    across were 100% cells the first pass never reached, against a 0.1% median
    elsewhere.

    ``drawn_mask`` takes the convex hull of the contours in each degree square,
    clipped to that square. It masks where there is no data, not where the fill
    is merely far from a contour: inside the described area the fill still
    reaches everywhere, which is the point of the reach behaviour. Bounding the
    carry instead, with isofill's ``--pass2-tile``, would suppress the streaks by
    reopening the voids.

    On gobras that is 5.5% of the raster against 31.2% for the squares that
    contain the contours, and it takes nothing from makaska's S37E147, whose
    sparse contours span their square: the hull covers 95.1% of it and masks out
    none of its terrain. Contours inside the mask still inform cells outside it,
    so its edge is not a wall to the ground beyond."""
    geojson = work / 'drawn.geojson'         # rasterise wrote it, from the contours alone
    n = len(json.loads(geojson.read_text())['features'])
    log(f'  drawn area: {n} square envelopes')
    out = work / 'drawn-mask.tif'
    gdal.Rasterize(str(out), str(geojson), options=gdal.RasterizeOptions(
        format='GTiff', burnValues=[1], initValues=[0], outputType=gdal.GDT_Byte,
        xRes=grid.res, yRes=grid.res, outputBounds=list(grid.te), creationOptions=CREATE))
    return out


# beside the water mask: ground the rings of water held at sea level say is
# dry, which the clamp keeps land (sea_mask.lake_seeds)
DRY_MASK = 'dry-mask.tif'


def water_mask(gpkg: Path, cont: Path, work: Path, log: Log = _quiet) -> Path | None:
    """Sea, from the coastline's own direction - land on the left, water on the
    right - which the squares already carry. None when they carry no coastline.

    It exists to stop the fill leaving elevation offshore: on zone-alved it
    covers 96.8% of the cells which had it, and 99.6% of what it marks is
    genuinely sea. It replaced zone-roantra's hand-kept ``water/roantra.osm``,
    which a build option, gone since, read in its place: built both ways on
    2026-11-12, the file's mask left a fill halo of 1-2 m land kilometres wide
    round every island and across the western bays, where the coastlines in
    the squares stop at the shore.

    Built before the fill, not after it. It has always been derived from the
    collected contours and the constraint raster, both of which exist by now, so
    the order was free either way - until ``--pass2 diffuse``, which needs the
    sea as a boundary rather than as something to clean up afterwards. Laplace
    has no notion of running out of information: bounded by a coastline at zero
    on one side and whatever the far shore carries on the other, it ramps
    between them and fills the sea. On zone-ellarca that took the sea from
    67.32% of the zone to 59.76%, because ``land_clamp`` looks for candidate sea
    where the DEM reads zero and water carrying a value is no longer recognised
    as water. The linear pass never needed telling, since it anchored every row
    and column at zero one step past its ends - a pull towards zero wherever the
    data is sparse, which was doing this job as a side effect."""
    out, dry = work / 'water-mask.tif', work / DRY_MASK
    for f in (out, dry):
        if f.exists():
            f.unlink()
    if sea_mask.sea_mask(str(gpkg), str(cont), str(out), log=log, dry_path=str(dry)):
        return out
    log('  no coastline - enclosed water will read as land unless a contour holds it')
    return None


def close_edges(mask: np.ndarray, gt: tuple, bounds: tuple, beyond: set) -> np.ndarray:
    """The drawn mask for a fill whose edge is not the end of the drawn ground
    (isofill's ``edge_void`` 0): a copy, with the raster's edge cells left out
    where the degree square across that edge is not one of ``beyond`` - the
    zone's - so the void floods from there as it did from the whole edge.
    Elsewhere the zone goes on, and the edge is no reason to hold ground at
    zero (N45E027 from N45E028's set, 2026-11-11): an edge cell there is
    drawn as the cell inside it is. ``bounds`` is the grid's
    (west, south, east, north) in whole degrees. A corner cell is closed if
    either square across it is not the zone's."""
    rows, cols = mask.shape
    west, south, east, north = bounds
    out = np.array(mask, dtype=np.uint8, copy=True)
    # each edge cell's own degree square, by its centre, kept inside the grid:
    # the edge rows and columns lie on the degree lines that bound it
    lats = np.clip(np.floor(gt[3] + (np.arange(rows) + 0.5) * gt[5]).astype(int), south, north - 1)
    lons = np.clip(np.floor(gt[0] + (np.arange(cols) + 0.5) * gt[1]).astype(int), west, east - 1)
    # the edge cells, the cells just inside them, and the squares across.
    # Open stretches take the drawn state of the cell inside: the drawn area
    # gives a cell on a shared degree line to the square south or east of it,
    # so the set's north row and east column are the squares beyond's, which
    # a set build does not draw, and read as undrawn - a void seed along the
    # whole edge, whatever isofill is told
    sides = []
    for cells, inside, across in (
            ((slice(None), 0), (slice(None), min(1, cols - 1)), [(west - 1, int(t)) for t in lats]),
            ((slice(None), cols - 1), (slice(None), max(cols - 2, 0)), [(east, int(t)) for t in lats]),
            ((0, slice(None)), (min(1, rows - 1), slice(None)), [(int(g), north) for g in lons]),
            ((rows - 1, slice(None)), (max(rows - 2, 0), slice(None)), [(int(g), south - 1) for g in lons])):
        closed = np.array([SquareName(lon, lat) not in beyond for lon, lat in across], dtype=bool)
        sides.append((cells, inside, closed))
    # every side opened before any is closed: a corner is on two sides, and
    # closed by either it stays closed
    for cells, inside, closed in sides:
        edge = np.array(out[cells])
        edge[~closed] = np.maximum(edge[~closed], mask[inside][~closed])
        out[cells] = edge
    for cells, _inside, closed in sides:
        edge = np.array(out[cells])
        edge[closed] = 0
        out[cells] = edge
    return out


def interpolate(cont: Path, mask: Path, water: Path | None, params: Params, work: Path,
                isofill: str = 'isofill', library: bool | None = None, log: Log = _quiet,
                extra: list[str] | None = None, keep_pass1: bool = False,
                beyond: set | None = None, held: Path | None = None,
                wall: Path | None = None, lines: Path | None = None) -> Path:
    """The surface between the constraints, by isofill.

    isofill, not ``gdal_fillnodata``: the latter will interpolate from a single
    sample, which terraces the surface into plateaus with straight edges where
    the chosen sample switches. A hillshade is a derivative and shows that
    plainly where a slope histogram averages it away. isofill takes the steepest
    pair of contours in line of sight and declines to fill at all from one,
    which is also what keeps water enclosed by a coastline empty.

    Its output is Float32, and has been since September 2026 - both passes work
    in float and write float. There is no rounding step after it either way:
    ``clamp`` writes the published DEM, and the whole-metre grid is what the
    float output exists to escape. (isofill's own README still says Int16 in its
    opening summary and Float32 forty lines later; the code writes Float32.)

    The barrier - how wide a contour is for the sight test only, not for its
    value - was tuned by measuring open water, so 1 was tried on the grounds
    that a thicker wall occludes the second contour a cell needs in order to
    interpolate at all, pushing cells out of the first pass and into the second,
    which has to invent them. Measured on zone-ellarca inside the described
    area, first pass only, at barrier 0, 1, 2 and 3, the ground the first pass
    resolves is 54.88, 54.71, 49.29 and 46.46%: all of the cost sits between 1
    and 2, 5.4 points, a ninth of what the pass answers.

    It was reverted because none of that reaches the map. Five zones were built
    at 1 and inspected against the same zones at 2, and the hillshade is the
    same picture - the cells that move are ones the second pass was already
    filling with the value the first pass would have derived. What does not come
    back is the cost: 195 s against 175 s on ellarca, and elevation left over
    water 0.776% against 0.738%, or on zone-tapira, which is 92% sea, 42 cells
    against 12. So 2 stands, on runtime and on the sea, and the measurement is
    kept because it says where to look if the first pass ever needs widening:
    the whole of the barrier's effect on coverage is in that one step.

    Needs isofill 0.4.0 or later, which fills the cells the first pass found
    nothing for rather than leaving them at zero - the behaviour 0.3.1 had
    behind ``--no-reach``. Against 0.3.1's default, 114,309 cells in zone-tapira
    read 1 m between ground at 130 m.

    Through the library by default - the binary's own in-core path is a call to
    the same function - and through the binary where the library cannot be
    loaded, or where the raster is larger than the in-core fill would hold and
    the binary would band it, which the library does not do. ``library`` forces
    the choice: True demands the library and raises rather than fall back, False
    never tries it; None is the default described above. ``extra`` is further
    flags for trying a change on one zone before it becomes the default, and it
    takes the binary, since the library has no flags to give them to.

    ``keep_pass1`` writes the first pass beside the surface, under the one name
    ``PASS1``, which is what ``first_pass_classes`` looks for: what the first
    pass left, from this same fill rather than from a second one. Only the
    library can give it - the binary writes one raster - and where the binary
    is what runs, for any of the reasons above, that is logged rather than left
    for the overlay to find out by filling again.

    No ``--grad-min``: the file's value is held equal to isofill's own default
    by a test, and neither path passes it. ``pass2`` has one implemented value
    and this refuses any other rather than ignoring it.

    ``held``, given, is ``rasterise_held``'s raster: the graded waterways,
    held at their heights by the second pass and unseen by the first (#372) -
    ``--held`` to the binary, ``held`` to the library. ``wall``, given, is
    ``rasterise_wall``'s: the cliffs, ``--wall`` and ``wall`` likewise.

    With ``params.plate``, isofill's thin plate after the second pass (#408),
    and ``lines``, given, the GeoPackage whose contours were burned - for the
    plate to hold each contour cell at its line's level carried to the
    cell's centre. Its vectors are counted in the budget only over the tiles
    it can write (``_plate_mb``), and above the budget the binary runs it out
    of core, as it does the second pass - the same surface either way."""
    if params.pass2 != 'diffuse':
        raise ValueError(f'pass2 = {params.pass2!r}: isofill implements only "diffuse" ("linear" was removed)')
    out = work / 'rounded.tif'
    if out.exists():
        out.unlink()
    budget = memory_budget(params, log)
    not_lib = None
    if extra:
        log(f'  extra isofill flags, so the binary: {" ".join(extra)}')
        if library is True:
            raise ValueError(f'extra isofill flags ({" ".join(extra)}) need the binary, not the library')
        library = False
    if library is not False:
        try:
            lib = isofill_lib.Isofill.load()
        except isofill_lib.IsofillError as e:
            if library is True:
                raise
            not_lib = str(e).splitlines()[0]
            log(f'  isofill library not used: {not_lib}')
            lib = None
        if lib is not None:
            ds = gdal.Open(str(cont))
            cols, rows = ds.RasterXSize, ds.RasterYSize
            layers = (isofill_lib.MB_MASK | (isofill_lib.MB_WATER if water is not None else 0)
                      | (isofill_lib.MB_HELD if held is not None else 0)
                      | (isofill_lib.MB_WALL if wall is not None else 0))
            mb = _core_mb(lib, ds, layers, held, params.plate, budget)
            if mb > budget:
                if library is True:
                    raise isofill_lib.IsofillError(f'{cols}x{rows} needs {mb:.0f} MB in core, above {budget}; the binary bands it')
                log(f'  {mb:.0f} MB in core is above {budget}: the binary bands it')
            else:
                return _interpolate_library(lib, ds, cont, mask, water, params, out, log,
                                            _pass1_file(work) if keep_pass1 else None, beyond=beyond,
                                            held=held, wall=wall, lines=lines)
    try:
        isofill_lib.check_binary(isofill)
    except isofill_lib.IsofillError as e:
        # both said, where the library was tried first: the binary is only
        # here because the library was not usable, and the fix is usually
        # the one build of the pair
        raise isofill_lib.IsofillError(str(e) + (f'\n(and the library: {not_lib})' if not_lib else '')) from None
    if keep_pass1:
        # the caller asked for the first pass and is not going to get one: the
        # binary writes a single raster. Said here rather than left for the
        # overlay to discover, because from there it looks like a build that
        # never asked, and the second fill it then runs is the cost this flag
        # exists to avoid
        log('  the binary cannot keep the first pass, so the overlay will fill again')
    if beyond is not None:
        # the binary reads the mask from a file: the edge-closed one, written
        # beside it, and the flag that says the edge is not the end
        ds = gdal.Open(str(cont))
        gt = ds.GetGeoTransform()
        m_ds = gdal.Open(str(mask))
        _same_grid(ds, m_ds, cont, mask)
        closed = close_edges(m_ds.GetRasterBand(1).ReadAsArray(), gt, _bounds(ds), beyond)
        m_ds = None
        edged = work / 'drawn-mask-edges.tif'
        o = gdal.GetDriverByName('GTiff').Create(str(edged), ds.RasterXSize, ds.RasterYSize, 1,
                                                 gdal.GDT_Byte, options=['TILED=YES', 'COMPRESS=DEFLATE'])
        o.SetGeoTransform(gt)
        o.SetProjection(ds.GetProjection())
        o.GetRasterBand(1).WriteArray(closed)
        o = ds = None
        mask, extra = edged, ['--no-edge-void', *(extra or [])]
    return _interpolate_binary(cont, mask, water, params, out, isofill, extra, log,
                               budget=budget, held=held, wall=wall, lines=lines)


def _bounds(ds) -> tuple[int, int, int, int]:
    """A grid raster's (west, south, east, north) in whole degrees: its edge
    cells' centres lie on them (``Grid``)."""
    gt = ds.GetGeoTransform()
    edges = (gt[0] + gt[1] / 2, gt[3] + (ds.RasterYSize - 0.5) * gt[5],
             gt[0] + (ds.RasterXSize - 0.5) * gt[1], gt[3] + gt[5] / 2)
    # a grid off the degree lines would give edge cells to the wrong square,
    # quietly; a tenth of a cell is far outside rounding
    if any(abs(e - round(e)) > abs(gt[1]) / 10 for e in edges):
        raise ValueError(f'the raster\'s edge cells are not centred on degree lines: {edges}')
    west, south, east, north = (round(e) for e in edges)
    return west, south, east, north


def _same_grid(a, b, a_path: Path, b_path: Path) -> None:
    """The binary checks the mask and water are the constraints' size; the
    library path checks they are the constraints' grid, since here the
    arrays meet with no file to carry the georeferencing."""
    if (a.RasterXSize, a.RasterYSize) != (b.RasterXSize, b.RasterYSize):
        raise ValueError(f'{b_path.name} is {b.RasterXSize}x{b.RasterYSize}, '
                         f'{a_path.name} is {a.RasterXSize}x{a.RasterYSize}')
    ga, gb = a.GetGeoTransform(), b.GetGeoTransform()
    res = abs(ga[1])
    # in cells, not degrees: an origin around 100 and a cell of 1/3600 are
    # eight orders apart, and one absolute tolerance cannot serve both
    off_by = max(abs(ga[0] - gb[0]), abs(ga[3] - gb[3])) / res
    scale_by = max(abs(ga[1] - gb[1]), abs(ga[5] - gb[5])) / res
    if off_by > 1e-6 or scale_by > 1e-9:
        raise ValueError(f'{b_path.name} is not on {a_path.name}\'s grid: origin off by {off_by:g} cells')


def _core_mb(lib: isofill_lib.Isofill, cont, layers: int, held: Path | None, plate: bool,
             budget: float) -> float:
    """What the library would take in core for the constraints ``cont``
    (open), as the binary reckons it before choosing to band: isofill's
    peak for the layers and the plate, GDAL's block cache, which reading
    the rasters fills, and the margin, ISOFILL_MB_MARGIN. The plate counted
    for every tile where that fits anyway - an editor's set always does,
    and pays nothing for the asking - and otherwise for the tiles it can
    write (``_plate_mb``)."""
    cols, rows = cont.RasterXSize, cont.RasterYSize
    cache = gdal.GetCacheMax() / (1024 * 1024)

    def total(plate_mb: float) -> float:
        return (lib.core_mb(cols, rows, layers, plate_mb) + cache) * isofill_lib.MB_MARGIN

    if not plate:
        return total(0)
    mb = total(lib.plate_mb(cols, rows))
    return mb if mb <= budget else total(_plate_mb(lib, cont, held))


def _plate_mb(lib: isofill_lib.Isofill, cont, held: Path | None) -> float:
    """What the thin plate takes in core, as the binary reckons it: for the
    tiles it can write, found as the binary finds them - the constraints,
    ``cont`` (open), and the held values, 64 rows at a time."""
    cols, rows = cont.RasterXSize, cont.RasterYSize
    t = isofill_lib.PLATE_TILE
    tiles = np.zeros(((rows + t - 1) // t, (cols + t - 1) // t), dtype=np.uint8)
    hd = gdal.Open(str(held)) if held is not None else None
    for ds in (cont, hd):
        if ds is None:
            continue
        band = ds.GetRasterBand(1)
        nd = band.GetNoDataValue()
        for y in range(0, rows, t):
            h = min(t, rows - y)
            lib.plate_tiles(tiles, band.ReadAsArray(0, y, cols, h), y, nd)
    return lib.plate_mb(cols, rows, tiles)


def _interpolate_library(lib, ds, cont: Path, mask: Path, water: Path | None, params: Params,
                         out: Path, log: Log, pass1: Path | None = None,
                         beyond: set | None = None, held: Path | None = None,
                         wall: Path | None = None, lines: Path | None = None) -> Path:
    """The library call, with the rasters read to arrays and the surface written
    as the binary writes it: Float32, ZSTD, the float predictor. This is the
    in-core branch of isofill.c's own main(), which is isofill_run()."""
    band = ds.GetRasterBand(1)
    cons = band.ReadAsArray().astype(np.float32)
    nodata = band.GetNoDataValue()
    m_ds = gdal.Open(str(mask))
    _same_grid(ds, m_ds, cont, mask)
    m = m_ds.GetRasterBand(1).ReadAsArray()
    if beyond is not None:
        m = close_edges(m, ds.GetGeoTransform(), _bounds(ds), beyond)
    w = None
    if water is not None:
        w_ds = gdal.Open(str(water))
        _same_grid(ds, w_ds, cont, water)
        w = w_ds.GetRasterBand(1).ReadAsArray()
    h = None
    if held is not None:
        h_ds = gdal.Open(str(held))
        _same_grid(ds, h_ds, cont, held)
        h = h_ds.GetRasterBand(1).ReadAsArray()
        h_ds = None
    wl = None
    if wall is not None:
        l_ds = gdal.Open(str(wall))
        _same_grid(ds, l_ds, cont, wall)
        wl = l_ds.GetRasterBand(1).ReadAsArray()
        l_ds = None
    plate = ln = None
    if params.plate:
        plate = isofill_lib.Plate.of(params)
        if lines is not None:
            ln = plate_lines.read(lines, ds.GetGeoTransform())
    result = lib.run(cons, params, mask=m, water=w, nodata=nodata, keep_pass1=pass1 is not None,
                     edge_void=beyond is None, held=h, wall=wl, plate=plate, lines=ln)
    surface, filled = result[0], result[1]
    log(f'  isofill {lib.version} as a library: pass 1 set {filled:,} of {cons.size:,} cells'
        + (f'; thin plate, band {plate.band}, {len(ln) if ln is not None else 0:,} lines' if plate else ''))
    if pass1 is not None:
        # the first pass is nearly all of the fill, so the alternative is
        # running the whole thing again to read it
        np.savez(pass1, surface=result[2],
                 gt=np.asarray(ds.GetGeoTransform(), dtype=float),
                 fill=_fill_identity(params, nodata))
    drv = gdal.GetDriverByName('GTiff')
    o = drv.Create(str(out), ds.RasterXSize, ds.RasterYSize, 1, gdal.GDT_Float32,
                   options=['TILED=YES', 'COMPRESS=ZSTD', 'ZSTD_LEVEL=9', 'PREDICTOR=3', 'BIGTIFF=IF_SAFER'])
    o.SetGeoTransform(ds.GetGeoTransform())
    o.SetProjection(ds.GetProjection())
    o.GetRasterBand(1).WriteArray(surface)
    o.FlushCache()
    o = None
    return out


def _interpolate_binary(cont: Path, mask: Path, water: Path | None, params: Params, out: Path,
                        isofill: str, extra: list[str] | None = None, log: Log = _quiet,
                        *, budget: int, held: Path | None = None, wall: Path | None = None,
                        lines: Path | None = None) -> Path:
    """The binary, with the flags the build sets and no others.

    What isofill may hold is a budget, not a peak. The two passes decide
    separately whether to band, and they are not equal: the first reads each
    band with a radius margin, so every interior cell still sees its whole
    search circle and a banded run is exact. The second banded is an
    approximation. So the budget wants to be large enough for the second pass on
    the largest zone even where the first must band - 13.6 GB for zone-yuethon
    at 46801 square, against 26.5 GB to hold that zone's first pass whole
    (2026-09; yuethon is 21601 square now, and muinon, 54001 by 28801, the
    largest).

    isofill sizes its own arrays against the budget, and GDAL's block cache, the
    rasterisation and the contour reads all sit outside it. Once isofill's own
    figures were made honest - the banded first pass also holds the whole output
    array, and the second pass holds both mask rasters - the measured peak on
    zone-axian is 1.06 times the budget, so it is close to the real ceiling
    rather than a number to multiply. 18500 cleared every zone's second pass,
    the largest then being zone-yuethon at 18104 MB. That was the banded path; the in-core
    path's reckoning was the first pass's arrays alone, about half its peak,
    until isofill 0.17.0's isofill_core_mb, taken with GDAL's cache and a
    fifth more. Below the budget the big zones fall to the second pass's
    out-of-core path. Up to isofill 0.11.0 that was an approximation - at
    15000, zone-axian took it and came out with a different sea; since 0.12.0
    it is the same answer, slower where memory is short."""
    cmd = [isofill, '--radius', str(params.fill_cells), '--barrier', str(params.barrier_cells),
           # Keyword and required, both deliberately. Defaulting it to the
           # file's number would let a caller quietly reintroduce the thing
           # this exists to stop, and defaulting it to 0 is no safer: isofill
           # takes the whole raster in core when its reckoning <= max_mem, so a
           # budget of zero silently bands everything and pages to disk where
           # it need not. There is no value that means "not decided".
           '--max-mem', str(budget),
           '--mask', str(mask)]
    if water is not None:
        cmd += ['--water', str(water)]
    if held is not None:
        cmd += ['--held', str(held)]
    if wall is not None:
        cmd += ['--wall', str(wall)]
    plate: list[str] = []
    if params.plate:
        plate = isofill_lib.Plate.of(params).flags() + (['--lines', str(lines)] if lines is not None else [])
    tail = list(extra or []) + [str(cont), str(out)]
    # which of the two ran, in the zone's own log. The library and the binary
    # are held equal cell for cell by the golden test, so this is not a warning
    # - but a build that silently changed code path between one night and the
    # next would be a bad thing to have to work out afterwards
    log(f'  isofill as the binary: {isofill}' + (', thin plate' if plate else ''))
    run = subprocess.run(cmd + plate + tail, capture_output=True, text=True)
    cmd = cmd + plate + tail
    if run.returncode != 0:
        # isofill answers a flag it does not take with its whole usage text,
        # which says nothing about which flag; interpolate's check_binary is
        # what catches that, and the usage is left out of the error
        err = run.stderr.split('usage: isofill', 1)[0].strip() or 'it printed its usage: a flag it does not take'
        raise RuntimeError(f'isofill failed ({run.returncode}): {err[-2000:]}\n{" ".join(cmd)}')
    return out

def clamp(rounded: Path, cont: Path, water: Path | None, work: Path, log: Log = _quiet,
          params: Params | None = None) -> Path:
    """Sea to zero, land never zero, the constraints back untouched, written as
    the published DEM is written.

    Land at sea level is not the sea. Flat coastal ground whose nearest
    constraint is the coastline interpolates to zero, and zero is transparent in
    the relief ramp, so it would vanish from the map - 64% of the low land in
    zone-roantra did."""
    out = work / 'dem.tif'
    if out.exists():
        out.unlink()
    dry = work / DRY_MASK
    plate = bool(params is not None and params.plate)
    lakes = None
    if plate and (work / LAKE_CELLS).exists():
        lakes = work / LAKE_CELLS
    land_clamp.clamp(str(rounded), str(cont), str(out), str(water) if water else None,
                     log=log, params=params, dry_path=str(dry) if dry.exists() else None,
                     plate=plate, lake_path=str(lakes) if lakes is not None else None)
    return out


# ----------------------------------------------------------------- build

@dataclass
class Result:
    dem: Path | None
    grid: Grid | None
    squares: dict[SquareName, Path]
    contours_gpkg: Path | None
    constraints: Path | None
    drawn_mask: Path | None
    water_mask: Path | None
    surface: Path | None = None         # rounded.tif: the fill before the clamp
    held: Path | None = None            # held.tif: the graded waterways (#372), None without any
    wall: Path | None = None            # wall.tif: the cliffs (#191), None without any
    envelopes: Path | None = None       # drawn.geojson, the outline R21 draws
    blank: int = 0                      # squares with a file but no contours


def build_dem(zone_dir: Path, work: Path, params: Params, names: Iterable[SquareName] | None = None,
              log: Log = _quiet, isofill: str = 'isofill',
              library: bool | None = None,
              extra: list[str] | None = None, stage: Log = _quiet,
              keep_pass1: bool = False, cache: Path | None = None,
              water_names: Iterable[SquareName] | None = None,
              beyond: Iterable[SquareName] | None = None) -> Result:
    """From squares to a DEM: extent, collect, rasterise, drawn area, water
    mask, interpolate, clamp. ``names``
    limits the build to a working set; None builds the whole zone. ``stage`` is
    called with each stage's name as it starts, which is where the timings come
    from. The DEM is None when there was nothing to build. ``cache`` is
    ``collect``'s, kept between builds by the editor. ``water_names`` are
    squares of ``zone_dir`` read for their held lakes alone - ``collect``'s
    ``water``. ``beyond``, given, is the zone's squares, for a build of a
    working set inside it: the raster's edge is not the end of the drawn
    ground except where the square across it is not one of them
    (``close_edges``)."""
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    stage('extent')
    listing = list_squares(Path(zone_dir), compressed_only=not is_staging(zone_dir))
    squares = squares_with_constraints(Path(zone_dir), names, log, listing=listing)
    # how many of the zone's squares are templates, which is a zone-wide count
    # and means nothing about a working set - the editor asks for named squares
    # and the ones it did not ask for are not blank, they are elsewhere
    blank = len(listing) - len(squares) if names is None else 0
    if not squares:
        # two different nothings: a zone whose squares are all still templates,
        # and a working set the editor opened over ground nobody has drawn.
        # blank counts the first and is 0 for the second, so the message has to
        # say which rather than reporting "0 squares, none with contours"
        log(f'  {blank} squares, none with contours - nothing to build yet' if names is None
            else '  no contours in this working set - nothing to build')
        return Result(None, None, {}, None, None, None, None, blank=blank)
    # anything to build only where a square holds an elevation: a square of
    # water and nothing else is drawn, and read, but has no ground to give
    # until a level is put on its water - and the five an import of the gobras
    # set creates would have widened its raster by a degree of nothing (G6c)
    elevated = [n for n, path in squares.items() if has_elevation(str(path))]
    if not elevated:
        log('  water and no elevation yet in this working set - nothing to build'
            if names is not None else
            f'  {len(squares)} squares of water and no elevation yet - nothing to build')
        return Result(None, None, squares, None, None, None, None, blank=blank)
    stage('collect')
    lined: set = set()
    water = {n: listing[n] for n in (water_names or ()) if n in listing and n not in squares}
    gpkg = collect(squares, work, log, lined, cache=cache, water=water)
    if gpkg is None:
        return Result(None, None, squares, None, None, None, None, blank=blank)
    # and over the squares holding a contour, of those: a spot height is a
    # constraint inside the contours and does not widen what they describe -
    # nor does a square of the main map's peaks and nothing else
    if not lined:
        log('  spot heights and no contour yet - nothing to build')
        return Result(None, None, squares, None, None, None, None, blank=blank)
    grid = grid_for(lined, params.arcsec)
    water_only = len(squares) - len(elevated)
    spots_only = len(elevated) - len(lined)
    log(f'  {len(lined)} squares with contours ({blank} blank'
        + (f', {water_only} of water alone' if water_only else '')
        + (f', {spots_only} with heights and no contour' if spots_only else '') + '), '
        f'{grid.west}..{grid.east} by {grid.south}..{grid.north}, '
        f'{grid.size[0]}x{grid.size[1]} at {params.arcsec:g}"')
    log(f'  fill bounded to {params.fill_metres:g} m = {params.fill_cells} cells')
    stage(f'rasterise at {params.arcsec:g}"')
    cont = rasterise(gpkg, grid, work)
    held_tif = rasterise_held(gpkg, grid, work)
    wall_tif = rasterise_wall(gpkg, grid, work)
    stage('drawn area')
    mask = drawn_area(grid, work, log)
    stage('water from the coastline direction')
    wmask = water_mask(gpkg, cont, work, log)
    stage(f'interpolate, radius {params.fill_cells} cells, barrier {params.barrier_cells}')
    pass1 = _pass1_file(work)
    if pass1.exists():
        pass1.unlink()                       # never a previous build's
    rounded = interpolate(cont, mask, wmask, params, work, isofill, library, log, extra, keep_pass1,
                          beyond=set(beyond) if beyond is not None else None, held=held_tif,
                          wall=wall_tif, lines=gpkg)
    stage('clamp')
    dem = clamp(rounded, cont, wmask, work, log, params)
    return Result(dem, grid, squares, gpkg, cont, mask, wmask, surface=rounded,
                  envelopes=work / 'drawn.geojson', blank=blank, held=held_tif, wall=wall_tif)


# ------------------------------------------------------------------- cli

def _shell_assignments(result: Result, params: Params) -> str:
    """What ``danu-build-zone`` needs in order to carry on from the DEM: the
    degree extent for the .hgt slicing, the 3 arcsecond grid for the derivative,
    and the DEM itself. Written to a file and sourced rather than eval'd from
    stdout - ``eval "$(cmd)"`` takes eval's exit status, so a build that died
    here would have been carried on from silently."""
    lines = [f'SQUARES={len(result.squares)}', f'BLANK={result.blank}']
    if result.grid is not None:
        g = result.grid
        lines += [f'WEST={g.west}', f'EAST={g.east}', f'SOUTH={g.south}', f'NORTH={g.north}',
                  'TE_HGT="{} {} {} {}"'.format(*(f'{v:.9f}' for v in g.te_at(params.hgt_arcsec)))]
    lines.append(f'DEM={result.dem or ""}')
    return '\n'.join(lines) + '\n'


def main(argv: list[str] | None = None) -> int:
    """``python -m danu.surface.build <zone-dir> <work-dir>`` - the stages up to
    the DEM, for a caller that goes on to publish. The log goes to stdout; the
    shell assignments go to the file ``--shell`` names, so nothing on stdout is
    ever evaluated."""
    import argparse
    import time

    from . import params as params_module

    ap = argparse.ArgumentParser(prog='python -m danu.surface.build', description=main.__doc__)
    ap.add_argument('zone_dir', type=Path, help='the directory of .osm.xz squares')
    ap.add_argument('work', type=Path, help='where the working rasters go')
    ap.add_argument('--arcsec', type=float, help='resolution; the file\'s value by default')
    ap.add_argument('--hgt-arcsec', type=float,
                    help='the spacing TE_HGT is reported at; the file\'s value by default. An '
                         'argument for the same reason --arcsec is: the caller may be overriding '
                         'it, and TE_HGT has to be the grid the caller then slices on')
    ap.add_argument('--params', type=Path, help='an elevation.toml other than the packaged one')
    ap.add_argument('--isofill-extra', default='', metavar='FLAGS',
                    help='further isofill flags, for trying a change on one zone')
    ap.add_argument('--shell', type=Path, metavar='FILE', help='write shell assignments here')
    ap.add_argument('--timings', type=Path, metavar='FILE', help='append stage timings here')
    ap.add_argument('--since', type=float, default=0.0, metavar='SECONDS',
                    help='what the caller\'s clock read when it handed over, so the '
                         'timings are one series and not two')
    ap.add_argument('--zone', default='', help='the zone name, for the stage headings')
    args = ap.parse_args(argv)

    p = params_module.load(args.params)
    if args.arcsec is not None:
        p = p.with_arcsec(args.arcsec)
    if args.hgt_arcsec is not None:
        p = replace(p, hgt_arcsec=float(args.hgt_arcsec))

    began = time.monotonic()
    prefix = f'{args.zone}: ' if args.zone else ''

    def log(line: str) -> None:
        print(line, flush=True)

    def stage(name: str) -> None:
        if args.timings:
            with open(args.timings, 'a', encoding='utf-8') as fh:
                fh.write(f'{round(args.since + time.monotonic() - began)}\t{name}\n')
        print(f'=== {prefix}{name} ===', flush=True)

    try:
        result = build_dem(args.zone_dir, args.work, p,
                           log=log,
                           extra=args.isofill_extra.split() or None, stage=stage)
    except (ValueError, FileExistsError, RuntimeError, isofill_lib.IsofillError) as e:
        print(f'{prefix}{e}', file=sys.stderr)
        return 1
    if args.shell:
        Path(args.shell).write_text(_shell_assignments(result, p), encoding='utf-8')
    return 0


# ------------------------------------------------------------ first pass

# isofill's sentinels for a cell the first pass did not answer, from
# isofill.c: nothing within reach; a pair too flat to trust; a single level
OUT_OF_REACH, NO_ELEV, ONE_LEVEL = -32767, -32768, -32766
# the classes first_pass_classes() writes
ANSWERED, UNREACHED, DECLINED, ONE_ONLY, OUTSIDE = 0, 1, 2, 3, 255


def first_pass_reading(classes: np.ndarray, gt: tuple) -> dict:
    """Cells, square kilometres and share of the drawn area, per class, on
    the constraints' own lat/lon grid. A cell's ground area is its degree
    size squared times cos(latitude) of its row: a cell at 20 N is 6% smaller
    on the ground than at the equator and at 60 N half the size. Counted here
    and nowhere else, so the build log and the panel say one number; the
    Mercator grid the overlay is drawn on inflates area by 1/cos² and is not
    a place to measure it."""
    rows, cols = classes.shape
    lat_rows = gt[3] + (np.arange(rows) + 0.5) * gt[5]
    km_per_deg = 111.32
    cell_km2 = (abs(gt[1]) * km_per_deg) * (abs(gt[5]) * km_per_deg) * np.cos(np.radians(lat_rows))
    inside = classes != OUTSIDE
    out = {'cells': {}, 'km2': {}, 'percent': {},
           'inside_cells': int(inside.sum()), 'inside_km2': float((inside.sum(axis=1) * cell_km2).sum())}
    for code in (UNREACHED, DECLINED, ONE_ONLY):
        rowsum = (classes == code).sum(axis=1)
        out['cells'][str(code)] = int(rowsum.sum())
        out['km2'][str(code)] = float((rowsum * cell_km2).sum())
        out['percent'][str(code)] = (100.0 * out['km2'][str(code)] / out['inside_km2']) if out['inside_km2'] else 0.0
    return out


def first_pass_classes(cont: Path, mask: Path, params: Params, work: Path,
                       log: Log = _quiet) -> Path:
    """Where the first pass found no answer, as a byte raster on the
    constraints' grid: 1 nothing in reach, 2 a pair too flat to trust, 3 a
    single level in sight, 0 answered or a constraint, 255 outside the drawn
    area. R20 calls this the single most useful thing the editor can tell a
    mapper - here is ground your contours do not describe - and the
    validation table wants it as area and fraction.

    The published build never runs this - it is the diagnostic isofill's README
    describes, ``--no-pass2`` - and the editor runs it on every surface, for the
    overlay.

    It reads the first pass ``build_dem(keep_pass1=True)`` left rather than
    filling again where there is one - having checked that the pass is of this
    grid and was filled with the four values that reach the first pass, since
    otherwise ``params`` would mean something on one path and nothing on the
    other -
    which is the difference between an edit
    costing one fill and two: the first pass is 0.56 s of a 0.67 s run, so the
    second fill was 95 s of the 208 s an edit took at 1 arcsecond on a three by
    three working set. Without one - the binary writes a single raster, and a
    build that took the binary leaves none - it runs the fill itself, which is
    what it always did."""
    ds = gdal.Open(str(cont))
    band = ds.GetRasterBand(1)
    # The constraints raster is the grid: its geotransform measures the reading
    # below and its size is what the classes are written out on. Everything else
    # is checked against it rather than against whatever it came with - a kept
    # first pass and the mask beside it are from the same build, so they agree
    # with each other and would say nothing about belonging to this one.
    grid = (ds.RasterYSize, ds.RasterXSize)
    m_ds = gdal.Open(str(mask))          # held: a chained Open().GetRasterBand() frees the dataset under the band
    m = m_ds.GetRasterBand(1).ReadAsArray()
    if m.shape != grid:
        raise ValueError(f'the drawn mask is {m.shape}, the constraints are {grid}')
    kept = _pass1_file(work)
    if kept.exists():
        with np.load(kept) as npz:
            surface, gt, fill = npz['surface'], npz['gt'], npz['fill']
        want = _fill_identity(params, band.GetNoDataValue())
        if surface.shape != grid or not np.array_equal(gt, np.asarray(ds.GetGeoTransform())):
            raise ValueError(
                f'the kept first pass is {surface.shape} at {(gt[0], gt[3])}, the constraints '
                f'are {grid} at {(ds.GetGeoTransform()[0], ds.GetGeoTransform()[3])}; '
                f"it is not this build's")
        if not np.array_equal(fill, want, equal_nan=True):
            raise ValueError(
                f'the kept first pass was filled with nodata/radius/barrier/grad_min {tuple(fill)}, '
                f'and this asks for {tuple(want)}; it is not this build\'s')
    else:
        log('  no first pass was kept, so the fill runs again for the overlay')
        lib = isofill_lib.Isofill.load()
        cons = band.ReadAsArray().astype(np.float32)
        surface, _ = lib.run(cons, params, mask=m, nodata=band.GetNoDataValue(), pass2=False)
    classes = np.full(grid, ANSWERED, np.uint8)
    classes[surface == OUT_OF_REACH] = UNREACHED
    classes[surface == NO_ELEV] = DECLINED
    classes[surface == ONE_LEVEL] = ONE_ONLY
    classes[m == 0] = OUTSIDE
    reading = first_pass_reading(classes, ds.GetGeoTransform())
    for name, code in (('nothing in reach', UNREACHED), ('too flat to trust', DECLINED), ('one level only', ONE_ONLY)):
        if reading['inside_cells']:
            log(f'  first pass, {name}: {reading["cells"][str(code)]:,} cells, '
                f'{reading["km2"][str(code)]:,.1f} km², {reading["percent"][str(code)]:.1f}% of the drawn area')
    (work / 'first-pass.json').write_text(json.dumps(reading), encoding='utf-8')
    out = work / 'first-pass.tif'
    o = gdal.GetDriverByName('GTiff').Create(str(out), ds.RasterXSize, ds.RasterYSize, 1, gdal.GDT_Byte,
                                             options=CREATE)
    o.SetGeoTransform(ds.GetGeoTransform())
    o.SetProjection(ds.GetProjection())
    o.GetRasterBand(1).WriteArray(classes)
    o.FlushCache()
    o = None
    return out



if __name__ == '__main__':
    sys.exit(main())
