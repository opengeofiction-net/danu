# Getting started

Danu draws the contours of an OpenGeofiction territory and shows the ground
they make, as the server will build it. Contours live in **squares**: one file
per degree of latitude and longitude, kept in a folder per zone.

## 1. Sign in to OGF

**File › Sign in to OGF…** opens your browser at opengeofiction.net. Signed
in, Danu can say whether the territory under your squares is yours. Importing
and opening squares work without it.

## 2. Import your zone

**View › Zones** shows the zones on the map: double-click a square of yours
to import its zone and open it. Or:

**File › Import…** lists the zones on the server and copies the chosen one's
squares to this machine - into the folder Preferences names under *where an
import goes*. Import again later to bring in what others have sent since: a
square that differs from the server's is overwritten only if you say so, and
the squares open with unsaved edits are kept. A square renamed on the server
comes in under its new name.

## 3. Open a square

**File › Open square…**: choose the zone's folder and a square, such as
`N20E087`. Danu opens it with its neighbours - three by three by default - so
the ground can be seen across the square's edges. **File › Open recent** has
the last few.

Ground nobody has drawn yet starts with **File › New blank square…**, or
**New…** on the start page: the square offered is the one in the middle of
the map, and it goes into its zone's folder, where Import puts the zone - or,
if the server has the square already, the zone is imported and the square
opened. That holds with another zone open too: a square outside it goes to
its own zone, not the one open. A square in no zone - a test square, say -
asks for a folder: make one of its own, outside the zones. **Help › Start
page** brings the start page back over whatever is open.

## 4. Draw

- **A** draws a contour at the *active* elevation, shown in the Elevation
  panel. Click to place each node; **Enter** finishes the line, **Backspace**
  takes back the last node, **Escape** stops.
- **W** and **S** step the active elevation by the small step, **2** and
  **X** by the big one; **Space** picks up the elevation of the contour under
  the cursor.
- While drawing, the status bar says how far the cursor is from the nearest
  contour a rung down and a rung up the ladder, and the slope that makes:
  *↓ 430 m: 62 m (9.2°) · ↑ 450 m: 140 m (4.1°)*. It reads the contours, so
  it needs no surface and works on a blank square beside drawn ones.
- Placing nodes one by one, the distance from the last node is written
  beside the pointer.
- **Q** selects: click a contour or a node to move, delete or split it.
- **Z** places a spot height; **M** measures a line and the ground along it.
- **Ctrl+F** finds an element of the open squares by its id - `w-50092477`,
  `n123`, `r248` - selects it and brings it into view.

### Changing a contour

- **Redraw a stretch:** at the contour's elevation, start a line on one of
  its nodes, draw the new course, and finish it with **Enter** or a right
  click near another of its nodes. The stretch between the two is replaced.
  A redraw has to come back to the contour it began on; **Escape** drops it.
- **Continue a contour** by starting a line on its end. A line ended on the
  end of a contour at its level joins it - one way, as long as that stays
  within the 2,000 nodes the main map takes in a way.
- **Move a node** by dragging it; drag it onto another node with **Ctrl**
  held to join the two. Onto the line of another contour at its level, with
  **Ctrl**, the two are merged - a ring beside a valley's contour taken into
  it, the line running round where the ring was. While **Ctrl** is held, a
  green halo on the other contour, and a link pointer, show where letting go
  would join or merge. A node of a contour that crossed nothing is not put
  down crossing another; one of a contour that already crosses moves, so a
  crossing can be mended a node at a time.
- **Move a whole contour** by dragging it with **Shift** held. With
  **Ctrl+Shift** a drag turns it about its middle, and with **Ctrl+Alt+Shift**
  scales it there.
- **Insert a node** with a double click on a line.
- Where lines and nodes lie together, **click again** in the same place for
  the next of them.
- **Pick many nodes** by dragging round them on empty ground with **Q**:
  a lasso, or with **Alt** a rectangle. **Shift** adds to what is picked,
  **Ctrl** takes away, and **Delete** deletes them - on contours, water and
  spot heights alike, though a river's points stay: they come from the main
  map. The right button moves the map.
