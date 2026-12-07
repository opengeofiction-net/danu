"""The constraints under an edit, re-burned for one box - R19's preview.

F3 showed that a box around an edit, solved against a rim held at the last
whole-raster answer, comes out right. What it assumed was its input: it takes
``constraints`` already carrying the edit. Producing those by rebuilding is the
thing the preview exists to avoid - on the gobras 3x3 at 3 arcseconds a whole
build is 5.57 s and no one stage dominates it (collect 1.63, water 1.26,
interpolate 1.41, clamp 0.86), so skipping any one of them is not enough. All
of it has to go.

So the contours are held in memory as a layer the editor mutates, and a box is
burned from that layer alone: 2.3 ms for a five-cell edit and 5.2 ms for a
two-hundred-cell one, against 10 to 18 ms for the solve that follows. Twelve to
twenty-three milliseconds together, inside phase 4's 50 ms with the clamp and
the shading still to come.

Re-burning, not patching. A cell cannot be un-burned - deleting a contour would
leave its cells behind - so the box is cleared to nodata and every contour
touching it is burned again.

**The order matters, and the obvious way to get it is wrong.** Rasterising with
``ATTRIBUTE=ele`` is last-writer-wins where two contours touch one cell, so a
box burned in a different order from the whole raster disagrees with it. Asking
the GeoPackage for the features through an OGR spatial filter hands them back
in *spatial index* order, and burning that way put 1,359 of 48,841 cells at the
wrong elevation - not at the box edge where it would have been noticed, but
scattered through it, median 31 cells in, every one holding a value in both and
a different value in each. That is the signature of the tie being broken the
other way. The MEM layer here keeps the build's own FIDs and hands them back in
FID order, which matches the whole-raster burn exactly at every box size tried.
``tests/golden/test_preview.py`` holds it there.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import NODATA, local
from .local import Box
from .params import Params

LAYER = 'contour'
LAKES = 'lake'
SPOTS = 'spot'
HELD = 'held'
SADDLES = 'saddle'
CLIFFS = 'cliff'
NO_ELEV = -32768.0               # isofill's: a cell nothing holds


def box_extent(gt: tuple, box: Box) -> tuple[float, float, float, float]:
    """The box's corners in the grid's own coordinates, as
    (west, north, east, south) on a north-up geotransform - which is the order
    the numbers come out in, x then y, and not the order a bounding box is
    usually written in."""
    rows, cols = box.shape
    x0, y1 = gt[0] + box.x0 * gt[1], gt[3] + box.y0 * gt[5]
    return x0, y1, x0 + cols * gt[1], y1 + rows * gt[5]


def _key(square, osm_id) -> tuple:
    """A feature's key: its square's name and its id, as text."""
    return (str(square) if square is not None else None, str(osm_id))


def _indices(lyr, names) -> tuple:
    """Each named field's index in ``lyr``, -1 for one it lacks. Asked once a
    layer: by name, OGR looks each field up afresh for every feature, which
    was half of the 3 s the editor stood still for as roantra's builds landed
    - 15,000 contours and 40,000 spot heights."""
    d = lyr.GetLayerDefn()
    return tuple(d.GetFieldIndex(n) for n in names)


def _text(f, i):
    """A field by index as text, or None where it is unset, null or absent."""
    if i < 0 or not f.IsFieldSetAndNotNull(i):
        return None
    return f.GetFieldAsString(i)


def _has_square(lyr) -> bool:
    """Whether a layer the build collected names each feature's square."""
    return lyr.GetLayerDefn().GetFieldIndex('square') >= 0


