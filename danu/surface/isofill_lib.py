"""isofill as a library, through ctypes.

The binary's in-core path is a call to ``isofill_run``, so a raster filled
through this module is the raster the binary would have written - the same
code, not the same idea of it. The golden test holds both to one reference
anyway, because "would have" is a claim and a test is a fact.

ctypes rather than CFFI, which the spec named: the API is plain C - arrays,
ints, a double - and ctypes is in the standard library, so the editor ships
with one less package on every platform. Nothing about the call needs more.

Where the library is found, in order: ``DANU_ISOFILL_LIB`` if set; beside the
``isofill`` binary on PATH, as ``../lib/libisofill.so`` (``.dll`` on Windows),
which is where ``make install`` puts the pair; then the bare name, for the
platform loader to find on its own paths. There is no stable ABI, so the
library's version must be the one this module was written against, or it is
refused.
"""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import NODATA
from .params import Params

# the isofill this module speaks to; extern/isofill's src/isofill.h says the
# same, and a test holds the two equal
EXPECTED_VERSION = '0.17.0'
# isofill_plate_mb's tile, ISOFILL_PLATE_TILE
PLATE_TILE = 64
# isofill_core_mb's layers and the margin its answer is taken with,
# ISOFILL_MB_* in isofill.h (held equal to it by tests/test_params.py)
MB_MASK, MB_WATER, MB_HELD, MB_WALL = 1, 2, 4, 8
MB_MARGIN = 1.2
NO_ELEV = -32768                     # ISOFILL_NO_ELEV in isofill.h
LIB_NAMES = ('libisofill.dll',) if sys.platform == 'win32' else ('libisofill.so',)


class IsofillError(RuntimeError):
    pass


# isofill's plate_shift, which danu leaves at the library's default: the
# furthest the lines move a contour cell from its level. The clamps keep a
# contour cell the plate holds within it, and put back one beyond it
PLATE_SHIFT = 12.5


def plate_kept(surface: np.ndarray, constraints: np.ndarray, lake: np.ndarray | None) -> np.ndarray:
    """The burned cells a clamp with the thin plate leaves at the plate's
    value (#408): a contour above zero, outside every lake, that the plate
    holds within ``PLATE_SHIFT`` of its level - its line carried to the
    cell's centre. Every other burned cell goes back to its level: a 0 m line,
    a lake's cells, and anything the surface does not hold near it."""
    keep = (constraints != NODATA) & (constraints > 0)
    keep &= np.abs(surface - constraints) <= PLATE_SHIFT + 0.5
    if lake is not None:
        keep &= ~lake
    return keep


class _Params(ctypes.Structure):
    """isofill_params, every field: isofill_params_default writes them all,
    so a structure short of the library's is memory it does not own."""
    _fields_ = [('radius', ctypes.c_int), ('barrier', ctypes.c_int),
                ('grad_min', ctypes.c_double), ('pass2', ctypes.c_int),
                ('threads', ctypes.c_int), ('edge_void', ctypes.c_int),
                ('thin_plate', ctypes.c_int), ('tension', ctypes.c_double),
                ('plate_band', ctypes.c_int), ('plate_kink', ctypes.c_double),
                ('plate_steps', ctypes.c_int), ('plate_shift', ctypes.c_double)]


class _Lines(ctypes.Structure):
    """isofill_lines: the contour lines the constraints were burned from, in
    cells (0.17.0)."""
    _fields_ = [('count', ctypes.c_int), ('points', ctypes.POINTER(ctypes.c_int)),
                ('xy', ctypes.POINTER(ctypes.c_double)), ('level', ctypes.POINTER(ctypes.c_float))]


class _Layers(ctypes.Structure):
    """isofill_layers: the inputs beside the constraints (0.16.0; lines 0.17.0)."""
    _fields_ = [('mask', ctypes.POINTER(ctypes.c_ubyte)), ('water', ctypes.POINTER(ctypes.c_ubyte)),
                ('held', ctypes.POINTER(ctypes.c_float)), ('wall', ctypes.POINTER(ctypes.c_ubyte)),
                ('lines', ctypes.POINTER(_Lines))]


@dataclass(frozen=True)
class Plate:
    """The thin plate's settings, as isofill takes them: ``band`` and the
    rest in cells and metres at the raster's own resolution (``Params.plate``
    converts)."""
    tension: float
    band: int
    kink: float
    steps: int

    @classmethod
    def of(cls, params: Params) -> 'Plate':
        """From the shared parameters, at their resolution."""
        return cls(tension=params.plate_tension, band=params.plate_band,
                   kink=params.plate_kink, steps=params.plate_steps)

    def flags(self) -> list[str]:
        """The same for the binary."""
        return ['--thin-plate', f'{self.tension:g}', '--plate-band', str(self.band),
                '--plate-kink', f'{self.kink:g}', '--plate-steps', str(self.steps)]


