#!/usr/bin/env python3
#
# Separate land at sea level from the sea itself - see Admin:Elevation process
#
#   land_clamp.py <dem.tif> <constraints.tif> <out.tif> [water-mask.tif]
#
# Flat coastal land whose nearest constraint is the coastline interpolates to
# zero, which is indistinguishable from sea: the relief ramp makes zero fully
# transparent, so those areas disappear from the map. Comparing a rebuild of
# zone-roantra against the DEM the old process publishes, 2.86% of the zone is
# land at 1 to 9 m, and 64% of it was coming back as exactly zero - whole
# low lying peninsulas rendering as ocean.
#
# The pipeline has no land/sea mask and does not need a new data source for one.
# The constraint raster records which cells were burned from the squares, so the
# coastline is a barrier: the sea is whatever runs from the edge of the zone
# through unburned zero cells without crossing it. Everything else at zero is
# land, and is clamped to 1 m so it reads as land.
#
# Connectivity settles the ocean but not water enclosed by its own shore - an
# inland sea, 10.8% of zone-roantra by area - which never reaches the edge and
# would be clamped to land, then coloured as ground by a ramp that should leave
# it transparent.
#
# That part cannot be answered from the rasters. Whether a region enclosed by a
# shoreline is a lake or an island is a question about which side of a polygon
# you are on, and adjacency to lines cannot answer it: measured against the
# existing dataset, enclosed regions run 2% to 89% sea depending only on their
# size, with no threshold separating them. So the water is supplied as a mask,
# which sea_mask builds from the squares' ways: the coastline's direction, land
# on the left, and the water held at sea level.
#
# Without a mask the ocean is still correct and enclosed water is clamped to
# 1 m - wrong but harmless for hillshade, visible in relief.
#
# Everything here is done a strip at a time, through temporary rasters on disk,
# rather than by holding the zone in memory. A zone's raster covers the bounding
# box of its squares, and a zone whose squares come in separated clusters is
# mostly empty box: zone-axian is 22 squares of data in 162 square degrees, or
# 2.1 gigapixels, which as whole arrays wanted about 12 GB on a server with 11.

import os
import sys

import numpy as np
from osgeo import gdal, ogr, osr

# one definition of each; see danu/surface/__init__.py. STRIP_BYTES and strips
# are re-exported because callers have imported them from here since before
# they moved.
from . import NODATA, STRIP_BYTES, strips  # noqa: F401

gdal.UseExceptions()
ogr.UseExceptions()




def srs_for(proj: str | None):
    """A spatial reference from a raster's projection, or None if it has not
    got one. Never an empty SpatialReference: a layer made with one of those
    reports a reference that cannot be read."""
    if not proj:
        return None
    srs = osr.SpatialReference()
    srs.ImportFromWkt(proj)
    return srs


def ogr_memory_driver():
    """The OGR in-memory driver, by whichever name this GDAL calls it.

    Renamed from Memory to MEM in GDAL 3.11. Trixie, and so the servers, ship
    3.10, where MEM does not exist and GetDriverByName returns None rather than
    raising - so asking for the wrong one fails later and elsewhere, as an
    AttributeError on None.
    """
    for name in ('MEM', 'Memory'):
        drv = ogr.GetDriverByName(name)
        if drv is not None:
            return drv
    raise RuntimeError('no OGR in-memory driver: tried MEM and Memory')




def open_band(path):
    """Dataset and band together. Taking a band off a temporary gdal.Open() lets
    the dataset be collected and the band dies with it - which surfaces later as
    a TypeError deep inside ReadAsArray, nowhere near the open."""
    ds = gdal.Open(path)
    return ds, ds.GetRasterBand(1)


def temp_raster(path, cols, rows, gt, proj, dtype=gdal.GDT_Byte):
    ds = gdal.GetDriverByName('GTiff').Create(
        path, cols, rows, 1, dtype,
        options=['TILED=YES', 'COMPRESS=DEFLATE', 'BIGTIFF=IF_SAFER'])
    ds.SetGeoTransform(gt)
    ds.SetProjection(proj)
    return ds


def plate_kept(surface: np.ndarray, constraints: np.ndarray, lake: np.ndarray | None) -> np.ndarray:
    """The burned cells a clamp with the thin plate leaves at the plate's
    value (#408): a contour above zero, outside every lake, that the plate
    holds within ``PLATE_SHIFT`` of its level - its line carried to the
    cell's centre. Every other burned cell goes back to its level: a 0 m line,
    a lake's cells, and anything the surface does not hold near it."""
    from .isofill_lib import PLATE_SHIFT
    keep = (constraints != NODATA) & (constraints > 0)
    keep &= np.abs(surface - constraints) <= PLATE_SHIFT + 0.5
    if lake is not None:
        keep &= ~lake
    return keep