class Contours:
    """The working set's contour ways as a layer a box can be burned from,
    kept in step with the editor.

    Loaded once from the GeoPackage the last exact build collected - 220 ms for
    the gobras 3x3's 7,240 contours - and then mutated per edit rather than
    rebuilt, which is the whole point. The build's FIDs are kept, because they
    are the order the whole-raster burn took the features in and a box has to
    agree with it.

    A contour drawn since that build has no FID of the build's to keep, so it
    takes the next one and burns last. Against the exact build that follows it
    may take the other side of a tie, and only where a new contour shares a
    cell with an old one - the preview is an approximation there, as it is at
    the rim, and the rebuild on idle is what settles it.
    """

    def __init__(self, gpkg: Path):
        from osgeo import ogr

        # by whichever name this GDAL calls the in-memory driver: renamed from
        # Memory to MEM in 3.11, and Trixie - so the servers, and CI - ships
        # 3.10, where GetDriverByName('MEM') returns None rather than raising.
        # Asking for the wrong one fails later and elsewhere, as an
        # AttributeError on None, which is how this was found: the suite passed
        # on a 3.12 desk and all three tests failed on CI
        from .land_clamp import ogr_memory_driver

        src = ogr.Open(str(gpkg))
        if src is None:
            raise OSError(f'no contours to preview from: {gpkg}')
        lyr = src.GetLayer(LAYER)
        self._mem = ogr_memory_driver().CreateDataSource('contours')
        self.layer = self._mem.CreateLayer(LAYER, srs=lyr.GetSpatialRef(),
                                           geom_type=ogr.wkbLineString)
        self.layer.CreateField(ogr.FieldDefn('ele', ogr.OFTReal))
        self.layer.CreateField(ogr.FieldDefn('osm_id', ogr.OFTString))
        defn = self.layer.GetLayerDefn()
        # by (square, id): a way id is unique within its square's file and no
        # further, and roantra had 973 in more than one. The build writes each
        # feature's square (``build._name_squares``); one from before that has
        # none, and is keyed by id alone, as it always was.
        self._fid: dict[tuple, int] = {}
        # ways whose key is claimed by more than one feature - which, with the
        # square in it, only a GeoPackage written before the build named the
        # squares can hold. Keyed by id alone, one entry wins, and a later
        # apply() or remove() then edits whichever registered last, in the
        # wrong square. Collected rather than guessed at, so the caller can
        # say which id and stop.
        self.collided: list[str] = []
        named = _has_square(lyr)
        ele_i, id_i, sq_i = _indices(lyr, ('ele', 'osm_id', 'square'))
        out_ele, out_id = _indices(self.layer, ('ele', 'osm_id'))
        top = 0
        for f in lyr:
            # every feature moves the high-water mark, including one this
            # skips: if the highest FID in the source is a contour without an
            # ele, a _next taken from the kept features alone collides with an
            # FID already in use, and CreateFeature at an existing FID either
            # fails or overwrites depending on the driver - on the one layer
            # the whole ordering argument rests on
            fid = f.GetFID()
            top = max(top, fid)
            ele = _text(f, ele_i)
            if ele is None:
                continue
            g = ogr.Feature(defn)
            g.SetFID(fid)
            g.SetGeometry(f.GetGeometryRef())          # a copy already
            g.SetField(out_ele, float(ele))
            osm_id = _text(f, id_i)
            if osm_id is not None:
                g.SetField(out_id, osm_id)
            self.layer.CreateFeature(g)
            if osm_id is not None:
                key = _key(_text(f, sq_i) if named else None, osm_id)
                if key in self._fid:
                    self.collided.append(str(osm_id))
                self._fid[key] = fid
        self._next = top + 1

        # The lakes held at their level, burned between the two as the build
        # burns them. Kept by the key the build gave each, its way or relation
        self.lakes = None
        self._lake_fid: dict[str, int] = {}
        self._lake_next = 0
        lake_lyr = src.GetLayer(LAKES)
        if lake_lyr is not None:
            self._make_lakes(lake_lyr.GetSpatialRef())
            ldefn = self.lakes.GetLayerDefn()
            top = 0
            named = _has_square(lake_lyr)
            ele_i, id_i, sq_i = _indices(lake_lyr, ('ele', 'osm_id', 'square'))
            out_ele, out_id = _indices(self.lakes, ('ele', 'osm_id'))
            for f in lake_lyr:
                fid = f.GetFID()
                top = max(top, fid)
                osm_id = _text(f, id_i)
                g = ogr.Feature(ldefn)
                g.SetFID(fid)
                g.SetGeometry(f.GetGeometryRef())
                g.SetField(out_ele, float(_text(f, ele_i)))
                g.SetField(out_id, osm_id)
                self.lakes.CreateFeature(g)
                self._lake_fid[_key(_text(f, sq_i) if named else None, osm_id)] = fid
            self._lake_next = top + 1

        # The spot heights, read and never written. They are constraints as
        # much as the contours are - R36 - and ``burn`` clears its box to
        # nodata before re-burning, so a preview over a hilltop would rub one
        # out and hand the solve a raster the build would never have produced.
        # Read-only because nothing edits a spot height yet; that is G2, and
        # this layer is where it will go.
        self.spots = None
        self._spot_fid: dict[tuple, int] = {}
        self._spot_next = 0
        spot_lyr = src.GetLayer(SPOTS)
        if spot_lyr is not None:
            # the source's own geometry type, not wkbPoint named again: the
            # layer is whatever VectorTranslate made of the OSM driver's points,
            # and a copy that declares something else is a preview burning a
            # different shape from the build - which is the one divergence this
            # whole arrangement exists to prevent
            self._make_spots(spot_lyr.GetSpatialRef(), spot_lyr.GetGeomType())
            sdefn = self.spots.GetLayerDefn()
            top = 0
            named = _has_square(spot_lyr)
            ele_i, id_i, sq_i = _indices(spot_lyr, ('ele', 'osm_id', 'square'))
            out_ele, out_id = _indices(self.spots, ('ele', 'osm_id'))
            for f in spot_lyr:
                fid = f.GetFID()
                top = max(top, fid)
                ele = _text(f, ele_i)
                if ele is None:
                    continue
                g = ogr.Feature(sdefn)
                g.SetFID(fid)
                g.SetGeometry(f.GetGeometryRef())
                g.SetField(out_ele, float(ele))
                osm_id = _text(f, id_i)
                if osm_id is not None:
                    g.SetField(out_id, osm_id)
                self.spots.CreateFeature(g)
                if osm_id is not None:
                    self._spot_fid[_key(_text(f, sq_i) if named else None, osm_id)] = fid
            self._spot_next = top + 1

        # The cliffs with a top and a height: the top a contour already, the
        # foot made from these for the grid it is burned on (#191)
        self.cliffs = None
        self._cliff_fid: dict[tuple, int] = {}
        self._cliff_next = 0
        cliff_lyr = src.GetLayer(CLIFFS)
        if cliff_lyr is not None:
            self._make_cliffs(cliff_lyr.GetSpatialRef())
            cdefn = self.cliffs.GetLayerDefn()
            top = 0
            named = _has_square(cliff_lyr)
            id_i, sq_i, b_i = _indices(cliff_lyr, ('osm_id', 'square', 'bottom'))
            out_id, out_b = _indices(self.cliffs, ('osm_id', 'bottom'))
            for f in cliff_lyr:
                fid = f.GetFID()
                top = max(top, fid)
                osm_id = _text(f, id_i)
                g = ogr.Feature(cdefn)
                g.SetFID(fid)
                g.SetGeometry(f.GetGeometryRef())
                g.SetField(out_id, osm_id)
                if f.IsFieldSetAndNotNull(b_i):
                    g.SetField(out_b, f.GetField(b_i))
                self.cliffs.CreateFeature(g)
                self._cliff_fid[_key(_text(f, sq_i) if named else None, osm_id)] = fid
            self._cliff_next = top + 1

        # Each saddle's pass, two lines falling from it, burned between the
        # lakes and the spot heights as the build burns them (#191). Keyed by
        # the saddle's node, which has two
        self.saddles = None
        self._saddle_fids: dict[tuple, list[int]] = {}
        self._saddle_next = 0
        saddle_lyr = src.GetLayer(SADDLES)
        if saddle_lyr is not None:
            self._make_saddles(saddle_lyr.GetSpatialRef())
            sdefn2 = self.saddles.GetLayerDefn()
            top = 0
            named = _has_square(saddle_lyr)
            id_i, sq_i = _indices(saddle_lyr, ('osm_id', 'square'))
            out_id, = _indices(self.saddles, ('osm_id',))
            for f in saddle_lyr:
                fid = f.GetFID()
                top = max(top, fid)
                osm_id = _text(f, id_i)
                g = ogr.Feature(sdefn2)
                g.SetFID(fid)
                g.SetGeometry(f.GetGeometryRef())
                g.SetField(out_id, osm_id)
                self.saddles.CreateFeature(g)
                self._saddle_fids.setdefault(_key(_text(f, sq_i) if named else None, osm_id), []).append(fid)
            self._saddle_next = top + 1

        # The graded waterways, held by the second pass and unseen by the
        # first (#372): a raster of their own, burned from this layer as the
        # build burns its. A way can make several runs, so each key has a list
        self.held = None
        self._held_fids: dict[tuple, list[int]] = {}
        self._held_next = 0
        held_lyr = src.GetLayer(HELD)
        if held_lyr is not None:
            self._make_held(held_lyr.GetSpatialRef())
            hdefn = self.held.GetLayerDefn()
            top = 0
            named = _has_square(held_lyr)
            id_i, sq_i = _indices(held_lyr, ('osm_id', 'square'))
            out_id, = _indices(self.held, ('osm_id',))
            for f in held_lyr:
                fid = f.GetFID()
                top = max(top, fid)
                osm_id = _text(f, id_i)
                g = ogr.Feature(hdefn)
                g.SetFID(fid)
                g.SetGeometry(f.GetGeometryRef())
                g.SetField(out_id, osm_id)
                self.held.CreateFeature(g)
                self._held_fids.setdefault(_key(_text(f, sq_i) if named else None, osm_id), []).append(fid)
            self._held_next = top + 1

    @staticmethod
    def _of(square, osm_id, fids: dict) -> tuple:
        """The key a feature of ``square`` is held by. A GeoPackage from
        before the build named the squares keyed everything by id alone, and
        its features are found that way still - or the first edit after such a
        build would add a second contour beside the one it was editing."""
        key = _key(square, osm_id)
        if key not in fids and (None, key[1]) in fids:
            return (None, key[1])
        return key

    def __len__(self) -> int:
        """The contours. Not the spot heights, which are a layer of their own
        and are not what a caller counting this is asking about."""
        return self.layer.GetFeatureCount()

    def _make_spots(self, srs=None, geom_type=None) -> None:
        """The in-memory spot layer, empty.

        Made on demand as well as on load, for a GeoPackage that has no
        ``spot`` layer at all. Every build since G1 produces one - both
        translates make their layer on the first square whatever it holds, so
        a working set with no spot height anywhere still has an empty layer -
        so what this covers is a GeoPackage written before that, which an
        editor started on an old working directory can still be handed.
        """
        from osgeo import ogr
        if self.spots is not None:
            return
        self.spots = self._mem.CreateLayer(
            SPOTS, srs=srs if srs is not None else self.layer.GetSpatialRef(),
            geom_type=geom_type if geom_type is not None else ogr.wkbPoint)
        self.spots.CreateField(ogr.FieldDefn('ele', ogr.OFTReal))
        self.spots.CreateField(ogr.FieldDefn('osm_id', ogr.OFTString))

    def _make_lakes(self, srs=None) -> None:
        """The in-memory lake layer, empty - made on demand as well, for a
        GeoPackage from a build before lakes were held."""
        from osgeo import ogr
        if self.lakes is not None:
            return
        self.lakes = self._mem.CreateLayer(LAKES, srs=srs if srs is not None else self.layer.GetSpatialRef(),
                                           geom_type=ogr.wkbPolygon)
        self.lakes.CreateField(ogr.FieldDefn('ele', ogr.OFTReal))
        self.lakes.CreateField(ogr.FieldDefn('osm_id', ogr.OFTString))

    def _make_cliffs(self, srs=None) -> None:
        """The in-memory layer of cliffs, empty - made on demand too."""
        from osgeo import ogr
        if self.cliffs is not None:
            return
        self.cliffs = self._mem.CreateLayer(CLIFFS, srs=srs if srs is not None else self.layer.GetSpatialRef(),
                                            geom_type=ogr.wkbLineString)
        self.cliffs.CreateField(ogr.FieldDefn('osm_id', ogr.OFTString))
        self.cliffs.CreateField(ogr.FieldDefn('bottom', ogr.OFTReal))

    def remove_cliff(self, square, way_id) -> bool:
        """Drop a cliff's foot. False when it had none."""
        fid = self._cliff_fid.pop(self._of(square, way_id, self._cliff_fid), None)
        if fid is None:
            return False
        self.cliffs.DeleteFeature(fid)
        return True

    def apply_cliff(self, square, way_id, points, bottom: float | None, is_cliff: bool = True) -> None:
        """Put a cliff in - its top edge as drawn, a wall, and its foot's
        level, None for a cliff with no top or no height - in place of what it
        had, at its own FID if it had one. ``is_cliff`` False takes it out."""
        from . import cliff
        self._make_cliffs()
        key = self._of(square, way_id, self._cliff_fid)
        fid = self._cliff_fid.pop(key, None)
        if fid is not None:
            self.cliffs.DeleteFeature(fid)
        if not is_cliff or len(points) < 2:
            return
        if fid is None:
            fid = self._cliff_next
            self._cliff_next += 1
        f = cliff.feature(self.cliffs.GetLayerDefn(), points, way_id, bottom)
        f.SetFID(fid)
        self.cliffs.CreateFeature(f)
        self._cliff_fid[key] = fid

    def cliff_of(self, square, way_id):
        """A cliff as the layer has it, as (points, foot level or None), or
        None."""
        fid = self._cliff_fid.get(self._of(square, way_id, self._cliff_fid))
        if fid is None:
            return None
        f = self.cliffs.GetFeature(fid)              # held: the geometry is the feature's
        g = f.GetGeometryRef()
        bottom = f.GetField('bottom') if f.IsFieldSetAndNotNull('bottom') else None
        return [g.GetPoint_2D(i) for i in range(g.GetPointCount())], bottom

    def burn_wall(self, gt: tuple, box: Box) -> np.ndarray | None:
        """The cliffs for ``box``, as ``build.rasterise_wall`` burns them: a
        byte a cell, 1 a wall (#191). None where no cliff crosses the box."""
        from osgeo import gdal
        if self.cliffs is None or self.cliffs.GetFeatureCount() == 0:
            return None
        rows, cols = box.shape
        x0, y1, x1, y0 = box_extent(gt, box)
        self.cliffs.SetSpatialFilterRect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        try:
            if self.cliffs.GetFeatureCount() == 0:
                return None
            out = gdal.GetDriverByName('MEM').Create('', cols, rows, 1, gdal.GDT_Byte)
            out.SetGeoTransform((x0, gt[1], 0.0, y1, 0.0, gt[5]))
            gdal.RasterizeLayer(out, [1], self.cliffs, burn_values=[1], options=['ALL_TOUCHED=FALSE'])
        finally:
            self.cliffs.SetSpatialFilter(None)
        return out.GetRasterBand(1).ReadAsArray()

    def _make_saddles(self, srs=None) -> None:
        """The in-memory layer of saddles' passes, empty - made on demand
        too, for a GeoPackage from a build before saddles were read."""
        from osgeo import ogr
        if self.saddles is not None:
            return
        self.saddles = self._mem.CreateLayer(SADDLES, srs=srs if srs is not None else self.layer.GetSpatialRef(),
                                             geom_type=ogr.wkbLineString25D)
        self.saddles.CreateField(ogr.FieldDefn('osm_id', ogr.OFTString))

    def remove_saddle(self, square, node_id) -> bool:
        """Drop a saddle's pass. False when it had none."""
        fids = self._saddle_fids.pop(self._of(square, node_id, self._saddle_fids), None)
        if not fids:
            return False
        for fid in fids:
            self.saddles.DeleteFeature(fid)
        return True

    def apply_saddle(self, square, node_id, lines) -> None:
        """Put a saddle's pass in - ``saddle.lines`` - in place of what it
        had; none, for a saddle the contours round it no longer show as one,
        takes it out."""
        from . import saddle
        self._make_saddles()
        self.remove_saddle(square, node_id)
        if not lines:
            return
        fids = []
        for f in saddle.features(self.saddles.GetLayerDefn(), lines, node_id):
            f.SetFID(self._saddle_next)
            fids.append(self._saddle_next)
            self._saddle_next += 1
            self.saddles.CreateFeature(f)
        self._saddle_fids[_key(square, node_id)] = fids

    def saddle_lines(self, square, node_id) -> list:
        """A saddle's pass as the layer has it, as ((lon, lat, ele), (lon,
        lat, level)) lines."""
        out = []
        for fid in self._saddle_fids.get(self._of(square, node_id, self._saddle_fids), ()):
            f = self.saddles.GetFeature(fid)          # held: the geometry is the feature's
            g = f.GetGeometryRef()
            out.append((g.GetPoint(0), g.GetPoint(1)))
        return out

    def _make_held(self, srs=None) -> None:
        """The in-memory layer of graded waterways, empty - made on demand
        too, for a GeoPackage from a build before they were held."""
        from osgeo import ogr
        if self.held is not None:
            return
        self.held = self._mem.CreateLayer(HELD, srs=srs if srs is not None else self.layer.GetSpatialRef(),
                                          geom_type=ogr.wkbUnknown)
        self.held.CreateField(ogr.FieldDefn('osm_id', ogr.OFTString))

    def remove_held(self, square, way_id) -> bool:
        """Drop a way's held runs. False when it had none."""
        fids = self._held_fids.pop(self._of(square, way_id, self._held_fids), None)
        if not fids:
            return False
        for fid in fids:
            self.held.DeleteFeature(fid)
        return True

    def apply_held(self, square, way_id, runs) -> None:
        """Put a way's held runs in - ``held.runs`` - in place of what it had.
        At the end of the layer: where two runs share a cell it is the vertex
        two ways meet at, and both hold it at its one height."""
        from . import held
        self._make_held()
        self.remove_held(square, way_id)
        if not runs:
            return
        key = _key(square, way_id)
        fids = []
        for run in runs:
            f = held.feature(self.held.GetLayerDefn(), run, way_id)
            f.SetFID(self._held_next)
            fids.append(self._held_next)
            self._held_next += 1
            self.held.CreateFeature(f)
        self._held_fids[key] = fids

    def held_runs(self, square, way_id) -> list:
        """A way's held runs as the layer has them, as (lon, lat, ele) lists."""
        out = []
        for fid in self._held_fids.get(self._of(square, way_id, self._held_fids), ()):
            f = self.held.GetFeature(fid)          # held: the geometry is the feature's
            g = f.GetGeometryRef()
            out.append([g.GetPoint(i) for i in range(g.GetPointCount())])
        return out

    def lines(self, gt: tuple, box: Box):
        """The contour lines over ``box``, in its cells, for the thin plate
        (#408): ``plate_lines.read_layer`` on the layer as the editor has it
        now, so a line just drawn is among them. A cell's margin round the
        box, for a line that crosses a corner of it."""
        from . import plate_lines
        x0, y1, x1, y0 = box_extent(gt, box)
        m = abs(gt[1])
        self.layer.SetSpatialFilterRect(min(x0, x1) - m, min(y0, y1) - m, max(x0, x1) + m, max(y0, y1) + m)
        try:
            return plate_lines.read_layer(self.layer, (x0, gt[1], 0.0, y1, 0.0, gt[5]))
        finally:
            self.layer.SetSpatialFilter(None)

    def burn_lakes(self, gt: tuple, box: Box) -> np.ndarray | None:
        """The cells of ``box`` whose centres a lake covers, for the clamp
        with the plate to put back at the lake's level; None without any."""
        from osgeo import gdal
        if self.lakes is None or self.lakes.GetFeatureCount() == 0:
            return None
        rows, cols = box.shape
        x0, y1, x1, y0 = box_extent(gt, box)
        self.lakes.SetSpatialFilterRect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        try:
            if self.lakes.GetFeatureCount() == 0:
                return None
            out = gdal.GetDriverByName('MEM').Create('', cols, rows, 1, gdal.GDT_Byte)
            out.SetGeoTransform((x0, gt[1], 0.0, y1, 0.0, gt[5]))
            out.GetRasterBand(1).Fill(0)
            with gdal.quiet_errors():
                gdal.RasterizeLayer(out, [1], self.lakes, burn_values=[1], options=['ALL_TOUCHED=FALSE'])
            return out.GetRasterBand(1).ReadAsArray().astype(bool)
        finally:
            self.lakes.SetSpatialFilter(None)

    def burn_held(self, gt: tuple, box: Box) -> np.ndarray | None:
        """The graded waterways for ``box``, as ``build.rasterise_held`` burns
        them - Float32, each run's height interpolated along it, NO_ELEV where
        none. None where nothing is held in the box, which is most boxes."""
        from osgeo import gdal
        if self.held is None or self.held.GetFeatureCount() == 0:
            return None
        rows, cols = box.shape
        x0, y1, x1, y0 = box_extent(gt, box)
        west, south = min(x0, x1), min(y0, y1)
        east, north = max(x0, x1), max(y0, y1)
        self.held.SetSpatialFilterRect(west, south, east, north)
        try:
            if self.held.GetFeatureCount() == 0:
                return None
            out = gdal.GetDriverByName('MEM').Create('', cols, rows, 1, gdal.GDT_Float32)
            out.SetGeoTransform((x0, gt[1], 0.0, y1, 0.0, gt[5]))
            band = out.GetRasterBand(1)
            band.SetNoDataValue(NO_ELEV)
            band.Fill(NO_ELEV)
            # burn_values 0: with BURN_VALUE_FROM=Z the burn value is added
            # to the Z, and RasterizeLayer's own default is 255
            gdal.RasterizeLayer(out, [1], self.held, burn_values=[0],
                                options=['BURN_VALUE_FROM=Z', 'ALL_TOUCHED=FALSE'])
        finally:
            self.held.SetSpatialFilter(None)
        return band.ReadAsArray()

    def lake(self, square, key) -> tuple | None:
        """A lake's (ele, polygon) as the layer holds it, or None."""
        fid = self._lake_fid.get(self._of(square, key, self._lake_fid))
        if fid is None:
            return None
        f = self.lakes.GetFeature(fid)
        return f.GetField('ele'), f.GetGeometryRef().Clone()

    def held_keys(self) -> list:
        """The lakes the layer holds, as (square, key) - the square None for
        one from a GeoPackage that did not name them."""
        return list(self._lake_fid)

    def remove_lake(self, square, key) -> bool:
        """Drop a lake held at its level. False when there was none."""
        fid = self._lake_fid.pop(self._of(square, key, self._lake_fid), None)
        if fid is None:
            return False
        self.lakes.DeleteFeature(fid)
        return True

    def apply_lake(self, square, key, rings, ele: float) -> None:
        """Put a lake in at its level, at its own FID if it had one - as
        ``apply`` keeps a contour's, so that where two lakes share a cell the
        one the build burned last still wins it."""
        from osgeo import ogr

        from .build import lake_polygon
        self._make_lakes()
        osm_id = str(key)
        key = self._of(square, key, self._lake_fid)
        fid = self._lake_fid.get(key)
        if fid is not None:
            self.lakes.DeleteFeature(fid)
        else:
            fid = self._lake_next
            self._lake_next += 1
        f = ogr.Feature(self.lakes.GetLayerDefn())
        f.SetFID(fid)
        f.SetGeometry(lake_polygon(rings))
        f.SetField('ele', float(ele))
        f.SetField('osm_id', osm_id)
        self.lakes.CreateFeature(f)
        self._lake_fid[key] = fid

    def remove_spot(self, square, node_id) -> bool:
        """Drop a spot height. False when there was none - a node with no
        ``ele`` never reached the layer and its deletion changes nothing."""
        fid = self._spot_fid.pop(self._of(square, node_id, self._spot_fid), None)
        if fid is None:
            return False
        self.spots.DeleteFeature(fid)
        return True

    def apply_spot(self, square, node_id, lon: float, lat: float, ele: float) -> None:
        """Put a spot height in, at its own FID if it had one - the same
        bargain as ``apply`` makes for a contour, and for the same reason:
        within the spot layer the last feature to touch a cell wins it, and a
        spot height moved or re-valued should land on the side of a tie the
        build would have put it.

        The FID is found by ``osm_id``, which is the only handle the layer
        carries back to the node. The build's points layer always has one -
        ``osmconf.ini``'s ``[points]`` asks for it - so every feature loaded
        from a GeoPackage this pipeline wrote is keyed. One written without it
        would be loaded, drawn and burned, and then an edit to that node would
        add a second feature beside it rather than replacing it. That is a
        different gap from the missing-layer one ``_make_spots`` covers, and
        nothing in this pipeline opens it."""
        from osgeo import ogr
        self._make_spots()
        key = self._of(square, node_id, self._spot_fid)
        fid = self._spot_fid.get(key)
        if fid is not None:
            self.spots.DeleteFeature(fid)
        else:
            fid = self._spot_next
            self._spot_next += 1
        point = ogr.Geometry(ogr.wkbPoint)
        point.AddPoint_2D(float(lon), float(lat))
        f = ogr.Feature(self.spots.GetLayerDefn())
        f.SetFID(fid)
        f.SetGeometry(point)
        f.SetField('ele', float(ele))
        f.SetField('osm_id', str(node_id))
        self.spots.CreateFeature(f)
        self._spot_fid[key] = fid

    def remove(self, square, way_id) -> bool:
        """Drop a way's contour. False when there was none - a way with no
        ``ele`` never reached the layer and its deletion changes nothing."""
        fid = self._fid.pop(self._of(square, way_id, self._fid), None)
        if fid is None:
            return False
        self.layer.DeleteFeature(fid)
        return True

    def apply(self, square, way_id, points, ele: float) -> None:
        """Put a way's contour in, at its own FID if it had one.

        Keeping the FID is what keeps a moved or re-tagged contour on the same
        side of a tie as the build would put it. Only a way the build never saw
        goes to the end."""
        from osgeo import ogr
        key = self._of(square, way_id, self._fid)
        fid = self._fid.get(key)
        if fid is not None:
            self.layer.DeleteFeature(fid)
        else:
            fid = self._next
            self._next += 1
        line = ogr.Geometry(ogr.wkbLineString)
        for lon, lat in points:
            line.AddPoint_2D(float(lon), float(lat))
        f = ogr.Feature(self.layer.GetLayerDefn())
        f.SetFID(fid)
        f.SetGeometry(line)
        f.SetField('ele', float(ele))
        f.SetField('osm_id', str(way_id))
        self.layer.CreateFeature(f)
        self._fid[key] = fid

    def burn(self, gt: tuple, box: Box, nodata: float, spots: bool = True) -> np.ndarray:
        """The constraints for ``box`` alone, burned as the build burns them:
        all touched, last writer wins, in FID order - the contours, then the
        lakes held at their level, then the cliffs' feet, then the saddles'
        passes, then the spot heights, so a spot height standing on any of
        them wins its cell.

        The cells a line runs through, as ``rasterise()`` burns them - the
        two must agree cell for cell (R35). ``spots`` False
        burns the contours alone, which is what the drawn area's envelope is
        taken from; the lakes are left out with the spot heights, since neither
        widens what the contours describe."""
        from osgeo import gdal
        rows, cols = box.shape
        x0, y1, x1, y0 = box_extent(gt, box)
        out = gdal.GetDriverByName('MEM').Create('', cols, rows, 1, gdal.GDT_Int16)
        out.SetGeoTransform((x0, gt[1], 0.0, y1, 0.0, gt[5]))
        band = out.GetRasterBand(1)
        band.SetNoDataValue(nodata)
        band.Fill(nodata)
        west, south = min(x0, x1), min(y0, y1)
        east, north = max(x0, x1), max(y0, y1)
        # the cliffs' feet lie a cell and a half off their tops: a cliff just
        # outside the box can have its foot inside it
        reach = 2 * abs(gt[1])
        for layer in (self.layer, *((self.lakes, self.cliffs, self.saddles, self.spots) if spots else ())):
            if layer is None:
                continue
            if layer is self.cliffs:
                layer.SetSpatialFilterRect(west - reach, south - reach, east + reach, north + reach)
            else:
                layer.SetSpatialFilterRect(west, south, east, north)
            # quietly, as the build: a half metre - a lake's, a spot
            # height's, a saddle's Z - rounded into Int16
            try:
                with gdal.quiet_errors():
                    if layer is self.cliffs:
                        from . import cliff
                        cliff.burn_feet(out, layer, abs(gt[5]))
                    elif layer is self.saddles:
                        # its height the line's Z, as the build's -3d; burn
                        # value 0, which RasterizeLayer adds to it
                        gdal.RasterizeLayer(out, [1], layer, burn_values=[0],
                                            options=['BURN_VALUE_FROM=Z', 'ALL_TOUCHED=FALSE'])
                    else:
                        gdal.RasterizeLayer(out, [1], layer,
                                            options=['ATTRIBUTE=ele', 'ALL_TOUCHED=FALSE'])
            finally:
                layer.SetSpatialFilter(None)
        return band.ReadAsArray()