- **Pick by level** with **Pick** in the Selected panel: *At the active
  elevation* picks only the nodes of contours at the level shown in the
  Elevation panel - lasso a hillside for its 150 m, press **W** for the next
  level and **Shift**-lasso to add it - and *From - to* those in a range,
  spot heights by their own level and a flattened lake at its level. Rivers
  have no one level and are left out.
  The status bar says when a filter is on.
- **Absorb pieces** of a contour into it with **E**: select the contour,
  **Shift**-lasso round the small pieces at its level beside it - a valley's tip
  and the rings up the river from it - and the contour runs round them all
  as one line, the pieces gone. A ring absorbs its pieces as well; with only
  rings picked, the largest is kept. Pieces more than 100 m apart are not joined.
  Two contours of one level listed in Validation's **Touching contours** need
  no lasso: choose the row, and **E** absorbs one into the other.
- **Fit contours to valley** with **Shift+E**: where a valley's contours
  stop short and leave small rings at their levels up the river, lasso the
  valley with its river in it, the range filter on the levels to lay again.
  They are laid again off a surface the river's profile is the floor of: each
  runs up the valley past its rings, the rings go, and the valley's sides are
  held as drawn - only a corridor along the river and round the rings is
  laid again, shown in the proposal. A small ring that is a hill is kept. The
  river comes from **Import** water; a lasso with none is refused, and so is
  one over a million cells (about 12 km²) - lasso a stretch at a time.
  Proposed first; **Enter** takes it.
- **Push back crossings** with **Shift+P**: in the open square, a recovered
  contour stepping back and forth over the line at the next level - a 10 m
  over the coastline - is pushed back off it to its own side, as one line,
  between it and the contour beyond. Proposed first; **Enter** takes it.
  Levels further apart, two recovered contours crossing, and stretches with
  no room are left in the Validation panel.
- **Fit contours to the coast** with **Shift+K**: where the low contours run
  out past an island's coastline - 10, 20 and 30 m over the sea, and 40 m
  keeping inside - choose the coastline, or **Shift**-lasso nodes on several,
  and the contours that cross it, or lie at sea beside it, are laid again
  between the coast and the contours that keep off it, following both.
  Every contour inside the island is kept. An islet with nothing kept above
  is laid up to its highest spot height. Where a kept contour comes too
  near the coast for the levels below it, they stop there, and the place is
  listed. Proposed first; **Enter** takes it.
- **Fit the mainland's coast in a lasso** with **Shift+K** too: lasso a
  stretch of coast and the contours up to the level to keep under - the
  highest level of the contours the lasso picks; set the range filter to
  keep that low. The contours below it are laid again between the coast and it
  inside the lasso, and joined to their old lines where they leave it;
  islands wholly inside are fitted as above. The lasso is drawn while it is
  worked out, and its area shaded in the proposal. Adding to the lasso with
  **Shift**, or taking away with **Ctrl**, leaves no one shape to fit in.
- **Move what is picked** by dragging one of its nodes; with **Shift** and
  **Ctrl** held the drag turns it about its middle, and with **Ctrl** and
  **Alt** it scales it there. The keys can be pressed or let go during the
  drag, which carries on as what they now say - a move, then a turn, then a
  scale, in one drag, as in JOSM - and the pointer shows which. Contours that
  crossed nothing are not put down crossing another; ones that already
  crossed move, and the status bar says how the crossings changed.

### Landforms

Ridges, aretes, valleys, gullies and gorges are held as graded rivers are;
dry lakes and plateaus flat at their level, as a lake is; every cliff and
earth bank is a wall the surface does not fill across; peaks, saddles and
sinkholes are spot heights, a saddle read as a pass.

- **Ctrl+Shift+I** (Edit › Landforms) imports the main map's landforms and
  spot heights into the open squares, in one step. Few have a height there:
  they arrive to be given one.
- **D** draws a landform of the kind chosen in Edit › Landforms › Draw as;
  it is edited as a contour is. A landform's **What** in the Selected panel
  makes it any other, and a contour's makes it a landform: a cliff keeps
  the contour's elevation as its top, turned so its low side is the lower
  contours'; a closed contour made a dry lake or a plateau keeps it as its
  level; a ridge or a valley drops it, for **G** to grade. A cliff or a flat
  area with an elevation is made a contour again the same way.
- **G** grades a ridge or a valley from the contours it crosses, putting a
  point at each crossing; **L** sets a level at a point of it. **F**
  flattens a dry lake or a plateau as a lake.
