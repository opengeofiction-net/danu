# Layers

What is on the map, from the bottom up.

## The map underneath

The tiles of the main OpenGeofiction map, chosen with the layers button at
the top left of the map:

- **OGF Carto** - the standard map.
- **Topo** - the topographic style.
- **CyclOGF** - the cycling map.

## Pictures

**File › Open picture…** shows a sketch over the map, under the surface and
the contours, to trace. Danu doesn't place a picture itself: fit it first,
then open it here.

- **PNG or JPG with a JOSM PicLayer calibration** - fit the picture over the
  OGF tiles in JOSM with PicLayer and save its calibration beside it, as
  `sketch.png.cal`. JOSM must be in its usual projection, EPSG:3857.
- **PNG or JPG with a world file** - `sketch.pgw`, `sketch.jgw` or
  `sketch.wld`, in EPSG:3857. One saved by PicLayer lies half a pixel from
  where JOSM draws it; its `.cal` is exact.
- **GeoTIFF** - from QGIS's Georeferencer or anything else, in any
  projection.

Each picture open has a row in the layers button's popup: tick it to show or
hide it, slide its opacity, **×** to close it. Clicks go through it to the
map. Save the sketch again, or fit it again in JOSM, and Danu reads it
again. The pictures open are reopened with the session.

## The squares

An outline round each square of the working set, the centre one heavier,
in the colours of the wiki's map of the topo layer: **green** for a square
with contours, **orange** for one holding only a coastline, **grey** for a
blank one. A square that has no file yet is hatched: the grid is always the
whole grid, so a gap shows as a gap. Names are written in the squares while
there is room.

## Zones

**View › Zones** opens the Zones panel, and while it is open the map draws
the zones squares are uploaded to, with their names, as the wiki's map does:
**blue**, and an inactive zone - built, but not on the tile servers -
**grey**. The panel lists them, and the map is a way in: outside the open
squares - or anywhere, with nothing open - **click** a zone to choose it,
and **double-click** a square to open it, its zone imported first if it is
not on this machine yet. **Import** imports the zone chosen.

**Ctrl and a double-click** on a square opens it: one of the open set's, and
the set moves onto it; one in a zone, imported first if need be. **Alt and
an arrow**, or **File › Open neighbouring square**, moves the set a square
west, east, north or south. Unsaved edits
go with the set. With the draw tool, Ctrl and a double-click stay the line's:
Ctrl snaps it, a double-click ends it. Each zone's
squares are drawn as the wiki's map draws them: **green** with contours,
**orange** a coastline only, **grey** blank. An
administrator edits them there, with the buttons under the list - each
named in its tooltip: **New zone…**, and **Edit squares**, which
makes a click or a drag add squares to the zone and ctrl and a drag take
them away, until **Save** - squares another zone holds show red, and are
not taken; **Inactive…** and **Active** set whether it is
drawn on the tile servers. **Split…** makes some of a zone's squares a new
zone: name it, paint the squares that go, and Save - their files go with
them. A change that would leave a square with contours in no zone is
refused, the squares named; blank and coastline-only squares it leaves out
are taken out of the build, kept on the server for an administrator.

## The surface

The ground the contours make, once it has been built (**Ctrl+R**). The Surface
panel's **Show** chooses how:

- **shaded relief** - colour by height, shaded by the slope.
- **hillshade** - the shading alone.
- **relief** - colour by height alone.
- **slope** - steepness. Down the legend, how far apart contours one
  ladder step apart lie on ground that steep - *5° 114 m* - with the step
  under the bar: *apart at 10 m*.
- **difference** - against the surface the server last published: red where
  yours is higher, blue where it is lower, clear where it has not moved. What
  has your editing actually changed?

**Ramp** is the colours by height, and **Scaling** what range they are spread
over: the whole set's land, the land on screen, a range you give, or pinched
about one height to tell close levels apart. The legend at the edge of the map
shows the ramp; drag it to pinch. **Opacity** lets the map show through, as
does **Alt** with the mouse wheel.

## Over the surface

- **Contours** - **Dark** lines read at any zoom; **Height colour** draws each
  line in its level's colour from the ramp.
- **Unknown ground** - where the contours say nothing and the build found no
  answer: ground a contour is missing from.
- **Single-level ground** - within the unknown, the cells that see one level
  only, mostly beside contours. It shows only while unknown ground does.
- **Envelope** - the outline of the ground the contours describe; the surface
  is not filled beyond it.

View has the same switches, and a toggle for each panel.

## Whose ground

Signed in, a square you share with a neighbour shows their ground: **amber**
within 10 km of yours, **red** beyond it. You may upload the whole square, and
are asked to keep to your own ground, reaching 10 km into theirs at most.
Your own ground and the sea are left clear. An administrator sees their
own ground this way too. **Whose ground** in the Surface panel, or in View, turns it off.

An administrator can see all of this as another user does with **File › View
as…**: the territory line, the shading and the upload mark are theirs until
the name is cleared. What you may upload stays your own, and the mark
doesn't know whether they are blocked on OpenGeofiction.

The status bar's middle part says whose territory the open square is on -
with a square partly yours, the neighbour's ground first, then yours - then whether it is yours to upload, as a mark: **^** yours, **~** shared with
a neighbour - your own ground, and within 10 km of it - **A** yours as an
administrator, **X** not yours, **?** not known yet. Its tooltip says it in
full - and, once the data drop has answered, which zone the square is in. A square in no zone can't be
uploaded: its **X** is a link to message **admin** on OpenGeofiction to set
one up. The status bar's own tooltip, on the left, holds its last three
messages.

## Scale and grid

The bar at the bottom left of the map is a length on the ground, measured
at the middle of the map: 1, 2 or 5 times a power of ten metres, about a
hundred pixels long.

**View › Grid** (**Ctrl+G**) draws lines the bar's length apart, so the grid
follows the zoom. They start from the
south-west corner of the square in the middle of the map, and are measured
true at the square's middle latitude: across that square they are within a
couple of percent, and further from it, nearer the poles, they drift - some
six percent two degrees away at 60° north. Zoomed out to
more than a few degrees across the grid is not drawn, as one spacing would
not be true across it.

**View › Rings round selection** (**Ctrl+Shift+G**) draws five rings the
grid's spacing apart round what is selected: circles round a spot height,
outlines either side of a way - a river, a coastline, a ridge, a contour -
and round a lake chosen in the Gone panel. With many nodes picked, circles
round the spot heights among them and outlines round the ways the rest are
on; where two would cross they merge, each ring the distance from the
nearest. Each is labelled at its highest point on screen, kept a little in
from the edges so the label is not cut off. Choose what to
ring as anything else is chosen - a click, **Ctrl+F**, or **Pick**.