def clamp_patch(surface: np.ndarray, constraints: np.ndarray,
                kept_dem: np.ndarray, plate: bool = False,
                lakes: np.ndarray | None = None) -> np.ndarray:
    """``land_clamp.clamp``'s arithmetic for one box: sea to exactly zero, land
    never zero, the burned constraints back untouched.

    The clamp has two halves and only one of them is local. Deciding *which*
    cells are sea is global - it polygonizes the candidates and keeps the
    regions that reach open water - and a box cannot do it, because whether a
    zero-cell is sea depends on what it joins up with a thousand cells away.
    The arithmetic that follows is four lines of numpy.

    So the decision is not recomputed; it is read off the last exact build,
    where a cell reading exactly zero is one the clamp called sea. That is an
    approximation and it was measured before it was relied on: deleting a
    contour level from the golden square moves 507 cells of the fill and
    changes the sea/land decision for 11 of 1,442,401 - 0.0008%. Those eleven
    are wrong in the preview until the rebuild on idle, which is the same
    bargain as the held rim.

    Burned cells are handled last and so need no care here: a coastline drawn
    at zero reads zero in ``kept_dem``, is called sea, and is then overwritten
    with its own burned value, which is zero.

    ``plate``: the surface is the thin plate with its lines, and a contour
    cell keeps the plate's value as ``isofill_lib.plate_kept`` says, and the
    rest go back - a contour at zero, a burned cell inside a lake
    (``lakes``), anything the surface does not hold near its level.
    """
    s = surface.astype(np.float32)
    d = np.maximum(s, np.float32(1))
    d[kept_dem == 0] = 0
    burned = constraints != NODATA
    d[burned] = constraints[burned]
    if plate:
        from .isofill_lib import plate_kept
        keep = plate_kept(s, constraints, None if lakes is None else lakes.astype(bool))
        d[keep] = np.maximum(s[keep], np.float32(1))
    return d