def clamp(dem_path, cont_path, out_path, water_path=None, log=None, params=None, dry_path=None,
          plate=False, lake_path=None):
    """The interpolated raster made publishable: sea to exactly zero, land
    never zero, the burned constraints back untouched. Returns (regions kept
    as sea, regions found, sea cells, land cells at 1..9 m, cells the water
    mask added).

    ``dry_path``, given, is ground the rings of water held at sea level say is
    dry (``sea_mask.lake_seeds``): land, whatever it joins up with. Without
    it, low ground outside roantra's inland sea that reached the edge of a
    working set flooded as sea.

    ``plate``: the surface is isofill's thin plate with the contour lines,
    which holds a contour cell at its line's level carried to the cell's
    centre rather than at the level (#408). Those cells keep the plate's
    value, as ``plate_kept`` says; the rest go back - a contour drawn at zero,
    every burned cell inside a lake (``lake_path``, the lakes burned at their
    levels on this grid, NODATA beyond), whose shore the plate may have moved
    below the water, and anything the plate did not hold near its level."""
    say = log if log is not None else (lambda *a: None)
    dem_ds, dem_band = open_band(dem_path)
    cont_ds, cont_band = open_band(cont_path)
    gt = dem_ds.GetGeoTransform()
    proj = dem_ds.GetProjection()
    cols, rows = dem_ds.RasterXSize, dem_ds.RasterYSize

    work = os.path.dirname(os.path.abspath(out_path))
    cand_path = os.path.join(work, '.candidate.tif')
    sea_path = os.path.join(work, '.sea.tif')
    for p in (cand_path, sea_path):
        if os.path.exists(p):
            os.unlink(p)

    # Candidate sea: cells holding no elevation, and not burned from the squares.
    # That is both zero and nodata - the bounded fill never reaches open water
    # more than its reach from a coastline, so most of the ocean arrives here as
    # nodata rather than zero. Burned cells are left out so the coastline itself
    # forms the barrier the flood cannot cross.
    cand_ds = temp_raster(cand_path, cols, rows, gt, proj)
    cand_band = cand_ds.GetRasterBand(1)
    for y, h in strips(rows, cols):
        d = dem_band.ReadAsArray(0, y, cols, h)
        c = cont_band.ReadAsArray(0, y, cols, h)
        # Under half a metre, not exactly zero. The DEM was Int16 metres when
        # this was written, so "reads zero" and "is under half a metre" were the
        # same statement; as Float32 they are not, and taking the strict one
        # would move the coastline - a cell the fill left at 0.3 m would stop
        # being a candidate and get clamped to land.
        cand_band.WriteArray((((np.abs(d) < 0.5) | (d == NODATA)) &
                              (c == NODATA)).astype('uint8'), 0, y)
    cand_band.FlushCache()

    # Polygonize to get connected regions - GDAL does the connectivity, reading
    # the mask off disk, so this needs no scipy and no whole-raster array
    # the rasters' own reference, given to every layer made from them: without
    # it RasterizeLayer has nothing to build a transformer from and says so -
    # 'Failed to fetch spatial reference on layer encl ... assuming matching
    # coordinate systems' on every build. They do match; this says as much.
    #
    # None when the raster has none, and not an empty SpatialReference: a
    # layer made with an empty one answers GetSpatialRef with an object that
    # raises OGR Error on being read, where None is simply no reference
    srs = srs_for(proj)
    drv = ogr_memory_driver()
    ds = drv.CreateDataSource('p')
    layer = ds.CreateLayer('poly', geom_type=ogr.wkbPolygon, srs=srs)
    layer.CreateField(ogr.FieldDefn('v', ogr.OFTInteger))
    gdal.Polygonize(cand_band, cand_band, layer, 0)

    west, north = gt[0], gt[3]
    east = west + cols * gt[1]
    south = north + rows * gt[5]
    tol = abs(gt[1]) / 2

    # Every candidate is sea to begin with, and the enclosed regions are then
    # subtracted. The other way round - rasterising the regions which do reach
    # the edge - looks more direct and does not work: the open sea is one region
    # with a hole in it for every contour cell, so on a zone whose contours cover
    # a few percent of its box that polygon carries hundreds of thousands of
    # holes and rasterises to nothing at all, silently. zone-sangria came out
    # with 90% of a degree square as land at 1 m by that route. The enclosed
    # regions are small and simple, so subtracting them is the cheap direction.
    sea_ds = temp_raster(sea_path, cols, rows, gt, proj)
    sea_band_w = sea_ds.GetRasterBand(1)
    for y, h in strips(rows, cols):
        sea_band_w.WriteArray(cand_band.ReadAsArray(0, y, cols, h), 0, y)
    sea_band_w.FlushCache()

    enclosed_ds = drv.CreateDataSource('encl')
    enclosed = enclosed_ds.CreateLayer('encl', geom_type=ogr.wkbPolygon, srs=srs)

    kept = total = 0
    for feat in layer:
        total += 1
        x0, x1, y0, y1 = feat.GetGeometryRef().GetEnvelope()
        if (x0 <= west + tol or x1 >= east - tol
                or y0 <= south + tol or y1 >= north - tol):
            kept += 1
            continue
        out_feat = ogr.Feature(enclosed.GetLayerDefn())
        out_feat.SetGeometry(feat.GetGeometryRef().Clone())
        enclosed.CreateFeature(out_feat)
    if total - kept:
        gdal.RasterizeLayer(sea_ds, [1], enclosed, burn_values=[0])
    sea_band_w.FlushCache()
    enclosed = enclosed_ds = None
    layer = ds = None
    sea_ds = sea_band_w = None
    cand_ds = cand_band = None

    # Anything the water mask covers is water, whether or not it reaches the
    # edge of the zone
    water_ds = water_band = None
    if water_path:
        water_ds, water_band = open_band(water_path)
    dry_ds = dry_band = None
    if dry_path:
        dry_ds, dry_band = open_band(dry_path)

    sea_ds, sea_band = open_band(sea_path)
    lake_ds = lake_band = None
    if plate and lake_path:
        lake_ds, lake_band = open_band(lake_path)

    # LERC_ZSTD, not DEFLATE. LERC is made for elevation rasters and takes a
    # stated maximum error, so it can be told how much precision is wanted
    # rather than preserving bits nobody reads. At 0.05 m that is 42.7 MB for
    # zone-ellarca against 102 for DEFLATE, and it reads three times faster -
    # and 0.05 m is a twentieth of the whole-metre quantisation this DEM went to
    # Float32 to escape, so it cannot bring it back. Checked in QGIS against the
    # DEFLATE original: no visible difference.
    #
    # The three numbers come from elevation.toml's [publish], because this is
    # the write that produces the published DEM and a parameter with two homes
    # has none.
    if params is None:
        from .params import load
        params = load()
    out_ds = gdal.GetDriverByName('GTiff').Create(
        out_path, cols, rows, 1, gdal.GDT_Float32,
        options=['TILED=YES', f'COMPRESS={params.dem_compress}',
                 f'MAX_Z_ERROR={params.dem_max_z_error:g}',
                 f'ZSTD_LEVEL={params.dem_zstd_level:d}',
                 'BIGTIFF=IF_SAFER'])
    out_ds.SetGeoTransform(gt)
    out_ds.SetProjection(proj)
    out_band = out_ds.GetRasterBand(1)

    added = n_sea = n_low = dried = 0
    for y, h in strips(rows, cols):
        d = dem_band.ReadAsArray(0, y, cols, h)
        c = cont_band.ReadAsArray(0, y, cols, h)
        s = d.copy() if plate else None
        sea = sea_band.ReadAsArray(0, y, cols, h).astype(bool)
        if water_band is not None:
            wm = water_band.ReadAsArray(0, y, cols, h).astype(bool)
            added += int((wm & ~sea).sum())
            sea |= wm
        if dry_band is not None:
            dry = dry_band.ReadAsArray(0, y, cols, h).astype(bool)
            dried += int((sea & dry).sum())
            sea &= ~dry

        # Sea reads exactly zero. Land keeps its elevation but never reads zero,
        # so it cannot be mistaken for sea by a ramp which makes zero
        # transparent. Cells the fill never reached hold no information and
        # become 1 m, which is what they are: land of unknown low elevation.
        np.maximum(d, np.float32(1), out=d)
        d[sea] = 0
        # anything the squares burned is authoritative and goes back untouched,
        # so a contour or a coastline drawn at zero stays at zero
        burned = c != NODATA
        d[burned] = c[burned]
        if plate:
            lake = lake_band.ReadAsArray(0, y, cols, h) != NODATA if lake_band is not None else None
            keep = plate_kept(s, c, lake)
            d[keep] = np.maximum(s[keep], np.float32(1))

        out_band.WriteArray(d, 0, y)
        n_sea += int((d == 0).sum())
        n_low += int(((d > 0) & (d < 10)).sum())   # 1 m exactly, up to 10

    out_band.FlushCache()
    out_ds = sea_ds = water_ds = dry_ds = lake_ds = None
    for p in (cand_path, sea_path):
        os.unlink(p)

    cells = rows * cols
    if water_path:
        say(f'  water mask adds {added:,} cells of enclosed water')
    if dry_path:
        say(f'  {dried:,} cells kept land, dry outside the water at sea level')
    say(f'  {kept} of {total} water regions kept as sea; '
        f'sea {100 * n_sea / cells:.2f}% of the zone, '
        f'land at 1..9 m {100 * n_low / cells:.2f}%')
    return kept, total, n_sea, n_low, added


def main():
    if len(sys.argv) not in (4, 5):
        sys.exit(__doc__.strip().splitlines()[2].strip())
    dem_path, cont_path, out_path = sys.argv[1:4]
    water_path = sys.argv[4] if len(sys.argv) == 5 else None
    clamp(dem_path, cont_path, out_path, water_path,
          log=lambda *a: print(*a, file=sys.stderr))


if __name__ == '__main__':
    main()