- A cliff's low side is on its right, where its teeth point. **R** reverses
  one drawn backwards. Give it an **Elevation** for its top and a **Height**
  for its drop, and the foot is laid as well.
- A peak, saddle or sinkhole with no height is drawn hollow, with a **?**.
- The Validation panel lists cliffs drawn backwards, cliffs the contours run
  across, and landforms with no height.

Every key can be changed in **File › Preferences…**; **Help › Keys** lists
them as they are set now. Its **Labels** tab sets the size of the contours'
elevations, the rings' distances and the distance while drawing, and whether
each has a pale box behind it.

## 5. See the ground

**Ctrl+R** (Surface › Rebuild surface) builds the surface the contours make,
by the same code as the nightly build. After that, **Surface › Rebuild** - or
the three choices under the Surface panel's Rebuild surface - says how it
keeps up as you draw:

- **auto**: each edit is previewed around itself, and the whole surface is
  rebuilt once you have stopped drawing for a minute. An edit while it
  rebuilds gives that rebuild up, until the next pause. Once a surface has
  been built, a set you move to or open is built too.
- **local**: each edit is previewed, and the whole surface waits for
  **Ctrl+R**. The previews are close, not exact, and the Validation panel's
  surface findings and the unknown ground are as they were at the last build.
- **manual**: the surface stays as it is until **Ctrl+R**.

On a large square, auto's rebuilds can make drawing stutter: local keeps the
previews without them.
The Surface panel
chooses how it is shown; **Help › Layers** says what each part of the map is.

Look for *unknown ground*, which the contours do not describe, and for the
Validation panel's findings - crossings, loops, contours touching. **Centre
square only**, at the top of the panel, lists and marks just the centre
square's.

## 6. Save, and send your squares in

**Ctrl+S** saves every square you have changed back to its file. Edits are
also autosaved as you work, and offered back if Danu is closed before they
are saved.

Each square's name on the map is followed by its marks: **\*** while it
has edits not saved, **^** while its file is not what the server has - saved
since your last import or upload, or not had from the server into this
folder at all. The window's title
has **\*** while any open square has unsaved edits, and **^** for the
centre square's file. Only the folders an import made are marked. **File › Upload changed squares…**
sends every **^** square of the open zone, one after another, listed
first for you to agree; other zones' wait until you open them.

**↓** marks a square the server has newer than yours - a neighbour's
upload to a square you share, since your last import - and the title has it
for the centre square. It is looked for when you open a set, after an import
and every half hour, and said on the status line; **File › Import** brings
it. With **^↓** both copies have changed: the import asks which to keep.

A square outside its folder's zone is marked **X**: a neighbour of the set
beyond the zone's edge, written by an import before Danu kept to the zone,
or drawn there. There is nowhere to upload it, so it is never sent. Imports
now hold what they bring in the zone's own squares: a river held in an
**X** square moves into the zone when you import water again, and a feature
wholly outside the zone is not imported.

**File › Upload square…** sends the open square to OpenGeofiction, where
it is built into the elevation the night after. Before you send it, the
mark after the territory in the status bar says whether it is yours to
upload, and its tooltip says why: a square of your territory, or one you
share with a neighbour, where you keep to your ground and within 10 km of
it in theirs. A square in no zone can't be uploaded yet; its mark links to
message admin to set one up, and an account blocked on OGF uploads nothing
while the block lasts. **File › Rename square…** changes its name on
the server and here, and **File › Delete square from server…** takes it off
the server, leaving your copy. **File › Revert square to the server's…**
throws your changes to the open square away - unsaved, and saved but not
uploaded - and takes the server's copy.

An upload is made from the version you last imported. If somebody else's
upload has gone in since, yours is refused: your version is kept beside the
square as `.mine.osm.xz` and drawn dashed over it, and theirs is imported in
its place. Redo your changes on theirs, upload again, and then
**File › Discard refused version…**. Mappers sharing a square sort this out
between themselves.

## If something goes wrong

If Danu meets an error it did not expect, it writes a report, saves your
edits to the autosave, and offers to open a GitHub issue filled in from the
report. Read the issue before you submit it, and take out anything you would
rather not share: nothing is sent until you submit it. If Danu stops without
warning, the report is offered the next time it starts.