class Band:
    """One band of a build's raster, read a window at a time.

    ``Kept`` used to hold whole arrays, which is why there was no preview above
    3 arcseconds: the gobras 3x3 is 308 MB of them at 3 arcseconds and 1.5 to
    2.8 GB at 1, so the editor refused rather than allocate it. But a preview
    reads one grown box and nothing else, and the build writes its rasters as
    tiled GeoTIFFs, so a window costs the window - 0.08 ms and 1.22 MB for 801
    by 801, against 44.2 ms and 44 MB for the whole constraints raster.

    Holding the dataset rather than the array is therefore the whole of it. The
    dataset is kept on the instance, not just the band: a band does not own its
    dataset, and reading through one whose dataset has been collected is a
    segfault rather than an exception.
    """

    def __init__(self, ds, dtype=None):
        self.ds = ds                      # held: the band dies with the dataset
        self.band = ds.GetRasterBand(1)
        self.shape = (ds.RasterYSize, ds.RasterXSize)
        self.dtype = dtype

    @classmethod
    def open(cls, path: Path | str, dtype=None, update: bool = False) -> 'Band':
        from osgeo import gdal
        ds = gdal.Open(str(path), gdal.GA_Update if update else gdal.GA_ReadOnly)
        if ds is None:
            raise OSError(f'{path}: not readable as a raster')
        return cls(ds, dtype)

    def read(self, box: Box) -> np.ndarray:
        """``box``, inclusive at both ends, as an array of ``box.shape``."""
        rows, cols = box.shape
        a = self.band.ReadAsArray(box.x0, box.y0, cols, rows)
        return a.astype(self.dtype) if self.dtype is not None else a

    def at(self, y: int, x: int):
        """One cell. The fresh-ground test asks about a handful of them and
        would otherwise read a raster to answer.

        Cast like ``read``: a band opened as float32 over an Int16 raster
        would otherwise hand back an int here and a float there, where
        ``ArrayBand`` casts once in its constructor and always agrees with
        itself."""
        a = self.band.ReadAsArray(int(x), int(y), 1, 1)
        return (a.astype(self.dtype) if self.dtype is not None else a)[0, 0]

    def write(self, box: Box, patch: np.ndarray) -> None:
        """``patch`` into ``box``. Only the surface and the DEM are written,
        and only by the caller keeping them current - see ``Kept.surface``.

        The shape is checked rather than trusted. ``WriteArray`` takes the
        window from the array it is handed and ignores the box, so a patch of
        the wrong shape lands as a smaller or larger rectangle at the box's
        corner and says nothing; ``ArrayBand`` assigns through ``box.slice``
        and raises. Two implementations of one interface disagreeing about a
        mistake is the drift the pair are tested against, so this one raises
        too."""
        patch = np.asarray(patch)
        if patch.shape != box.shape:
            raise ValueError(
                f'patch is {patch.shape}, box is {box.shape}: WriteArray would '
                f'take the patch and put it at the corner')
        self.band.WriteArray(patch, box.x0, box.y0)

    def read_all(self) -> np.ndarray:
        """The whole band. For a test or a measurement, not for a preview -
        this is the allocation the class exists to avoid."""
        a = self.band.ReadAsArray()
        return a.astype(self.dtype) if self.dtype is not None else a


