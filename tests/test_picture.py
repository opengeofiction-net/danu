"""A picture's placement (#389), from PicLayer's .cal and from a world file."""

import math

import pytest

from danu.core import picture as pc
from danu.ui import mercator as m

# the requester's test picture on #389, 1544 x 1222, fitted in JOSM over the
# OGF tiles; checked by eye against them, its border on OGF's to 80 m
CAL = """#JOSM PicLayer plugin calibration data
#Tue Dec 01 19:34:01 EST 2026
INITIAL_SCALE=23467.7332702651
M00=0.664504216482741
M01=0.0
M02=-4.217856116831224
M10=0.0
M11=0.664504216482741
M12=23.6563876588437
POSITION_X=1.769379587576105E7
POSITION_Y=-4870567.136583317
"""


def test_the_requesters_picture_lies_where_josm_drew_it():
    p = pc.from_cal(CAL, 1544, 1222)
    west, north = pc.lonlat(*pc.corner(p, 0, 0))
    east, south = pc.lonlat(*pc.corner(p, 1544, 1222))
    assert (west, north) == pytest.approx((157.52204, -39.22100), abs=1e-5)
    assert (east, south) == pytest.approx((160.34688, -40.93160), abs=1e-5)


def test_a_cal_with_no_matrix_is_the_picture_centred_at_its_scale():
    # 100 pixels are INITIAL_SCALE ground metres: on the equator, 3857 metres
    p = pc.from_cal('POSITION_X=1000\nPOSITION_Y=0\nINITIAL_SCALE=500\n', 200, 100)
    assert pc.corner(p, 100, 50) == pytest.approx((1000, 0))
    assert p[1] == pytest.approx(5.0, rel=1e-9)
    assert p[5] == pytest.approx(-5.0, rel=1e-9)


def test_the_centre_is_javas_integer_half():
    # an odd width: PicLayer draws from -width / 2, an int
    p = pc.from_cal('POSITION_X=0\nPOSITION_Y=0\nINITIAL_SCALE=100\n', 3, 3)
    assert pc.corner(p, 1, 1) == pytest.approx((0, 0), abs=1e-9)


def test_a_rotation_in_the_matrix_turns_the_picture():
    c, s = math.cos(0.3), math.sin(0.3)
    text = f'POSITION_X=0\nPOSITION_Y=0\nINITIAL_SCALE=100\nM00={c}\nM01={-s}\nM10={s}\nM11={c}\n'
    p = pc.from_cal(text, 100, 100)
    e, n = pc.corner(p, 100, 50)              # the middle of the right edge: 50 px east, turned
    assert (e, n) == pytest.approx((50 * c, -50 * s), rel=1e-6)


@pytest.mark.parametrize('text, says', [
    ('POSITION_Y=0\nINITIAL_SCALE=1\n', 'POSITION_X'),
    ('POSITION_X=a\nPOSITION_Y=0\nINITIAL_SCALE=1\n', 'not a number'),
    ('POSITION_X=0\nPOSITION_Y=0\nINITIAL_SCALE=1\nSCALEX=1\n', 'old format'),
    ('POSITION_X=3e7\nPOSITION_Y=0\nINITIAL_SCALE=1\n', 'EPSG:3857'),
    ('POSITION_X=0\nPOSITION_Y=0\nINITIAL_SCALE=0\n', 'flat'),
])
def test_a_cal_that_places_nothing_is_refused_in_words(text, says):
    with pytest.raises(pc.PictureError, match=says):
        pc.from_cal(text, 10, 10)


def test_a_world_file_is_read_from_the_pixel_centre_as_gdal_reads_it():
    p = pc.from_world('10\n0\n0\n-10\n1005\n2995\n')
    assert pc.corner(p, 0, 0) == (1000, 3000)
    assert pc.corner(p, 2, 1) == (1020, 2990)


def test_a_short_world_file_is_refused():
    with pytest.raises(pc.PictureError, match='six'):
        pc.from_world('1\n0\n0\n-1\n')


def test_the_cal_is_preferred_to_a_world_file(tmp_path):
    pic = tmp_path / 'sketch.png'
    pic.write_bytes(b'')
    assert pc.calibration(pic) is None
    (tmp_path / 'sketch.wld').write_text('1\n0\n0\n-1\n0\n0\n')
    assert pc.calibration(pic).name == 'sketch.wld'
    (tmp_path / 'sketch.pgw').write_text('1\n0\n0\n-1\n0\n0\n')
    assert pc.calibration(pic).name == 'sketch.pgw'
    (tmp_path / 'sketch.png.cal').write_text(CAL)
    assert pc.calibration(pic).name == 'sketch.png.cal'


def test_the_placement_on_the_scene_agrees_with_the_maps_own_mercator():
    p = pc.from_cal(CAL, 1544, 1222)
    m11, m12, m21, m22, dx, dy = pc.to_scene(p, m.WORLD)
    for u, v in ((0, 0), (1544, 0), (700, 1222)):
        lon, lat = pc.lonlat(*pc.corner(p, u, v))
        x, y = m.lonlat_to_scene(lon, lat)
        assert (m11 * u + m21 * v + dx, m12 * u + m22 * v + dy) == pytest.approx((x, y), abs=1e-3)