@dataclass(frozen=True)
class Lines:
    """Contour lines for the plate, in the raster's cells: x the column and y
    the row, the top left corner 0, 0. ``points`` is each line's number of
    points, ``xy`` every point's x, y one line after another, ``level`` each
    line's level as the constraints hold it."""
    points: np.ndarray       # int32
    xy: np.ndarray           # float64, 2 per point
    level: np.ndarray        # float32

    def __len__(self) -> int:
        return int(self.points.size)

    def shifted(self, x0: int, y0: int) -> 'Lines':
        """The same lines in the cells of a window whose top left is cell
        (x0, y0) of theirs."""
        xy = self.xy.reshape(-1, 2) - np.array([x0, y0], np.float64)
        return Lines(self.points, np.ascontiguousarray(xy.ravel()), self.level)


def candidates() -> list[Path]:
    out = []
    env = os.environ.get('DANU_ISOFILL_LIB')
    if env:
        out.append(Path(env))
    exe = shutil.which('isofill')
    if exe:
        base = Path(exe).resolve().parent.parent
        out += [base / 'lib' / n for n in LIB_NAMES] + [base / 'bin' / n for n in LIB_NAMES]
    out += [Path(n) for n in LIB_NAMES]
    return out


_binary_versions: dict[tuple[str, float], str] = {}


def binary_version(exe: str) -> str:
    """What ``exe --version`` says, as ``0.13.0``; kept per path and
    modification time, so a rebuilt binary is asked again."""
    path = shutil.which(exe) or exe
    try:
        key = (str(Path(path).resolve()), Path(path).stat().st_mtime)
    except OSError as e:
        raise IsofillError(f'no isofill binary at {exe}: {e}') from e
    if key not in _binary_versions:
        try:
            run = subprocess.run([path, '--version'], capture_output=True, text=True, timeout=30)
        except OSError as e:
            raise IsofillError(f'{path} could not be run: {e}') from e
        words = (run.stdout or run.stderr).split()
        if run.returncode != 0 or len(words) < 2 or words[0] != 'isofill':
            raise IsofillError(f'{path} --version did not say which isofill it is')
        _binary_versions[key] = words[1]
    return _binary_versions[key]


def check_binary(exe: str) -> str:
    """The binary's version, or IsofillError where it is older than
    EXPECTED_VERSION. Older, not other: unlike the library, the command line
    only gains flags, so a newer binary still takes the ones the build passes.
    Asked first so that an old binary fails with its version, not with a
    usage text for a flag it does not know."""
    version = binary_version(exe)
    try:
        older = tuple(int(x) for x in version.split('.')) < tuple(int(x) for x in EXPECTED_VERSION.split('.'))
    except ValueError:
        older = True
    if older:
        raise IsofillError(f'{shutil.which(exe) or exe} is isofill {version}; '
                           f'this build of danu wants {EXPECTED_VERSION}')
    return version


def _lines_struct(lines: Lines | None):
    """isofill_lines over ``lines``, and the arrays it points into, which the
    caller keeps alive across the call. (None, None) for no lines."""
    if lines is None or not len(lines):
        return None, None
    pts = np.ascontiguousarray(lines.points, dtype=np.int32)
    xy = np.ascontiguousarray(lines.xy, dtype=np.float64)
    lev = np.ascontiguousarray(lines.level, dtype=np.float32)
    if xy.size != 2 * int(pts.sum()) or lev.size != pts.size:
        raise IsofillError(f'lines: {pts.size} lines of {int(pts.sum())} points, '
                           f'{xy.size} coordinates and {lev.size} levels')
    ln = _Lines(int(pts.size), pts.ctypes.data_as(ctypes.POINTER(ctypes.c_int)),
                xy.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
                lev.ctypes.data_as(ctypes.POINTER(ctypes.c_float)))
    return ln, (pts, xy, lev)