class ArrayBand:
    """A ``Band`` over an array already in hand, with no dataset behind it.

    Two callers want this. The ui tests run on a job with Qt and no GDAL, so
    they cannot open a raster at all and their fake working set is numpy; and
    a caller that has legitimately read a whole grid should not have to write
    it to a file to hand it to ``Kept``.

    It is a second implementation of an interface, which is a thing to keep
    honest rather than to be pleased about - ``test_preview.py`` asserts that
    the two present the same methods, because a fake that drifts from the real
    one tests the fake.
    """

    def __init__(self, a: np.ndarray, dtype=None):
        self.a = a.astype(dtype) if dtype is not None else a
        self.shape = self.a.shape
        self.dtype = dtype

    def read(self, box: Box) -> np.ndarray:
        return self.a[box.slice]

    def at(self, y: int, x: int):
        return self.a[int(y), int(x)]

    def write(self, box: Box, patch: np.ndarray) -> None:
        self.a[box.slice] = patch

    def read_all(self) -> np.ndarray:
        return self.a


@dataclass
class Kept:
    """What the last exact build left, which a preview reads and updates.

    ``Band``s on the build's own lat/lon grid - five, or four where there is no
    water mask - each an open dataset rather than an array, because a preview
    reads one window of each and the whole of none. ``surface`` is ``rounded.tif``, the fill's answer before the clamp,
    because that is what a solve continues from and what a solve returns - and
    it is the caller's to keep current: splice each patch into it, or the next
    preview holds the rim at a surface two edits old. That splice is a write
    into the file now, as is the clamped patch into ``dem`` - the two bands
    opened for update.

    Neither is a build artefact. ``_read_rasters`` copies both before opening
    them, because one working directory serves a whole session and a preview
    runs while the next rebuild is in flight: writing in place would have the
    preview and the running build writing the same two files.
    """
    constraints: Band | ArrayBand
    mask: Band | ArrayBand
    water: Band | ArrayBand | None
    surface: Band | ArrayBand                   # opened for update: the caller splices
                                    # each patch into it
    geotransform: tuple
    nodata: float          # the build's own; None would reach SetNoDataValue
    contours: Contours
    dem: Band | ArrayBand           # opened for update too: the caller writes
                                    # each clamped patch back. The clamped
                                    # surface, which clamp_patch
                                    # reads the sea decision off. Not optional:
                                    # the default was documented as being for
                                    # a caller that solves without clamping,
                                    # and there is no such caller - what it
                                    # bought was a TypeError in a slot, from a
                                    # Kept built without one

    @property
    def shape(self) -> tuple[int, int]:
        return self.constraints.shape


