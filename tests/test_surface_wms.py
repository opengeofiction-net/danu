"""The WMS without Qt (#397): what the editor's loopback server and the
published ground's both answer with."""

import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from danu.surface import shade, wms

ROOT = Path(__file__).parents[1]


def test_imports_without_qt_or_gdal():
    code = "import sys; sys.modules['PySide6'] = sys.modules['osgeo'] = None; import danu.surface.wms"
    env = {**os.environ, 'PYTHONPATH': str(ROOT)}
    done = subprocess.run([sys.executable, '-c', code], env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]


def q(**kw):
    return {k: str(v) for k, v in kw.items()}


def test_a_getmap_read():
    g = wms.getmap(q(request='GetMap', layers='relief,slope', width=256, height=128,
                     bbox='0,0,10,5', srs='EPSG:900913'))
    assert g == wms.GetMap((0.0, 0.0, 10.0, 5.0), 256, 128, 'EPSG:3857', ('relief', 'slope'))


def test_130_4326_is_lat_lon():
    g = wms.getmap(q(VERSION='1.3.0', CRS='EPSG:4326', WIDTH=1, HEIGHT=1, BBOX='1,2,3,4'))
    assert g.bbox == (2.0, 1.0, 4.0, 3.0)
    g = wms.getmap(q(VERSION='1.1.1', SRS='EPSG:4326', WIDTH=1, HEIGHT=1, BBOX='1,2,3,4'))
    assert g.bbox == (1.0, 2.0, 3.0, 4.0)


@pytest.mark.parametrize('kw, says', [
    ({'WIDTH': 1, 'HEIGHT': 1}, 'BBOX'),
    ({'WIDTH': 'x', 'HEIGHT': 1, 'BBOX': '0,0,1,1'}, 'WIDTH'),
    ({'WIDTH': 1, 'HEIGHT': 1, 'BBOX': '0,0,1,1', 'SRS': 'EPSG:27700'}, 'EPSG:27700'),
    ({'WIDTH': 1, 'HEIGHT': 1, 'BBOX': '0,0,1'}, 'BBOX'),
    ({'WIDTH': 4097, 'HEIGHT': 4097, 'BBOX': '0,0,1,1'}, '4096'),
])
def test_a_getmap_refused(kw, says):
    with pytest.raises(wms.WmsError, match=says):
        wms.getmap(q(**kw))


def test_render_colours_the_cells_under_the_pixels():
    dem = np.add.outer(np.arange(1.0, 65.0), np.zeros(64)) * 10   # land, rising south
    s = shade.Shaded(dem=dem, shade=np.full(dem.shape, 200, np.uint8),
                     geotransform=(0.0, 100.0, 0.0, 6400.0, 0.0, -100.0), metres=100.0)
    rgba = wms.render(s, wms.Style(mode='relief'), (10.0, 640.0), (0, 0, 6400, 6400), 64, 64)
    assert rgba.shape == (64, 64, 4) and rgba[..., 3].min() == 255
    assert not np.array_equal(rgba[0, 0], rgba[-1, 0])
    # beyond the surface: clear
    off = wms.render(s, wms.Style(mode='relief'), (10.0, 640.0), (10000, 0, 16400, 6400), 8, 8)
    assert not off.any()


def test_png_and_etag():
    data = wms.png(np.zeros((2, 3, 4), np.uint8))
    assert data[:8] == b'\x89PNG\r\n\x1a\n' and b'IHDR' in data
    assert wms.etag((1, 'a')) == wms.etag((1, 'a')) != wms.etag((2, 'a'))
