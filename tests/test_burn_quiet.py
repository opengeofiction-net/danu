"""A level of half a metre - a lake's 37.5, a spot height's 299.2 - goes into
the Int16 constraints rounded, as it always has, and nothing is said of it:
GDAL from 3.12 warns of every such burn on the terminal."""

import pytest

gdal = pytest.importorskip('osgeo.gdal')
ogr = pytest.importorskip('osgeo.ogr')

from danu.surface import build  # noqa: E402


def test_a_half_metre_is_burned_rounded_and_quietly(tmp_path, capfd):
    gpkg = tmp_path / 'c.gpkg'
    ds = ogr.GetDriverByName('GPKG').CreateDataSource(str(gpkg))
    srs = ogr.osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    layer = ds.CreateLayer('contour', srs, ogr.wkbLineString)
    layer.CreateField(ogr.FieldDefn('ele', ogr.OFTString))
    f = ogr.Feature(layer.GetLayerDefn())
    f['ele'] = '37.5'
    f.SetGeometry(ogr.CreateGeometryFromWkt('LINESTRING (10.2 20.5, 10.8 20.5)'))
    layer.CreateFeature(f)
    ds = None
    capfd.readouterr()
    out = build.rasterise(gpkg, build.Grid(10, 11, 20, 21, 30.0), tmp_path)
    err = capfd.readouterr().err
    assert 'Warning' not in err, err             # not GDAL's wording, which may change: nothing at all
    z = gdal.Open(str(out)).ReadAsArray()
    assert (z == 38).sum() > 10 and not ((z != 38) & (z != build.NODATA)).any()