def radii(params: Params, cover: int | None = None, slack: int | None = None,
          removing: bool = False) -> tuple[int, int]:
    """The cover and the slack, defaulted.

    The pair, not the sum: ``patch`` needs them apart, because they answer
    different questions and either may be overridden on its own, while the
    driver only wants to know how far a box grows. A function returning the sum
    cannot be the one place the defaults are written - which is what the first
    version of ``grown_by`` was, spelling them out a second time thirty lines
    from ``patch``'s copy, in the same file, under a docstring about a copy
    that nothing would notice going stale.

    Both were two radii, chosen in F3 on accuracy alone; what they cost in time
    was not part of that decision, and at 1 arcsecond they are most of what a
    preview costs - the first pass sweeps the grown window and these set how
    big it is. Measured again at 1 arcsecond, on eight node drags and five
    contours deleted, each judged against a whole-raster rebuild of the same
    edit:

    ``slack`` is one radius now. Halving it costs at most 0.19 m of patch error
    across both sets and takes a drag from 2,950 ms to 1,930, and it cannot
    leave anything stale - it is the clearance the solve keeps, not the ground
    it hands back.

    ``cover`` is one radius, and two when the edit *removed* a contour. It is
    what decides how much ground the patch refreshes, so cutting it leaves the
    rest showing the surface from before. Over eight drags nothing was left
    stale at half a radius - 0.000 m, every one - so one radius is twice what
    they were measured to need. Deleting is the case that is not like that: of
    five, four left nothing stale at half a radius and the fifth moved 47,614
    cells and left 1.616 m at half, 0.564 at one radius and 0.001 at two. That
    is F3's own finding reproduced, and it is why the two radii stay exactly
    where the risk was found rather than everywhere.

    A drag is the common edit. Its row in that table goes from 2,950 ms to
    1,244; on one box of the gobras set at 1 arcsecond, where the whole
    before-and-after is measured rather than the best of a set, it is 1,854 ms
    to 720.
    """
    fill = params.fill_cells
    return ((2 * fill if removing else fill) if cover is None else cover,
            fill if slack is None else slack)


