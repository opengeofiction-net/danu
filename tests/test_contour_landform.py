"""A contour made a landform, and a landform a contour again - R55.

The contour's ``ele`` goes where the kind has a place for it: a cliff's top,
a flat area's level; a crest or a floor drops it, for G to grade.
"""

from danu.checks import landforms
from danu.core import edits
from danu.core.square import Node, Square, SquareName, Way

NAME = SquareName(125, -24)


def square() -> Square:
    """Three contours 0.002 deg apart, about 220 m, run east to west - 60,
    70, 80 m from south to north - and a closed 90 m ring: 1-2, 3-4, 5-6;
    7-8-9-7."""
    sq = Square(name=NAME, present=True)
    for i, (ele, lat) in enumerate(((60, -23.300), (70, -23.298), (80, -23.296))):
        a, b = 2 * i + 1, 2 * i + 2
        sq.nodes[a] = Node(id=a, lat=lat, lon=125.9)
        sq.nodes[b] = Node(id=b, lat=lat, lon=125.1)
        sq.ways[-(i + 1)] = Way(id=-(i + 1), refs=[a, b], tags={'ele': str(ele), 'contour': 'elevation'})
    for n, (lat, lon) in zip((7, 8, 9), ((-23.2, 125.5), (-23.19, 125.51), (-23.19, 125.49)), strict=True):
        sq.nodes[n] = Node(id=n, lat=lat, lon=lon)
    sq.ways[-4] = Way(id=-4, refs=[7, 8, 9, 7], tags={'ele': '90', 'name': 'Mesa'})
    return sq


def test_a_contour_made_a_ridge_drops_its_elevation_and_keeps_its_other_tags():
    sq = square()
    sq.ways[-2].tags['name'] = 'Spine'
    cmd = edits.contour_landform(sq, -2, 'ridge')
    cmd.apply(sq)
    assert sq.ways[-2].tags == {'natural': 'ridge', 'name': 'Spine'}
    cmd.undo(sq)
    assert sq.ways[-2].tags == {'ele': '70', 'contour': 'elevation', 'name': 'Spine'}


def test_a_contour_made_a_cliff_keeps_its_elevation_as_its_tops_and_is_turned_when_asked():
    sq = square()
    refs = list(sq.ways[-2].refs)
    cmd = edits.contour_landform(sq, -2, 'cliff', reverse=True)
    cmd.apply(sq)
    assert sq.ways[-2].tags == {'ele': '70', 'natural': 'cliff'}
    assert sq.ways[-2].refs == refs[::-1]
    cmd.undo(sq)
    assert sq.ways[-2].refs == refs and sq.ways[-2].tags['ele'] == '70'


def test_the_contours_beside_a_contour_say_which_way_round_its_cliff_runs():
    """Run west, the 70 m contour has the 80 m on its right: backwards as a
    cliff, so the editor turns it."""
    sq = square()
    back, right = landforms.square_votes(sq, sq.ways[-2])
    assert back > right
    sq.ways[-2].refs.reverse()
    back, right = landforms.square_votes(sq, sq.ways[-2])
    assert right > back


def test_a_closed_contour_made_a_plateau_is_held_at_its_level_and_an_open_one_is_refused():
    sq = square()
    edits.contour_landform(sq, -4, 'plateau').apply(sq)
    assert sq.ways[-4].tags == {'ele': '90', 'name': 'Mesa', 'natural': 'plateau'}
    assert 'only a closed contour' in edits.contour_landform(sq, -1, 'dry_lake')


def test_a_landform_with_one_height_is_a_contour_again_and_one_without_is_refused():
    sq = square()
    edits.contour_landform(sq, -2, 'cliff').apply(sq)
    sq.ways[-2].tags['height'] = '30'
    edits.contour_landform(sq, -2, 'contour').apply(sq)
    assert sq.ways[-2].tags == {'ele': '70'}
    edits.contour_landform(sq, -1, 'ridge').apply(sq)
    assert 'no one height' in edits.contour_landform(sq, -1, 'contour')


def test_water_a_landform_and_a_contour_already_are_refused():
    sq = square()
    sq.ways[-1].tags['waterway'] = 'river'
    assert edits.contour_landform(sq, -1, 'ridge') == 'it is water'
    assert edits.contour_landform(sq, -2, 'contour') == 'it is a contour already'
    edits.contour_landform(sq, -3, 'valley').apply(sq)
    assert edits.contour_landform(sq, -3, 'gully') == 'it is natural=valley already'