@dataclass
class Isofill:
    lib: ctypes.CDLL
    path: Path
    version: str

    @classmethod
    def load(cls) -> 'Isofill':
        errors = []
        for cand in candidates():
            try:
                lib = ctypes.CDLL(str(cand))
            except OSError as e:
                errors.append(f'{cand}: {e}')
                continue
            lib.isofill_version.restype = ctypes.c_char_p
            lib.isofill_version.argtypes = []
            version = lib.isofill_version().decode()
            if version != EXPECTED_VERSION:
                raise IsofillError(f'{cand} is isofill {version}; this build of danu wants {EXPECTED_VERSION}')
            lib.isofill_params_default.restype = None
            lib.isofill_params_default.argtypes = [ctypes.POINTER(_Params)]
            lib.isofill_whole_mb.restype = ctypes.c_double
            lib.isofill_whole_mb.argtypes = [ctypes.c_int, ctypes.c_int]
            lib.isofill_core_mb.restype = ctypes.c_double
            lib.isofill_core_mb.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_double]
            lib.isofill_run.restype = ctypes.c_longlong
            lib.isofill_run.argtypes = [
                ctypes.POINTER(ctypes.c_float), ctypes.c_int, ctypes.c_double,
                ctypes.POINTER(ctypes.c_ubyte), ctypes.POINTER(ctypes.c_ubyte),
                ctypes.c_int, ctypes.c_int, ctypes.POINTER(_Params),
                ctypes.POINTER(ctypes.c_float)]
            lib.isofill_run_ex.restype = ctypes.c_longlong
            lib.isofill_run_ex.argtypes = lib.isofill_run.argtypes + [
                ctypes.POINTER(ctypes.c_float)]
            lib.isofill_run_held.restype = ctypes.c_longlong
            lib.isofill_run_held.argtypes = [
                ctypes.POINTER(ctypes.c_float), ctypes.c_int, ctypes.c_double,
                ctypes.POINTER(ctypes.c_ubyte), ctypes.POINTER(ctypes.c_ubyte),
                ctypes.POINTER(ctypes.c_float), ctypes.c_int, ctypes.c_int,
                ctypes.POINTER(_Params), ctypes.POINTER(ctypes.c_float),
                ctypes.POINTER(ctypes.c_float)]
            lib.isofill_run_layers.restype = ctypes.c_longlong
            lib.isofill_run_layers.argtypes = [
                ctypes.POINTER(ctypes.c_float), ctypes.c_int, ctypes.c_double,
                ctypes.POINTER(_Layers), ctypes.c_int, ctypes.c_int,
                ctypes.POINTER(_Params), ctypes.POINTER(ctypes.c_float),
                ctypes.POINTER(ctypes.c_float)]
            lib.isofill_diffuse_wall.restype = ctypes.c_int
            lib.isofill_diffuse_wall.argtypes = [
                ctypes.POINTER(ctypes.c_float), ctypes.POINTER(ctypes.c_ubyte),
                ctypes.POINTER(ctypes.c_ubyte), ctypes.POINTER(ctypes.c_ubyte), ctypes.c_int, ctypes.c_int]
            lib.isofill_hold.restype = ctypes.c_int
            lib.isofill_hold.argtypes = [
                ctypes.POINTER(ctypes.c_float), ctypes.POINTER(ctypes.c_float),
                ctypes.c_int, ctypes.c_int, ctypes.c_int]
            lib.isofill_plate_tiles.restype = None
            lib.isofill_plate_tiles.argtypes = [
                ctypes.POINTER(ctypes.c_float), ctypes.c_int, ctypes.c_double,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_ubyte)]
            lib.isofill_plate_mb.restype = ctypes.c_double
            lib.isofill_plate_mb.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_ubyte)]
            lib.isofill_diffuse_plate.restype = ctypes.c_int
            lib.isofill_diffuse_plate.argtypes = [
                ctypes.POINTER(ctypes.c_float), ctypes.POINTER(ctypes.c_float), ctypes.c_int,
                ctypes.c_double, ctypes.POINTER(_Layers), ctypes.POINTER(ctypes.c_ubyte),
                ctypes.c_int, ctypes.c_int, ctypes.POINTER(_Params)]
            lib.isofill_diffuse.restype = ctypes.c_int
            lib.isofill_diffuse.argtypes = [
                ctypes.POINTER(ctypes.c_float), ctypes.POINTER(ctypes.c_ubyte),
                ctypes.POINTER(ctypes.c_ubyte), ctypes.c_int, ctypes.c_int]
            return cls(lib, cand, version)
        raise IsofillError('no libisofill could be loaded:\n  ' + '\n  '.join(errors))

    def run(self, constraints: np.ndarray, params: Params, mask: np.ndarray | None = None,
            water: np.ndarray | None = None, nodata: float | None = None,
            pass2: bool = True, threads: int = 0,
            keep_pass1: bool = False, edge_void: bool = True,
            held: np.ndarray | None = None, wall: np.ndarray | None = None,
            plate: Plate | None = None, lines: Lines | None = None) -> tuple[np.ndarray, int] | tuple[np.ndarray, int, np.ndarray]:
        """Fill. ``constraints`` is rows x cols; cells equal to ``nodata`` (or
        NO_ELEV when None) are unset. Returns (surface float32 rows x cols,
        cells the first pass set).

        ``keep_pass1`` adds the first pass to that, as the third item: the
        surface as ``--no-pass2`` would write it, sentinels and all, taken
        before the second pass overwrote the cells the first declined. The
        first pass is nearly all of the run, so a caller that wants both -
        which is the editor, drawing the ground its contours do not describe
        over the surface they made - gets both for one fill rather than two.

        ``threads`` of 0 is all but two of the machine's cores, from 0.10.0.
        It used to be every one of them: the count was resolved in isofill's
        own main() and a library caller got whatever OpenMP chose, so the
        command line left two cores free and the editor took the lot - on the
        machine somebody is drawing on. No caller in danu passes a number, and
        none needs to; a 77.8 M cell fill costs six and a half per cent for
        the headroom.

        ``edge_void`` False is 0.13.0's ``--no-edge-void``: the raster's edge
        is not the end of the drawn ground - a working set inside its zone -
        so it seeds no void and the solve mirrors it. Where nothing is drawn
        beyond, the caller leaves those edge cells out of ``mask``.

        ``held`` is 0.14.0's ``--held``: a float raster the shape of the
        constraints, a cell held at its value by the second pass unless it is
        NO_ELEV or NaN, and unseen by the first - a graded river's heights
        (#372). Since 0.15.0 the ground within the radius of one that no
        constraint reaches is solved rather than void. The kept first pass is
        without either.

        ``wall`` is 0.16.0's ``--wall``: bytes the shape of the constraints,
        non-zero a cliff, which the first pass does not see past and the
        second does not diffuse across (#191).

        ``plate`` is 0.17.0's thin plate, after the second pass (#408), and
        ``lines`` the contours for it: each contour cell held at its line's
        level carried to the cell's centre. Lines without a plate are not
        used."""
        cons = np.ascontiguousarray(constraints, dtype=np.float32)
        rows, cols = cons.shape
        out = np.empty_like(cons)
        m = w = None
        if mask is not None:
            m = np.ascontiguousarray(mask, dtype=np.uint8)
            if m.shape != cons.shape:
                raise IsofillError(f'mask is {m.shape}, constraints are {cons.shape}')
        if water is not None:
            w = np.ascontiguousarray(water, dtype=np.uint8)
            if w.shape != cons.shape:
                raise IsofillError(f'water is {w.shape}, constraints are {cons.shape}')
        h = None
        if held is not None:
            h = np.ascontiguousarray(held, dtype=np.float32)
            if h.shape != cons.shape:
                raise IsofillError(f'held is {h.shape}, constraints are {cons.shape}')
        wl = None
        if wall is not None:
            wl = np.ascontiguousarray(wall, dtype=np.uint8)
            if wl.shape != cons.shape:
                raise IsofillError(f'wall is {wl.shape}, constraints are {cons.shape}')
        # the binary's defaults, then only what the shell's flags set: radius,
        # barrier and pass 2. grad_min is left as the library has it, exactly
        # as the binary path passes no --grad-min - the same flags and no
        # others, by construction rather than by a copied number
        p = _Params()
        self.lib.isofill_params_default(ctypes.byref(p))
        p.radius = params.fill_cells
        p.barrier = params.barrier_cells
        p.pass2 = int(bool(pass2))
        p.threads = int(threads)
        p.edge_void = int(bool(edge_void))
        if plate is not None:
            p.thin_plate = 1
            p.tension = float(plate.tension)
            p.plate_band = int(plate.band)
            p.plate_kink = float(plate.kink)
            p.plate_steps = int(plate.steps)
        cptr = lambda a: a.ctypes.data_as(ctypes.POINTER(ctypes.c_ubyte)) if a is not None else None  # noqa: E731
        fptr = lambda a: a.ctypes.data_as(ctypes.POINTER(ctypes.c_float))                              # noqa: E731
        pass1 = np.empty_like(cons) if keep_pass1 else None
        ln, _alive = _lines_struct(lines) if plate is not None else (None, None)
        layers = _Layers(cptr(m), cptr(w), fptr(h) if h is not None else None, cptr(wl),
                         ctypes.pointer(ln) if ln is not None else None)
        filled = self.lib.isofill_run_layers(
            fptr(cons), int(nodata is not None), float(nodata if nodata is not None else 0.0),
            ctypes.byref(layers), cols, rows,
            ctypes.byref(p), fptr(out), fptr(pass1) if pass1 is not None else None)
        if filled < 0:
            raise IsofillError('isofill_run_layers: ' + ('out of memory' if filled == -2 else 'bad arguments'))
        if keep_pass1:
            return out, int(filled), pass1
        return out, int(filled)


    def hold(self, surface: np.ndarray, held: np.ndarray | None, radius: int) -> np.ndarray:
        """The held cells written into a surface the first pass left, as
        ``run`` with ``held`` does between its passes (0.15.0's
        ``isofill_hold``): the ground within ``radius`` of a held cell that
        the first pass called out of reach declined, and each held cell at
        its value - a cell held unless it is NO_ELEV or NaN, as for ``run``.
        In place, and returned; None holds nothing. ``diffuse``
        after it is the rest of ``run``, cell for cell - for the editor's
        solves, which run the two passes apart."""
        if held is None:
            return surface
        if surface.dtype != np.float32 or not surface.flags.c_contiguous:
            raise IsofillError('hold writes in place: the surface must be C-contiguous float32')
        h = np.ascontiguousarray(held, dtype=np.float32)
        if h.shape != surface.shape:
            raise IsofillError(f'held is {h.shape}, the surface is {surface.shape}')
        rows, cols = surface.shape
        fptr = lambda a: a.ctypes.data_as(ctypes.POINTER(ctypes.c_float))   # noqa: E731
        rc = self.lib.isofill_hold(fptr(surface), fptr(h), cols, rows, int(radius))
        if rc != 0:
            raise IsofillError('isofill_hold: ' + ('out of memory' if rc == -2 else 'bad arguments'))
        return surface

    def diffuse(self, surface: np.ndarray, mask: np.ndarray | None = None,
                water: np.ndarray | None = None, wall: np.ndarray | None = None) -> np.ndarray:
        """The second pass alone, over what the first pass left. Returns the
        solved surface; the argument is not written.

        The boundary is whatever the surface already carries: the solve does
        not move a cell holding anything but a sentinel. So a caller re-solving
        a box out of a larger surface writes the rim from the last whole-raster
        answer, and the diffusion runs up to it instead of to the raster's
        edge."""
        out = np.ascontiguousarray(surface, dtype=np.float32).copy()
        rows, cols = out.shape
        m = w = None
        wl = None
        for name, arr in (('mask', mask), ('water', water), ('wall', wall)):
            if arr is None:
                continue
            a = np.ascontiguousarray(arr, dtype=np.uint8)
            if a.shape != out.shape:
                raise IsofillError(f'{name} is {a.shape}, the surface is {out.shape}')
            if name == 'mask':
                m = a
            elif name == 'water':
                w = a
            else:
                wl = a
        cptr = lambda a: a.ctypes.data_as(ctypes.POINTER(ctypes.c_ubyte)) if a is not None else None  # noqa: E731
        rc = self.lib.isofill_diffuse_wall(out.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
                                           cptr(m), cptr(w), cptr(wl), cols, rows)
        if rc != 0:
            raise IsofillError('isofill_diffuse_wall: ' + ('out of memory' if rc == -2 else 'bad arguments'))
        return out

    def diffuse_plate(self, surface: np.ndarray, constraints: np.ndarray, plate: Plate,
                      nodata: float | None = None, mask: np.ndarray | None = None,
                      water: np.ndarray | None = None, wall: np.ndarray | None = None,
                      held: np.ndarray | None = None, keep: np.ndarray | None = None,
                      lines: Lines | None = None, edge_void: bool = True) -> np.ndarray:
        """``diffuse`` and then the thin plate, over a box (0.17.0's
        ``isofill_diffuse_plate``): what ``run`` does after its first pass,
        for the editor's solves that run the passes apart. ``constraints``
        are the box's, for the plate to hold and the lines to match; ``held``
        the graded waterways, which it holds too; ``keep``, bytes, the rim
        the caller wrote from the last whole answer, held by the plate - two
        cells deep, since it is fourth order. ``edge_void`` True is
        ``diffuse``'s own. Returns the solved surface; the argument is not
        written."""
        out = np.ascontiguousarray(surface, dtype=np.float32).copy()
        rows, cols = out.shape
        cons = np.ascontiguousarray(constraints, dtype=np.float32)
        arrs = {}
        for name, arr, dt in (('constraints', cons, np.float32), ('mask', mask, np.uint8),
                              ('water', water, np.uint8), ('wall', wall, np.uint8),
                              ('held', held, np.float32), ('keep', keep, np.uint8)):
            if arr is None:
                arrs[name] = None
                continue
            a = np.ascontiguousarray(arr, dtype=dt)
            if a.shape != out.shape:
                raise IsofillError(f'{name} is {a.shape}, the surface is {out.shape}')
            arrs[name] = a
        cptr = lambda a: a.ctypes.data_as(ctypes.POINTER(ctypes.c_ubyte)) if a is not None else None  # noqa: E731
        fptr = lambda a: a.ctypes.data_as(ctypes.POINTER(ctypes.c_float)) if a is not None else None  # noqa: E731
        ln, _alive = _lines_struct(lines)
        layers = _Layers(cptr(arrs['mask']), cptr(arrs['water']), fptr(arrs['held']), cptr(arrs['wall']),
                         ctypes.pointer(ln) if ln is not None else None)
        p = _Params()
        self.lib.isofill_params_default(ctypes.byref(p))
        p.edge_void = int(bool(edge_void))
        p.thin_plate = 1
        p.tension = float(plate.tension)
        p.plate_band = int(plate.band)
        p.plate_kink = float(plate.kink)
        p.plate_steps = int(plate.steps)
        rc = self.lib.isofill_diffuse_plate(fptr(out), fptr(arrs['constraints']), int(nodata is not None),
                                            float(nodata if nodata is not None else 0.0), ctypes.byref(layers),
                                            cptr(arrs['keep']), cols, rows, ctypes.byref(p))
        if rc != 0:
            raise IsofillError('isofill_diffuse_plate: ' + ('out of memory' if rc == -2 else 'bad arguments'))
        return out

    def whole_mb(self, cols: int, rows: int) -> float:
        """What the in-core fill holds, as the binary reckons it before
        choosing to band - the binary's own function, so the two cannot
        disagree about where banding begins."""
        return float(self.lib.isofill_whole_mb(cols, rows))

    def core_mb(self, cols: int, rows: int, layers: int, plate_mb: float = 0) -> float:
        """The in-core fill's peak, as isofill reckons it: the caller's
        arrays for the ``layers`` given (MB_*) and the larger of the first
        pass's and the plate's (``plate_mb``, 0 without it). GDAL's block
        cache and the margin are the caller's to add."""
        return float(self.lib.isofill_core_mb(cols, rows, layers, plate_mb))

    def plate_mb(self, cols: int, rows: int, tiles: np.ndarray | None = None) -> float:
        """What the thin plate adds, as the binary reckons it: a pin byte
        and its pyramid's third of two floats a cell, and six floats a cell
        over the tiles it can write - every tile without ``tiles``, and with
        them those within two of one marked by ``plate_tiles``."""
        if tiles is None:
            return float(self.lib.isofill_plate_mb(cols, rows, None))
        t = np.ascontiguousarray(tiles, dtype=np.uint8)
        return float(self.lib.isofill_plate_mb(cols, rows, t.ctypes.data_as(ctypes.POINTER(ctypes.c_ubyte))))

    def plate_tiles(self, tiles: np.ndarray, block: np.ndarray, y0: int, nodata: float | None) -> None:
        """Mark in ``tiles`` - ceil(rows / PLATE_TILE) by ceil(cols /
        PLATE_TILE) bytes, written in place - those holding a value in
        ``block``, rows ``y0`` on of the raster."""
        if tiles.dtype != np.uint8 or not tiles.flags.c_contiguous:
            raise IsofillError('plate_tiles: tiles must be C-contiguous uint8, as it is written in place')
        b = np.ascontiguousarray(block, dtype=np.float32)
        self.lib.isofill_plate_tiles(b.ctypes.data_as(ctypes.POINTER(ctypes.c_float)), int(nodata is not None),
                                     float(nodata if nodata is not None else 0), b.shape[1], y0, b.shape[0],
                                     tiles.ctypes.data_as(ctypes.POINTER(ctypes.c_ubyte)))

    def default_grad_min(self) -> float:
        """The default the binary uses when no --grad-min is passed."""
        p = _Params()
        self.lib.isofill_params_default(ctypes.byref(p))
        return float(p.grad_min)