def grown_by(params: Params, cover: int | None = None, slack: int | None = None,
             removing: bool = False) -> int:
    """How far ``patch`` grows a box before solving it.

    The driver needs this to decide whether merging two boxes is free: comparing
    the boxes themselves rather than what they cost to solve keeps
    near-identical solves apart. It takes ``removing`` for the same reason
    ``patch`` does - a preview that is about to be solved with two radii of
    cover grows its boxes twice as far, and merging them is a different
    question at the two sizes."""
    cover, slack = radii(params, cover, slack, removing)
    return cover + local.reach(params, slack)


def patch(kept: Kept, box: Box, params: Params, cover: int | None = None,
          slack: int | None = None, lib=None,
          removing: bool = False) -> tuple[np.ndarray, Box]:
    """The surface around an edit, and the box it is good for.

    Everything the solve reads is one window - the edited box grown by the
    cover and the reach - and nothing here touches a whole raster. The
    constraints for that window are not read at all: they are re-burned from
    ``contours``, which is every contour in the set as the editor now has it,
    so the burn *is* the window's constraints after the edit rather than a
    patch applied to them.

    That is what retired the old dance. ``constraints`` used to be a whole
    array that the burn was written into for the call and taken back out
    afterwards - written, because ``local.resolve`` took the whole raster;
    taken out, because leaving it would have the kept constraints drift from
    the build that produced them, one box at a time. Reading a window makes
    both halves unnecessary: the array the solve gets is already this call's
    own.

    ``mask``, ``water`` and the surface are read the same way and are not
    written back. ``isofill`` takes the two masks as ``const``, and a test
    asserts they come back untouched.
    """
    *args, held, wall, lines = prepared(kept, box, params, cover, slack, removing)
    return local.resolve_window(*args, nodata=kept.nodata, lib=lib, held=held, wall=wall, lines=lines)


def prepared(kept: Kept, box: Box, params: Params, cover: int | None = None,
             slack: int | None = None, removing: bool = False):
    """Everything ``resolve_window`` needs for one box, read out of ``kept``.

    The seam between what has to happen where. This touches the contour layer
    and the datasets, so it belongs to whichever thread owns them - the editor
    mutates the OGR layer on every keystroke - while what it returns is arrays
    and can be solved anywhere. ``patch`` does both in a row for a caller that
    does not care; the editor calls this on the UI thread and hands the rest
    to a worker, because at 1 arcsecond the solve is seconds.

    One implementation either way. Two would be two things to keep in step,
    and the whole point is that the worker solves what ``patch`` would have.

    The last three of what it returns are the graded waterways and the
    cliffs' walls over the window, burned from the layer as the constraints
    are (``Contours.burn_held``, ``burn_wall``), each None where none is
    there, and with the thin plate the contour lines over it
    (``Contours.lines``), None without - ``resolve_window``'s ``held``,
    ``wall`` and ``lines``.
    """
    cover, slack = radii(params, cover, slack, removing)
    shape = kept.constraints.shape
    good = box.grown(cover, shape)
    grown = good.grown(local.reach(params, slack), shape)
    fresh = kept.contours.burn(kept.geotransform, grown, kept.nodata)
    return (fresh, kept.mask.read(grown),
            kept.water.read(grown) if kept.water is not None else None,
            kept.surface.read(grown), good, grown, shape, params,
            kept.contours.burn_held(kept.geotransform, grown),
            kept.contours.burn_wall(kept.geotransform, grown),
            kept.contours.lines(kept.geotransform, grown) if params.plate else None)
