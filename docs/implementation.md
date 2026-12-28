# Danu - what each phase actually did

The specification, the requirements and the plan are in `spec.md`. This is
the record of what building it turned out to involve: written after each
phase, because the plan and the work differ and a plan which quietly
rewrites itself to match is worth nothing. `spec.md` cross-references the
sections here by name.

## What phase 0 actually did

Written after the fact, because the plan and the work differ in three places
and a plan which quietly rewrites itself to match is worth nothing.

**The tile servers were not deployed to, and do not need to be.** That line was
written before the consuming scripts were left in `ogf-server-scripts`.
`fetchDemData.sh` and its two companions read published files; nothing on a tile
server imports Danu.

**`danu.cli` is empty, and `server/bin` is the implementation rather than a
wrapper over it.** Porting a thousand lines of working shell was not worth doing
during a migration whose whole purpose was to change nothing observable, and the
golden surface proves the published output is unchanged for the square it
pins. But the consequence needs stating,
because it lands on phase 2 and not here.

The golden test runs `danu-build-zone` as a subprocess. That is the whole build,
which is the right thing to pin. The editor will not run the whole build: its
incremental path calls the rasteriser and `isofill` on a box directly. So as
soon as that path exists there are two ways to produce a surface, and only one
of them is under test - which is precisely the drift this architecture is
designed to prevent.

Two ways out, and the choice belongs to phase 2 rather than to a plan written
before either existed. Either the per-step logic moves into `danu.cli` and both
the shell and the editor call it, which is what this plan assumed; or the golden
test grows a second case which drives the editor's path over the same fixture
and asserts the same surface. The first is tidier. The second is cheaper and
tests the thing that actually matters, which is that the two agree.

**The Windows build of `isofill` never built, and CI said it did.** The job
was there from the first push with `continue-on-error` set for Windows, and
`make` failed in under a second every time on `gdal-config not found`: conda's
`libgdal` does not put a `gdal-config` script on a PowerShell path, and the
Makefile stops without one. The override turned that red into green, and it was
read as green for the whole of phase 0, including in this document. Found on
2026-09-18 while sizing phase 1. The override went the same day, and the job
was honestly red for a few hours. Then it built: MSYS2's UCRT64 environment
gives the runner `gcc`, `make` and a GDAL whose `gdal-config` works, so the
Makefile builds there exactly as on Linux and `isofill` itself needed no
change. The job also runs the binary and asks for its usage text, because a
build that links and cannot load its DLLs is the Windows failure a build step
never sees. Green from 2026-09-18, on the log rather than the badge: the run
that landed this shows the compile line against `/ucrt64` and the usage text
the binary printed. It was found in phase 1 because
packaging for other people's machines was the reason it was meant to be a phase
0 deliverable - not at release, where the plan said this kind of thing gets
found.

**The week of nightly builds is a clock, not a task.** Phase 0's code, packaging
and cutover were finished on 2026-09-18; what remained was six nights of forced
rebuilds and the decision phase 2 inherits. They are forced because the quiet
nights the pipeline would otherwise have are not evidence - see `danu-soak`
above.

**All six nights are in, and they are clean.** Two zones a night in name
order, queued at 02:45 and built at 03:00: alved and antumnia on the 19th,
axian and deodeca, ellarca and gobras, gwynian and hesperis, iscu and january
on the 23rd, and kofuku and liberian the same evening - the sixth night was run
by hand rather than waited for, so that phase 0 closed before phase 4 opened.
That is twelve of the thirty-two zones, each rebuilt from its squares and
published rather than found unchanged. The sizes are what makes them builds
rather than no-ops: 63M and 153M, 479M and 7.1M, 176M and 73M, 972M and 7.8M,
6.6M and 7.9M, 368M and 67M. Neither unit failed once in the week. The soak
then stopped queueing of its own accord - the count reached zero, the cursor
stands at twelve, and the script removed its own `limit-build.txt` - so there
was nothing to turn off. **Phase 0 is closed.**

What the week did turn up was in its own logs, and nobody read them: every
build printed `Failed to fetch spatial reference on layer encl`, which is ours
- `land_clamp` gave the polygon layers it makes from the sea rasters no
reference, so GDAL had nothing to build a transformer from. It was found from
the other end, in phase 3's review, because the editor runs the same build and
prints the same line where a mapper can see it. That is the argument for the
editor and the server being one codebase, made by accident: a warning that had
been on the server nightly for a week was found the day a person watched it
happen. The fix is in the editor's tree; the sixth night still printed it twice,
because `util` had not taken it yet.

## What phase 1 actually did

Ended on 2026-09-19, in six pull requests over two days, with a mapper able to
open a square from their mirror of `osm-squares/` and look at it over the
tiles. Where it differed from the plan:

**The Windows `isofill` build came first, and had never built.** Found while
sizing the phase: `continue-on-error` had reported a one-second `gdal-config
not found` as green since the first push. Made honest in one pull request,
made to build in the next, by way of MSYS2 rather than the Makefile change the
plan assumed - and the binary is run, not only linked, because a build that
links and cannot load its DLLs is the Windows failure a build step never sees.
All four Windows and UI jobs are required checks now.

**The tiles' colour ramp moved into the package.** The editor's traditional
ramp is `relief.ramp`, the gdaldem table the build applies to every published
relief raster, read from `danu/surface/` by the editor and installed from there
to `/etc/danu` for the build; `server/etc/relief.ramp` is a symlink. One file.
The editor's *default* contour colouring is the spectral ramp over the working
set's range, deliberately not the server's, for telling levels apart.

**Index contours are every fifth distinct level, not every 100 m.** The first
version drew nothing on the golden square, whose levels are 101, 145, 149, 151
- the odd ladders described under *The elevation ladder* - and has no round
hundred in it. Until the ladder is inferred (phase 3), the data decides.

**Two `QGraphicsView` facts that will matter again.** `option.exposedRect` is
clipped only in a real `paintEvent`; under `render()` it is the whole item, and
a tile layer that trusted it asked for the entire world. Paints bound
themselves by the painter's device rect. And a bare change of scale leaves the
scroll position in view pixels, so the view slides; every zoom anchors on a
point now, and `centerOn` snapping to whole pixels is corrected in the
transform, with the scene given a world of margin so the correction survives
the world's edges.

**The read is on a worker, and honestly not silky.** The spec asks that the UI
thread never block; a Python parse on a pool thread yields little under the
GIL. The window is alive - events are processed - and the interface does not
change when the reader gets faster.

**Not done, by choice.** R7, territory and owner, is advisory on editing and
moves to the start of phase 3. R5, blank squares from the editor, goes with
editing. Ladder inference, and the increments and keys under *Elevation
control*, were always phase 3.

**A second reviewer, before the first.** The pull request review runs locally
on the branch before the pull request exists, from the same prompt the
workflow uses (`packaging/ci/cr`). Over phases 0 and 1 the substantive
findings came from the local pass more often than not; the public rounds
dropped from five to one or two.

## What phase 2 actually did

Ended on 2026-09-19, in six pull requests here and two in `isofill`, all in one
day, with the exit criterion met the way the phase asked: the golden fixture
runs three ways - the shell build, the editor through the `isofill` binary, the
editor through the `isofill` library - and every way produces the one
reference, cell for cell. Where it departed from the plan:

**The second way, and it held.** The editor's surface path is
`danu.surface.build`: the shell's stages as functions over the GDAL bindings,
each carrying a `shell:` line naming the command it stands for, checked by a
test that names every stage (`tests/golden/test_editor_surface.py`, and its twin
for the shading stages). The three stages that were already Python became
callable with their command lines unchanged, so both paths run the same code
for them. On the gobras 3x3 at 3 arcseconds, 3.7 seconds to a DEM.

**`isofill` is a library, and the binary calls it.** `isofill_run()` is the
in-core fill, arrays in and an array out, and the binary's own in-core path is
a call to it - one code path, not two that agree. `isofill_params_default()`
hands out the command line's defaults so a caller sets only what it means to
set; `isofill_whole_mb()` is the banding reckoning, so the editor decides
library-or-binary with the binary's arithmetic. Through `ctypes`, not the CFFI
named above: plain C arrays, standard library, one less package per platform.
Versions 0.6.0 and 0.7.0, surface unchanged, and the golden reference built
with 0.5.0 still matched at each step. The proof that the library is the
binary is not the golden square alone: a synthetic raster with a mask *and*
water, which the fixture has neither of, filled both ways, agrees on every
cell.

**The same hillshade is a test, not an afternoon.** The golden job runs the
shell build once, and the editor shades the DEM it published by the same
stages - box filter through a VRT kernel, warp to spherical Mercator, `gdaldem`
- and matches the shell's published hillshade cell for cell, at both
z-factors. The relief is the canvas's own: either ramp from phase 1, scaled
three ways as R11 asks, composed with the hillshade; the hypsometric ramp
means metres, ignores scaling, and keeps the sea see-through.

**R20 and R21 on the screen.** Pass 1 alone, read into three classes and
warped onto the surface's grid, with the envelope as a dashed outline. Three
thousand square kilometres of the gobras set is ground its contours do not
describe, 5.6% of the drawn area, most of it the bay north of the capital
with no coastline at zero to hold it - which is R20's sentence, read off the
screen. The "one level in sight" class is drawn only on request: it is mostly
the barrier cells beside every contour, and drawn by default it buried the
other two.

**What the pre-flight caught that the golden square could not.** Three
things, each a way the two paths could have diverged with nothing going red.
The editor's library call passed `grad_min` from the file while the binary
passed nothing - closed in `isofill` 0.7.0 by giving the library the binary's
defaults, rather than by copying a number. The overlay's area was measured on
the Mercator grid - the equator's scale, twelve percent high at gobras'
latitude - and the log and the panel each counted their own; measured once
now, by the cosine of latitude, and both read it. And 255 told to be nodata on
one side of a warp made GDAL rewrite every valid 255 to 254, so the outside of
the drawn area counted as inside. None of those is a surface difference the
reference would have shown. That is what a second reviewer is for.

**Two facts corrected, both mine.** `elevation.toml` was described as "the
file the shell reads"; the shell reads no file and carries the values as
`${VAR:-default}` constants. Until it reads the file, a test holds the
constants equal to it, key by key (`tests/test_params.py`). And the shell does not read `relief.ramp`
or `osmconf.ini` from `server/etc/` any more: all three files live in the
package, with symlinks at the old paths, so an installed editor has them.

**Two `QGraphicsView` facts from phase 1 recurred as GDAL facts here.** A
chained `gdal.Open(p).GetRasterBand(1).ReadAsArray()` frees the dataset under
the band; every dataset is held in a name now, and the comment beside the
first one is quoted by the third. `gdaldem hillshade` writes 1 for complete
shadow and 0 only for nodata - measured on a 3 km wall face, 199 cells, every
one a 1 - so transparent-at-zero is its own meaning.

**Not done, by choice.** R22, the published DEM as tiles around the working set
with a visible seam, needs `data.opengeofiction.net` to serve the DEM tiled and
belongs with the server's phase 3 changes. Windows packaging of the editor with
GDAL and `libisofill` is the release phase's polish; the MSYS2 job proves both
build there, which is what phase 0 wanted proven early.

**The `danu.cli` question, re-evaluated as promised.** The second way was
taken because rewriting the build would have pulled the rug from under phase
0's soak, and because it tested the property that matters. Having taken it,
the picture is this: `danu.surface.build` now *is* the per-step implementation
`danu.cli` was meant to wrap, held to the reference by nine golden cases. The
port the first way asked for is no longer writing code that does not exist; it
is making `danu-build-zone` call `python -m danu.surface.build` step by step -
wrapping code that already passes - and retiring the shell's own copies of
those steps. It is worth doing, it is small, and it should wait for the soak
to finish and for the shell to start reading `elevation.toml`, which is the
same change. Recommended for the start of phase 4, before the incremental path
adds a third caller. Not decided here; decided by the reader.

## What phase 3 actually did

Ended on 2026-09-23, in seventeen pull requests here and one in `isofill`, over
the four days from the 19th, with the exit criterion met the way the phase
asked: a square nobody has drawn gets a hill through the edit commands, is
saved as the editor saves, and `danu-build-zone` builds the zone it lands in -
the editor's own path building the same cells, and the summit reading the top
contour's value (`tests/golden/test_editor_surface.py`). 157 tests that need
neither Qt nor GDAL, 155 on the canvas, 29 that need GDAL. Where it departed
from the plan:

**Undo is one history over the working set, not one per square.** R17 asks for
one undo key and an edit near an edge touches the neighbour, so `SetUndoStack`
records `(square, command)` and `dirty` is answered per square, because each is
its own file to save. Every command says which ways it changes (`ways()`), and
that is what the canvas redraws - one projected geometry per way, so an edit
re-projects what the command names and rebuilds only the levels it was and is
at. On the gobras 3x3, 6,401 contours and 335,293 segments, an edit costs
0.19 s and a pick 65 ms.

**The ladder is read from the data, and the data is odd.** The modal gap
between distinct elevations is the interval, the residue most contours share
is the phase, and the notches are every value that exists with the regular run
filled and continued. `N20E086` reads as 25 m on phase 0, and the ad hoc run
below 100 m - 0, 3, 5, 7, 9, 10, 12, 13, 15 and on - is kept as the mapper
left it. The spec's own worked example is a test, from a checked-in census of
ways per elevation (2,807 ways, 78 lines) rather than the 20 MB square, because
inference needs no geometry. `off_ladder` names 113 and 135 in that square, and
the 43, 55, 87 and 91 the spec lists.

**R16 moved to where the spec always said it was.** *Enforced on commit,
warned live*, which the tools did not do at first: every click was refused
outright, and the first attempt to redraw a stretch of a real contour was
refused for crossing the very wiggle it was replacing. So a crossing with the
contour a line began on no longer blocks, and what is asked instead is whether
the contour that results crosses anything - checked over the new run once the
swap is in, and taken back with its reason if it does. Everything else is still
refused at the click.

**Redrawing a stretch was asked for in the review and is the phase's largest
addition.** Start on a contour, draw a new section, end on the contour, and the
stretch between the two points is replaced: same way, same id, same tags, one
step of undo, `redrew 11 nodes of the 100 m contour as 2`. Two stretches run
between any two nodes of a ring, so the one the line was drawn along is the one
replaced, and where that straddles the ring's join the ring is turned first -
the same ring cut open elsewhere, which the build cannot see: the golden square
with all 25 of its rings turned a third of the way round differs from itself in
0 of 1,442,401 cells. A way's direction means nothing for a contour, which is
what makes that safe; `natural=coastline` carries the land on its left and the
sea on its right, and `build.water_mask` reads the sea from exactly that, so a
coastline can never be a redraw's target - the elevation is what keeps it out,
and now a test says so.

**What the review found that the tests could not.** Four faults reached the
mapper's hands through green suites, and each was found by driving the real app
rather than by reasoning:

- *Every click snapped to the contour being redrawn.* Its nodes are 87 m apart
  in gobras - under the ten-pixel snap radius at every zoom that shows a whole
  contour - so click after click landed on one, and each ended the redraw over
  a sliver and left the rest of the gesture as a new line. Clicks on that
  contour are ordinary points now and the redraw ends when the line does.
- *Deleting a contour was there and out of reach*, for the same arithmetic: a
  way could only be selected at zoom 16 and above, where it does not fit on
  the screen. Shift and a click take the line; shift and Delete take it away.
- *Opening a square named a neighbour.* A ladder change refreshed the status
  line through the last cursor position, and that position read the ladder
  again from wherever the cursor had been. The fixture's own working set does
  not contain the view's home, which is why no test saw it.
- *The colour scale tore across the map on every pan.* A scroll blits the
  pixels the viewport has and repaints only what the move exposed, so anything
  drawn in viewport coordinates is dragged along. Giving up the blit costs a
  full repaint per pan step - 104 ms at zoom 11 on the gobras set, 28 ms at
  zoom 15 - so the scale is a widget instead, and a child of the view: a child
  of the *viewport* is carried off by the scroll with everything else in it,
  measured at -33866, -30325 after one pan.

**The wheel was wrong, out of the spec's own reading of the keys.** "The wheel
follows the keys" made it step the elevation, with ctrl to zoom, and in use
reaching for the wheel to zoom and changing the drawing elevation instead was
the thing that would not stop happening. It zooms; ctrl steps. The map is
dragged with the right button as JOSM does it, because the left belongs to the
tools and on this ground almost every press lands on a contour. Zoom and the
current tool are on the map as well as on the keys.

**The suite was making 809 requests to OGF's servers per run.** A window builds
a real tile fetcher from the shipped layer config and painting it asks for every
visible tile; since R7 landed it also fetched the territory files, a megabyte
and a half, on every open. None of it was looked at by any test. Stopped at
conftest import rather than in a fixture, because a window built in one test
goes on painting during later ones and a fixture's patch is undone between
tests. 809 to nil, counted.

**And it was crashing.** Two of six runs on this machine, roughly one in seven
on CI, landing on whatever test was running - which is why it read as the change
under review each time. A Qt object is destroyed wherever Python collects it,
and the loader parsing a square on a pool thread triggers plenty of collections:
the crash was that thread deleting a `QGraphicsItem` while the main thread
painted it. Each test now waits for its workers and collects on the main thread.
A second shape of it, which does not reproduce here at all, was a runnable built
inline as `start()`'s argument: the pool deletes its C++ side when `run()`
returns and nothing held the Python wrapper. Both workers own their jobs now.

**Two facts corrected in the spec, both mine.** R4 said ids must be unique
across a zone; they need only be unique within a square, because a square is
edited, sent and built as one file. And `territory.json` is `[lat, lon]`, not
the `[lon, lat]` the spec claimed - gobras found no territory at all until the
axes were swapped.

**Six claims I got wrong and had to withdraw.** Worth listing, because each was
stated before it was measured: that repeating an arc rule would fix the redraw
taking the inside (the arc rule was not what was wrong); that a screenshot
showed the colour scale smearing (it was the synthetic surface's own edge, and
the artefact does not reproduce offscreen at all); that a widget over the
viewport did not paint (it had been scrolled off the window); that turning
HTTP/2 off silenced the socket message (five runs each way say otherwise, and
it costs 1.4 to 2.5 times the tile latency); and twice, an assertion that could
not fail - a tautology in the tool tests, and a version-tolerant check that
asserted nothing on the version it was written against. The pattern is the
same each time: a plausible mechanism, reported before it was tested.

**Not done, by choice.** The validation panel is phase 6 (R29-R33), so the
crossing and duplicate checks that would *find* rogue contours are not here -
the review hit that limit, and the crossing test from E4 would make an interim
finder cheap if it is wanted before then. The surface does not update while
drawing: that is R19 and the whole of phase 4. Starting a redraw on a
contour's end node continues it rather than redrawing, because a redraw wants
contour on both sides. A log of clicks, positions and actions, which would have
shortened three of the review's findings to one reading, belongs with phase 6's
session files. And `QIODevice::read (QSslSocket)` is still Qt's own, still
emitted, and now filtered rather than fixed.

**The optimisation the review asked for is phase 4's, deliberately.** The
per-edit cost above, `.osm.xz` re-compressed on every build of a dirty square
(0.7 s for gobras' 20 MB), `WorkingSet.open` at 1.4 s and the canvas at 0.8 s
for a 3x3: all of it is the same question the incremental path asks, which is
what to recompute per edit. Sized there, with the `danu.cli` port, rather than
piecemeal here.

## What phase 4 actually did

Ended on 2026-09-30, in thirty-five pull requests here and five in `isofill`,
over the eight days from the 23rd, with the exit criterion restated rather than
met as written - see *Phase 4* in `spec.md`, and *The exit criterion, measured*
below for the numbers that forced it. 191 tests that need neither Qt nor GDAL,
250 on the canvas, 52 that need GDAL.

The phase went to plan as far as F4 and then stopped being about what it said
it was about. F1 to F4 are the incremental path and the job queue, in the order
the plan gave them. F5 was to be the preview and then the margin; the margin
turned out not to be the binding constraint, nor the second, nor the third, and
what the afternoon of using the editor found instead is F5c - four things
ahead of it, none of which anyone had planned for, and the one that mattered
most was the drawing rather than the solve.

**F1, the one surface.** Phase 3 shipped two implementations of the stages from
the squares to the DEM - `danu-build-zone` had its own, the editor had
`danu.surface.build`, and the golden test held the two to one reference cell for
cell. That test can only catch a disagreement after it has been written, so the
shell's copy goes: it calls `python -m danu.surface.build`, gets back the degree
extent and the DEM, and carries on with the stages only a publisher needs - the
smoothed copy for the hillshade, the Mercator rasters, the contour extract, the
`.hgt` archive. The script drops from 634 lines to 304.

Two things had to move with the code rather than be deleted with it. The first
is the reasoning: two hundred lines of the shell's comments are measurements
that cost a rebuild each - why the coastline is read as a line and not an area,
why the barrier is 2, why the second pass is masked, what the memory budget
actually buys - and they are in the module's docstrings and in
`elevation.toml`'s comments now, with a test naming four of them so a tidy-up
cannot quietly drop them. The second is the guards: the check that a square
which converted to nothing stops the build, which is the one that caught
liberian losing 81% of its constraint lines, and the refusal of a way over
10,000 nodes.

The shell reads `elevation.toml` for the three parameters it still needs rather
than carrying `${VAR:-default}` copies of them, so the test that held the two
equal is gone - there is nothing left to hold. Verified by building tempeira and
deodeca on `util` both ways, from the real squares: every published artefact is
byte for byte identical except the GeoPackage, whose SQLite carries a
`last_change` timestamp, and whose features hash the same. A misattribution came
out in the wash - the old script's `say` for the interpolate stage fired before
the drawn area and water steps, so every build has been recording isofill's time
under "water from the coastline direction".

**F2, the optimisation pass.** Phase 3 shipped correct-but-slow deliberately,
and this is where the bill came due. Everything below was measured on the local
gobras 3x3 - 6,317 contours, 335,751 segments, 342,068 points - before and after.

The per-edit costs first. `_rebuild_arrays` built one small numpy array per way
and walked all 342,000 points in Python to build the node index, and an edit to
one way rebuilds all of them: one vectorised operation per array took it from
122 ms to 12 ms, and an edit from 136 ms to 15 ms. `_rebuild_levels` stepped a
numpy `(n, 2)` array row by row, which builds an array scalar per coordinate;
`tolist()` first is 66 ms against 400. The whole set is projected through one
numpy call per way rather than a Python call per point. That is held to the
scalar projection to a hundred-thousandth of a pixel - not to the last bit,
which is what the test first asserted and what CI disproved: numpy's log, tan
and cos are not always the libm `math` reaches, and the two part company in the
last place on the runner. What has to be exact is a contour and the node a
mapper snaps to agreeing with each other, and they do by construction, being
the same array. Staging writes the edited square as a bare
`.osm` - it lives for one build, read by a build that expands it anyway, so xz
was work done to be undone - which took a staging from 692 ms to 177.

Then the one that mattered. The editor was running isofill's first pass **twice**
for every surface: once inside `build_dem`, and again in `first_pass_classes` to
classify the cells it could not answer for the overlay. The first pass is nearly
all of a fill - 0.56 s of a 0.67 s run - so the second was 95 s of the 208 s an
edit took at 1". isofill 0.8.0 adds `isofill_run_ex`, which hands back the first
pass from the same fill; the classes it gives are identical to the second
fill's, cell for cell. An edit at 1" is 114 s rather than 208 - measured back
to back in one process after a warming run, since the absolute pair moves a few
per cent between runs on this machine and the ratio does not.

Two things this pass is worth recording beyond the numbers. A correctness bug
fell out of the first change: the node index paired `way.refs` with the
projected points, but a ref whose node the square has lost has no point - JOSM
will save a way whose node was deleted under it - so every ref after such a gap
sat on the next node's position and the last was dropped. A click snapped to one
node and dragged another. And `_label` was left alone: it looked like the
obvious next target at 45 ms, and vectorised it is 38.6, because numpy's
per-call overhead eats the gain on arrays averaging 54 points. Measuring first
is the difference between those two outcomes.

What F2 does not do is reach 50 ms. After it, the whole-raster solve is 85% of
an edit at 1"; the micro-costs are noise. That is the incremental path's job,
and F2's was to stop the waste around it.

**F3, the local solve.** The preview's whole premise, and the open question
below: a cell's first-pass value depends only on contours within `radius`, so a
box grown by that much is exact inside, but the second pass is Laplace and
Laplace is global. A box solved against a rim held at the last whole-raster
answer is an approximation, and if its seam shows the preview is worth little.

It does not show. `danu.surface.local.resolve` solves a box and hands back a
patch; against a whole-raster solve of the same edit, over eighteen edits the
editor would accept on the gobras 3x3, the patch is wrong by at most **0.268 m**
and leaves nothing behind it out of date. At 1 arcsecond the worst of six edits
is 0.035 m. On the hardest case found - a whole contour level deleted from the
golden square, which opens new ground the first pass cannot answer rather than
merely disturbing old - the patch is exact. Rendered as hillshade, local and
global do not differ by a single grey level.

Those are the two-radii figures, and the radii moved when the margin was
measured for time as well - see *And last, the margin*. On that same hardest
case the patch is 0.000061 m out now rather than exact: a float32 last bit,
about two parts in a million of the contour interval it is drawn against, and
below anything a hillshade can show. Everything else
here stands.

Two numbers control it and they answer different questions, which is worth
saying because treating them as one number hid both for a while. **Cover** is
how far past the edited box the patch reaches, and it decides what goes *stale*:
an edit moves ground beyond the box it was drawn in, and whatever the patch does
not cover keeps showing the surface from before. **Slack** is how much clearance
the solve keeps beyond the patch, on top of the radius, and it decides what the
patch gets *wrong*, because that is the distance between the ground being
answered and the rim the answer is held against. Both want two radii. Deleting a whole contour level from the golden square,
which is the case the tests build:

| | stale outside | wrong inside |
|---|---|---|
| the minimal box | 115.794 m | 0.557 m |
| one radius | 42.392 m | 0.002 m |
| two radii | none | exact |

Over the eighteen gobras edits, which are ordinary rather than worst, the same
two radii take the worst patch from 3.278 m to the 0.268 m above. Nothing there
comes out exact, and the golden square's row does, because one square with one
level taken out of it is a smaller problem than a three by three working set.

What is left at two radii is not the rim at all. It is entirely cells the first
pass declined, where the second invents a value by diffusing across a region of
unanswered ground that runs past any box worth solving - so the patch solves a
truncated version of it and lands a little differently. That is the irreducible
part of being local, and it is what the exact rebuild on idle exists to remove.

`isofill_diffuse` is what makes a box solvable: the second pass on its own, over
a surface the first pass has already written. There is no "hold this cell" in
it, because a cell carrying anything but a sentinel is already fixed - a caller
writes the rim from the last whole-raster answer and the solve runs up to it. I
built a held mask first and measured it doing nothing, over 1024 cells, before
taking it out again.

Two things the measuring caught that reading would not have. The rim must not be
written where the box runs into the raster's own edge: there is nothing outside
to hold it at, the whole-raster solve treats that edge as an edge, and pinning
it at the pre-edit surface left a cell 82.656 m out that no margin could reach.
And the patch must be cropped before it is handed back - the ring where the
first pass is truncated by the crop is not a worse answer, it is no answer, and
splicing it in put 115.794 m into the surface.

**F4, the job queue.** Phase 3's builder ran one build and refused the next:
a second Ctrl+R, or a change of resolution while a build was running, was
answered with *a surface is still building* and dropped. Phase 4 has the editor
asking after every edit, so dropping is not an option - and queueing each
request is worse, since twenty edits would cost twenty builds to show the
twentieth.

So requests coalesce. A request made while a build runs replaces whatever was
waiting rather than joining it, and only the newest is ever started: a run of
edits costs one more build, not one each. Staging moved with it, from the
request to the start of a build, because it is 177 ms on the gobras 3x3 and the
requests that never start should not each pay it.

A build already running cannot be stopped. `isofill` is a C call with no
cancellation hook, so a superseded build is spent whether or not its answer is
used - and it is used: what comes back is the surface as things stood a moment
ago, which beats a blank canvas while the newer one runs. `finished` carries a
stale flag and R19 is what makes it visible.

How long a build took travels with its result. A single attribute on the window
cannot hold it once builds overlap - the superseded build is delivered while
its successor is queued, and one slot is one build's worth of a quantity there
are now two of. It was in fact safe, because the queue emits before it starts
the next, and that was measured rather than argued; but it was safe by an
ordering nothing at the window end can see, so the number goes in the signal.

The build function and the executor are both injectable, which is what lets the
queue be tested without GDAL and without threads - coalescing, staleness,
recovery after a failure, and staging once per build rather than once per
request, each checked by breaking the implementation and watching the test
fail.

One thing found on the way, unrelated to the queue but in the way of seeing it:
the UI suite is written for Qt's offscreen platform and CI sets it in the job's
environment, but nothing set it for a developer running `pytest`. The tests
opened real windows, and the window manager took focus back from whichever one
was mid-keystroke - six failures in `test_elevation`, `test_legend`,
`test_mapview` and `test_tools` which passed on CI and failed on a desk. The
conftest sets it now.

**F5a, the constraints under an edit.** F3 solves a box around an edit and gets
the whole raster's answer, but it takes constraints that already carry the
edit, and producing those by rebuilding is the thing the preview exists to
avoid. Timed per stage on the gobras 3x3 at 3 arcseconds, a whole build is
5.57 s and no one stage dominates it - collect 1.63, water 1.26, interpolate
1.41, clamp 0.86 - so there is nothing to skip. All of it has to go.

The contours are held in memory instead, as a layer loaded once from the
build's GeoPackage (220 ms for gobras' 7,240) and mutated per edit, and a box
is burned from that. 2.3 ms for a five-cell edit and 5.2 ms for a
two-hundred-cell one, against 10 to 18 ms for the solve: twelve to
twenty-three milliseconds together, against the 50 ms the phase ends on, with
the clamp and the shading still to come. Deleting a contour level from the
golden square and previewing it gives the rebuild's answer exactly - 0.000 m,
and nothing left out of date around it.

The trap is ordering, and the obvious way to get it is wrong. Rasterising with
`ATTRIBUTE=ele` is last-writer-wins where two contours touch one cell, so a box
burned in a different order from the whole raster disagrees with it. An OGR
spatial filter hands features back in *spatial index* order, and burning that
way put 1,359 of 48,841 cells at the wrong elevation - not at the box edge
where it would have shown, but scattered through it, median 31 cells in, every
one holding a value in both and a different value in each. Keeping the build's
FIDs and burning in FID order matches exactly at every box size tried;
reversing the order puts 40 cells wrong - 80 while contours were burned all
touched - which
`test_burning_in_the_wrong_order_is_a_different_raster` renumbers the FIDs to
show - without it, every other assertion here would pass just as well if the
order made no difference at all.

**F5b, the clamp and the shading for a patch.** The rest of what stands between
a solved box and a pixel, measured the same way.

The clamp has two halves and only one is local. Deciding *which* cells are sea
polygonizes the whole raster and keeps the regions reaching open water - a box
cannot do it, because whether a zero-cell is sea depends on what it joins up
with a thousand cells away. The arithmetic that follows is four lines of numpy.
So the decision is read off the last exact build, where a cell reading exactly
zero is one the clamp called sea, and only the arithmetic is redone. Measured
before it was relied on: deleting a contour level from the golden square moves
507 cells of the fill and changes the sea/land decision for 11 of 1,442,401 -
0.0008%. Those eleven are wrong until the rebuild, which is the held rim's
bargain again.

The shading is the box filter, the Mercator warp and the hillshade, on an
in-memory window: 14.4 ms for 215 by 215 and 19.8 for 411 by 411, against 2804
ms for the whole of the gobras 3x3. Each stage reads its neighbours, so the
window carries a halo and only the inside is the whole raster's answer.

One thing the measuring caught. A warp told a resolution and left to choose its
own bounds snaps to the window's extent, which lands up to half a cell off the
display's grid - three grey levels out against the whole raster's shading,
invisible on screen and fatal to splicing, since a patch between cells cannot
be written into an array at all. ``shade_window`` takes the target
geotransform and is put on exactly that grid.

**The budget, measured on the real path rather than assembled from parts.**
The first figures here were 2.3 to 5.2 ms to burn, 10 to 18 to solve and 14.4
to 19.8 to shade - twenty-seven to forty-three against fifty. The solve's share
of that was measured at one place on the raster and quoted as the cost, and it
is not: it is the cheapest of forty. A three-cell edit at forty points on the
gobras 3x3, solved over the same 201 by 201 each time, runs 23.2 ms at best,
41.4 median, 64.7 at worst, and exceeds fifty on its own ten times in forty.
The cost is about the ground, not the box - it tracks how much of the solved
area the first pass could not answer, though only at +0.38, so that is not the
whole of it either.

End to end, one node of a real contour moved on the gobras 3x3 at 3 arcseconds
costs 63 to 73 ms: roughly 1 to mark the box, 2.7 to burn, 45 to solve, 0.5 to
clamp, 14 to shade and half a millisecond to recolour.

That last figure was 1,472 ms until a review asked what the other numbers left
out. The surface is recoloured to be shown, and the whole of it was being
recomposed for every patch: 24.4 M cells, twenty-four times the solve it
followed, so an edit measured at 62 ms took a second and a half to appear. The
comment in the way said `compose` was "the UI thread's cheap end" and that
composing a rectangle instead "would buy a few milliseconds of the fifty" -
both asserted without measuring either. `SurfaceLayer.recolour_box` composes
the rectangle that moved and paints it into the pixmap, which is what the half
millisecond is, and it keeps the surface's own colour scale rather than
restretching to the patch's contents.

**So the phase does not end yet.** Fifty milliseconds is where phase 4 ends and
the preview is over it, by a quarter on a typical edit. The lever is the solve,
and the obvious one is the margin: a three-cell edit is solved over 201 by 201
because cover and slack are two radii each, and F3 chose two radii by measuring
accuracy alone. What it costs in time was not part of that decision and now has
to be. That is **F5c**, below, and not some later phase: fifty milliseconds is
this phase's own exit criterion.

**The wiring.** `danu.ui.preview.PreviewDriver` joins them: the editor says
which ways an edit touched, the driver keeps the contour layer in step, and two
timers decide when anything happens. A short one coalesces a gesture - drawing
a contour is one edit per node, and previewing each would spend the budget many
times over on frames nobody sees. A long one asks for the exact rebuild through
F4's queue once the drawing stops, which is where the preview's approximations
are settled rather than compounded: every build re-adopts the exact grids, so a
preview always starts from an answer.

R19's third clause, the two states told apart at a glance: the surface draws a
dashed amber edge while it is provisional, and the panel says *preview, N ms -
exact on idle*. Around the whole surface and not the patch, because what is
provisional is the surface - one preview's rim is the next one's ground, and
outlining only the last box edited would say the rest had been settled.

R20's overlay is the first pass's classes, which a preview does not recompute,
so it is faded over the ground previewed since the last build and left at full
strength everywhere else. Two things about that were wrong before they were
right, and both are the kind that come back. It is the overlay's own pixmap
drawn twice through a clip, never a wash over the top: a translucent rectangle
over this layer does not dim the overlay, it paints over the hillshade beneath
it, and `unreached_rgba` is transparent wherever the first pass had an answer -
which is most of any box - so a wash turned a mostly-answered patch into a pale
grey rectangle with no red in it. And the clip path is set to winding fill,
against `QPainterPath`'s odd-even default: the rectangles overlap as a matter
of course, since a contour drawn node by node is one preview per gesture, and
under odd-even an overlap cancels out of the faded path, falls back into the
crisp one and is drawn at full strength - the middle of a stroke coming out
brighter than its ends. Both are pinned by rendering tests rather than by
attributes.

The fade costs about 2 ms of a viewport repaint with nothing stale and 5 to 6
with fifty rectangles accumulated, which is the most a gesture reaches between
rebuilds. It is outside the 63 to 73 ms below, which is the driver's own span
from edit to spliced arrays.

What bounds it is memory, and the bound is one this design chose rather than
one it was given - see *F5c*. The preview holds the build's grids as whole
arrays: 308 MB for the gobras 3x3 at 3 arcseconds, 1.5 to 2.8 GB at 1. So they
are kept at the drawing resolution and not at the publishing one, where the
menu already says *slow* and an edit waits for the exact build, and the driver
says which side of that line it is on rather than looking broken. The rasters
are tiled GeoTIFFs and a solve reads one grown box of them, so holding them
open and reading windows would have cost neither; that was not seen until the
editor was used at 1 arcsecond. And the grids are read on the worker inside a `try`: a build
that produced a DEM has produced what was asked for, and if its intermediates
cannot be read back the editor loses the live preview and rebuilds on every
edit, which is what it did before phase 4.

This is the point at which F3, F5a and F5b stop being library and start being
what the editor does.

Running it turned up a shutdown crash the idle timer had made ordinary.
`closeEvent` removed the builder's working directory, and a build still writing
into it reached the clamp to find its own `rounded.tif` gone; Qt then tore down
the signal the failure was being reported through, so what reached the console
was *Signal source has been deleted* out of `QRunnable::run`, with the real
cause underneath it. Closing during a build used to mean closing during a
Ctrl+R and was rare. Once something asked for builds by itself it became what
closing after drawing does. Cleanup waits for the running build now - on the
job's own flag, since the pool's answers for whatever else is on it - and
leaves the directory behind rather than pull it from under a live writer if the
wait runs out.

**F5c, what is actually slow.** Items 1, 2 and 3 done, 4 half done. Named for
the margin, and then
the app was used for an afternoon and the margin turned out not to be the
binding constraint - nor the second, nor the third. What follows is measured on
the gobras 3x3, in the real window rather than in a harness.

In the order a mapper would feel them:

1. the contour layer, which owned 150 ms of a 153 ms repaint - **done**;
2. the recolour after a build, which redrew 24 M cells to move 30 of them -
   **done**;
3. `Kept` holding whole rasters, which is why there was no preview at 1
   arcsecond - **done**;
4. the rebuild trigger, which fired on a timer rather than on the two things
   that need it - **half done, and the other half moves to phase 7**: fresh
   ground triggers a rebuild, the detector for the other half turned out not
   to discriminate, and using the editor since has put a different question
   under it - whether a long session wants automatic rebuilds at all;
5. the margin, which by then may not be worth changing.

Timing one node moved, through the editor, from the command to the frame:

| | |
|---|---|
| `editor.do`, including the contour layer's refresh | 16.6 ms |
| the preview driver's own span | 62.8 ms |
| the patch recoloured and the panel updated | 0.6 ms |
| **Qt repainting the scene** | **~300 ms** |
| end to end | 377.9 ms |

The preview does what F5b says it does. Everything else is the drawing, and
the drawing is one layer:

| repaint of the map | |
|---|---|
| all layers | 150.8 ms |
| without the surface | 151.2 ms |
| without the unreached overlay | 149.5 ms |
| **without the contours** | **2.7 ms** |
| the tiles alone | 0.6 ms |

`ContourLayer.paint` built one `QPainterPath` per elevation and culled by each
path's `controlPointRect`. On a working set that is 72 elevations over 6,401
ways and 341,694 points, every path spans nearly the whole set, so nothing was
ever culled and a third of a million points were redrawn antialiased on every
paint - on every pan, and on every edit.

**Done.** One path per way, each with its own rectangle. The whole map's
repaint, on the gobras 3x3 at a 687 by 954 viewport. 6,305 ways there, not the
6,401 above: ninety-six of those carry an `ele` but fewer than two points the
square still holds, so they are not geometry and the layer never builds one.

| zoom | | before | after | ways drawn |
|---|---|---|---|---|
| 9 | index levels only | 187.6 ms | 47.6 ms | 1,088 of 6,305 |
| 11 | every level | 170.0 ms | 37.0 ms | 1,062 of 6,305 |
| 12 | every level | 51.0 ms | 22.9 ms | 235 of 6,305 |
| 13 | every level | 36.2 ms | 10.7 ms | 32 of 6,305 |
| 16 | every level | 28.4 ms | 5.7 ms | 5 of 6,305 |

`ZOOM_ALL` is 11, so the first row draws a fifth of the levels and the rest
draw all of them; each row compares like with like, since the same filter
applied before. Faster at every one, including zoom 11, where every level is
drawn and a sixth of the ways still are: a rectangle test per way costs
nothing against the points it saves. The floor - the same repaint with the
layer hidden - is 0.2 ms, so from zoom 13 in the contours are no longer what a
repaint is.

**Correcting F5b's own account.** It said "what F5c does not need to account
for is the drawing", on the strength of the overlay fade measuring 2 to 6 ms.
That measurement was right and the conclusion drawn from it was not: the layer
measured was the one just changed, not the one that dominates. The fade is
still 2 to 6 ms. The contour layer was never measured until it was looked for.

**One arcsecond is the second thing, and it is three problems wearing one
coat.** The window stops responding, an edit takes two minutes, and there is no
preview at all. Each has a different cause and only the third is about the
fill.

The freeze is the *recolour*, not the build. The display grid at 1 arcsecond is
15,291 by 14,367 - 219.7 M cells and 0.82 GB of RGBA - and `recolour` measures
a flat 74 ms per million cells from 4 M to 42 M. That is about sixteen seconds
on the UI thread, after every rebuild. And almost all of it is wasted: an exact
rebuild after one node moved changes **30 cells of 24.4 million**, in eleven
rows. A build is not a reason to recolour a raster, it is a reason to find out
what moved.

**And it was not only the time, which is why the popup came back.** Once item 3
made 1 arcsecond usable, the window manager started putting up *python3 is not
responding* again on the first build of a session - the one case `set_shaded`
still recolours whole. Measured rather than assumed: `shade.compose` allocates
**104 bytes of working space per cell**, dead linear from 2.2 M cells to 56 M.
`rgba[..., :3].astype(np.float32)` is twelve of them and the multiply, the
`rint` and the `clip` are twelve each again, against the four bytes per cell it
produces - about twenty-six times the size of its own answer. Three more copies
sat around it: `Scaling.range_for` built a boolean mask and a compacted copy of
every land cell to answer a min and a max, `img.copy()` duplicated the finished
RGBA, and the layer then held that RGBA for the life of the session.

At 3 arcseconds that is 2.5 GB and merely wasteful. At 1 arcsecond it is about
**25 GB on a 15 GB laptop**, so the freeze was never sixteen seconds of
arithmetic - it was that plus swapping.

**Done, for the memory.** `compose` and `range_for` work a strip at a time,
through the same `strips()` the surface comparison uses, and the two spare
copies are gone: `QPixmap.fromImage` copies into the platform format itself, so
`img.copy()` was a second full copy nothing read and keeping the array was a
third. The composed output is byte for byte what it was, over every mode and
both ramps.

| a whole recolour at 1 arcsecond | before | after |
|---|---|---|
| working space | ~25 GB | **0.95 GB** |
| `compose` alone | 104 bytes/cell | 4.3 bytes/cell |

**And done for the block - though not for the popup, which turned out to be
something else.** Bounding the memory stopped it swapping and did not stop it
blocking: the arithmetic is unchanged
and so is its cost, and a window manager gives up long before twenty-one
seconds. So a whole recolour composes on a worker. The layer keeps a runner -
`QThreadPool.start`, installed by the window - and `recolour` hands the job
over and returns, leaving the surface already on screen until the new one is
ready. The UI thread's share is the `QImage` and the `QPixmap`.

Measured at the 1 arcsecond display grid, through the layer configured as the
window configures it - the layer's own default is to compose inline, so the
second and third rows are the window's arrangement and not the class's:

| | UI thread blocked |
|---|---|
| composing on the UI thread | **20.89 s** |
| handing it to a worker | 0.2 ms |
| applying the result when it lands | 65.8 ms |

The nineteen seconds of arithmetic are still nineteen seconds; they are just
not in front of anybody. There is one implementation of the arithmetic,
`_composed_now`, called on a worker or on the calling thread, because two
would be two things to keep in step and the point of the worker is that it
produces what the inline path would have.

Three things the worker needs that composing in place did not. A job cannot be
stopped mid-array, so a superseded one finishes and is dropped by serial when
it lands - the alternative is a surface arriving in a ramp nobody chose. The
style goes to the job as a copy, since `Style` is a mutable dataclass and a
job composing under one ramp while the user picks another must finish saying
what it was asked. And `_moved` refuses to compare while a compose is in
flight: the pixmap is then older than the surface that asked for it, so boxes
would be right about the two surfaces and wrong about the screen, leaving
everything outside them showing a surface two builds old.

Only one compose runs at a time, newest wins - the queue `SurfaceBuilder`
keeps, for the same reason and a sharper one. Asking for another while one ran
used to start it alongside: the serial made the *result* right and nothing
bounded the number in flight, and the default `QThreadPool` offers sixteen
threads against a compose that is 0.88 GB of output on top of its working
space. A mapper editing through a twenty-second compose could stack enough of
them to put a 15 GB machine into swap, which is the failure the banding was
for. The one running is left to land, and what follows it is whatever the
surface and the style are by then.

What the pixmap is of is now recorded rather than assumed. `self.shaded` and
`self._pixmap` are different surfaces for the twenty seconds a compose takes,
so `_drawn` names the one on screen and the two guards that used to ask about
`self.shaded` ask about that instead - which is also what keeps them right
when a compose *fails*, where `_pending` would stay set with nothing coming.
A box is refused while a compose is in flight as well, on a second ground: a
landing compose replaces the whole pixmap with colours worked out before the
patch existed, so patching is work thrown away after being shown, which is a
surface going backwards on screen. That costs the live preview for as long as
a compose takes, and applying one a strip at a time is what would fix it
properly.

**What this was not.** It was taken on as the fix for *python3 is not
responding* at 1 arcsecond, and it is not. A trace of a real session has a
whole recolour happening twice, both at startup, and the status bar reading
"preview, 5643 ms": what a mapper meets on every edit is the preview's own
solve, which is on the UI thread and which this change does not touch. The
work here still earns its place - a whole recolour is twenty-one seconds and
a style or ramp change asks for one - but the popup is the preview's, and the
measurement that said otherwise is corrected below.

A fourth thing, which using it found rather than reasoning about it did. The
rectangle `paint` stretches the pixmap into belongs to the *pixmap*, not to
`self.shaded`, and with the compose on a worker there are twenty seconds
between the two. `set_shaded` had been setting it eagerly, so a rebuild whose
extent had grown - which is what drawing on fresh ground produces - grew the
rectangle at once and left the old pixmap stretched across the new ground:
draw in a fresh area, let the rebuild land, edit there again, and the surface
went *back to the original extent*. Composing on the UI thread had kept the
two in step by accident, there being no moment between them. The compose
carries its surface back with its colours now, and the rectangle and the
pixmap are set together from it.

The layer's own default is still to compose on the calling thread, which is
what every test and every raster small enough wants; the window opts in, and a
test asserts that it does so this cannot quietly stop happening.

**Done.** `set_shaded` compares the new surface with the one on screen and
recolours the boxes that differ. On the gobras 3x3 at 3 arcseconds, showing a
rebuild after one node moved goes from about **1,500 ms to 25 ms**:

| | |
|---|---|
| walking the two rasters in strips | 14.3 ms |
| the colour-scale guard, `range_for` over the new surface | 10.2 ms |
| recolouring the boxes | 0.3 ms |
| recolouring the whole raster, which is what it did before | ~1,500 ms |

The first surface of a session still costs a whole recolour, because there is
nothing to compare it against. So does any build that changes the grid or moves
the colour scale.

Two things about those figures. A whole recolour of that set varies by about
five per cent between runs - 1,475 to 1,547 across the ones taken here - so
they are quoted to the nearest sensible figure rather than to the tenth. And
the colour-scale guard is not free: it is nearly half of what showing a rebuild
now costs, and a build that goes on to recolour the whole raster pays it twice,
since `recolour` works it out again. Worth removing when the sum it sits in
matters; against 1,500 ms it did not.

The comparison walks the two rasters in strips - `strips()`, which was written
for `land_clamp` and now lives where it does not need GDAL to reach - so its
working set is bounded whatever the resolution, and it yields one box per strip
rather than one for the raster, so a change in two places does not drag the
ground between them into the redraw.

Three things send it back to a whole recolour, and the third is the one that
is easy to miss: nothing on screen yet; a grid that has changed, since a build
whose extent grew is a different raster and a box in one is not a box in the
other; and a colour scale that has moved, because in `auto` the ramp is
stretched over the land in the whole array, so a build that raised the highest
ground recolours every cell - including ones whose own elevation did not
change. Recolouring only what moved there would leave the rest at the old scale
and the patch would show as a rectangle.

**Also done, and smaller than it looked.** Re-measuring after the two items
above moved an edit from 378 ms to about 165, and changed what was left: two
contour repaints at 36 ms each, a 58 ms solve, and 17.8 ms inside `editor.do`.
That last one was `_rebuild_arrays`, which rebuilds the flat segment and node
arrays for every way whenever one way changes - and nothing in `paint` reads
them. They are for picking a contour, picking a node, and the crossing check.
Built when something asks instead, an edit costs 5.6 ms there rather than 17.8,
and drawing a contour node by node stops paying for an answer it never uses.

The labels were the other half and gave less. A contour label is text turned
into glyph outlines, and there are only as many distinct strings as elevations
- 72 against 86 labels in one window - so the outline is built once per string
now. That took labels from 9.2 ms of a zoom-13 repaint to 7.3, not to nothing:
building the outline is the smaller half of drawing a label, and stroking a
halo round it and filling it is the larger, which is per label however the path
was made.

An edit measures about 146 ms after both, taken afresh rather than worked out.
Working it out would have given about 149, and the three milliseconds between
them are where run-to-run variation sits on a figure like this - which is the
reason to take the measurement rather than do the arithmetic, and the reason
both numbers are here instead of only the tidier one.

**And the labels stop until z14.** Using it at 146 ms an edit found z12 and z13
still lagging, and the guess was that the labels were in it. They were, and
they cost most where they say least: a contour carries one label however far in
you are, so zooming out puts more of them on screen and makes each one smaller.

One run, so the columns subtract:

| | labels from z12 | from z14 | saved |
|---|---|---|---|
| a repaint at z12 | 33.6 ms, 86 labels | 23.2 ms | 10.4 ms |
| a repaint at z13 | 21.7 ms, 55 labels | 14.6 ms | 7.2 ms |
| a repaint at z14 | 13.2 ms, 11 labels | 13.2 ms | - |

About a third of a *repaint* at both. Not a third of an edit: an edit is two
repaints on top of a solve, so 7.2 ms at z13 is about 14 of some 145 - worth
having, and a different claim from the one the repaint figures make on their
own. An edit measures about 136 ms against 146 before, which is that saving
inside the run-to-run spread rather than distinguishable from it.

Two zooms above `ZOOM_ALL` rather than one, which is the part worth writing
down: the contours are what a mapper is reading at z12 and z13, and the labels
were a third of the cost of showing them.

Index contours below z12 was measured as well, and rendered rather than
guessed at - 12 ms cheaper at z11 and, unexpectedly, easier to read, since z11
draws 1,957 ways and is the smudge this layer's own level-of-detail note warns
about. At z12 the same change takes 44 levels to 8 and the low ground loses its
shape entirely. Not taken, either way, until someone wants z11 specifically.

**Done, and it retires `PREVIEW_ARCSEC`.** The preview was off above 3
arcseconds
because `Kept` holds the build's grids as whole arrays and they would be
gigabytes - but a solve reads *one grown box*, and the rasters are tiled
GeoTIFFs written 256 by 256:

| | cells | time | bytes |
|---|---|---|---|
| the whole constraints raster | 23.0 M | 44.2 ms | 44 MB |
| a 201 by 201 window | 0.040 M | 0.01 ms | 0.08 MB |
| an 801 by 801 window | 0.642 M | 0.08 ms | 1.22 MB |

A window costs the window. So `Kept` holds five `Band`s - an open dataset
each - and reads a box when a preview asks for one. `patch` reads the grown
window of the mask, the water and the surface, and does not read the
constraints at all: it re-burns them from `contours`, so the burn *is* that
window's constraints after the edit. That retired the old put-in-take-out
dance, where the burn went into the whole kept array for the call and came
back out afterwards, which existed only because `local.resolve` took whole
rasters. `resolve` now splits at the seam it always had - it sliced its four
arguments once and worked on the windows from there - so `resolve_window` is
what a caller with a window calls, and the array signature is unchanged for
the golden tests that use it.

Measured cold, in a process that did not do the build, on the gobras squares
around N20E087:

| | 3 arcseconds | 1 arcsecond |
|---|---|---|
| the grid | 2,401 x 2,401, 5.8 M cells | 7,201 x 10,801, 77.8 M cells |
| the five grids as arrays | 81 MB | **1,089 MB** |
| `Kept` open, over a bare interpreter | **+66 MB** | **+66 MB** |
| five successive previews | 18 to 36 ms | 23 to 37 ms |
| peak RSS | 100 MB | 117 MB |

**The preview row is wrong and is left here corrected rather than quietly
fixed, because it was quoted to justify the change.** Those boxes were at the
raster's centre, which on this working set is 0.0% drawn ground: the mask is
empty there, the fill has nothing to answer, and what was being timed was the
window being read and isofill returning. On drawn ground - 65.7% of the solve
window, where a mapper actually draws - the same call at 1 arcsecond is **1.8
to 2.0 s**, and a trace of real use has it between 1.3 and 7.0 s. The memory
rows are unaffected: they do not depend on what the fill finds.

A grid thirteen times the size costs the same to keep. The +66 MB is identical in both columns because it is the contour
layer, which is the same contours either way; the rasters cost nothing until a
box is read, and RSS is flat across five previews, so the windows are not
accumulating. The preview at 1 arcsecond is slower only because `good` is 243
cells square against 83 - the fill radius is 60 cells there and 20 here - which
is 8.6 times the cells for about 1.3 times the time.

`PREVIEW_ARCSEC` is gone. There is no resolution at which the editor declines
to preview.

Writing back is the one thing that is not a read. The surface carries each
patch forward so the next preview holds its rim at what is on screen, and the
clamped patch goes into the DEM for the same reason; both are writes into a
file now, at 0.12 ms for a patch.

Not into the build's own files. One working directory serves a whole session -
`SurfaceBuilder` takes a single `mkdtemp` - so every build writes the same
`dem.tif` and `rounded.tif` into it, and a preview runs *while* the next
rebuild is in flight, because that is what a preview is for. Opening the
build's two files for update would have the preview and the running build
writing the same two files, for the seventy-four seconds a 1 arcsecond build
takes; as arrays there was no such thing. They are compressed GeoTIFFs, 15.5 MB
and 5.2 MB at 1 arcsecond, and copying them is 0.01 s against that build, so
`_read_rasters` copies both into a directory of its own per build and opens the
copies. The build's own rasters are never written at all, and a test says so.
The three nothing writes are opened in place.

There are two implementations of the band interface, which is a thing to keep
honest rather than to be pleased about: `Band` over a dataset, and `ArrayBand`
over an array, because the ui tests run on a job with Qt and no GDAL and cannot
open a raster at all. `tests/golden/test_preview.py` asserts the two present
the same methods with the same arguments and give the same answers over the
same data, and the golden preview test itself now opens the build's real files
rather than handing `Kept` arrays it already had - if nothing there reads a
raster then nothing tests the path a mapper is on.

What cannot be banded is isofill's second pass, which is a global multigrid
solve over the whole raster. It is not, though, where the time goes: measured
over a 77.8 M cell fill, both passes cost 92.9 s and the first pass alone 88.0
- the second is about five per cent of the fill, and the fill is 92.5% of a 1
arcsecond build (65.8 s of 71.2). The two minutes is the first pass, which
bands. What the second pass cannot do is go away, and it runs on a worker, so
it is wall-clock and not a frozen window; it is the rebuild trigger below that
rations the whole build.

**The rebuild, and when it is really needed.** R19 says the surface is rebuilt
exactly on idle, and the editor does it after every pause. Measured against a
rebuild at each of twenty-one successive edits, seventeen of the twenty-one
previews were already right to 0.013 m - so most of those rebuilds recompute an
answer that had not changed, at 4.6 seconds a time and two minutes at 1
arcsecond.

Two things do need it, and a timer is the wrong detector for both.

The first is fresh ground. `drawn area` and the extent belong to the build;
`preview.patch` passes the build's mask straight through. A contour drawn
outside the drawn envelope moved **0 of 25 cells** in the preview - extending
coverage into ground nobody has drawn shows nothing at all until a rebuild, and
no local solve can change that, because the fill is told not to reach outside
the mask. An edit whose box meets the mask's edge, or a square gaining its
first contour, is a rebuild whatever the timer says.

**Fresh ground, done** - and the test is the contour, not the patch. The drawn
mask is the fill's reach from the contours rather than a solid blob, so it is
full of holes and edges an ordinary patch straddles: over twelve edits on the
gobras 3x3, between 1.9% and 28.3% of each patch lay outside it. As a trigger
that fires on almost every edit and is worse than the timer it replaces. The
moved contour's *own* cells lay outside the mask 0.0% of the time across all
twelve, because a contour moved within drawn ground is on drawn ground by
definition. That is the signal.

**The second detector does not work, and the premise behind it was wrong.**

It was to be this: a preview whose solved box has unanswered ground touching
its own boundary is one to distrust, since that is F3's residual - pass 2
diffusing across a region that runs past the box - and the classes are already
computed for R20. Measured over twenty-one edits it discriminates nothing. Any
unanswered cell on the boundary flags 43% to 53% of the boundary on *every*
edit, good and bad alike. Narrowed to the connected region the edit actually
lands in, it flags 8 of 11 wrong previews and the 1 right one as well.

And the figure it was built on - seventeen of twenty-one previews already right
to 0.013 m - is the golden square's, which is one sparse square. Repeated on
the gobras 3x3, with the exact build re-adopted after each edit as the editor
does, eleven of twelve previews are between 0.085 m and 0.877 m out and one is
0.003. Not accumulation: each is measured on its own. Previews on a real
working set are simply less exact than on that fixture, which is worth knowing
wherever the 0.013 m figure is quoted - including in the case for the ten
second backstop above, which it weakens without overturning, since 0.877 m
against a 25 m contour interval is still nothing a hillshade shows.

What would detect the bad ones is not known. It is not the classes.

With those two, the idle timer becomes a long backstop rather than the
mechanism, and the provisional rim says what it already says.

**Lengthened in the meantime.** A second and a half is shorter than an ordinary
pause in drawing - reading the ground, moving the mouse, deciding where the next
node goes - so the rebuild fired mid-gesture and was superseded, repeatedly,
which is what using it feels like rather than what any measurement said. Ten
seconds now. The two costs are asymmetric and the old value was set as though
they were not: waiting is nearly free, since seventeen previews of twenty-one
were already right to 0.013 m, and firing is 5.6 seconds of a core at 3
arcseconds and two minutes at 1. It is still a timer standing in for a
condition, and the conditions above are what replace it.

**And the preview itself goes to a worker, which is what the popup was.**
Composing was taken on as the fix and was not it: a trace of a real session has
a whole recolour twice, both at startup, and the status bar reading "preview,
5643 ms". What a mapper meets on every edit is the preview's own solve.

Measured on the gobras set at 1 arcsecond, over the 604 by 604 window a
three-cell edit grows to:

| | |
|---|---|
| the first pass, the sight test | 1.7 to 2.2 s |
| the second pass | 17 ms |
| burning the constraints and reading the windows | 6 ms |

The first pass is the whole of it, and none of it was ever on a worker. The
seam is `preview.prepared`: it touches the contour layer and the datasets, so
it belongs to whichever thread owns them - the editor mutates the OGR layer on
every keystroke - and what it returns is arrays and can be solved anywhere.
`patch` is the two in a row for a caller that does not care, so there is one
implementation and the worker solves what `patch` would have.

| the UI thread's share of one preview | |
|---|---|
| `patch()`, all on one thread | **1736 ms** |
| `prepared()`, which stays | **6 ms** |
| `resolve_window()`, to the worker | 1726 ms |

One at a time, and edits during a solve stay pending for the next preview
rather than starting a second: two solves at 1 arcsecond compete for the same
cores and neither arrives sooner. A solve that cannot run comes back as a
value rather than an exception, because re-raising it from the slot that
receives it would leave a queued slot with no caller, and PySide6 aborts the
process rather than printing it - which is the failure that handling was
written for in the first place.

**What grows, and what does not.** The trace has four previews of nearly one
size at 1301, 2852, 3535 and 6989 ms, which looks like something accumulating
and is not. The contour layer does not grow - `apply` reuses a way's FID.
Drawing barely moves the burned cells: 78,792 to 79,185 over five edits, and a
run that reapplies one way id climbs the same. Writing patches into the
compressed rasters does not slow the reads: 1 to 2 ms, flat over six rounds.
What it is: the same solve run twelve times on identical input goes from 1,783
to 3,466 ms while the average clock sags from about 1,500 MHz to 1,000, and
then levels off. It is the laptop throttling - sixteen cores at 100%, 75 C -
and in a real session a rebuild competing for them as well. There is nothing
to fix there, which is worth knowing before treating a worker as having hidden
it.

**And every build is adopted, not only the ones that are not stale.** This is
the surface being lost, and it took the trace to see. `follow` points the
driver at the array the layer draws and runs for every build; `adopt` gives it
the grids a preview works *from*, and ran only when a build was not stale, on
the reasoning that the approximations should restart from an exact answer
rather than compound.

At 1 arcsecond it does the opposite. A build is a hundred seconds and an edit
lands inside every one of them, so every build finishes stale and none is ever
adopted: a traced session has five `follow`s and one `adopt`, every preview
reading `kept_gen=1` while the display is on its third. The preview worked from
the first build's surface throughout, and spliced patches derived from it over
the exact ground each later build had just put on screen - which is a mapper
drawing a contour, watching the rebuild land correctly, and watching the next
preview take it away again.

A stale build's grids are not the newest edits. They are the newest exact
answer there is, and strictly closer than one five builds back; and what a
preview owes each edit it re-burns from `contours`, which has every edit in it
either way.

**And last, the margin - done, and it was not last after all.** `cover` and
`slack` were two radii each because F3 measured what they were worth in
accuracy: two radii take the worst of eighteen edits from 3.278 m to 0.268 m,
and no further. What they cost in time was not part of that decision. At 3
arcseconds it is 63 to 73 ms and nobody would look again; at 1 arcsecond the
first pass sweeps the grown window and the radii are most of a two-second
preview.

Measured again at 1 arcsecond, eight node drags and five contours deleted, each
against a whole-raster rebuild of the same edit. Two numbers per setting,
because the radii answer different questions: how wrong the patch is where it
claims to be right, and how much ground the rebuild moved that the patch does
not cover at all and so leaves showing the surface from before.

| cover | slack | best ms | worst, drags | worst, deletes |
|---|---|---|---|---|
| 2r | 2r | 2,950 | 1.312 m | 0.819 m |
| 2r | 1r | 1,930 | 1.312 m | 1.007 m |
| 1r | 1r | 1,244 | 1.250 m | **0.564 m stale** |
| ½r | ½r | 663 | 1.122 m | **1.616 m stale** |

`slack` is one radius now. It is the clearance the solve keeps, so it cannot
leave anything stale, and halving it costs at most 0.19 m across both sets.

`cover` is one radius, and two when the edit *removed* a contour. Over eight
drags nothing was left stale at *half* a radius - 0.000 m, every one - so one
radius is twice what they were measured to need. Deleting is not like that: of
five, four also left nothing stale at half a radius, and the fifth moved 47,614
cells where the others moved 197 to 1,575, and left 1.616 m at half a radius,
0.564 at one and 0.001 at two. That is F3's own finding reproduced, and it is
why the two radii stay where the risk was found rather than everywhere. The
driver already knows which kind of edit it has - a way it can no longer find in
the square is a deletion - and it asks for the wider cover for the whole
preview when any edit in it removed something, because boxes are merged and a
piece cannot say which edits it came from.

A drag is the common edit. On the gobras set at 1 arcsecond, over the same box:

| | window | |
|---|---|---|
| before | 604 x 604 | 1,854 ms |
| a removal | 484 x 484 | 1,138 ms |
| a drag | 364 x 364 | **720 ms** |

**How it was measured, because four different ways of doing it gave confident
wrong answers first.** Moving a node by degrees rather than cells moved it less
than one cell, and the constraint raster came out byte for byte identical -
there was nothing to measure and the harness said so by reporting no change at
all. Dragging eight cells took contours across each other, which the editor
refuses, and moved ground 305 m at distances no cover reaches, so every setting
looked equally bad. Boxing the one node that moved rather than the contour made
every setting exact, because the cover reached far past anything that changed.
And judging each setting over its own `good` box flatters the small ones: a
bigger cover is judged over more ground and can only look worse, so what is
reported here is the worst error anywhere on the displayed surface - the patch
where the patch reaches, what was there before everywhere else.

The settings are interleaved and taken best-of three, not run one to
completion after another, because this laptop drops from about 1,500 MHz to
1,000 under sustained all-core load and whichever ran last would otherwise
look slowest.

**One thing that does not reproduce.** F3's figures for the two-radii setting
are 0.268 m over eighteen edits at 3 arcseconds and 0.035 m at 1; this harness
gives 0.777 m and 1.312 m for the same setting. The comparison between settings
is sound - every setting sees the same edits through the same harness - but the
absolute disagreement is real and unexplained, and most likely the edits: F3's
eighteen are not these thirteen.

**And the small things.** `local.resolve` loads `libisofill.so` and has no
fallback to the binary, which `interpolate` has had all along, so a machine
with one and not the other builds but cannot preview. The squares saved before
ids were unique across a working set still hold two contours claiming to be the
same way, which the preview detects and refuses rather than repairs. And the
overlay's second checkbox, *and cells seeing one level*, stays live when the
first one is off, where it does nothing.

**Decided, and done.** Changing the resolution used to do nothing until
*Rebuild* was pressed: the panel named one resolution while the surface stayed
at another, and an edit redrew at the old one. That was deliberate - it is what
stops an automatic rebuild spending 77 seconds at a resolution nobody asked for
- and it reads as the control not working, because that is what it looks like.
Choosing now builds. The Rebuild button stays, for rebuilding at the resolution
already chosen.

The idle rebuild still settles the surface on screen rather than the resolution
named in the panel, which is now a distinction only visible while a build is
running - but it is the right one either way, since what a preview needs
settling at is the ground it was drawn over.

**The exit criterion, measured.** Phase 4 ends when drawing a contour moves
the hillshade under the cursor inside 50 ms, and the zoom that matters is z15
to z19 because that is where contours are drawn. Driven through the real
window - `editor.do`, then the preview driver's `patched`, then the next paint
of the surface layer - on the gobras 3x3, one node moved:

| ms, 3 arcseconds | z13 | z15 | z17 | z19 |
|---|---|---|---|---|
| `editor.do` | 30.2 | 30.1 | 28.6 | 30.0 |
| - of which `layer.refresh` | 27.3 | 28.2 | 26.8 | 27.6 |
| to the patch | 123.6 | 111.0 | 109.3 | 111.7 |
| to the frame | 124.3 | 111.8 | 109.9 | 112.8 |

At 1 arcsecond: `editor.do` 22 to 30 ms, the patch at 1,388 to 1,546 ms with
the solve 1,318 to 1,479 of it, the frame at 1,388 to 2,761.

**Zoom no longer matters**, which is the first thing the measurement says and
not what it was taken to find out. Flat from z13 to z19 at both resolutions:
F5c item 1 took the zoom dependence out of the repaint, and there is nothing
left that scales with what is on screen. The question the criterion was waiting
on had already been answered by something else.

**The criterion is missed**, by about twice at 3 arcseconds and thirty times at
1. But the UI thread is free in about 30 ms either way, so the editor is
responsive throughout and what is slow is the hillshade catching up. Those are
two clocks and one number cannot describe both. The budget at 3 arcseconds is
30 ms of `editor.do`, 30 of `GESTURE_MS` - the coalescing window that turns a
fast hand's run of edits into one preview, and deliberate - and 52 of the
solve. At 1 arcsecond the solve is everything.

**The one thing left on the UI thread was the contour layer, again.** Moving
one node re-projected 723 ways and 28,618 points, because `refresh` rebuilt
every way at the elevations the edited ways were and are at: a piece was
reachable only through the level that held it, so there was no way to replace
one. F5c item 1 had fixed `paint` and left `refresh` alone.

A piece now carries its own elevation and label, so dropping one is a list
removal by identity and adding one is a single path:

| ms, 3 arcseconds | z13 | z15 | z17 | z19 |
|---|---|---|---|---|
| `layer.refresh` | 3.9 | 4.2 | 5.4 | 4.8 |
| `editor.do` | 8.2 | 8.1 | 9.4 | 8.7 |
| to the frame | 96.4 | 89.0 | 91.2 | 97.1 |

`index_levels` is worked out again only when a level appeared or emptied,
which is the only thing that can move an index contour. Sorting every drawn
level is small against re-projecting 723 ways, but it still grows with the
working set, and that shape is what the change is for.

By identity and not by equality, in both the code and the test that holds it:
the pieces are rebuilt to the same coordinates, so an equality test would pass
on exactly the behaviour being removed. The first version of that test compared
`id()` values and passed for a worse reason still - a dropped `Label` is freed,
and the replacement landed on its address.

What the change does not do is end the phase. It takes 21 ms off a 110 ms edit
at 3 arcseconds and 22 off 1,400 at 1. What is left, at 3 arcseconds, is:

| | |
|---|---|
| `layer.refresh` | 4 ms |
| the signals `do` emits, run on the spot | 4 ms |
| `GESTURE_MS`, the coalescing window | 30 ms |
| the solve, on a worker | 52 ms |
| the frame | ~1 ms |

The eight milliseconds of `editor.do` are per-edit work on the UI thread and
belong to the responsiveness clock, not to the coalescing one; the thirty is a
deliberate wait for the rest of a gesture, and the fifty-two is the answer
being worked out. Three different things, which is why one number over the sum
of them does not say anything useful about any of them.

**So the criterion is two, and both are met.** `spec.md` carries the wording;
what it comes to is that the editor takes the next input in eight milliseconds
at either resolution, and that nothing a frame waits on grows with the raster,
because the solve, the compose and the build are all on workers. The original
number was a statement about the frame and not about the fill, and the fill is
now somewhere else. What that leaves is not a latency to shave but a policy
question - whether a long session should be waiting on those builds at all -
which is phase 7's and not a reason to hold this one open.

The fifty is the same fifty. What narrowed is what it is measured over - the
UI thread rather than the whole frame - and that is the right narrowing rather
than a convenient one, because the fill it used to include has moved off the
thread the frame is on.

Said plainly, because a restated criterion is the easiest thing in a document
like this to mistake for a lowered one: at 1 arcsecond it is still about 1.4
seconds from the edit to the hillshade moving, nearly all of it the solve.
Nobody is claiming otherwise. The claim is that the editor is drawing
throughout, which is what the fifty milliseconds was for.

**What is not F5c.** Persisting the display settings, and the contour tools a
mapper wants next - split, merge, join - are phase 5 and 6 work that using the
editor surfaced early.

## What phase 5 actually did

Ended on 2026-10-08, in forty-three pull requests, #79 to #121, over the nine
days from 30 September, on the three measurements it set itself - all met, see
*Phase 5* in `spec.md` and *The three measurements* at the end of this
section. 454 tests that need no Qt, 492 on the canvas, 72 golden.

It set out as the anchors that are not contours - water and spot heights -
and grew a second half: the checks panel, brought forward from phase 6 as G8a
because a river crossing a rogue contour reads as a climb a burn would bend
real contours to fit, then G8b to G8e and R38 as using it on gobras found the
next thing. The burn went through three designs in two days (G7b), each
because the mapper ran the last one at the Bosco River. And the end of the
phase was the editor being used: the envelope taken from the contours alone,
saves and the checks off the UI thread, dirty by step, the spot-height import
only where the contours are and listing heights the main map changed, and a
way across to JOSM.

**G1, spot heights are constraints.** R36 says a node carrying `ele` is a
constraint the same as a contour way. Nothing had ever read one, and the reason
turned out to be one line of configuration rather than a missing feature:
`osmconf.ini`'s `[points]` lists `ele` among its `unsignificant` keys, which is
GDAL's own default, and a node tagged with nothing else is then not reported in
the points layer at all. So `ele` moves into `[points] attributes` and out of
`unsignificant`, `collect` gathers the points into a `spot` layer beside
`contour`, and `rasterise` burns both.

**What it is worth, on four rings and nothing else.** Contours can only bracket
a summit - the ground inside the top ring is above it and below a ring nobody
drew - so the fill has nothing to aim at and leaves a plateau:

| | peak | cells at the peak | centre |
|---|---|---|---|
| rings alone | 175.0 m | 6,400 | 175.0 m |
| with a spot height at 240 | 240.0 m | 1 | 240.0 m |

That is R37 in two rows. The test asserts the pointedness as well as the
summit, because a test that only read the centre cell would pass on a spot
height burned into an otherwise flat plateau.

**The spot heights burn after the contours**, so one standing on a contour wins
the cell. A contour says the ground reaches this height somewhere along here; a
spot height says it is exactly this high at this point, and the point is the
more specific statement. It is also the case R37 exists for: a contour burned
over a summit flattens the thing the spot height is there to raise.

**The barrier measurement the phase asked for first.** `barrier_cells` widens a
constraint for the sight test, so a one-cell spot height becomes a five by five
occluder where a contour is a line and hardly notices. Measured on the same
hill, three placements - a spot on the summit, one standing between two rings
where rays have to pass it, and one outside every contour - **no cell loses its
reach in any of them**, and the summit one gains reach for the 1,257 cells of
the disc that can now see something. The fear was reasonable and the answer is
no.

Counting that required naming the classes rather than comparing them: 1 is
nothing in reach, 3 is a single level in sight, 0 is answered, and a first pass
at this read the numbers as a severity ranking and reported 1,256 cells getting
"worse" when what had happened was 1,257 cells getting better.

**A spot height beyond the contours stretches the envelope**, and that is now a
decision rather than an accident. `drawn_area` takes the convex hull of the
constraints raster per degree square and a spot height is in that raster, so
one placed outside grows the drawn area - 519,841 cells to 649,621 on this hill
- and the ground between gets filled. It follows from R36 reading a spot height
as a constraint *the same as a contour way*, since a contour way out there
would stretch the hull too. The alternative is coherent as well - the envelope
being the lines' alone, with spot heights constraining inside it and never
extending it, which isofill supports either way because a constraint outside
the mask still counts as evidence - and a test now says which one is in force
so that changing it is a decision someone makes. It was changed after G9 - see *The envelope
is the contours'*, below.

**The preview had to follow, which was not the plan.** G1 was to be the
pipeline alone. But `preview.Contours` burns its box from a layer of contours
after clearing the box to nodata, so a preview over a hilltop would have rubbed
the spot height out and handed the solve a raster the build would never have
produced - the hill flattening under the cursor until the exact rebuild. The
preview now carries the `spot` layer too, read-only, burned after the contours
in the same order the build uses. Editing a spot height is G2, and that layer
is where it will go.

**The burn order is ours and not GDAL's.** `rasterise` first passed both
layers in one `Rasterize` call with `layers=['contour', 'spot']`, which leaves
the order to whether GDAL iterates the list or the datasource - the
GeoPackage's internal layer order, possibly differently between versions. The
preview burns layer by layer in a Python loop, so it has no such doubt, and the
two paths disagreeing about which constraint wins a cell is the failure the
preview architecture exists to avoid. It is one call per layer now, in order.
Not the same mechanism at both ends - the build's first call creates the raster
and initialises it to nodata, the second adds to it, and the preview fills its
window by hand before burning either layer - but the same *order*, decided by
us in both, which is the part a cell's value turns on. That the second call
adds rather than starts again is the other half of it, and has a test of its
own: the contours still read what they read, and a spot height adds exactly one
constraint cell.

**The silent-loss guard extends to them, and warns rather than stops.** The
scanner behind `check_long_ways` already told an `ele` inside a way from one
outside it - it had to, or a spot height before a way made that way look tagged
- and threw the second count away. It now returns it, and `collect` says so
when a square holds `ele` outside its `way` elements and contributes no spot
height, which is the failure that cost liberian 81% of its constraint lines
silently. A
warning and not a refusal, because the count is of `ele` outside a *way* rather
than on a *node*: telling those apart means matching `<node` as well, and there
are two and a half million of those in the largest square, which is the whole
reason this scans rather than parses. A relation tagged `ele` would be counted
and is not a thing these squares hold - not yet: G3 grows the model to carry
them, and R26 flattens a water body by putting `ele` on one, so the false
alarm this tolerates becomes a case that actually arises. The cost of being
wrong is a line in a log rather than a zone build stopped, which was the right
call for one reason and stays the right call for the other.

**What it costs on deployment.** The golden square holds no such node, so the
committed reference surface is unmoved and `test_golden_surface` is
unaffected - though the golden *suite* is not untouched, since the scanner's
count is now a five-tuple and the test holding it to a parse of that same
square counts its node-level `ele` tags too, of which it has none. Both tests
read `S24E125_Los_Pizarrales.osm.xz`, and the scanner's one now asserts the
absence rather than assuming it - so a fixture that grew a spot height says so
there, loudly and by name, rather than in a reference surface moving under
somebody. Of the
squares checked out on this machine on 2026-10-01 exactly one carried one -
`gobras/N20E086`, a node at 225 m - so what a rebuild changed there was one
hilltop. That is a reading of a working tree on a day and not a property of
anything; what a zone costs is whatever its squares hold. Elsewhere it is whatever the
zones hold, and the change is a DEM rebuild rather than a packaging one: same
input files, no new dependency, no new data file.

**G2a, a spot height is an edit the preview can show.** G2 is the editor
editing them, and it splits where F5a and F5b split: what an edit *is* and how
the preview follows it, then the canvas. This is the first half. Nothing in the
editor places a spot height yet; everything underneath one is here.

**`Command.spots()`, beside `ways()`.** A command says which ways a view has to
redraw; it now also says which nodes may have stopped or started being
constraints. *May*, and the word is doing work: `MoveNode` does not know
whether the node it moves is a spot height, a vertex of a contour or neither,
and it answers from its own fields because it is asked before apply and after
undo alike. So it names the node and the driver asks the square - which is
exactly what `ways()` already makes the driver do with a way that may or may
not carry an elevation. The default is empty, because most commands are about
ways and the two that are not say so.

`AddNode` is new and is not `InsertNode`: one puts a vertex into a way, the
other is a node that belongs to nothing, which is the only kind of node that
means anything on its own. `SetNodeTags` is `SetTags` for a node, and is how a
node becomes a spot height or stops being one. `MoveNode`, `DeleteNode` and
`Compound` name their nodes; `InsertNode` and `SetTags` do not, and a test says
so rather than leaving it to the reader of a default.

**The preview's spot layer stops being read-only.** G1 put it there to keep the
preview and the build burning the same raster. It now takes `apply_spot` and
`remove_spot`, mirroring `apply` and `remove` down to keeping each feature's
FID - for the same reason, which is that within a layer the last feature to
touch a cell wins it, and a spot height moved or re-valued should land on the
side of a tie the build would have put it.

**And the driver follows a node the way it follows a way.** Three cases,
settled against the square rather than against the command: it carries an
elevation now, so put it in the layer and box it - and the cell it came from as
well, since a spot height moved leaves ground behind it; it carried one and
does not now, so take it out, box where it was, and ask for the wider cover
that a constraint taken away needs; or it never did, so do nothing and box
nothing, because a node with no elevation constrains nothing and boxing it
would solve ground the edit cannot have touched. An `ele` that is not a number
is the third case, not a constraint at zero - `ele=TBD` on a lake outlet and
`ele=tbd` on a peak are both real, and the build drops them.

**Held against a rebuild, which is the only claim worth making.** Placing,
moving and removing a spot height in the preview's layer, then burning a box
from it, gives cell for cell what a build of the square that edit describes
puts there. The placing case starts from a working set with no spot height in
it, which is the one a mapper is in the first time.

**One thing G1 got wrong and this corrects.** G1's `collect` comment said the
`spot` layer does not exist until some square contributes a spot height, and
its test was written to cover the append that creates it. Both translates make
their layer on the first square whatever that square holds, so an empty `spot`
layer is there from the start, exactly as an empty `contour` layer would be.
The test is kept - a later square appending to an existing empty layer is still
the path a zone build takes - and it says what it actually covers. The
preview's make-the-layer-on-demand branch is kept too, and now says what it is
for: a GeoPackage written before G1, which an editor started on an old working
directory can still be handed.

**G2b, the canvas.** The other half: a mapper can now see a spot height, put
one down, pick it up, move it and take it away.

**Drawn from z12 up**, which is not where they started. The first version drew
them at every zoom this layer draws at, index levels or not, on the argument
that a spot height is not a level - there is one of it - so hiding it with the
intermediate contours would hide the only thing that says how high a hill goes.
That is still true about *levels* and was the wrong conclusion about *zooms*: a
working set holds a spot height per hilltop, and at z8 to z11 they are a
scatter of dots over index contours too coarse to place them against. `ZOOM_SPOTS`
is 12, where a hill is a hill rather than a smudge.

**And picking follows painting**, with the rule in the layer rather than at the
call site so the two cannot drift. A click that selects something invisible is
worse than one that selects nothing, because the next keystroke goes somewhere
the mapper cannot see.

The marker is a ring in the elevation's own colour, sized in pixels rather than
scene units: it marks a point, and a marker that scales with the zoom is a dot
at z12 and a blot at z19. The value sits beside it from `ZOOM_LABELS`, where
the contour labels start.

**Picked before the contours.** It is a few pixels across and sits on ground a
contour runs through, so a click that could mean either means the small thing.
Shift still reaches the line, as it already did for a contour's nodes, and for
the same reason.

**`Selection.way` becomes optional**, which is the whole of what R36 costs the
selection: a node that is its own constraint rather than a vertex of something.
Every reader of it has to ask, and `Selection.spot` is the question. The one
place it changes behaviour rather than just guarding is undo: a contour's node
undone away leaves the contour selected with no node picked, where a spot
height undone away leaves nothing selected, because there is nothing left.

**The tool is `Z`**, under `Q` for select and `A` for draw. The tools are a
column under the left hand for the same reason the elevation keys are, and
there was a third row free beneath them.

**What it does not do: change the elevation of one that is already placed.**
The way to is to delete it and put another down. That is parity rather than a
gap - there is no action that re-tags a *contour* either, and the editor has
shipped three phases without one - but it is felt more here, because a spot
height's value is the whole of its content where a contour's line is most of
its. An action that re-tags whatever is selected would serve both and belongs
with the rest of phase 6's polish.

**And a button on the map**, under select and draw, because a hand on a map
looks for the tools on the map - which is what the phase 3 review said about
zoom and the mode beside it. The icon is a triangle with a dot in it, the
surveyor's mark for a measured height. Four were drawn and looked at: a dot
beside two short rules, meaning *a point with a value written next to it*,
reads as a dot beside an equals sign; a dot under an up arrow reads as *move
up*; a ringed crosshair reads as *aim*. The triangle says height without a
digit, and a digit at eighteen pixels says nothing. Looked at, because the
first one drawn passed every test and read as a musical note.

**The `ele` tag has to read back, and now says so.** The elevation goes into
the tag through `format_ele` and comes out through `float()` - in another
module, inside a `try` that reads a failure as *this is not a constraint*,
which is right for the `ele=TBD` a square really carries on a lake outlet. That
leniency is what would turn a change to `format_ele` into a spot height
silently not drawn and not pickable rather than into an error. `format_ele`
says what it owes its readers, and the round trip is held twice: over a few
hundred values in `tests/test_ladder.py`, and through the editor at 0, 12.5,
-3, 1234 and `0.1 + 0.2`.

**An elevation that is not a number, in the other sense.** The round trip
above is about a tag our own readers would *decline*; review found the hole on
the other side, a tag they **accept**. `float` reads `inf` and `nan` back
happily, so `parse_ele` returned them, and an infinite elevation reaches a
colour ramp, a ladder, a label and a rasteriser, each of which does something
different and silent with it. That is not new with spot heights - a contour
tagged `ele=inf` has always got through - but a spot height's whole content is
its number, and placing one is how the editor would write such a tag itself.

Refused at both ends now. `parse_ele` declines a non-finite value exactly as it
declines `tbd`, which is the one place a tag becomes a number for contours and
spot heights alike; and `format_ele` raises rather than write one, because the
elevation reaching it comes from a spin box, from arithmetic along the ladder,
and from a value picked up off whatever a square holds.

The two new readers stopped having their own copy of the rule as part of it:
`_project_spot` and the preview driver both call `parse_ele` now, where each
had its own `float()` in a `try`. Three spellings of *is this tag an
elevation* was two too many.

**One thing worth recording about the tests.** The first version of the
drawing test set the zoom inside its loop and the centre outside it, so each
step zoomed away from the spot height and found nothing drawn. It read as a
layer that stops drawing above z9. The test was wrong and the code was right,
which is worth saying because the opposite conclusion was one line away and
would have had me 'fixing' a paint that works.

**G3, the square carries relations.** R41. `read_square` skipped a relation
and `write_square` wrote none, so a square was nodes and ways; it is now nodes,
ways and relations, read in file order, written back in it, and minted from the
allocator that already took one counter across two namespaces and now takes it
across three.

`Member` is its own frozen record of type, ref and role, because all three are
data: a multipolygon's rings are told apart by the role, and an absent role is
written absent rather than as an empty string, which is what the file means.
Relations go last, as JOSM writes them - a member names a way by id, and
putting the ways first means a reader meets the reference after the thing it
refers to.

**The thing that was actually going to break is the split.** `split_long_ways`
cuts a way over two thousand nodes into pieces, the first keeping the id and
the rest taking fresh ones. A relation naming that way would have kept the
first piece and lost the rest - a lake's outer ring down to its first two
thousand nodes, a hole in the shape, written on save, and nothing said. Both
implementations of that rule mend it now: `_ReplaceWays` on the model replaces
the member with one per piece, in order and with the same role, keeping the
whole member list for the undo; and `danu/core/split_long_ways.py`, which
rewrites the XML textually on the server every night, does the same during its
single pass. It can, because a square writes its relations after its ways, so
the pieces are known by the time a member is read - and a file that does not
is refused rather than half mended. Checked as *no way after a relation*: the
first version asked whether a relation came before the first way, which a file
that interleaves them walks straight past, and interleaved is exactly what a
hand-edited or third-party file does.

The test that holds the two implementations together already compared them way
for way. It compares them relation for relation now, by shape rather than by
id: the two mint their fresh ids from different counters, which is why every
comparison in that test was of sequence and not of identity in the first place.
Writing it the obvious way - member refs equal on both sides - failed, and
failed for the right reason.

**And the build does not notice.** Nothing reads a relation yet; `collect`
gathers lines and points. A square that grows one has to build exactly as it
did before, which is not a given: GDAL's OSM driver assembles multipolygons
into a layer of their own, and a driver that dropped member ways from `lines`
while doing it would take a contour out of the constraints for no reason the
file shows. It does not, and there is a golden test saying so rather than an
assumption.

**What G3 does not do** is let anything *edit* a relation - no tool, no
command, no selection. A square round-trips one faithfully and the split keeps
it whole; creating and changing them is G4's business, where the import is what
produces them.

**G4a, what an import is.** The mechanics, without the editor: the query, the
fetch, the filter and which square each feature belongs to. Nothing writes a
square yet - that is G4b, where an import becomes one undoable step.

**It asks for the working set's bounds.** Not the centre square: a river is
graded along its course and a lake flattened across its surface, and both are
cut short by asking a degree at a time. Not the view, which moves.

**It keeps `natural`, `water`, `waterway`, `name` and `ele`, and nothing
else.** A square is somebody's file, and an import that drags in `source`,
`wikidata` and a decade of someone's tagging is harder to reconcile and harder
to read. The tags come out in the order `KEEP` names them, so that two imports
of one feature write the same line and a diff of two versions of a square is
worth reading.

`waterway` is in that list and was not in the sentence that set it, which said
`natural=water`, `water=*`, `name=*` and `ele`. It is here because R27 -
*flowing water is never flattened* - cannot be honoured by a square that
cannot tell a river from a lake, and R25 grades a river along its course.
Dropping it would import rivers as untagged lines and leave G6 and G7 unable
to do the thing they are for. Written down rather than slipped in, because it
is a widening of what was asked.

**A feature goes whole into one square**, the one holding its anchor - a way's
first node, a relation's first member that resolves to one - and its nodes go
with it even where they fall in a neighbour. Whole rather than clipped at the
boundary, for two reasons that are the same reason: a clipped river is two
ways with two ids and the next import has nothing to match the original
against, which is R40 and the whole of G5; and a clipped ring is not a ring,
so cutting a lake at a degree line turns an island into a peninsula.

**Relations are placed before ways**, and a way that is a member goes where
its relation goes rather than where its own first node falls. Otherwise a
lake's outer ring is placed twice - once on its own account and once as a
member - and a square two degrees away holds half its shape.

That rule had a test which passed without it. For a relation of one way
member the two anchors cannot differ, because the relation's anchor *is* that
way's first node: the fixture had to grow a node member in another square
before the test could tell the rule from its absence. Found by taking the rule
out and watching the test go on passing, which happened twice in this file -
the nested-relation test had the same shape and the same fault.

**Relations nest, which review caught and the first version dropped.** A
multipolygon's outer may itself be a relation, a shape OSM really holds; with
only way and node members handled it imported as a shape with nothing in it.
Three things make that work: `_put` follows a relation member, `_outermost_first`
places a relation that nothing names before one that is named - or a child is
placed on its own account first and then again by its parent, in two squares -
and a `seen` set stops a relation that names itself, directly or round a ring
of others, from walking for ever. Bad data rather than a shape, but bad data
is what a public API returns.

**Only a relation that was placed claims anything.** One anchored outside the
set is dropped, and a member way of it that *is* inside has to be left for the
standalone pass; claiming on behalf of a relation that never landed would have
the way belong to nothing and vanish.

**Nothing reaches the network.** The fetch takes its opener as an argument,
as the tile and territory fetchers take theirs, and every test here hands it
one.

**Two things review asked for, one of which I could not reproduce.** The
anchor's cycle guard is now the recursion path rather than the whole walk -
added on the way in, discarded on the way out - which was asked for on the
argument that an accumulating set would mark an inner relation seen on a
branch that found nothing and then refuse a later branch that needed it. I
could not build that case, and it cannot exist: whether a relation resolves
depends on what it can reach and not on how it was reached, so a second visit
returns what the first did. The path-scoped shape is kept because it is the
right one and costs nothing, and the docstring says it is not a fix for a bug
anyone has seen. The test written for it was dropped, because it did not
distinguish the two.

The other was the claim that an imported positive id cannot collide with one a
mapper draws. It is true - `IdAllocator.include` takes `min([0, *ids])`, so a
positive id never moves the counter - and it was asserted rather than shown,
which for the thing the whole identity story rests on is not good enough. It
has a test now.

**And one for G4b.** `place` deliberately files a feature's nodes under the
square the *feature* is in, which for a river crossing a degree line is not
the square some of those nodes are in. That is the point - a feature stays
whole and keeps its id - and it means G4b has to write a bucket into the
square it is filed under rather than sorting the nodes by where they fall.
`write_square` writes a node where it is, so the file is right either way;
what would be wrong is a river split across two files by a writer being
clever.

**The query, tuned.** Three changes, all from reading it rather than running
it. The box moves into the settings as `[bbox:...]`, where every statement
inherits it, instead of being written out on each - the same query, written
once. The waterways become two exact matches rather than one regex, because a
tag value is an index lookup where a pattern is a test run over what the index
returned. And the timeout comes down from the batch grading's 900 seconds to
60: a quarter hour at 3am is nothing and an editor is somebody sitting there.
The read waits 75, a little longer than the server's own limit, so a timeout
comes back as Overpass saying so with its reason rather than as us cutting the
connection and guessing.

`>>` stays, and that is the one place this costs anything. `recurse.cc` has
`DOWN` collecting a relation's member nodes, its member ways and those ways'
nodes, and `DOWN_REL` doing the same after a `relations_loop` over member
*relations*. Under `>` a multipolygon whose outer is itself a relation arrives
as a member id with nothing behind it - a feature without its geometry, which
is not something a square can hold, and which `place` has code to follow.
Settled from the Overpass checkout rather than from memory.

**Measured, against the real server.** Three variants over the gobras 3x3
(86..89 E, 19..22 N), then the whole import end to end.

| | fetch | payload | ways | nodes |
|---|---|---|---|---|
| river + stream + bodies | 0.7 s | 12.94 MB | 4,446 | 147,439 |
| the same with `way["waterway"]` | 0.6 s | 14.50 MB | 5,415 | 164,701 |
| river + stream + riverbank + bodies | 0.7 s | 13.89 MB | 4,561 | 158,633 |

**`way["waterway"]` was tried and is not kept.** It brings 969 more ways: 467
drains, 280 ditches, 44 canals, 32 docks, 24 dams, 5 weirs, two lock gates, a
boatyard and a fish pass. None of them is graded by anything - the batch
grader reads rivers and streams as lines and has done since it was written -
so each would sit in somebody's square and be reconciled on every re-import. A
dam and a weir are lines *across* water; a ditch graded as a valley floor is a
dug channel read as terrain. R23 names the scope and it is rivers, streams and
water bodies.

**`waterway=riverbank` is kept, and finding it is why the experiment was worth
running.** Deprecated in favour of `natural=water` + `water=river`, and the
data has not caught up: 115 of them over this box, 114 closed, and **not one
also carrying `natural=water`**. Without it the river *surfaces* are missed
entirely - 11,835 nodes of them - which is a gap and not a tidiness question.
It turned up in the batch grader's own `FLOWING` list and nowhere in the
query.

**`>` and `>>` returned byte-identical answers.** There is no water relation
inside another water relation anywhere in this box, so the nested-relation
handling in `place` currently exercises nothing in this data. `>>` stays
because it costs nothing here and the shape it covers is real elsewhere, but
the honest state of it is untested-in-anger.

**Does a global `[bbox:]` bound the recurse?** Review said it might, and
called it the one thing to settle before merge - rightly, because a bounded
recurse would hand a square a river with its far bank missing, and the whole
argument for `>>` is that a feature's geometry has to come with it. Run both
ways over the same box:

| | nodes | ways | relations | nodes outside the box |
|---|---|---|---|---|
| box on each statement | 158,633 | 4,561 | 112 | 1,535 |
| `[bbox:]` in the settings | 158,633 | 4,561 | 112 | 1,535 |

Identical id for id, and the second column is the one that answers it: 1,535
nodes beyond the bounding box came back either way, across the 39 ways that
cross it. The two files differ by one line, which is the `<bounds>` element
the global form echoes. The setting reaches the selection statements and not
the recurse.

**And the thing G4b needs.** End to end, on a warm server:

| | |
|---|---|
| fetch | 0.72 s, 13.89 MB |
| parse | 0.52 s, 158,633 nodes into 4,673 features |
| place | 0.04 s |

About one and a third seconds, which is twenty-six times the frame budget and
a fortieth of what the batch grading's timeout was written for. It wants a
worker, as the build and the preview solve do; it does not want a progress
dialogue. One measurement on a quiet server with a warm cache, which is why
the 60 second timeout is there.

Two things the numbers said that the plan had not. **Seventy per cent of the
import lands in one square** - N20E086 takes 3,277 of the 4,673 features - so
"an import is one undoable step" is mostly one square's step. And **features
land in squares that have no file**: N19E086 and N19E087 are not present in
this set and are given 261 and 94 features between them. Whether an import may
bring a square into being, when R5 has blank templates created deliberately,
is a question for G4b and not one the import gets to answer by writing a file.

**G4b, an import is one undoable step.** `ImportWater` writes one import's
features into one square and takes them all back. R40 asks for that in as many
words, and the reason is not tidiness: an import writes hundreds of features at
once over somebody's file, so the answer to a bad one has to be Ctrl+Z and not
an afternoon.

What it writes is what it is given. Deciding what to write when the square
already holds a feature of that id is reconciliation, which is G5; this records
whatever was there and puts it back on the undo, so a second import replaces
and takes itself back exactly - the floor G5 builds on rather than the rule it
will apply.

Its fields are `new_nodes`, `new_ways`, `new_relations` and not the obvious
names, because a dataclass field called `ways` **shadows the `ways()` every
command owes its caller**: the instance attribute wins the lookup and
`cmd.ways(square)` becomes an attempt to call a dict. Written the obvious way
first, and ruff said nothing - the clue was a `noqa: F811` I had added to quiet
the redefinition without asking what it was telling me.

**Bringing a square into being needs nothing.** #87 settled that an import may,
and `save_square` already frames a square that is not present, writes it and
marks it so - the same path a mapper's first contour in a blank square takes.
The import puts features into the in-memory `Square`; the save does the rest.

**R42, measured first.** `has_constraints` now takes an elevation, a coastline
or water, where before it took an `ele` tag and nothing else. Three things the
measurement said that the decision could not:

The widening changes less than it looks. A square whose water carries an
elevation was already caught by the `ele` scan - which is why coastline-only
squares have always counted, a coastline being tagged `ele=0` - and one whose
water carries none contributes no ground anyway, because `collect` gathers
lines with an `ele` and nothing else. What it stops is such a square being read
as a blank template, which is what it is not.

The cost I predicted did not appear. A water-only square outside the zone's
current bounding box would enlarge the raster, and the two squares an import of
the gobras set would create are at lat 19, which looked like a third more
raster - except the real zone already spans 86..90 by 18..22 because of
`N18E089`, so they fall inside it and the grid does not move at all. Measured
rather than asserted, and the assertion was wrong.

And the pair is matched either way round, with anything between, as long as
both halves are inside the one tag element. The first version wanted them
adjacent and `k` first, which is what JOSM writes and what `write_square`
writes - and this file is read from wherever a mapper got it, so a reversed or
separated pair would have gone unseen and a water-only square been read as a
blank template. `[^>]` is what keeps the two halves in one tag: allowed to run
past it, `natural=wood` followed by `landuse=water` answers yes.

The pair match needed a wider window than the scan had. `k='natural'
v='water'` is twenty-one bytes where the longest token before was ten, and the
tail kept was the last sixteen bytes *of the block just read* - so a chunk
smaller than the token leaves the window shorter than the thing being looked
for, and a pair spanning three reads is never whole in any one of them. It is a
rolling tail now. Written the old way the test fails at chunk sizes 8 to 11 and
15 and passes everywhere else, which is the kind of bug that waits for a file
of an awkward size.

**And three the review was right about, after one it was not.** `apply`
re-snapshotting `before` on every call reads as losing the original on a redo.
It does not - the undo puts the square back before the redo snapshots it, so
the second snapshot equals the first - and the test walks that cycle three
times rather than arguing about it. But the invariant was the caller's and not
the command's: applied twice with no undo between, a second snapshot records
the import and the original is gone. `before` is captured once now, and a test
applies it twice.

`spots()` named every node it imported, and the driver walks that list on the
UI thread. A river network is 158,633 vertices on the gobras set; each one
would have been looked up, read for an `ele` it does not have, and dropped -
a hundred and fifty thousand no-ops between two keystrokes. It names the nodes
that carry an elevation, which it can do because unlike `MoveNode` it holds
the nodes rather than their ids. That is the rare node an import brings that
is a constraint and not geometry: a named spring on a river line.

And the coastline claim was stated as if it were about OSM. It is about *these
files*: a coastline in the gobras squares carries `ele=0` as well as
`natural=coastline`, checked rather than assumed, which is why coastline-only
squares have always counted under the `ele` scan alone. A coastline from
anywhere else carries no elevation, so the coastline branch of the pair match
is not the redundancy it looked - it is what catches one drawn elsewhere, or
by a mapper who did not add the zero.

**G4c, the editor does it.** Ctrl+I, a worker, one step on the history, and
water on the canvas.

**A step can span squares now, which is what R40 needed.** `SetUndoStack` kept
one `(square, command)` per entry, and an import of a working set lands in up
to nine files at once; one Ctrl+Z had to take all of them. An entry is a
*list* of pairs - `do_across` puts them on together, `undo_across` takes them
off in reverse, and `do`/`undo`/`redo` are the one-pair case of each. `dirty`
counts a step once for each square it names, which is what offers every
touched file to the save.

**The importer is the builder's queue with a different job.** Newest wins: a
mapper who presses import twice gets one import. The one already out cannot be
stopped - `urlopen` is a blocking read with no cancellation hook - so it
finishes and its answer is dropped by serial, which costs a few seconds of
somebody else's bandwidth and no correctness.

**Water is drawn under the contours**, in one colour rather than the ramp's,
because none of it has an elevation to take a colour from until G6 - a river
is where the valley floor is and not how high it is. Under, because it is the
context a contour is drawn against and not the work.

**And a lake nearly drew as nothing.** A multipolygon's rings carry no tagging
of their own; the relation holds it. A layer that asked the way alone would
keep 1,434 tagged `natural=water` ways and silently drop every ring of the 112
relations - which on this data is most of the lakes. `_project` takes the
square's water-relation members as an argument, gathered once per square
rather than searched per way: 112 relations against four thousand ways is the
difference between a lookup and a scan.

The test for that failed first for a better reason than the one it was written
for. `_project` returns None for a way that is neither contour, coastline nor
tagged water, so an untagged ring never became a geometry at all and the later
"is it a member" check had nothing to ask about. The decision belongs in the
projection, where both the open path and the edit path go through it, and not
in the two callers afterwards.

**Caught during the work, not in it.** Three `str.replace` calls were written
without asserting their anchor, against a file whose anchors were on the parked
`viewport-first` branch rather than on main - so they did nothing, and
`ruff --fix` then tidied away the imports for code that had never landed. The
menu entry appeared and the method behind it did not. It was redone with
`assert old in s` and the branch carries the mended version; the note is here
because asserting the anchor is the difference between a failed edit and a
silent one, and this file has said so since the splice that deleted two tests.

**What the two reviews changed.** Four of their findings were real and three
were worth the change anyway.

The real one was the working set. `_water_imported` read `self.working_set`,
which is the set open when the fetch *returns* and not the one whose names
chose the squares. The names of two grids can match and the `Square` objects
behind them cannot, so moving in that second and a half put the features into
squares nobody asked about, silently. The answer carries its set out with it
now and the window refuses one that is no longer open. `started` carries it
too, for the same reason one step down: a queued request begins when the one
before it answers, so the status line could name bounds nobody was fetching.

`self.water` was initialised in `set_working_set` and not in `__init__`, which
`_paint_water` reads to decide there is none - a layer painted before it had a
set raised `AttributeError`. The `spots` dict had always been in `__init__`;
this was the odd member out, and the test that catches it builds a bare layer
and renders it.

`do_across([])` went on the history. The Ctrl+Z that reached it popped the
empty step, undid nothing, and answered `None` - which every caller reads as
"the history is empty" - so the keypress was swallowed and the edit before it
stayed done. Nothing is not a step.

The predicates disagreed. `_is_water` took any `waterway` on a way;
`_water_members` took only `natural=water` on a relation. The import cannot
produce the difference, because the query asks for `relation["natural"="water"]`
and nothing else, but a `type=waterway` relation can be drawn or already be in
a square, and its members carry no tagging of their own exactly as a lake's
rings do. Both now call one `_water_tags`, so they cannot answer differently.

The tooltips named keys rather than bindings - `(Q)`, `(A)`, `(Z)`, `(Ctrl+I)`
written out, while every one of those four is in `DEFAULT_KEYS` and reboundable
from the settings. `MapControls` takes the settings and builds the tooltip from
`key(action)`.

The rest of the second review was the diff read without the files around it:
`ImportWater`, `dirty_squares` and `Water.__len__` were all reported as
possibly missing and all three are on the branch.

## Water drawn as water

Two things, taken together because the first is what the second needs before
G5 lands.

**One forward path.** `_water_imported` wrote out `history.do_across`, the two
refreshes and the two signals - the same lines as `_history_move` minus
`_after_history_move`. Two review rounds pointed at the duplication and I
filed it as deliberate twice. It was harmless only because an import adds:
nothing under the selection could vanish, so there was nothing to clear. G5's
reconciliation replaces superseded features, which is a delete, and then the
forward path would leave a selection pointing at a way no longer in the square
while undoing the same step cleared it. `EditController.do_across` is the one
entry point now, and the test deletes the selected way forward to prove the
ask is made.

**Filled bodies.** A lake drawn as an outline reads as a very round contour,
which is the one thing the water layer exists to stop. So the bodies are
filled, and every water way is still outlined over the top - two passes,
because they say different things: the fill says *inside*, the edge says
*shore*, and where the wash is faint the edge is what a mapper draws against.

The fill is per *relation*, not per ring. An island in a lake is an inner ring
and filling each ring on its own paints the island solid - the one case
relations were grown for in the first place. All of a relation's rings go in
one `QPainterPath` with an odd-even fill, and the hole falls out of the
geometry rather than out of a role we would have to trust.

Which means the rings have to be stitched back together first, and that is
`danu/core/rings.py`: a lake's boundary is a dozen ways in whatever order the
relation lists them and whatever direction each was drawn, so the chaining is
greedy and takes a piece off the pile when either of its ends meets either end
of the chain. It is core rather than ui because it is topology and the `tests`
job can run it without Qt.

Two things keep the stitch from depending on the order the members arrive in,
and the local review found both. A piece that is already a ring is lifted out
first and kept whole: spliced into an open chain it grafts a loop onto a line
and makes a shape that is in neither, and on the real gobras import that was
one lake drawn wrong - the relation fills went from 92 to 93 when it was
fixed. And the rest are sorted by their own node ids, so where a node is
shared by more than two members and the greedy choice is genuinely ambiguous,
it still falls the same way every time. The editor and the server read the
same relation and have to fill the same shape; "whichever order the members
happened to be listed in" does not give that.

What does not close is not filled. A square holds its own degree, so a lake
crossing the edge arrives cut, and those pieces chain into an open line. It
keeps its outline and gets no fill. Closing it would draw a shore along the
square edge that nobody mapped.

The gobras 3x3 does not exercise that, and an earlier draft of this paragraph
said it did. Of the 112 relations in the Overpass answer, 19 are placed into
N19E086, which the set does not hold, so they are never drawn; the other 93
land in present squares and all 93 stitch. Nothing in this box fails to close.
The count here was 92 before the closed-member lift, and the one it recovered
is the only evidence this data gives: the straddling case is covered by tests
rather than by the import.

**The cost, measured.** Painting: +2.2 ms at z10, +0.5 ms at z13 and z15, on
773 fills drawn of 2,072 - the per-piece rectangle cull was already there and
the fills use it. Opening: 65 ms of the 579 ms `set_working_set`, which is on
a worker.

Editing was the one that needed fixing. Rebuilding the square's fills on every
water edit cost **50.7 ms** on N20E086, which holds seventy per cent of the
box's water - a whole frame, on the UI thread, which is exactly the cost phase
4 was spent taking out of `refresh`. A way can only change its own fill and
the fills of the relations that name it, so only those are rebuilt: **0.5 ms**,
and finding which relations name it is a walk of 112 relations rather than of
four thousand ways.

**What the PR review changed.** Three, and all three are about a fill that
stops being true rather than one that never was.

A ring missing a node was filled across the gap. `_project` allows a way in a
square whose nodes are not all in it, and draws the part it knows, which is
right for a line - but a line may stop short where a shape may not, and
joining the two sides of a missing node draws a shore nobody mapped. It is the
straddling case by another road, and gets the same answer: outline, no fill.
`_ring_path` now wants every ref placed, not merely four of them. On the real
import it costs nothing - 2,073 fills before and after - which is the
reassuring result, because it means the invariant usually holds and the guard
is for when it does not.

A relation that stopped *naming* a ring kept the ring. The rebuild was keyed on
"a changed way is a member of this relation", and a relation that loses its
outer ring names no changed way at all. That is exactly what G5 does -
reconciliation rewrites member lists - so the fill a relation was built from is
remembered and compared, and a relation whose members moved is redone whatever
the changed ids say. The first attempt at a test for this passed without the
fix, because the edit it made happened to name the new member; the one that
bites reports a river nearby and nothing else.

And `_add_water_fills(square, members=frozenset())` had a default that was a
lie: called without `members`, every ring of every relation gets a second fill
of its own, the one thing the docstring warns against. It is required now.

The review also asked for the ordering test to compare rings rather than node
sets - two stitchings can group the same nodes in a different order, and the
order is the shape - so it compares them up to rotation and reversal.

**The second review: one real, one that dissolved.**

The real one was a guard that made its own check unreachable. `refresh` only
called `_refresh_water_fills` when one of the changed ways already had a fill
or a line - and the one thing in there that an *ordinary* edit can have broken
is a relation's member list, which names no changed way at all. So the
staleness check added in the round before could never fire on the only path
where it was the only thing that could. The guard is gone. It costs 0.25 ms on
N20E086, six thousand ways and seventy-eight relations, which against the 8 ms
an edit has is worth paying to make a check true rather than decorative. The
test that pins it edits a contour and nothing else.

The second dissolved when the test for it was written, which is the useful
thing about writing the test first. The claim was that a closed way which is a
member of a relation the square cannot stitch loses its fill: skipped by
`_way_fill` for being a member, and not drawn by the relation because the
relation drew nothing. But a closed member *is* a ring - `closed_rings` lifts
it out whatever happens to the cut pieces around it - so the relation always
has a path and the member's ring is in it. The test written to show the gap
showed the lake filled, and is kept saying so, with the cut piece beside it
getting an outline and no fill.

**The water was the ramp's blue.** Reported from the running editor, on
N20E086, as "contours are getting drawn as water" - and the fills were
innocent: the ten largest on that square are the Bosco River, Lake Kinser and
seven `waterway=riverbank`, all correctly tagged. What was wrong was the
colour. Contour lines take theirs from the hypsometric ramp, and spectral
starts at (43, 131, 186) and walks through teal into green, so a 40 m contour
sat 18 units in RGB from the water's (70, 130, 190) and everything under 80 m
within 33. Eighteen units is the same line. On a coastal square almost every
contour is under 80 m, so the whole sheet read as drainage.

Water is (20, 70, 140) now, 80 units clear of the nearest colour the ramp can
make at any elevation in the square. It had to come out of the darkness and
not the hue: the ramp spends its first two hundred metres walking from blue to
green, so there is no free hue down there, only a free value. The test asserts
the distance against the ramp rather than against a literal, so changing the
ramp breaks the test rather than the map.

Two lessons, and the second is the one worth keeping. The first is that a
colour chosen against a white page is not chosen until it has been put next to
everything else that is drawn. The second is that I had seen this myself, in
the z15 render made while settling the fill alphas, and set it aside as a
follow-up to raise rather than a fault to fix. It was in front of me and it
was this change's business.

**The water pass filled the contours.** Reported from the editor on N20E086,
a square that had never seen an import, with the surface at zero opacity: the
whole terrain drawn in water.

```python
painter.setPen(Qt.PenStyle.NoPen)
painter.setBrush(WATER_FILL)      # set before anything is known about there being any
for piece in self.water_fills.values(): ...
if not self.water:
    return                        # and left on the painter
```

The contour pass below sets a pen per level and no brush. It always relied on
`_paint_water` leaving `NoBrush` behind, which the version before this change
did - it returned before touching either when there was no water, and ended
with `setBrush(NoBrush)` when there was. The fill pass broke that silently: on
a square with no water it sets the brush, draws nothing, returns early, and
every closed contour is then filled with it.

Fixed at both ends, because the fault was the implicit dependency and not the
one line. `_paint_water` wraps itself in `save`/`restore`, so it cannot leak
whatever it does; and `paint` sets `NoBrush` before the contour loop, so that
pass says what it needs instead of inheriting it.

The lesson is not about brushes. The counter said `fills drawn 0`, which was
true - no fill was drawn, the brush did the filling - and I offered that
number to the mapper as evidence that nothing was filled, twice, without
opening the image it came from. A rendering fault is settled by looking at the
rendering. This file has said so since the pass-2 streaks, and the rule has
now caught me from the other side: there, a statistic hid a fault that was
obvious on sight; here, a counter did. The test that pins this reads a pixel
inside a contour ring, and the second one hands the pass a magenta brush and
requires it back.

## G5a, the merge rule

R40's split of ownership, in `danu/core/reconcile.py`: upstream owns where the
water is - refs, node positions, members, and the tags it is the authority for
(`natural`, `water`, `waterway`, `name`, now `overpass.UPSTREAM_OWNS`). The
mapper owns how high it is - `ele`, and any tag outside that set, since nothing
else would have put one on an imported feature. Upstream's `ele` fills in only
where the mapper has set none.

Identity is free. An import lands under the upstream OSM ids, so a second
import names exactly the ids the first wrote. On the gobras squares a first
import overlaps nothing they hold - no way, no node, no node a contour uses -
and a second overlaps everything.

Before this, a second import overwrote a held feature whole. It took itself
back exactly, which is what G4b set out to prove, and it threw away every
elevation set since the first import, which is the fault G5 exists for.

`ImportWater.upstream_owns` has no default. It is the line between the two
owners, and an import that did not say where it fell would be choosing
silently. The merge is worked out when the step is applied, against the square
as it stands; a redo after an undo works it out again against the square the
undo put back, which is the same square, so the same answer.

What the merge does beyond the features it names:

- **Vertices a re-route left behind** - named by the held way, not by
  upstream's - are removed when untagged and named by nothing else in the
  square. Tagged, they stay: a node with an `ele` is a spot height somebody
  placed.
- **A node a contour shares with a river moves with the river**, and the
  contour is reported in `moved` so it is redrawn. `ways()` and `spots()` keep
  answering after an undo, because the driver asks them then to know what moved
  back. None of the gobras data does this yet; G7's burn will.
- **Merged objects are new.** The undo holds the square's own, and one altered
  in place would come back altered.

Measured on N20E086, seventy per cent of the box's water: a first import 32 ms
for 3,199 ways, 78 relations and 96,251 nodes. Then forty river levels set, ten
lake levels, twenty-five vertices nudged by hand, and a second import: 89 ms,
40/40 and 10/10 levels kept, 25/25 vertices back where upstream has them, and
an undo of 11 ms that restores the square exactly. Nearly all of a second
import's vertices carry no tags on either side and are written as upstream's
own objects rather than new ones saying the same thing; that fast path is most
of why 96,251 comparisons cost under a tenth of a second.

Ten mutations of the rule were run against the seventeen tests and every one
failed at least one: overwriting whole, merging in place, removing nothing,
removing tagged vertices, ignoring a contour's hold on a vertex, not reporting
moved contours, letting local `name` win, writing the mapper's tags first,
forgetting what to redraw on undo, and letting upstream's `ele` win.

## G5b, gone from upstream

R40's other half: *a feature gone from upstream is reported rather than
deleted.* `danu/water/gone.py` compares what the set holds against the
answer and decides nothing; G5c gives the report a dock.

A held feature is gone when the answer does not name it **and the query would
have**. That second test is `overpass.asked_for`, the query's own selection
said a second time, and a test holds the two together by reading the
selectors out of `query()`. Without it every contour and coastline would be
reported missing on every import. Re-importing the unchanged gobras answer
reports nothing across 11,070 held features.

Absence then means deleted upstream, or retagged out of what the query asks
for (a river become a drain). The report says neither, because it cannot tell
which.

Three limits on what counts:

- **Positive ids only.** A negative id was allocated in the editor for
  something the mapper drew. It was never upstream, so it cannot have left.
- **A way a held lake relation names counts, tagged or not.** A ring carries
  no tags of its own. When upstream redraws it under a new id the relation
  comes back naming the new one, and the old way is left as an untagged line
  that nothing names. So the comparison runs *before* the import is applied,
  while the held relation still names it. Computed after, the case is
  invisible; the test that pins this was written after a first mutation that
  only emptied the report, which proved nothing about the order.
- **The whole answer, not the square's share of it.** Placement is per
  square and identity is not. A feature placed next door is not gone.

**An answer that says it is incomplete is refused.** Overpass sends what it
had, with an HTTP 200 and a `<remark>` saying *runtime error*. `parse`
ignored it, which was harmless to the merge and would not have been harmless
here: absence from a truncated answer reads as deletion. `IncompleteAnswer`
is an `OSError`, so it fails the import exactly as a network error does.

**A held feature goes back where it is held.** `place` took a feature's
square from its anchor, a way's first node. Upstream redrawing a river from
its other end moves the anchor across a degree line without the river moving
at all. The new copy would then land in the neighbour, without the elevation
set on the held one, while the held one stayed put: one id, two files, which
is the duplication R40 forbids. `held_by` snapshots which square holds each
id on the UI thread when the import starts, and the worker places against
that snapshot rather than walking dictionaries a mapper may be editing.

Measured on the gobras set after a real import: `held_by` and `gone` each
take 1.0 ms on the UI thread over 11,070 held features. Five rivers and a lake
deleted from the answer are reported as exactly those six, by name. Deleting
the lake realistically, so that its two untagged rings leave the answer with
it, reports the relation and both rings.

Eleven mutations, each failing at least one test: ignoring the remark,
refusing any remark, placing by anchor, an empty snapshot, counting any tag as
asked for, counting negative ids, losing the ring rule, deleting instead of
reporting, comparing after the import was applied - and, against the selector
test once the local review had it read the whole union, a selector in another
syntax and one `asked_for` does not know.

## G5c, the dock

R40's report where a mapper can work through it. A list, not a status line,
which could only count, and not a dialog, which is dismissed and gone. The
features want looking at one at a time, and the list outlives the moment the
import finished. It is a tab beside the Surface panel, hidden until an import
finds something gone and raised when one does. Its toggle is under Edit,
beside Import water. Opening another set clears it, because the report names
squares of the set it was made against.

**Choosing a row selects the feature as the map would** and fits the view to
it. What follows is the editor's own: Shift+Delete removes it, Ctrl+Z puts it
back, and keeping a feature means doing nothing. A deleted row stays, struck
through, and comes back on an undo. A list that rearranged itself while the
mapper worked down it would lose their place.

**A lake's rings are listed under the lake** when the lake is gone too;
`Gone.of` says which relation names a ring. A ring whose lake is still
upstream - one upstream replaced under a new id - has nothing to sit under,
and stands on its own.

**A relation can be selected now**, and that was the real work. A lake is a
relation, not one of its rings, and deleting it has to mean the lake. Without
this a gone lake could be looked at but never removed, and would be reported
again on every import. `Selection.relation` is set only from the dock: a
click lands on a line, and which of the relations naming that line was meant
is not something a click says. Four readers of a selection needed to know
about it:

- `_after_history_move` clears it when an undo takes the relation, as it
  already did for a way.
- `delete_way` used to answer "that is a spot height".
- `delete_selected` used to reach `sel.way.id` and raise.
- The overlay used to draw nothing. It now haloes every held member way,
  without per-node marks, since nothing here edits a relation's vertices.

**`edits.delete_relation` is what deleting a lake means**: the relation, plus
the member ways that are nothing without it, as one step. An untagged ring
nothing else names goes with it; left behind, it would be exactly the junk
G5b reports on the next import. A tagged ring is a feature in its own right,
and a ring another relation names - a lake sharing a shore with a riverbank -
still has a use. Both stay. `DeleteRelation.ways()` names the members,
because they were drawn as water only because the relation said so, and the
layer has to look at them again.

The pixel test for the relation halo first said the lake was not drawn. The
image showed it plainly drawn: the halo is orange at alpha 140, which over
the map's grey comes out (246, 183, 106), and the test's guess had excluded a
blue of 106. The threshold is now from that measurement, and the test still
fails with the halo removed.

Walked through on the gobras set with the window: a first import, then an
answer with a named lake (and so its two untagged rings) and two named rivers
deleted upstream. The dock opened with the lake, its two rings nested, and
the two rivers. Choosing the lake fitted the view to it, haloed - the Pool of
the Nation, a reflecting pool with an island, still drawn with its hole.
Shift+Delete gave `deleted "Pool of the Nation" and its 2 rings` and struck
all three rows. Ctrl+Z put all three back. The second import took 355 ms on
the UI thread across the set, the merge and the layer's refresh together:
once per import, a pause rather than a stall.

Eleven mutations, each failing at least one test: deleting the relation
without its rings, taking a tagged ring, taking a shared ring, not naming the
members for redraw, Delete reaching `sel.way.id`, a selection outliving its
relation, no strike-through, a flat list, not raising the dock, a report kept
across sets, and choosing a row without bringing it into view.

## G6a, select water and set a level by hand

R24 by hand. Until this the editor could import water but not give it a
level, so G5a's protection of a mapper's levels had nothing to protect.

**What a click on water selects.** Selection takes **the nearer of a contour
and a water way**. A river runs down the valley a contour bends round, so
contour-first would leave it unselectable at every zoom that shows both. A
test puts a contour three pixels from a river and clicks each.

- A **lake's ring** selects the lake: the relation, when exactly one water
  relation names that ring. The level belongs to the relation, and the ring
  is untagged.
- A **vertex of a waterway** selects that point, because a river's level
  lives there (decision 1 of G6): a river descends, and one number on the
  way could not say so.
- **Shift** selects the whole line, as it does for a contour.

Water has its own `pick_water`, kept out of the segment arrays that `pick`
shares with the crossing checks. In those arrays, every contour drawn across
a river would have been a refused crossing. Measured on the gobras set: 0.7 ms
a click over 4,270 water ways.

**Setting a level** is **L**, or *Edit > Set the level of the water*, and
uses the active elevation:

- a lake's goes on its relation (`SetRelationTags`, new);
- a pond drawn as one closed way takes it on the way;
- a river takes it at the selected vertex (`SetNodeTags`).

A river selected whole is asked for a point. A river area (a `riverbank`, or
`natural=water` + `water=river`) is refused: R27 says flowing water is never
held flat, and one level is exactly that. Flattening the Bosco River's area
at one level once put the whole of it at its mouth's height. What flows is
`overpass.FLOWING`, moved there from `water/constraints.py` (which imports
GDAL) so that the editor and the batch grader share one list.

**Upstream owns the shape, the mapper owns the height.**

- A river's vertex is never dragged: G5a puts it back on the next import, so
  a drag would be an edit that does not last.
- For the same reason, **Delete on a river's point removes its level, not the
  point**. The first version read the level for its message after the step
  had replaced the tags, and raised; the test caught it.

**Drawn.**

- A river's level is a **hollow diamond in the water's colour**, with its
  value above and to the right. A spot height is a filled ring in the ramp's
  colour, so a river graded at three hundred vertices reads as a river with
  levels on it, not as three hundred hilltops.
- The value first sat level with the mark, as a spot height's does. At z16
  that showed its white halo eating the diamond's right half, and the text
  sitting on the river line. Now it sits up and right, drawn before the mark.
- A **lake's level is written on the lake**, centred, from `ZOOM_SPOTS` - the zoom spot
  heights appear at.
- `Spot.on_water` keeps a river's levels out of spot-height picking.
- `_water_refs` counts water vertices so the layer can tell the two apart.
  It is built in `__init__`, not only `set_working_set`, after the
  `self.water` lesson of #90.

The pixel tests were written from the rendering, not from the pen colour.
Twice the guessed colour found nothing on an image that plainly showed the
mark. A 1.6 px antialiased diamond never reaches its pen's colour, and comes
out the same blue as the river through it. So the river test reads **shape**:
ink two and three rows off the line's own row, which the line never reaches.
A companion test reads the same rows at a point with no level and finds
nothing.

**A latent fault found on the way.** The layer drew `ws.present()` only.
"Present" means *has a file*, and an import can fill a square that has none
(#87), so a rebuild dropped water imported there from the canvas while the
square still held it. Nothing in the app rebuilds before such a square is
saved today, but a test that did is what found it. The layer now walks every
square; an empty absent one costs nothing.

**G5a, in the editor at last.** Set a river level and a lake level by click
and **L**, re-import the same answer, and both survive.

Fourteen mutations, each failing at least one test: contour-first picking, no
water picking, a ring not taken for its lake, no vertex selection, one level
on a river, a river area held flat, Delete removing the point, dragging
water, a river level taken for a spot height, no mark drawn, no lake label,
a relation retag naming no ways to redraw, water in the crossing arrays, and
walking only present squares.

## The selection panel

Out of the first session spent using phase 5: there was nowhere to see what was
selected, and no way to change a contour's elevation once drawn. G2's notes had
already said *"an action that re-tags whatever is selected would serve both and
belongs with the rest of phase 6's polish"*. It came before G6b instead,
because selection had just become complete, with G5c and G6a covering every
kind there is. G6b's grade and G7's burn both want somewhere to show what they
propose.

A dock under the Elevation panel says what the selection is: a contour, a point
on one, a spot height, a point on a river, a river, a river area, a lake, or a
lake ring two lakes share. It shows the name, the elevation, where it is, and
its other tags. **Only `ele` is editable.** Danu is not a general OSM editor,
and on imported water upstream owns `name` and the rest (G5a).

**The selection announces itself now.** It was an attribute set all through
the controller, and nothing heard about a change. It is a property that emits
`selectionChanged` on every assignment, so every one of those places says so
without remembering to. It fires on every assignment rather than on a change,
because telling a change means comparing Selections, and a Selection's
dataclass equality compares its Square, which is every node and way in it.

**`EditController.set_ele(value)`** is the one edit, for every kind, with the
rules L follows:

- A **contour** is re-levelled - the edit there was no way to make before. A
  node of one is the contour.
- A **spot height**'s value changes without deleting it.
- Neither can be **cleared**: a way with no elevation is not a contour, and
  Delete is how a spot height goes.
- A **lake** takes one level, and can be cleared.
- A **river** takes levels at points, and a point's can be cleared.
- A **river area** is refused (R27).

L still sets only water, as its menu says. The panel is what re-levels a
contour.

The field commits on Enter. An unchanged value is not a step on the history,
and anything that isn't a number is refused with the field put back. Escape
also puts it back. Either way the keys go back to the map, because the tools
are keys and a mapper who typed a level should not then find Q typed into the
field. **Why** a field is disabled is written under it in grey, not hidden
in a tooltip, which is found only by someone already hovering over the thing
they were told they could not use.

Seen, not only tested, on the gobras set:

- **A river area got a river line's advice.** It said "select one of its
  points", which a closed area never lets a click do. It says R27 now, in the
  panel and in L's message.
- **"Levels at 0" read oddly.** It says "levels at 0 of 419 points" now.
- **"Drawn here" was wrong.** The squares are JOSM files never uploaded, so a
  contour drawn there years ago carries a negative id as surely as one drawn
  in Danu this morning. The panel says "(local)".

The panel's tests type into the field as a mapper does. The first version of
the helper cleared nothing - selecting text is not deleting it - and two tests
of clearing failed on the helper, not the panel.

Twelve mutations, each failing at least one test: the selection not
announcing itself, the panel not following an undo, a contour clearable, a
spot height clearable, a river area editable, a river whole editable, the
keys not handed back, an unchanged value made a step, Escape keeping the typed
text, bad text accepted, the reason hidden, and a river area given a line's
advice.

## G6b, grade from the contours

R24's other half: a level *from the contours it touches*. **G**, or the panel's
button, works one out for the selected water and **proposes** it. The panel
shows what it found and a profile, the map shows where, and Enter accepts it
as one step or Escape drops it. Any edit or change of selection drops it too,
since it was worked out against the square as it was.

**A river** is graded between the contours it crosses, by distance along it.
`profile.grade_along` is the batch grader's `grade` over distance, not cell
index, and on evenly spaced points the two agree over two hundred random
profiles drawn downstream and two hundred drawn upstream, the batch grader
handed the latter downstream. The crossings are vector ones, `ContourLayer.crossings_of`:

- **against every contour in the working set**, because a river near a
  degree line crosses the contours its neighbour holds;
- **and nodes it shares with a contour**, which `geometry.crossings` counts
  as a touch, though a contour snapped to a river is the clearest crossing
  there is.

Two kinds of span are left ungraded, never forced down, and the summary tells
them apart: one where the contours **climb**, which is the data disagreeing
with itself, and one **running over 5 km without a contour**, which is ground
nobody contoured. On the gobras set, the Bass River climbs from 200 m to 350 m
and back down as drawn. The Prado River's lowland run has descending crossings
too far apart. The first version reported both kinds as "climb".

**Downstream is found, not assumed.** A way's direction means nothing
elsewhere in Danu, and mappers draw rivers either way round. Water descends,
so the end at the higher crossing is upstream. The way is never reversed;
only levels are written. Rocky River and Wine River grade though drawn
upstream, and the summary says so.

Levels go on the vertices (G6 decision 1), **to the decimetre**: the build
rasterises to the metre, so a millimetre is precision nobody measured, and a
whole metre would turn a slow river into a staircase. A grade is one
`SetNodeLevels`, not a `Compound` of `SetNodeTags`, because each of those
scans every way in the square for its one node and a grade names hundreds.

**A lake** takes the lower of two candidates:

- its **outlet**: the lowest graded river level inside it or on its shore;
- its **rim**: the lowest contour its shore crosses, which is where it would
  spill, and so a ceiling.

The batch grader takes the outlet whenever there is one. That is right there,
because it grades every river at once, so the outflow is always graded and
always lowest. The editor grades one river at a time. On the gobras set, with
only Oleander Creek graded, Lake Therran's "outlet" came out at 25.2 m, 10 m
above the 15 m contour crossing its own shore: the creek flows *in*. Taking
the lower of the two keeps the batch's answer wherever it had a true outflow,
and says so when an inflow is higher than the rim. An outflow *starting* at a
shore has no level there, since a river grades only between crossings. The
outlet comes from a river mapped through the lake, the OSM convention, whose
vertices inside sit between the contours upstream and downstream.

**What the map shows.**

- **Ungraded spans in red.** They were drawn under the selection's orange
  halo, on the very river being graded, and could not be seen. They are drawn
  over it now.
- **Proposed levels as dark diamonds on a white halo.** Amber on orange
  vanished.
- **No selection vertex marks while a grade is open.** At z12 those marks,
  the same size as a proposed level, made the Prado River look graded at both
  ends when it was graded at one. It took a close-up of each end to see that
  the data was right and the picture wasn't.

**The profile** in the panel plots distance against elevation: crossings as
dots, proposed levels in amber, current levels in grey, ungraded spans shaded
red. A climb shows as a line going up, which a list of numbers hides.

**The pixel tests took three tries.** "Any reddish pixel" passed with the
proposal drawn under the halo. A threshold from the commonest colours missed
the core rows of the line. Measured down a column, the core is (189, 50, 44)
on top and (207, 87, 34) under, and green tells them apart. The test that the
selection's marks are hidden reads blue at a vertex in the climbing span: the
mark under the red is (212, 54, 24), and nothing else there falls below 49.

Sixteen mutations, each failing at least one test:

- **the grade itself:** interpolating by index, assuming drawn is downstream,
  forcing climbs down, no length limit, writing to the millimetre, one reason
  for every rejection;
- **the crossings:** the river's own square only, no shared-node crossings;
- **the lake:** the outlet over the rim (the batch rule, unmodified);
- **the proposal's life:** not dropped by a selection, not dropped by an
  edit, Escape clearing the selection with it, a grade as many steps;
- **the panel and map:** no grade button, the proposal drawn under the halo,
  the selection's marks shown under a proposal.

The local review counted those as sixteen against a "seventeen" written here,
and was right. And `ui (windows-latest)` failed the span test: it sampled a
fixed window east of the map's middle, and with Windows' wider docks the map
was narrow enough that most of it fell off the image - 42 red pixels where
Linux has 300. The test finds the span from its own vertices now and asks what
share of its columns is red over the halo; it passes at map widths of 387, 87
and 68 px, and still fails with the order reversed.

**A river area mapped as a relation was proposed one level.** The GitHub
review noticed that the grade button showed for any selected relation.
Following that up found the worse case: `grade()` sent every relation down
the lake path without asking whether it flows. So a river area drawn as a
multipolygon (`natural=water` + `water=river`) was proposed one flat level,
which is exactly what R27 forbids and how the Bosco River's area once got its
mouth's height. `set_ele` refused it; `grade` did not. Both refuse now, and
only water relations are offered a grade.

## G6d-1, chains

Mappers split a river wherever they stopped, or a tag changed, or a bridge went
over: on the gobras set 158 of 398 named rivers and streams are more than one
way, the Bosco River thirty-eight. Graded way by way, a piece with one crossing
gets nothing though the next has five. **G now grades the chain the selected
way belongs to** - JOSM's non-branching way sequence - and on the gobras set,
through the editor's own code, the 149 chains of three or more ways level
**7,478 points instead of 4,090**, 83% more. Wandrasoon Creek, nine ways: 428
of 539 points, 100 m to 15 m over 12.3 km, as one step.

`danu/core/chains.py`, with no Qt. A chain runs end to end through nodes where
exactly two waterway lines meet, both ending there, and stops where a third
meets it (a confluence - 241 on the set), where one passes through without
ending (a tributary drawn on to a river's side - 496, G6d-2's ground), where it
comes back on itself (12), and where it ends (1,099). Its pieces are walked in
one order, each against its drawing where it has to be, and never reversed;
the grade finds downstream itself (G6b). A chain runs into the next square by
an imported node's id, which is the same OSM node in every file that holds it
- so **a level on a junction is written into every copy**, the chain's squares
and any other that holds it, as one step across them.
A negative id belongs to one file and chains nothing next door.

**Gaps of up to 5 m between free ends are walked across, for the grade only.**
No node is added or moved; the gap's length is distance along the chain; and
each is reported, with where it is, as a mapping error to join upstream. On
the gobras set that is seven, all in two-way chains: six are two nodes on one
spot never merged - said as that, since "a 0 m gap" names nothing to fix - and
one is 2.5 m at the Petunia River. None crosses into a differently named
waterway, and that is refused anyway, as is a gap with two pieces in reach of
it, which is a branch the data does not say is one. The 5 m was chosen from a
measurement: end to end, 1 m catches six of the set's breaks and 5 m seven,
and nothing within 25 m joins two differently named streams. Most snapping
misses are not end to end at all but a tributary stopping short of a river's
side, which is a network join and G6d-2's.

**Seen on the gobras set:** Wandrasoon Creek's summary said 429 points and
wrote 428. Its way 30384414 passes through one of its own nodes twice, which
gives that node two distances and two levels; the first visit in walking order
is the one written, and points are counted as nodes now, not as places along
the chain.

**And a G6b fix that never landed.** G6b's review commit said the Proposal's
annotations matched their neighbours; on main they did not. A falsification
probe later in G6b restored `tools.py` from a copy saved before that edit,
silently reverting it. Done here - and mutations now take a fresh copy just
before each one and `cmp` it after restoring, rather than reusing one across
edits.

Fourteen mutations, each failing at least one test, every one from a fresh
copy: no gap crossing, any distance, crossing into another named stream,
crossing with two in reach, walking through a pass-through, walking through a
confluence, local ids treated as global, a junction written in one square
only, a gap not counted as distance, a shared node walked twice, one way only,
points counted as places, a gap not reported, and the chain not drawn. Three of
them survived the first tests - the gap's distance, the shared node and the
drawing - and have tests of their own now: the proposal's distances read
straight, and the chain's halo read from pixels on a piece that was not
clicked.

## G6d-2, networks

**Shift+G grades the river network the selected river or stream belongs to**,
as one proposal and one step; G still grades the chain. A network is every
waterway line connected to it - by a shared node, by a gap end to end, or by
an end that stops short of another line's side within 5 m. It is split into
stems, and each stem is graded as a chain is, in an order that lets a
tributary take the level its river has where they meet: a tributary with one
crossing of its own, which neither G nor G6d-1 could grade, is graded from
that crossing down to the river.

**Stems by name first, then by length.** At a confluence a stem carries on
into the one arm with its own name (`Network.stem_of`) - on the gobras set the
name settles 445 of the 632 confluences, and agrees with the longer arm at 340
of them. Where it does not, the stem stops, and stems are claimed named before
unnamed, the longest name first, then the longest way. **A stem is graded
after the stems its ends sit on**, at a shared node or beside a side; among
stems ready together, named first, then longer. The level a stem inherits is
exact at a shared node, and interpolated along the segment where a tributary
stops short. A level set by an earlier stem is not changed by a later one.
The network is named after its first named stem graded, not the line clicked.

**Tributaries that stop short of a river's side are joined for the grade
only** and reported with where they are, like G6d-1's gaps. On the gobras set
four of the 93 networks with contours to grade from walk a gap: four
tributaries short of a side, 0.7 to 5 m, and one gap end to end.

**On the gobras set**: 280 networks, 187 with too few crossings to grade -
said, and nothing proposed. Graded one network at a time, the rest level
22,404 points, against 19,186 graded one chain at a time - 17% more. One
point a chain levels the network does not: a lone 62.8 m on the Palaconsino
River, whose two-way chain mostly climbs; followed through its confluences by
name, the longer stem's grade leaves it out. The largest network - Prado
River, 423 ways, 211 stems - is proposed in 1.0 s.

**Two bugs the gobras set found.** A network asked for from its river did not
include a tributary that stops short of it - the join was only found from the
tributary's end, and one network was proposed three ways depending on the
line clicked. Gaps and sides are now links both ways. And segments were
looked up by the cell of their middle: a segment a kilometre long, beside a
tributary's end near one of its own ends, was not found.

`crossings_of` asked of every contour for each of a network's ways was 7.3 s
for the largest; the contour segments by grid cell and contour vertices by
node, built once per rebuild of the arrays, make it 0.48 s with the same
answers on all 422 ways. Free ends are found by cell too.

Eleven mutations, each failing at least one test, every one from a fresh copy:
no inheritance at a shared node, none at a side, dependency order ignored, no
name continuation, joins found one way only, a segment in one cell only, the
network named after the line clicked, no refusal, a side with two lines in
reach, a side for an end that already meets a line, and sides left out of the
network.

## G6d-3, what a grade found, on the map

A grade's findings were a sentence: "81 spans left ungraded - 69 where the
contours climb, 12 running over 5 km", and on the profile red bands that all
looked the same. **Each is now an item with its place** (`tools.Issue`): a
span left ungraded, told apart as a climb - the contours and the river
disagreeing, a fault in one or the other - or a span over 5 km with no
contour, which is only ground nobody contoured; and a gap walked across,
between two ways or a tributary short of its river's side.

- **The panel lists them** under the summary, gaps first since they are the
  mapping errors to fix, then climbs, then long spans, each with a swatch in
  its map colour. A click takes the map to it and outlines it in yellow. The
  summary keeps the counts; the coordinates moved into the list.
- **The profile shades a climb red and a long span grey.** Hover says which,
  with how far along; a click takes the map there. A span is found within
  3 px of its band - on the Bosco River's 86 km stem a climb of a hundred
  metres is a pixel wide.
- **On the map** the same two colours: red solid, grey dashed.
- **The map goes no nearer than z16** to show one. Fitted to the window, a
  climb of a few hundred metres went to z19 and a gap to z18, where the river
  round it, which is what says where it is, was off the screen. A zoom and
  not a margin, since the zoom a margin comes to depends on the window.

**River level labels are thinned below z16.** A river graded at every vertex
wrote its values over each other at z14 and z15. Now a value is written only
where no other is within 60 px; every diamond is still drawn, and from z16
every value. By cells of scene pixels, so the labels kept do not change as the
map pans. On the gobras set after grading the Prado River network, a view at
z14 draws 149 levels and labels 24, at z15 70 and 14, at z16 14 and 14.

Thirteen mutations, each failing at least one test, every one from a fresh
copy. Two survived the first tests - the z16 limit, and a network's spans in
the list - and have tests of their own now.

## G6c, the build reads the squares and nothing else

**The Overpass switch is gone from the build.** `danu-build-zone` turned
`--water-constraints` on unless `WATER_CONSTRAINTS=0`, and
`server/etc/danu.conf` set it to 0, so the server never fetched - but the
switch was there, a deployment away from every nightly build reaching the
network. The editor imports water into the squares now, and a level on it
reaches the build as a spot height with no build change (G6 decision 1). Gone:
the option, the environment variable, the conf entry, `build.water_constraints`
and `build_dem`'s `water` argument, and the golden lock's `water_constraints`,
which was false. A test reads the server scripts, the surface build and
`constraints.py` for Overpass, the network or the switch, as text, so it runs
without GDAL.

**`danu/water/constraints.py` stays, reading a file.** `fetch` is gone and
`--osm` is required. G7's measure is that the editor's burn writes the same
constraints as this does over the same input, cell for cell, so its burn is
kept to compare against. Run on the gobras graded zone's contour raster with
the raw Overpass answer as input it grades 892 waterways and adds 12,068 cells,
as before.

**A square of water alone no longer widens the grid.** The concern from G4 -
water written after the envelope is taken lands outside it - went with the
step. What a build of the gobras 3x3, every network graded and saved, showed
instead: the import creates five squares of water and nothing else, none of
which a grade levels (every graded point lies in a square with contours), and
three of them a degree west of the zone - so the grid ran 85..88 where the
ground is 86..88, 3601x3601 cells for 2401x2401 worth. Such a square is still
drawn (R42) and read; `has_elevation`, an `ele` anywhere, decides which squares
the grid is taken over. The envelopes are the same four, and the DEM over the
common area differs by at most 0.1 m, the fill near the raster's moved edge. A
working set of water alone has nothing to build, and says so. Once a level is
put on such a square's water it is elevated, and counts.

`LINE_KINDS` is one list, in `core.chains`, which `overpass` and
`constraints.py` and the selection panel take; `core` does not import from
`water`, so it lives on the lower side. `danu/checks/rivers.py` still fetches
from Overpass - a check run by hand, not part of the build, and not touched.

Four mutations, each failing a test, every one from a fresh copy: the grid
over every drawn square, `has_elevation` answering for water, a working set of
water alone built, and the switch put back into `danu-build-zone`.

## `danu/water/constraints.py` goes

G6c kept it, reading a file, for one purpose: G7's measure that the editor's
burn writes the same constraints as it does, cell for cell. The spec now has
G7 burn and flatten through the contours in the editor, with the build reading
no water (#102), so that comparison has nothing to compare and the module
nothing to do. `profile.grade`, the per-cell grader it alone called, goes with
it. Its two properties - a graded run never ascends, and a climb rejected
leaves the levels stepping up across the gap rather than forced down - are now
tested on `grade_along`, the grader the editor uses, drawn either way round.
Both fail when `grade_along` is let grade a climb. The agreement test between
the two graders goes, its reference with it; `densify` and the segment lengths
keep their tests, in `test_profile_geometry.py`.

## G7a, flatten

**F flattens the selected lake at its level**, proposed like a grade and
accepted as one step across every square it touches. Four edits, in
`danu/water/flatten.py`, with no Qt:

- the level on its outline as `ele` - a closed way's own, a relation's member
  ways, an island's ring among them. A member another relation names is
  refused, and one that is flowing water's bank says so (R27);
- contours in the water deleted, the islands' kept;
- contours crossing the shore clipped, and drawn back from it by a distance
  the proposal sets - 100 m by default, tried before it is accepted - unless
  at the lake's own level, which stay touching it;
- fill lines across the water at its level, every 120 m, tagged `danu:fill`.

**The fill lines are an interim measure, and the measurement that made them
one.** The design said a closed contour at the lake's level with nothing
inside fills flat. It does not. Lake Kinser flattened that way came out 125 to
150 m with 8% of it at its level, median 132. The shore was in the
constraints; isofill declines a cell that sees one level in every direction -
which is how a hilltop looks, a closed contour with nothing inside - and its
second pass filled the lake from the 150 to 200 m islands. Holding it flat from
the squares needs something inside it. Spot heights on a grid needed 2,586
nodes at 120 m for 96% at 3 arcseconds. Straight lines, as AlvedC's mapper
had drawn across its big lake a kilometre apart, need far fewer:

| Lines at 125 m, 120 m apart unless said | nodes | at 125 m, 3" | at 125 m, 1" |
|---|---|---|---|
| none | 0 | 8% | - |
| 1,000 m | 38 | 35% | - |
| 250 m | 144 | 95.1% | 97.1% |
| 120 m | 296 | 98.8% | **99.7%** |

At 250 m the hillshade showed smears off the islands' tips; at 120 m none, and
no striping. Through the editor, the flatten of Lake Kinser - 105 contours
removed, 21 drawn back, 148 fill lines - built at 1 arcsecond puts 41,734 cells
of lake at 125 m to 99.7%. An isofill change that holds a marked one-level
enclosure flat, for plateaus as much as lakes, is the real fix; then every way
tagged `danu:fill` is deleted in one pass.

**Water with a level is still water in the editor.** Any way with a usable
`ele` was a contour, which a flattened lake's outline now has. A lake's
outline - a closed `natural=water` way, or a ring of a water relation - stays
water: drawn, filled and picked as the lake, left out of the contour arrays and
the ladder. A waterway *line* with an `ele` is a contour as before: Los
Pizarrales has eight `ldata:survey=thalweg` river pieces pinning a valley floor,
and the first version of this rule took them away from the golden ladder. Fill
lines are drawn dashed over the water and are in nothing a click or a grade
reads. Lake Kinser showed why the rule is needed: one of its rings is also
tagged `natural=wood`, and with a level on it the editor drew and picked it as
a 125 m contour.

**A flattened lake's level stays one level.** Setting it by L, the panel or G
carries the new level to its outline and fill lines in the same step;
clearing it takes the outline's `ele` and the fill lines. Its contours were
clipped against the old level, and the message says F again redoes them.

`ReplaceWay` is the new edit: a way replaced by pieces through its own nodes
and new ones, orphans kept for the undo - G7b's bends will use it too. The
shore tests went to numpy after the first version took 4.9 s on Lake Kinser's
3,000 shore edges; 0.85 s now, the same answers.

Not yet: reporting a flattened lake whose outline a re-import changes, which
the spec asks for - a follow-up.

Fourteen mutations, each failing a test, every one from a fresh copy.

## G7a-bis, a re-import that reshapes a flattened lake

A flattened lake's fill lines and clipped contours are laid against its shore
as it was. Upstream owns the shore (G5a), and a re-import that moves it leaves
them laid against a shore that is no longer there. So, as the spec asks, the
lake is reported for flattening again.

Before the import is applied, every flattened lake's outline is taken as it
stands - a lake with fill lines, or a relation whose rings carry a level, so a
lake too narrow for a fill line still counts. After it, the same lakes are
compared. An outline is its rings' coordinates, each ring from its lowest point
and the shorter way round, so the same shore redrawn from another node or the
other way about is no change - a property test walks random rings from every
start, both ways. A lake whose shore no longer closes in the square is reported
as that; a lake gone altogether is the gone report's. And a relation lake whose
ring upstream redrew under a new way, the same shore, is reported too: the new
way does not carry the level, so the build has lost the lake's shore contour
though nothing moved. Review asked whether a renumbered ring would be a false
report; it is not, the outline is coordinates - but it found this.

The report is a second group in the gone dock, *Flattened, and reshaped
upstream since*: the same kind of thing a mapper looks at after an import, so
the same list. Choosing a row selects the lake and says F flattens it again;
accepting that strikes the row through, as a deleted feature's row is, rather
than taking it away from under the mapper. On gobras, with Lake Kinser
flattened, finding the flattened lakes takes 3 ms and re-importing the same
answer reports nothing.

Seven mutations, each failing a test, every one from a fresh copy.

## G8a, the checks panel: contours that cross

Brought forward from phase 6, ahead of G7b's burn. Looking at the climbs the
grade lists before designing the burn, gobras showed contours that cross
dozens of others - and a river crossing one of those reads as a climb, which a
burn would then bend real contours to fit. R16 was enforced on what is drawn
and never asked of what the squares already hold.

**Gobras holds 6,714 crossings between 279 contours**, none at the same level.
Most come from a few dozen rogue ways in N20E086 and N20E087, of two kinds:
wanderers - a 425 m contour (way -63580402) down the east side of the massif
across 36 others from 300 to 500 m, 337 times - and edge-runners, 625 to 750 m
contours along the square's southern edge across the 25 to 100 m ones that
reach it, and a block in N20E087 crossing 13 to 16 contours each. Deleting the
425 m wanderer alone takes the count to 6,377 among 261 contours: 18 others
crossed nothing else.

The first count was 2,292, and wrong: done in degrees, the orientation test's
`EPS` was near the size of a 20 m segment's cross product, and missed most of
them. In metres the check agrees with a brute-force walk of the worst contour,
337 both ways. A crossing met twice - the same two segments in two cells, or a
crossing on a vertex, where both segments meeting at it cross - is one.

`danu/checks/crossings.py`, with no Qt: segments in 500 m cells, each cell's
pairs tested at once; a long segment goes in the cells along its line rather
than its box, which for a degree drawn diagonally was tens of thousands of
cells and turned a 2 s test into 54 s. A full scan of gobras is 1.3 s; the
`Index` keeps it as edited, an edit re-testing only the ways it touched against
the segments in their cells - 1.4 ms for a typical way, 42 ms for the 425 m
rogue's 613 segments, which tested against everything near it at once was
400 ms. Tested equal to a fresh full scan after every kind of edit.

**The panel**, *Checks*, in the Edit menu: one row per contour, the one crossing
the most others first, with what it crosses under it - a rogue is one row at
the top, not hundreds. A crossing does not say which of its two is wrong; one
that crosses thirty-six others usually does, and the fix is the mapper's.
Choosing a row selects the contour, rings its crossings and brings them into
view; while the panel is open the map marks every crossing.

**The index is built when the panel is first opened**, not with the working
set: 3.6 s on gobras. Built in the loader's thread it added 70 ms to every
window the UI tests open - the build competing for the interpreter with the
thread waiting for it - and the suite went from 85 s to 163 s.

Not in G8a, by decision: contours that touch at a node at different levels,
which R16 also forbids - gobras has 4,266 such nodes - and the rest of the
spec's checks.

Thirteen mutations, each failing a test, every one from a fresh copy. Putting a
long segment in its box of cells instead is slower, not wrong, and no test
fails for it.

## G8b, moving a contour whole

The checks panel found the rogue contours; for many of them the fix is not
deleting one but putting it where it belongs - its shape right, its place not.
The editor could drag one node at a time and redraw a stretch, and nothing
moved a contour as a whole.

**Shift and a drag carries a contour.** Shift already meant the line rather
than a node of it; with a drag it carries the line. A dashed ghost follows the
cursor and nothing in the square changes until the drop, which is one step -
`edits.TranslateWay`, every node moved by the same offset in scene terms.

**R16 asked of the move, not the contour.** A node drag is refused if what
results crosses anything. A misplaced contour crosses its neighbours where it
is, and the first drag towards the right place need not land it. The first
version refused any move that made a crossing the contour did not already
have - and in use the 425 m rogue could go nowhere: threaded through 36
contours, 50 m south crossed four new ones, 50 m north three, 200 m east two.
The refusal named "the 425 m contour" - another 425 m rogue, way -63580714 -
which read as the contour crossing itself. So a contour that already crosses
others is in breach of R16 and moves freely, the mapper repairing it, told
how it went: "crosses 31 contours, was 36", "still crosses 2", "crosses nothing
now". A contour that crosses nothing may not be moved into a crossing - that is
good data - and the refusal names the other contour's level and way and rings
where. On gobras the rogue moved 50 m south now: 38 contours, was 36, and it
came away from the one node it shared. A drop that moves the rogue is about
1 s, most of it the edit redrawing a 614-node way.

**A node it shares is copied, not moved.** Moving a shared node drags the other
way with it - a contour snapped to a neighbour, or to the coastline. A
misplaced contour moved away from what it was snapped to comes away from it:
it takes a new node at the new place and the other way keeps the old one, and
the status says how many it left.

**The selected contour is the one carried.** On gobras the first try carried
a 575 m contour, not the 425 m rogue it was meant for: in a massif a press is
near several, and the nearest wins a plain pick. A contour chosen in the checks
panel is selected, and a shift-press that lands on it carries it, though
another runs nearer. Dropping the rogue's 613 segments - the crossing test
before and after, by the layer's segment grid - is 0.3 s.

Eleven mutations: ten fail a test, each from a fresh copy - among them the
first version's rule, which the test of a crossing contour moving into a new
crossing now fails. The eleventh, moving a ring's closing node twice, is
equivalent - both moves are to the same place.

## G7b, burn

**B burns the climb chosen in the grade's list or on its profile; Shift+B every
climb the grade found.** Proposed like any grade - the old line across the
river struck through, the new lines drawn, pieces dropped greyed, what could
not be burned listed with why - and accepted as one step. The setback is the
strength, tried before it is accepted.

**What a climb is, on cleaned gobras.** Of the 128 one-step climbs, 120 are a
contour crossing the river twice with lower ground between: 85 where it
crosses again just downstream, a bump of a contour a stream runs along or a
hill's flank it runs into and out of; 35 where the pair is a proper crossing
upstream and a wrong one downstream, a ridge's finger the river cuts the tip
from. Eight cross only once (spurs) and are not burned yet; five are climbs of
more than a step.

**The cut.** The contour is cut at its two crossings and each piece closed
along its own bank, set back from the river. The first design took the shorter
part of a closed contour and moved it across; the mapper's question - why not
split the closed way in two - was right: the strip across the river is ground
the mapper drew, and if the river runs through the hill the hill is now two.
So nothing is deleted that the setback leaves room for, and a piece with
nothing left once its vertices within the setback are taken off is dropped and
said.

**The spur.** Built that way, 87 of the 128 were refused: the cut line ran into
another contour. In 73 of them other contours cross the river between the pair
- nearly all higher, +25 to +100 m: the river is not nicking a contour's tip,
it runs over a whole spur, in through the 250 and the 275, 300, 325 and out
again. So every contour crossing the river between the pair is cut, each set
back one step further than the one below - the river's level plus one step at
the setback, plus two at twice it - and the river runs in a V-shaped notch
through the spur, its sides rising one contour every setback. 50 m a step is a
steep side, some 27 degrees; it is the proposal's to change. Contours above the
river's level that come nearer than their own setback without crossing it are
pushed straight back to it, and a spur's inner contour wholly inside the notch
is cut away with it.

**On gobras**, one Shift+B on every river and then a second: 139 climbs, 3,473 m
of climb, to 95 and 2,403 m, then 87 and 2,223 m - 36% less. The first pass
burned 39 and the count fell by 44, a spur's cut taking its neighbours' climbs
with it. A cut at Bass River, where the river ran over the 400 m hill's lower
flank, lowered 171 cells at 1 arcsecond by up to 75 m, the rest of the surface
untouched. What stops the rest is mostly the cut line running into a contour
above and a lower contour crossing inside the stretch - another climb, to be
burned first. Hands-on use is what will say whether it hits the spot.

**Along the way**: a contour that crosses the river at a vertex of either line
- a contour snapped to it shares a node - is a crossing, as the grade has it;
the burn missed every one at first. Which bank is which is judged against the
bank line, which runs from one crossing to the other in the contour's order -
judged against the river's own direction it closed each piece on the wrong
side whenever the contour was drawn the other way. A spur's contours are cut
one after another and their new nodes took each other's ids until the plan
kept one allocator a square. And F on a lake flattened with no pull-back at
all: the action's triggered signal passes checked=False, which `flatten` took
for 0 m - G7a's, found here, tested through the action now.

Thirteen mutations, each failing a test, every one from a fresh copy: which
bank judged against the river's direction, one setback for every contour of a
spur, only the climbing contour cut, a lower contour inside not waited for, no
push, a contour inside the notch a refusal, crossings at a vertex not counted,
an allocator a cut, no clash check, the farthest climb burned instead of the
nearest, the setback not re-proposing, F through its action, and what was not
burned left out of the list.

**After PR 108's review.** Four points held, and two small ones:

- **A second Shift+B found nothing.** Accepting a burn replaces the grade, and
  Shift+B took its climbs from the grade in front of it - the second pass,
  the way a spur's neighbours are reached, said to grade first. It grades
  again now: the same kind of grade as last time, of what is selected.
- **The strike-through on a ring was the wrong part.** It ran the arc between
  the crossings, which on a hill is half of it. It is the old line at each
  crossing, out to the first vertex kept on either side.
- **A push gave up on the whole contour** for one vertex on the river; it
  skips that one.
- **Contacts were counted node by node.** A contour snapped along the river
  for a stretch shares a run of its nodes, each a crossing, and a touch that
  turns back counted as one. A run is one contact now, and a crossing only if
  the contour goes over. The gobras refusals for a contour crossing four, six
  or twelve times inside a climb are not this - those weave across the river
  properly, and are still refused.
- The spec says the setback is per contour step; the mutations are listed.

Five more mutations, each failing a test, every one from a fresh copy: the
second Shift+B not grading again, a touch counted, a run counted node by node,
a push dropped for one vertex, and the strike-through not reaching out.

## G7b, a run burned whole

**At the Bosco River the burn refused all but one of six climbs.** The river
climbs from 75 m over a spur to 225 m and back down to 75 m in two
kilometres; the grade sees a climb per step, and the burn took each with its
own contour's other crossing, so the 100 m's cut line ran into the 125 m
still crossing inside it. The mapper's point: the unit is the run, not the
climb. A run goes from the crossing the river climbs from to the first
downstream back at or below that level; runs nest or keep apart, and each
climb goes with the largest holding it, so B on any of the six burns the
hill.

**Cutting a run pair by pair did not do it.** The 125 m weaves - over the river
and back four times, 20 to 90 m north of it between - and the 100 m's line,
50 m back the whole length of the run, crossed the part of the 125 m between
its pairs. The run is the river burned down to its level from one end to the
other, so every contour above that level is kept its setback from the whole
stretch: what lies nearer is clipped out, and the ends are joined along the
notch's rim on the high side. One rule then does the cut, every pair of a
weave, a contour that only comes near - `_push` went, the rim does it - and
the cut-away of one wholly inside. Which side is high is read from the contour's direction
where it crosses the river, rising across the first crossing; reading it
from the river below each stretch of rim failed on the Bosco's 100 m, which
touches the river at one node without crossing it.

**The rim** is the stretch's offset either side and a half circle round each
end. Inside a bend tighter than the setback the offset folds back on itself;
those points are nearer the river than the setback and are left out. A rim
that would cross the river where it comes back, or a contour it did not cross
before, refuses the run.

**On gobras**, one Shift+B on every river: 133 climbs and 3,390 m of climb, to
46 and 1,285 m - 62% less, against 36% from two passes before, and a second
pass now finds nothing more. Refused: 10 contours crossing only once in a run,
9 rivers never back down to the run's level, and 4 rims that would cross a
contour or the river. At the Bosco the river now runs in a gorge through the
spur, its tip left a hill of its own south of it; the plan takes 1.1 s there,
from 13.7 s, once proper and vertex crossings test only segments whose boxes
meet.

Fifteen mutations, each failing a test, every one from a fresh copy: each climb
its own run, a run ending only below its level, the high side flipped for a
contour crossing and for one only near, a ring losing its piece through its
start, the fold kept, a piece taken whole not said, an odd crossing count not
refused, a run never back down not said, no clash check, a rim over the river
not refused, one setback for every contour, rim joins the wrong way round, a
pair crossing before refused, and sampling too coarse. A change to Shift+B's
filter for contours shared between rivers was made and taken out: mutated, no
test noticed, because it compares each square's commands against what earlier
rivers used, never against its own.

## G8c, a contour crossing itself

**The checks panel's second check.** R16 asked of one contour: two of its
segments properly crossing, or the contour passing through one node twice.
On the gobras originals, 23 crossings in 7 contours and 61 pinches; after the
cleaning, none and 12, in 6 contours. The pinches are three shapes: a loop
through a node; a spike, out along a segment and back over it; and, where the
contour area meets N20E087's edge at lon 87.2617, contours running out along
the edge and back over the same nodes - a pinch at every node of the run.
One row a place under the crossings; choosing one selects the contour and
rings it, and the list follows edits as the crossings do.

**O cuts out the loop**, proposed with what goes struck through: the part of
the contour between the two visits, a node put where the strands cross. A
closed contour has two such parts and loses the shorter - which is why it is
proposed and not done. A run out and back goes whole with its outermost pinch;
cutting an inner one first leaves the outer to cut.

**The scan** is every contour's segments grouped by contour and 500 m cell,
the pairs of every group tested together: 1.1 s over gobras, from 3.6 s a cell
at a time, since nearly every group holds a few segments and a numpy call a
group was most of it. It runs when the panel opens, with the crossings; an
edit asks again of the ways it touched.

**Along the way**: the cut is handed the way and reads it again from the
square, since an edit replaces the object - a second cut on the same contour
was refused as a loop no longer there. And after a cut the selection is the
contour as it now stands, not the way it replaced.

Nine mutations, each failing a test, every one from a fresh copy: a ring's
closing node counted as a pinch, an open line's ends taken for neighbours, the
longer side of a ring cut, no node where the strands cross, a loop already
gone cut anyway, the way handed in used, the panel not following an edit, the
selection left on the old way, and an empty list shown.

## G8d, split and join

**P splits the contour selected at the node selected**, as JOSM's does. An
open contour becomes two, the first keeping the way's id; a closed one opens
there into one line, from the node round to it. The two new ends are unglued
- a node each, the old one going unless another way holds it - and drawn 5 m
back along their own lines, a third of a short segment at most, so they come
apart where a mapper can see and take hold of them: 34 px at z19.

**Ctrl and a drag of an end onto another contour's end joins them**, as
JOSM's merge does: one way, keeping the dragged contour's id, the other turned
to meet it. Onto the contour's own other end, it closes. Refused, the end put
back and the reason said: another level, a node in the middle of a contour, a
closed contour, an end in another square - squares meet at their edges - and
a joining segment that would cross a contour (R16). Dropped where no node is,
or without ctrl, it is a move as before. The node under the drop is found
passing over the one dragged, which is under the cursor itself.

**The surface's pinch moves from P to C.** A key already rebound in the INI
keeps its own.

**After the local review**: the joined way keeps both contours' tags, and a
join whose tags disagree on a key - beyond the level, said first - is refused,
naming it; and a closed contour through the node twice is not split there, as
an open one already was not.

Thirteen mutations, each failing a test, every one from a fresh copy: drawn back
past the next node, the ends not drawn apart, a ring opened at its first node
and not the one chosen, an end split, a join across levels, a join onto a
middle node, the other way not turned to meet, a join without ctrl, a join
across a contour, the dragged node taken for the target, the pinch still on P,
the other way's tags lost, and a ring split through a node it holds twice.

## G7c, a level a contour beside the river contradicts

**What neither the grade nor the burn sees**: a contour that runs beside the
river without crossing it, at a level the river is nowhere near. On gobras the
Merta River crosses N21E086's southern edge where 25, 50 and 75 m contours run
in a dead-straight stack along it a metre apart, the 75 m 1 m from the river and
48 m above its graded level; the Semes touches a 110 m contour 29 m below its
own. The surface has to put both in a cell or two - a cliff nobody drew, or a
river perched above the ground beside it.

**The rule** is a contour within one cell of the river - 30 m, the build's 1
arcsecond - at a level more than 25 m, a contour step, from the river's there,
either way. A survey of every graded chain on gobras, sampled every 10 m, set
it: within 30 m nothing was more than 50 m off, and a step or less a cell away
is a steep bank - hundreds of samples of it. More than a step is a fault: the
check itself, sampling every 5 m, finds 14 places across the set, 12 with the
contour above - after the mapper's later tidying, from some twenty in the
survey. Only between graded vertices;
an ungraded span says why already.

**Listed with what a grade found**, G and Shift+G alike, orange on the map and
in the profile - a stretch of river and one contour, said with its nearest
approach and the worst difference - and counted in the summary. Nothing is
proposed: the fix is the mapper's, a contour to move or a level to set.

**Kept to a grade's time.** Measuring every 5 m sample against every segment of
every contour whose box met the river took Shift+G on the Prado network, 211
stems, from 1.1 s to 155 s. The contours are read once a network, their boxes
stacked; a stem's samples sorted by x, so a contour's are found by halves; and
the samples taken in strips of 64, each paired only with the segments reaching
it: 1.5 s.

Nine mutations, every one from a fresh copy. Eight fail a test: a contour
below not seen, any distance a contradiction, the nearness said at the worst
and not the nearest, the samples in reach picked wrong, the segments in reach
picked wrong, the level not graded between vertices, Shift+G not listing them,
and G not saying how many. The ninth - a sample measured with only one of its
vertices graded - is equivalent: its level is not a number, and no comparison
passes it.

## G8e, contours that touch or lie on one another

**R16's other half.** A contour may not cross one of another level at all, and
the editor counts a touch as a crossing while drawing; the crossings check
(G8a) finds only proper crossings in what the squares hold. Two more, the
checks panel's third list:

- **a node two levels share** - 47 on cleaned gobras, 35 of them N21E086's
  straight edge line at lon 86.4127, where 25 to 200 m contours run in a stack
  a metre apart sharing nodes; over 4,000 in the originals. Contours of one
  level meeting at a node are two ways of a contour joined, and not listed.
- **a stretch of one contour within 1 m of another** for a segment or more -
  the validation table's duplicate coincident contours, and more: 51 on
  gobras, 10 of them at one level (two closed 100 m knolls sharing a side, a
  100 m triangle lying on the 100 m line beside it), 41 at two (the edge
  stack, up to 1.9 km). The golden square holds 39 contours duplicated whole.

These are what made the surface depend on the order of a square's ways: two
levels in one 1" cell, and the way written last wins it. A shared node inside a
stretch of the same two is said once, as the stretch.

**U unglues a shared node**: the contour selected keeps it, and every other one
holding it gets a node of its own, drawn 5 m - a third of the way at most -
toward the middle of its own neighbours, into its own bend, so the two come
apart where they met. One running straight through moves square to its line,
away from the way kept. Choosing a shared row selects the contour at the node,
ready for U. A stretch is the mapper's to mend: delete a duplicate, move a
contour lying on another.

**Kept as edited.** The index keeps every contour's points and box by square;
an edit reads its ways again and asks them against the ways whose boxes come
near, and only in the cells about them - 9 ms an edit on gobras, the worst 73.
Checked against a full scan after an unglue and an undo of every shared node
on gobras: the same, once two faults were out. What was said for a pair with a
stretch each way round, and whether its shared node was said as well, hung on
the order the square held its ways - and an undo, which puts a way back at the
end, changed the list; it is now the longest stretch, the lower way id of two
as long, and a node is not said where any stretch of the pair holds it. And an
edit to one of three contours sharing a node asked again the pair of the other
two, without their stretch.

**The mutation runner** had run stale code: a mutation that changes no
length, restored within the second, leaves Python's cached bytecode - checked
by size and modification time - the mutated one, and the next run tested that.
Runs now write no bytecode, and the suites of G7b, G7c, G8c and G8d were run
again so - 45 mutations, each still failing its own test.

Ten mutations, each failing a test, every one from a fresh copy and with no
bytecode: one level sharing a node a fault, coincident at any distance, a
stretch of no length, a stretch round a ring's start in two, a shared node in a
stretch said twice, the index keeping an edited way's old points, unglued out
of its bend, a straight one moved toward the way kept, a shared row not
selecting the node, and the panel not following an edit. And the two faults
above, each mutated back in, failing its own test.

## G9, spot heights from the main map

**The gap**: phase 5's last measurement wants a hill with a spot height on it,
and the editor could only place one by hand, while the main map holds them -
near Gobras, 556 peaks and 8 saddles, 231 and 2 with an `ele`. Ctrl+Shift+I, or
the peak button under the water one, imports them as the water import does
(R23, R40): under their OSM ids, one undoable step, placed in the square they
fall in or the one already holding them. The mapper's decisions: the height set
in the square wins on a second import, as on water, upstream's filling in only
where there is none; and a peak with no height is skipped, not imported to be
set later.

**What lands** is `natural=peak`, `volcano` or `saddle`, with `natural`, `name`
and the height in metres - a saddle is a ridge's low point, and shapes the
surface as surely as a summit. A height reads as metres or feet, thousands
separators aside: "8,635 Ft" lands as 2,632 m, feet to the metre, since a height
in feet is good to a third of one at best. Anything else is skipped and
counted. A held spot height upstream no longer answers - deleted, or its height
taken off - goes in the gone-from-upstream report, and choosing it selects it
for Delete or to keep.

**On gobras**: over the 3x3 working set, 253 spot heights - 251 peaks and 2
saddles - in 0.2 s, 174 of them in N20E086; the 556 and 231 above are the 2x2
degrees north-east of N20E086 asked by hand. The water import keeps a
`natural=peak` on a river's vertex that carries one, with no height, and the
first run reported two such vertices as gone from upstream: what the import
holds is a kind asked for with a height, which every one it brings carries -
not a node no way passes through, which a spot height a mapper snapped a line
to would stop being.

**What the heights say against the contours**, measured but not yet listed: of
the 173 peaks inside a closed contour, 82 agree with the innermost; 82 are below
a ring they are inside - 51 of them by 5 m or less, a 349 m peak inside the
350 m, 28 by up to 25 m, 3 by more - and 9 are more than two steps above
theirs, Colonie Hill 698 m inside a 250 m ring. Each is a constraint the
surface has to meet. R38's check, a spot height which contradicts the contours
around it, is what lists them.

## R38, a spot height the contours contradict

**Brought forward with G9.** The import put 253 of the main map's heights into
the gobras squares, and every one is a constraint the surface meets. The checks
panel's fourth list: 92 on gobras once imported - 82 below the ring they stand
inside, 10 past the next contour up.

**The rule.** The ring that matters is the innermost closed contour round the
spot height, by area, and the next ring out at another level says which way the
ground goes: inside a 125 m inside a 100 m, a hill, and the spot height lies
between 125 m and the next rung of the square's ladder, 150 m; inside a ring
inside a higher one, a hollow, the same turned over. One ring alone is a hill.
The next rung is the regular ladder's - the interval from the ring's level -
and not the next value the square holds: the inferred ladder carries the
off-ladder values it found, and the first run had Genoa Peak past "the 135 m"
round a 125 m ring. A spot height is a node with an elevation no way passes
through; a graded river's vertices carry levels, and G7c judges those. One in
no ring is R39's question, not this.

**At the worst**: Colonie Hill, 698 m on the main map, stands inside the 250 m
ring - past the 275 m, the next contour - on ground that rises to some 450 m to
the east - the height is wrong for
where it is, or the peak is in the wrong place; Genoa Peak 567 m inside a
125 m. Choosing a row selects the spot height, its height in the panel to set.
The list follows edits: a spot height named by one is judged again, and so is
every one in the box of a ring an edit touched, as it was and as it is - 0.14 s
for the whole set, so nothing cleverer.

Ten mutations, each failing a test, every one from a fresh copy with no
bytecode: the outermost ring and not the innermost, a hollow read as a hill,
below and above swapped, the next contour an off-ladder value, one past it not
found, a river's vertex taken for a spot height, inside taken as any crossing,
a ring edited not asking the spot heights in it again, the panel not following
an edit, and a row not selecting the spot height.

## The envelope is the contours'

**G1's decision reversed.** The main map's heights imported over gobras: of the
253, 29 stand in the drawn squares beyond their contours and 20 more in four
squares that hold none, and a spot height stretching the envelope widened the
surface to all of it - eight envelopes to the contours' four, 3.8 million mask
cells at 3″ to 0.9 million, and the grid from the drawn 86..88 by 20..22 to
the whole 3x3. The mapper saw the surface grow and said so. The envelope is now
taken from the contour lines alone, between `rasterise`'s two burns, and a spot
height constrains inside it and is still burned where it stands outside.

**The grid follows**: the squares that brought a way with a numeric `ele`, as
`collect` reads them, not every square with an `ele` anywhere. Which caught one
more: N19E085 holds nothing of gobras's but the main map's Kettle Lake,
`ele=1,853 Ft`, a way the cleanup drops - and `has_elevation`, an `ele`
anywhere, had it in the grid. `has_elevation` still says whether there is
anything to read. The editor's fresh-ground rebuild already asked of contours
alone, so it agrees.

## Saves and the checks off the UI thread

**"python3 is not responding"**, the desktop said, once on opening the checks
panel over the tidied gobras set and again on saving it. Measured: the four
indexes' first scan was 9.3 s of the UI thread, and saving the 3x3 after an
import 21.6 s, 18 s of it xz at preset 6 - N20E086 alone is 28 MB of text and
10 s to compress, against 0.6 s at preset 0 for a file 43% bigger. The preset
stays; the work moved.

**A save** takes the square's text on the UI thread, which is 0.6 s for the
nine, and compresses and writes it on a thread of its own - one, so two saves
of a square land in order. The square is clean once its file has landed, at the
history as it stood when the text was taken: an edit made while it is written
keeps it dirty, and staging, which writes a dirty square from memory, never
reads a file half there. A close, and an open, wait for the writes first; a
write that fails says so in a dialog and leaves the square dirty. The contour
layer is no longer redrawn whole on every save, only when a frame or a split
changed it - 1.6 s of the nine.

**Dirty was a count**, and that was a bug of its own: saved, undone and edited
again was as many steps as the file, read clean, and a close would not have
asked. It is the last step done on the square now, by identity.

**The checks' first scan** runs on a worker, the panel saying so. The squares
go on being edited meanwhile; each edit is kept and put to the indexes when
they land, which asks again of any way the scan read before the edit changed
it, and a scan a dict changed under is started again. Over gobras, the longest
the UI thread then went without an event was 0.25 to 0.8 s for the checks and
0.74 s for the save - the scan and the compression hold the interpreter in
bursts, and the save's is the text being taken.

Seven mutations, each failing a test: marked clean as it stands rather than as
it was written, the edits made during the scan not put to it, dirty by count in
either history, no second scan, a close not waiting, a failed write not said.

## The import brings spot heights only where the contours are

With the envelope the contours' alone, a spot height beyond them shapes
nothing the build publishes - and one near its edge can still pull at the
ground inside it, as isofill counts a constraint outside the mask. So the
import leaves them out: a new one in a square with no contour line, or past
the box of its square's contour vertices, which is the build's envelope to the
cell, is not imported and the status line counts it. Near Gobras that is 49 of
the 253 - the 20 in four squares with no contour and the 29 beyond them in
the drawn ones - and 204 come in. The boxes are taken on the UI thread with
the rest of the import's snapshot, 0.26 s over the 3x3. A spot height the set
already holds is reconciled wherever it stands: an import never deletes. One
left out is answered all the same, so it is not reported gone; drawn out to,
the next import brings it.

Five mutations, each failing a test: nothing left out, a held one left out, a
lake whose level is in feet taken for a contour, one left out reported gone,
a vertex counted in its way's square rather than the one it falls in.

## A height the main map gives otherwise, listed

**Colonie Hill**, imported at 698 m, inside the 250 m ring: set to 286 on the
main map, the Overpass server synced - version 7 at 20:06, `osm_base` 20:11 -
and imported again, and the checks still said 698. Not a cache. The square's
height is the mapper's on a second import (R40, as G9 decided with the
mapper), and the first import had written 698 into it. A square cannot tell an
imported height left alone from one set here, so the import cannot pick for
the mapper.

So it lists. Each held spot height whose height the answer reads otherwise is
a row of the import report, under its own heading: *peak "Colonie Hill" -
698 m here, 286 m on the main map*. Choosing it selects it; one button takes
the main map's for that row, the other for every row, one step across the
squares either way. A row is settled from the square, not from the button:
struck through once the square's height is the main map's, however it got
there, and unstruck by the undo that puts it back. A height that reads the
same - 300 against 300.0 - is no row, and nor is a spot height with no height
of its own, which takes upstream's.

Five mutations, each failing a test: the same height listed, one button
taking every row, all of them taken a step a square, an undo leaving a row
struck, a row not settled from the square. A sixth survived, and showed a
claim of the first version wrong - that the rows had to be asked before the
import was applied: the import keeps the square's height, so before and
after agree. The button and the row ask one test of whether a height is the
main map's, so 300 against 300.0 is settled for both.

## Show in JOSM

The water and the peaks are fixed on the main map and uploaded from JOSM, and
the checks and the import report are where Danu finds what to fix. J - or the
button in either panel - sends JOSM's remote control a `/zoom` to the box the
map shows, selecting what is selected if it came from the main map. A row
chosen has already put both here: the place in view, and the feature
selected. `/zoom` loads nothing, so JOSM shows the data it holds, edits and
all, and selects among it; a contour, or anything drawn here, has a negative
id and is in no layer of JOSM's, so the place is sent alone and the status
line says why nothing was selected. A node goes before its way, the most
particular first.

The request is Qt's, on the UI thread's event loop, three seconds at most: a
JOSM not running is a status line telling the mapper to start it with Remote
Control on, and its own refusal - a 400 with its reason - is said in its
words. The address is `josm/url` in the INI, the loopback port by default.

The tests stand a server on a loopback port up as JOSM, answering as it does;
nothing leaves the machine. Six mutations, each failing a test: a drawn way
selected, top and bottom swapped, a refusal said as JOSM not running, the
selection not sent, the button not wired - and a JOSM that takes the request
and never answers kept quiet, which the first version did: the transfer
timeout cancels a reply, and so does a newer request replacing it, and only
the second is to say nothing. The replaced are recorded as they are aborted.

## The three measurements

Taken on a copy of the gobras 3x3 as the mapper left it on 8 October: the
contours tidied by hand with the checks panel, and the main map's 204 spot
heights within the contours imported. Over it, through the editor in a script:
the main map's water imported live, 4,920 features; Shift+B on every river; and
G then F on every lake. Each stage written as a zone and built by
`server/bin/danu-build-zone` off the server, with its paths pointed at the copy
- which ran to the 3 arcsecond derivative and the rasters and stopped at the
contour extract, wanting the system's `python3-pyosmium`; everything measured
comes before it.

**The lakes.** 2,137 lakes, 228 levelled and flattened. The 1,909 refused are
almost all ponds no graded river reaches and no contour crosses - nothing to
grade from. Cells within half a metre of the lake's level:

| | lakes | cells | at the level | wholly |
|---|---|---|---|---|
| burned, not flattened - server 1" | 215 | 74,317 | 28.0% | 53 |
| flattened - server 1" | 215 | 74,317 | **99.15%** | 200 |
| flattened - editor 3" | 180 | 8,260 | 99.33% | 172 |
| flattened - server's 3" `.hgt` | 180 | 8,260 | 97.13% | 132 |

The worst at 1" are lakes at sea level - Gazzag Lake, Pax Nova Lake, Firebird
Water - at 0 to 1 m: the land clamp lifts enclosed water at 0 to 1 m unless it
is held at sea level, and says so in its own notes. The
`.hgt`'s misses are lakes of a cell or two, averaged with their shore on the
way to 3". The editor at 1" is the server's code on the same squares, held to
it by the golden test; at its default 3" it builds natively and reads flatter
than the `.hgt`, which is the 1" averaged.

**The burns.** Shift+B on every chain the grade found a climb on burned 86
climbs on 28 chains, in 609 s; by the grade, 130 climbs and 3,058 m to 44 and
978 m. On the surface - the server's 1" DEM sampled every 15 m along each way
in its own direction, ascent counted past a metre of hysteresis - the 28
chains, 259 km of river, climb 5,046 m before and 3,120 m after: 38% less. Less
on 26, the same on one, and Suunardi Creek 6 m more. Bass River 736 m to 452,
Suunardi Creek South 315 to 55, the Bosco River's two chains 256 to 79 and 609
to 446. The surface keeps more than the grade does because it climbs on the
spans no burn was run on - a river drawn over ground its contours do not hold
in a valley - and on the 44 climbs refused.

On the hillshade, at the three places the burn moved most ground - 150 to
225 m at the deepest cell: a stream that ran over broken hills runs in a
channel through them; a river that crossed a ridge runs in a V-shaped gorge cut
through it, its tip left a hill of its own; and one runs in a notch through a
hill's flank. Each reads as a valley, and its walls are straighter than the
ground round them - the setback rim, one contour a setback. The rest of each
picture is the same ground.

**The spot heights.** Of the 204, 38 are a summit the measurement can judge
cleanly: above the level of the innermost ring round it, alone in that ring,
the ring holding no other contour, and not on R38's list. On the server's 1"
DEM:

| | the top | cells at the top |
|---|---|---|
| the rings alone | the ring's level, median 325 m | median 36, up to 110 |
| with the spot heights | the spot height's value, to 0.05 m, at all 38 | 1 for 89%, 8 at most |

The eight-cell tops are spot heights a metre above their ring, where the
whole small ring is within a metre of the top. Colonie Hill, set to 286 m on
the main map, stands in a 250 m ring holding ground to 450 m - open contours
inside a closed one - and is not among the 38.

## What phase 6 has done so far

Checks and polish, in six steps - see *Phase 6* in `spec.md`.

## H1a, what the files say

The checks panel's fifth list, under a heading a kind, three rows of the
validation table that need no surface:

- **ways over 2,000 nodes, and over 10,000** (R30). Save splits them; until
  then a row says which limit - the API's refusal, or GDAL dropping the way
  without a word.
- **an `ele` that is not a number** (R31), on a way or a node. The build drops
  it, and said so only in its log. The main map's Kettle Lake, `ele=1,853 Ft`,
  is the one in the gobras set.
- **a contour at a value off the square's ladder, used once or twice** - the
  advice line under the elevation panel, as rows to choose. On the gobras set
  after phase 5, 26: 113 and 135 in N20E086, the spec's own example, and the
  low ground's 9, 13, 35, 55, 90 and 91 m.

The advice line under the elevation panel went once the rows were in: the
same values, twice over, and the line could only show six. So did the save
report's note on the status line, and with it the ladder a save was handed and
the `infer` it ran on every square saved.

All three are asked of a whole square again on any edit to it: 12 ms for
N20E086's 260,000 nodes and 7,000 ways, 0.04 s for the 3x3, so nothing
cleverer. A row selects its way or node and brings it into view.

Eight mutations, each failing a test: a way at the limit counted, the GDAL
limit not told apart, nodes not asked for an `ele`, a number taken for not
one, every value listed as off the ladder, the index not following an edit,
the panel not told of one, and a row not selecting.

## H1b, what lies inside the rings

The checks panel's sixth list, the last two rows of H1:

- **water spanning contours** (R33) - a lake, a closed `natural=water` way or a
  water relation, with a contour at another level inside it. Flowing water is
  no body: a river area descends along its course (R27). A contour at the
  lake's own level is not another level - flatten leaves those touching the
  shore - and nor is a vertex it shares with the shore, by node, not by place. The row
  selects the lake, for F.
- **rings with nothing inside** (R39) - a closed contour holding no other
  contour and no spot height: a hilltop or a hollow with nothing to say how
  high or deep it goes. A report, so under a heading that starts folded and
  puts no mark on the map. Removed 2026-11-01, with its area in Preferences:
  it said little a mapper acted on, and its rings were asked again on every
  edit near them.

**Inside is a vertex in it, or a segment across it.** The first version took
a vertex in the water, by crossings of a ray with every ring counted together
so that an island is a hole. A contour with a vertex either side of a small
lake is in neither, and the first test said so: counting segments that cross
the outline - properly, so a contour touching the shore at a node does not -
took the gobras lakes spanning contours, before flattening, from 132 to 233.

**On the gobras 3x3** after phase 5's burn, 233 lakes span contours and 3,882
rings hold nothing; after its flatten, 3 lakes and 3,758 rings. The 3,882 are
gobras's knolls, drawn a ring each - which is why it is a report, and why it
reports only a ring of some size. Half the 3,758 are under 0.6 ha, a knoll a
few dozen metres across, where a spot height would say nothing the ring does
not; 1,552 are 1 ha or more, 170 are 10 ha or more and 58 are 25 ha or more.
So 10 ha by default, `checks/bare_min_hectares` in the INI, and the row says
the ring's area: 182 after the burn, 170 after the flatten.

**Kept as edited.** Per square, the contours by their boxes. An edit asks
again only the rings and lakes round what moved: the points an edited line or
outline had and has not, or has and had not, and where an edited spot height
was and is. Asked of every ring in the edited contour's box instead, a node
moved on N20E087's 2,000-node contour asked 632 rings and took 135 ms; this
way it is 15 to 37 ms. The lakes are read again only when water is edited, the
spot heights only when one is or a way runs on or off one. The index over the
3x3 is 2.3 s, on the worker with the others, after a list membership test
that was quadratic came out: 5.8 s.

Fifteen mutations, each failing a test: no threshold, the INI's not read, the
area in the wrong unit; no crossing counted, for a lake and for a ring; an island not a hole; a shore vertex counted; the lake's own level
counted; flowing water a body; a spot height not asked; only the edited ways
asked again; the spot heights and the lakes never read again; the report
marking the map; and the report open. Three of them first survived - the
random-edit test spread its edits over the whole degree, so rarely inside a
ring - and the test now edits where the rings are.

## The checks' first scan, seen

"While the checks run there is no feedback," the mapper said. Captured every
0.7 s on the gobras 3x3: 13.8 s - six indexes now, H1 having added two - with
one grey line at the top of the panel over six empty white boxes and a greyed
button, and nothing on the status line. Now the panel comes to the front, a
bar counts the six and the line names the one being built, the empty lists
and the buttons are put away until there is something in them, and the status
line says it is finding them and, when they land, how long it took. The
worker reports a step before each index through `background.Job.report`,
queued to the UI thread. Four mutations, each failing a test: no report, the
empty lists shown, the bar left up, and nothing said.

## H2, what the surface says

The checks panel's seventh list: the three rows of the validation table only a
built surface can answer.

- **rivers which climb** (R29), on the DEM. A waterway sampled along the
  surface at its resolution, and the smaller of its ascent and descent - the
  climb it cannot lose whichever way the water runs, `checks.rivers`'
  irreducible ascent. The grade's climbs are the contours'; this is the
  ground's. On gobras after phase 5's burn, of 1,601 waterways 477 climb a
  metre or more, which the surface's own rounding reaches, and 162 ten: so 10
  m, worst first, placed at the run that climbs highest. One climbing most of
  its way and falling little is said apart, as drawn backwards - its fix is
  to reverse the way, not to move contours.
- **sea level off the drawn coastline** (R32), `checks.zero_line`'s question
  of the DEM's own zero line: a stretch over 1 km long and more than 500 m
  from any drawn `ele=0` vertex, in a square where sea level is drawn. The
  first look at gobras found two stretches of 184 and 114 km up to 60 km from
  any shore - the drawn envelope's edge, which is a zero line because the
  surface is 0 outside it; half the cells either side of them were outside
  the drawn mask. So a vertex is judged only with drawn area two cells either
  side of it, and what is left is 1 to 7 km stretches 1 to 1.5 km off a shore
  - the fill running out, which is what the row is for.
- **unreached ground** (R20) as area and fraction, a row a square, from the
  first pass's classes the overlay draws.

**Asked of the build's own grids, on its worker.** A snapshot of what the
checks read of the squares - the waterway lines, the drawn sea level - is
taken on the UI thread as the build starts, 26 ms over the 3x3, so the checks
are of the state that was built; the build's job asks them of its grids before
it hands the surface back, so the next build cannot be writing into the same
directory while they read. 0.4 s at 3 arcseconds, 1.3 s at 1. Only while the
checks panel is open: closed, a build takes no snapshot and asks nothing. A
check that fails costs its list and says so, not the surface. `zero_line`'s
`osmium` import moved into the one function that needs it, so the editor can
take its distances without it.

**Said as it stands.** While a build that will answer is running, the line says
so with a busy bar; when it lands, which build it was; once an edit follows,
that the next build will say again. On the gobras 3x3 at 1 arcsecond, through
the window: 157 rivers climbing, 25 drawn backwards, 8 stretches of sea level
off the shore, 3 squares with ground unreached. A sea level or a square row is
a place with nothing to select, and shows it.

Eleven mutations, each failing a test: the drawn envelope's edge judged, no
backwards, every bump a climb, unreached as a share of the whole square rather
than its drawn area, not worst first, a drawn island's shore taken for none,
the checks not asked after the build, a failing check failing the surface,
pending and stale not said, and a place row taken for a feature.

## H3a, slope and a scaling over the view

From the review of the phase 6 plan, two ways of showing the surface.

**Slope**, a fourth mode. The gradient of the Mercator DEM taken against the
ground: a Mercator cell is `metres` across on the map and that times
cos(latitude) on the ground, row by row, so 100 m a cell is 5.7 degrees at the
equator and 11.3 at 60 north. Coloured in degrees, as the hypsometric ramp's
colours mean metres - pale on the flat, yellow by 5, orange by 15, red by 30,
dark past 45 - so the ramp and the scaling do not apply and are greyed. The
sea stays clear. Composed in strips like the rest, each with a row of halo
either side so the gradient at a strip's edge has its neighbours; a test
holds a banded compose to the whole one. The legend reads 0 to 45 degrees and
does not pinch. On gobras at 3 arcseconds a hill's flanks come out orange to
red against pale lowland, the contours over them.

**The view scaling.** `auto` stretched the ramp over the whole set's land -
0 to 1,062 m on gobras - although its own docstring said "the land in view",
so a coastal stretch that rises 183 m read as one blue. `view` takes the land
in the part of the surface on screen: the window hands the panel the rows and
columns under the viewport once the map has been still for 400 ms, and a
recolour follows only if the scaling reads them and they changed - a recolour
is a second and a half at 3 arcseconds, on a worker, so not on every step of
a pan. With no land in view, the set's range. The range is the one place it is
decided, `Scaling.range_for`, so the compose, the legend and a preview's
rectangles agree. The legend's ends go to the metre - they read 1061.819 m
and 0.012 m - or a tenth where the span is under ten.

**The reading under the cursor**, asked for while this was under way: the
status line's bottom right had the active elevation - what a contour drawn
next would be - and where, and nothing of the ground. It now says what the
surface on screen reads there, from the arrays the layer draws so that a
preview's patch reads as it looks: "ground 100 m", or "slope 11.1°" while
slope is shown, "sea" at sea level, nothing off the surface. Over the gobras
hill at 3 arcseconds, 11.1 degrees on its flank and 1.1 in the lowland.

Twelve mutations, each failing a test: slope on the map rather than the
ground, no halo, the view window ignored, the sea coloured, the legend not
spanning the view, the panel dropping the window, slope pinchable, the window
not told; and for the reading, slope never read, rows and columns swapped, the
mode not followed, and the sea read as ground.

## R38, a spot height in no ring

"Rogue spot heights, created by a mapper ignorant of the DEM": the main map's
Suprrina Hill, 69 m, 100 m from the 5 m contour, and Apson Hill, 192 m, 432 m
from the 10 m with nothing over 30 m within 2.7 km. R38 had judged a spot height
only against the rings round it, and neither stands in one; one in no ring was
left to R39.

**In no ring, a spot height stands between the contours nearest it.** So it is
judged against them: the first contour each of eight rays from it meets
within 3 km. More than a step of the square's ladder above the highest of
those is a summit nobody drew a ring round, or a height that is wrong; as far
below the lowest, a hollow, the same. Fewer than six of the eight meeting a
contour is too little to say. On the gobras squares, of the 29 spot heights so
judged, 12: Neetaukeit Hill 405 m among contours of 25 to 50 m, Paza Peak 309
m among 75 to 87, Apson Hill and Suprrina Hill, and down to Zunda Hill, 52 m
among 10 to 20. They are rows of R38's list, said as in no ring, with the
nearest contours' range.

**Kept as edited.** The contours as segments, a way at a time, so an edit
replaces its own; a spot height in no ring is asked again when a point of a
contour within 3 km of it moved, rather than when anything in the edited
contour's box did - for a long contour that box is most of the square, and
the first version asked 112 spot heights again, at 105 ms an edit. The rings
are now kept the same way, an edited way's replaced: rebuilt whole they had
been 48 ms of every edit since R38 came in. 16 to 19 ms now, on N20E086, and a
random-edit test holds the kept list to a fresh scan.

Eleven mutations, each failing a test: no ring not judged, no step of slack,
below not asked, too few directions judged, the farthest contour taken for the
first, an edit not asking the spot heights within reach of what moved, a
deleted contour's segments kept, the panel not counting them apart - and the
two the review found: what moved gathered across the edit's ways by symmetric
difference, so a node two of them share cancelled itself out; and the reach
taken from a segment's ends, a fixed 2 km of slack, so a long segment passing
close with both ends far off was not met.

## H3b, measure and profile

One tool, M or the ruler on the map, for both: a line and what lies along it.
Points clicked, ended by a double click, Enter or a right click - the draw
tool's gestures - or a drag, which is a straight line of its two ends. While
it is drawn the status line reads the length and the ground at the cursor
against the start; ended, the profile panel, docked along the bottom, gives
the length on the ground, the ground at the ends, the rise and gradient
between them and what the line climbs and falls along the way, and draws it.

**The ground** is read a cell apart from the arrays the layer draws, by the
arithmetic the status line's reading uses, so the two agree; and only from an
exact surface, the spec's rule for any measurement. While a preview stands
the panel says so and draws nothing, and the window tells the tool when the
exact build lands. With no surface built it measures the distance alone.

**What it crosses** is the layer's to say, from the grid of contour segments
the grade's crossings already read, and the water by each way's rectangle as a
click on water is picked: the contours at their values, a lake at its level, a
river at the level between those its vertices carry either side - and none
past the first or the last, since a river's level is not carried beyond where
anyone gave it one.

**The climbs.** The grade's question first - ground above the lowest the line
has been, walking it as drawn, `OGF::Terrain::RiverProfile`'s - and on a 25 km
line across gobras' rolling lowland it shaded nearly all of it: everything
after the first dip counts. A climb is now a rise from a trough to the peak
after it, a turn wanting a metre of fall or rise so the surface's rounding is
not one. Drawn down a valley, the shading is still where water could not run;
across a hill, it is the hill's near side. Shaded in the profile and red on
the map, and a climb clicked takes the map to it.

**Kept.** An ended line stays when another tool is taken up, and is measured
again as the edits made against it land - once they pause for half a second,
since an edit makes the layer's crossing index stale and asking it again is
0.3 s on the gobras 3x3; 2 ms otherwise. A line half drawn goes with its tool.

On gobras at 3 arcseconds, a 21 km line from the Gobras City lowland into the
hills south: 5 m to 75 m, 121 m up and 51 m down along it, 30 contours crossed,
eight climbs, the last 60 m over 2 km. The squares hold no water yet, so the
water is held by tests: a stream between levels of 40 and 20 m crossed at 25,
and a lake at its 33.

**After review.** The status line's reading and the profile read the cell
under a point by one function, `along.sample`, rather than by two that were
said to agree; and a line off the surface and back on neither climbs nor
falls across the gap - the review's, the jump from the last cell before to the
first after counted as ground walked. A profile panel the mapper closed stays
closed when the line is measured again after an edit; a line ended shows it.

Sixteen mutations, each failing a test: rows and columns swapped in the
sampling, the last climb dropped, no metre of fall before a turn, the trough
followed only when the ground falls a metre below it, a river's level carried
past its last, distance in scene units rather than on the ground, a preview
not refused, a lake's level and a river's not read, an edit not measuring
again, a drag not a line, a crossing put at the wrong end of its segment, the
window not telling the tool of an exact build, a climb or a fall across a gap,
and a closed panel shown again.

## H3b again: slope, the map's colours, and no climbs

**No climbs.** Asked what the red meant and what to do about it, there was no
good answer: on a line drawn anywhere a climb is only the ground going up, and
the profile already shows that. It meant something only along a river drawn
downstream, where the grade already shows the climbs on the river's own
geometry and the burn mends them. Gone, from the profile and the map.

**Slope.** A switch over the profile, Elevation or Slope. The slope is the
ground's as the map's slope mode gives it - `shade.slope_degrees` over the
cells the line's box holds and one round them, read at each point's cell - so
it is the status line's "slope N°" along the line, not the gradient of the
line itself, which the elevation profile already shows. The steepest goes in
the summary: 10.1° on the 21 km gobras line, where the hills begin. In slope,
what the line crosses is ticks along the foot, since no slope is theirs.

**Filled in the map's colours.** Under the line, each stretch is the colour
the map gives that place, from the legend's own colours - `Legend.colours`,
which the bar now draws itself with - so the profile, the bar and the map
cannot differ: the ramp through the scaling in force, pinch and view
included, or the slope's colours while the map shows slope, whichever the
profile is drawn as; grey in hillshade, which has none. The legend says when
its colours change, and the profile repaints.

**A click on the profile** takes the map to the place, as a climb clicked did.

Ten mutations, each failing a test: rows and columns swapped in the slope's
cells, the slope window's first row taken for the grid's, the mean taken for
the steepest, the fill by the ground while the map shows slope, colours in
hillshade, the legend not saying its colours changed, the fill grey always, a
click on the profile not taking the map there, the switch not switching, and
the slope plot drawing the ground.

## H3c, the difference

"What have I actually changed?" A fifth way of showing the surface, beside
shaded relief, hillshade, relief and slope: the exact build less the published
DEM, red where the ground is higher than the server last built it, blue lower.

**The published DEM** is the zone's `dem-<zone>.tif` on `data.opengeofiction.net`,
6 MB for gobras, built 23 September. Fetched on a worker the first time the
difference is shown and kept in the cache directory, its modified time the
server's, so later looks ask with If-Modified-Since and are answered 304; a
server that cannot be reached leaves the copy held in use, said in the status
line. The fetch is `danu.core.published`, not `danu.surface`: the build's
package fetches nothing, and `test_build_offline` holds it to that - it
caught the first placement.

**Onto the map's grid.** Warped bilinear onto the Mercator grid the layer
draws, as the build's own DEM is, and subtracted there: NaN past the
published extent, and sea in both no difference whatever depth the server gave
its sea. The colours are a diverging ramp over ±a span: the 98th percentile of
the cells that changed by half a metre or more, to a tenth and then up to a
figure that reads - 1, 1.5, 2, 3, 4, 5, 6 or 8 a decade - and never under 5 m,
so one bulldozed hill does not wash the other edits out. Under half a metre is
clear, and what shows is what moved. The legend reads ±the span and does not
pinch; the ramp and scaling are greyed, as for slope; the status line reads
"changed +12.0 m", "unchanged" or "not published"; and the profile fills under
its line with the difference along it.

**Of an exact build only.** Worked out as a build lands - on a worker, 2 s on
the gobras 3x3 at 3 arcseconds once the file is held - and kept with it; a
preview's patches recolour nothing in this mode, so the difference shown is
always an exact build's, the spec's rule for a difference.

On gobras at 3 arcseconds, 380,000 of 6.1 million cells changed by half a
metre or more since 23 September, a median of 2.4 m and a span of ±40 m; at 1
arcsecond 436,000 of 55 million, a median of 8 m and ±100 m.

Fifteen mutations, each failing a test: sea in both made a difference, the
unchanged left coloured, the unchanged counted in the span, the largest
change taken for the span, the sign turned, the published extent's edge read
as 0, a 304 not kept, an unreachable server not falling back on the copy, a
preview recolouring the difference, a new build keeping none, the fetch made
for every mode, the legend pinching, the ramp left choosable, the profile
filled with the ground, and nothing ever said unchanged.

## H3d, magnify

A loupe at the cursor, because contours are drawn at cell precision and the
map is not: at zoom 14 a 3" cell is ten pixels and a 1" cell three, and a
mapper drawing there cannot see which cells a contour runs through or where
two come into one. V, or the lens under the tools, turns it on; a circle 240
px across centred on the cursor shows the map four times over, and shift and
the wheel step it through 2, 4, 8 and 16 - shift and the wheel zoom the map as
before while it is off.

**The scene again, not the screen scaled.** `QGraphicsScene.render` draws the
60 px about the cursor into the loupe, so every layer paints at the loupe's
scale: cosmetic lines stay a pixel wide, labels are the size they are on the
map, and the measure line or the contour being drawn is in it as it is drawn.
The loupe is drawn again when anything in the scene changes, and a paint is 10
ms on the gobras 3x3 at zoom 14. Two layers are told they are in the loupe for
its render. The surface draws its pixmap unsmoothed, so a cell is a square of
its own colour, and the loupe draws the cells' grid over it once a cell is 8
px across each way. The tiles stay at the map's zoom, scaled up: they are the
background, and left alone the tile layer asked for tiles one to four zooms
deeper wherever the loupe went.

**It takes no click.** `WA_TransparentForMouseEvents`, so a press lands on the
map under the cross, and the tools go on as they were. A child of the view, as
the legend and the map's buttons are, and hidden when the cursor leaves the
viewport.

Twenty-one mutations, each failing a test: the surface smoothed in the loupe,
or left unsmoothed on the map after it, the map's own paint ignoring the flag,
the grid always drawn, or never, or for cells too short to see, the
magnification not applied, the loupe off centre, shown while off, following
while off, not hidden off the map - by the view or by the loupe - not shown on
turning on under a cursor already there, taking the click, shift and the wheel
zooming the map while it is on, or stepping the loupe while it is off, the
magnification wrapping past its end, the button not turning it on, the tiles
fetched deeper or left capped after, and not drawn again when the scene
changes.

## H4a, autosave and recovery

H4 in three: this, the session file (H4b), and the usage log (H4c).

**What is written** is each dirty square's change since its last save, as an
OSM change file: what its edits created, modified and deleted, against the
file it was read from. Its cost is the size of the edit - on the gobras 3x3,
a contour drawn, a node moved, a way deleted and one reshaped in each of two
squares is a 12 KB and a 3 KB file and a 5 ms flush, where saving N20E086 is
ten seconds of xz.

**What the edits touched** is kept by the history, not found by comparing
the square with its file, which would mean holding a second copy of a square
that can take 860 MB. Every command says exactly which nodes, ways and
relations it changes, `Command.touched`, from its own fields as `ways()`
does - but exact, where `ways()` and `spots()` are for redrawing: a relation
is named, and so is every node a removal takes with it. The history asks it
before each apply or undo and again after, since an apply fills in what it
removed and an undo empties it, and keeps a journal a square: each id
touched since the save, and whether the file holds it, which is read the
first time the id is touched - held now, if the command named it before it
ran; held, if it was named only after, as the orphans a deletion takes are.
A save forgets what it took into the file, up to the history's generation
when the text was taken, so an edit made during the write stays in the next
change.

**The order is part of the change.** The build burns ways in the order the
square holds them, and a way an edit replaces goes to the end - so a square
put back with the right ways in the wrong order would be a different
surface. The change carries its tail, what ends the square, found by walking
back from the end while what is met was touched; the recovery puts the tail
back at the end in that order. Put back, the square is the one that was in
memory, order and all.

**Held to that by the whole suite.** `DANU_CHECK_JOURNAL=1` checks every
step any test does, undoes or redoes: the change the journal gives, through
its text and back, put onto a copy of the square as it was at its last save,
is the square as it now is - every node, way and relation, in their order.
It passes over the 1,145 tests; with the orphans of `DeleteWay` left out of
`touched` two of the core tests fail, and with those of `ReplaceWay` five of
the interface's.

**The store**, `~/.local/share/danu/autosave/<zone>-<hash>/`, holds a change
and a manifest a square: the file the change is against with its size and
modified time as read or last saved, the order, and the counts. The change
goes under a name of its own and the manifest naming it is moved into place
before the last change is removed, so a kill at any moment leaves a whole
pair. Written five seconds after the edits stop and at least once a minute
while they do not; taken away when the square is saved, or thrown away on
closing, and only by the run that wrote it - an earlier run's is the
mapper's until offered.

**Recovery** is offered as a working set opens, for its squares: each change
put onto the square as read, one step for all of them, which an undo takes
back, and the squares dirty. Refused where the file has changed since, said
in the offer. What is not taken is set aside as an `.osc` JOSM can open, and
leaving a set with unsaved edits writes them first, kept for the next time
it is opened. Killed with SIGKILL on the gobras 3x3 4.8 s after the last
edit, the next run put both squares back exactly.

Twenty-one mutations, each failing a test: whether the file holds an id
taken as always, or read after the command ran as well as before; the tail
left out, or not put at the end; the journal not forgotten on a save, or
forgotten past an edit made during it; deletions not applied; the note
before an apply or before an undo left out; the old change removed before
the manifest is moved; the file's stamp not compared, or not taken on a
save; an earlier run's autosave taken away by a flush; the timers armed by
opening a set, or not by an undo back to clean, or the idle's or the
minute's not at all; a save, a discarding close or leaving a set not seen
to; and what is not taken left where it was.

## H4b, the session

`danu/ui/session.py`: `session.json` beside the autosave, holding the
working set, the view (centre and zoom), the window's geometry and Qt's saved
state of its docks, the layer and its opacity, every choice on the surface
panel and the resolution of a surface built, the tool, the loupe and the
active elevation. A surface is never kept, only how to make it: one that was
built is built again as the set lands - four seconds at 3" on the gobras
3x3.

Written a second after any of those changes - the view coming to rest, a
style, a tool, a layer, the set landing - and on closing, so a kill loses at
most the last second. Read by `main()` when Danu is started with no square:
the window and its docks put back before it is shown, so it opens there
rather than jumping, then the choices, then the set opened; the view, the
elevation and the surface once it has landed, after the window's own fit to
the centre square. What a square holds is the squares' and, unsaved, the
autosave's: reopening the set makes the recovery offer as any opening does.

Run twice through `main()` against a data directory of its own: the first
opened gobras at N20E086, built the surface, moved to zoom 13 at 86.4, 20.4
and chose relief; the second, given nothing, opened there, in relief, with
the surface built again.

Fourteen mutations, each failing a test: the zoom, the centre, the elevation,
the tool, the loupe, the layer, the mode or the docks not put back; the
surface not built again, or said built when none was; the session not
written on closing, or not as things change; a zone that is gone opened
anyway; and a file of another version read.

## H4c, the usage log and its replay

`danu/ui/usage.py` writes a JSON line an event under
`~/.local/share/danu/usage/`, a file a run, the last twenty kept, each line
flushed as it is written so a crash leaves the log whole. An event filter on
the map's viewport and on the view takes the input as Qt delivers it - a
press, a release, a double click, a move while a button is held, a wheel
turn, a key - with the place on the ground, the zoom, the centre, the tool
and the active elevation. A press carries what it could mean: the node within
the snap radius and how many pixels off, the contour within the pick radius
and the segment, the spot height - the print that found the phase 3 review's
two misread bugs, kept. Actions are logged by name, connected ahead of their
own slots so the line comes before what they did; a tool and the loupe by
what they became, since their buttons do not trigger the actions. The
editor's new `stepped` signal gives each step done, undone or redone, with
what `touched` names, and its messages are logged as said.

**The cursor between inputs matters.** The first replay of a test log drew a
contour the recorded run had refused: the tools keep the cursor from the
last move, a draw click's crossing check reads it, and the log had dropped
hovering. Every hover would be sixty lines a second, so the cursor's last
place is written just before the next input instead - which is all of it the
tools keep.

`danu/ui/replay.py` plays a log back: the set opened, then each input at the
same place on the ground with the view at the logged zoom and centre and the
elevation set to the mapper's - a snap radius is in pixels, so the zoom
decides what a press reaches - and each action triggered by name. What the
tools do in answer, the steps and the messages, is held against what the log
says they did, and the first input where they part is reported. Files changed
since the log was written are said before anything is played; saves and the
imports are not replayed.

Recorded and replayed on the gobras 3x3 through real events: a stroke of 25
moves that made a 16-node contour, a line of clicks refused where it crossed
it, an undo and a redo - 44 events, every outcome as logged, and the square
the same, in 4 s.

Sixteen mutations, each failing a test: hovering logged move by move, or its
last place not at all; the press's snap left out; the replay not at the
logged zoom, centre or elevation; the log made after the menus, so an action
comes after what it did; a step done, or one undone and redone, not told; the
keys not logged; a line that does not read raising; changed files not said; old logs
kept; lines left in a buffer; a parting not reported; and the wheel not
replayed.

## H5, the surface in JOSM

`danu/ui/wms.py` serves the surface as a WMS on the loopback, and Shift+J
asks JOSM's remote control to add it with `/imagery` - JOSM's own `{proj}`,
`{bbox}`, `{width}` and `{height}` left in the GetMap URL it is given. One
layer, `danu`; GetCapabilities and GetMap; EPSG:3857 - JOSM's Mercator, with
its older names taken for it - and EPSG:4326, latitude first under 1.3.0.
The port is 8115 unless the INI says, so a layer JOSM keeps from one day to
the next finds Danu again; another is taken if that one is in use.

**Each request colours its own.** The layer keeps no array of its colours -
0.88 GB at 1 arcsecond - so a GetMap takes the cells under its pixels,
nearest, a stride apart where a pixel spans many, and composes that window
with the layer's style and the colour scale of its last whole recolour: work
in proportion to the pixels, not the surface, and colours the map's own. The
window carries a stride of halo and its own geotransform, so slope is the
ground's at any stride and at a tile's edge. On the gobras 3x3 at 3", a
256-pixel tile is 8 to 24 ms from zoom 8 to 17, and 1024 pixels square over
the set 142 ms; at a point, a tile's colour is the map's to the byte.

**Kept current, cheaply.** Each answer carries an ETag of the layer's
revision - which every new surface, recolour and preview patch counts up -
with the style and the scale, and `no-cache`, so JOSM asks again and is told
304 until the map has changed. The PNG is written with zlib so the server's
thread never touches Qt, and the server reads the layer's surface and style
as they stand, never waiting on the UI thread nor making it wait. 127.0.0.1
only; started the first time it is asked for, stopped on closing. If the
port is in use - another Danu, as a rule - another is taken, and the status
line says a layer JOSM kept will not find it.

Not tried against a running JOSM in the making of it - the tests stand a
remote control up on the loopback, and the mapper's JOSM was left alone.

Nineteen mutations, each failing a test: the window coloured over its own
range, not the surface's; slope without its halo, or at the cells' spacing
rather than the stride's; EPSG:4326 taken as metres, or 1.3.0's axis order
ignored; the tag blind to the style, or to the layer's revision, or a preview
patch not counting it up; no `no-cache`; any address bound; the
size limit gone; any projection taken; the PNG's filter bytes misplaced;
pixels off the surface coloured; the difference left out; JOSM asked for TMS;
the server left running on closing; and a JOSM asked with no surface built.

## H6, zooms 19 and 20

The map went to 19, the tiles' limit; it goes to 20 now (`mercator.MAX_ZOOM`).
The scene is still measured at 19, so 20 is a view scale of 2 and nothing
else moves: the tile layer asks for 19 and draws it stretched, and the
contours, water, spot heights, selection and overlays are vector and draw at
any zoom. Measured on the gobras 3x3 at 20: only 19's tiles asked for, and a
zoom from 20 to 19 and back about a point leaves it where it was, to the
scene unit. Zoom in is greyed at 20.

Why 20 and no further. The view's scroll bars are ints, and the scene with
its margin of a world each side is 3 * 2**27 units across: at 20 that is 805
million pixels, inside 2**31; 22 would overflow it. And 20 is what the case
that raised it needs. The Water of Meeonoa on gobras, a stream a median
1.4 m from the outline of the river area it runs in, is 5 px from it at 19,
inside the 8 px pick radius; at 20 it is 10 px, outside it. A test draws the
two 1.4 m apart: a click 3 px off the stream picks the outline at 19 and the
stream at 20. Preferring a line to an outline, and cycling through what is
under the cursor as JOSM does, stay with the interface review.

## H6a, the menus and panels

The Edit menu had taken every action as it came. Now there are five menus:

- **File**: open, recent, save, save as, a new blank square, the username,
  quit.
- **Edit**: undo and redo; delete, delete contour, split and unglue; the four
  tools; a **Water** sub-menu (import, set level, grade, grade the river
  network, flatten, burn and burn all) and a **Spot height** one (import);
  cut out the loop chosen (Edit › Cut out loop).
- **View**: magnify and Show in JOSM; the surface panel's three overlays;
  a toggle for each of the seven panels; Reset panels.
- **Elevation**: the steps, the metre nudges, pick under cursor, sea level and
  re-read ladder.
- **Surface**: rebuild, pinch, and Show in JOSM for the surface (Shift+J).

The labels are shorter, the explanation left to the tooltips. Every action
keeps its name (`edit.grade`, `view.josm_surface`), so the INI's keys and the
usage log mean what they did. The checks panel is titled Validation, ahead of
its tree in H6d.

The three overlays in View are their own actions, each kept in step with the
surface panel's box both ways. Single-level ground is part of the unknown, so
it is greyed while unknown ground is off.

**Panels never float.** Under Wayland Qt cannot grab the mouse for a floating
dock window, so one let go of could not be moved again (`This plugin
supports grabbing the mouse only for popup windows`). Each panel is closable
and movable only, and `restore_layout` - the session's restore and Reset
panels both - docks any panel the saved state left floating, as a session
from before this step may. Closing a panel was a way of losing it: Layers,
Surface, Elevation and Selected had no menu entry. View has all seven.

**Reset panels** is the window's `saveState` taken once the panels are
built, before a session is restored over it.

## H6b, the map's buttons

**The layers** were a panel of three radio buttons and a slider. They are a
button on the map now, under zoom, its popup a `QMenu` holding the same
widget (`LayersChooser`, in `danu/ui/layers.py`) through a `QWidgetAction` -
a click on a radio or a drag of the slider keeps it open. It is still one
layer at a time. A session saved before this step names a `layers` dock that
no longer exists, and Qt's `restoreState` passes over it.

**The tool in use.** The buttons had Qt's own checked look, a shade darker,
which the review could not tell from the rest. A stylesheet on the column
draws every button flat on the palette's button colour and fills a checked
one with the highlight; each checkable button's icon has a second pixmap,
drawn in the highlight's text colour, for its on state. Both come from the
palette, so a dark desktop gets the same contrast.

**Undo, redo, delete, split and unglue** are buttons, each clicking the
window's action, so the usage log has it by name as it has the key. Undo and
redo are greyed by the history. Delete, split and unglue are greyed by
`EditController.applies`, which asks the selection what the edit would:
`edits.split_refusal` and `edits.unglue_refusal` are the tests `split_way`
and `unglue_node` begin with, factored out so the button and the edit cannot
disagree - a test puts every node of every way of a board to both. Only the
buttons grey: P with nothing to split still says what to choose. The unglue
test looks through the square's ways for another holding the node, 0.7 ms on
Artana's 3,345.

New icons, drawn as the others are: arrows turning back for undo and redo, a
bin for delete, scissors for split - a line broken at a node was drawn
first, and read as a crosshair - and two contours drawn back from where they
met, each to a node of its own, for unglue.

**Fifteen buttons** do not fit down a short map: at 900 by 480 the column was
taller than the viewport. They are laid out by hand now, a group at a time,
a group that would run off the bottom starting a column beside it.

## H6c, the panels

`danu/ui/widgets.py` holds what the three panels share:
- `unit` puts a small "m" at a field's right, in place of the " m" suffix
  inside it. The suffix was in the way of a mapper selecting the value to
  type over it, and no other field carried one.
- `info` is an "i" whose tooltip holds an explanation, drawn flat in the
  text colour as the map's icons are - the style's blue disc stood out.

**Elevation.** The keys were a paragraph of grey prose under the ladder line.
They are the tooltip of an "i" beside it, a key a line. Active, Small step
and Big step carry their unit beside them.

**Selected.** The elevation and a flatten's draw-back carry their unit beside
them. A right click on the name offers Copy name, greyed when there is none,
and on Where, Copy ID and Copy URL - a copy button beside Where was tried
first and looked out of place beside Name and Tags. `describe` sets
`Info.osm` to the object upstream:
- a lake or river area chosen whole, or a way that is a ring of a water
  relation, gives the relation - the lake is what a mapper means;
- a spot height, or a point on a river, gives the node;
- a contour, or a node of one, gives the way.

An upstream id is copied as `w633126`, or as its page on the server. A
local one, negative, is copied too - `w-49942840` names the contour in a
message or an issue - but has no page, so Copy URL is greyed for it. The
server is `ogf/server` in the INI, `https://opengeofiction.net` until H6e's
preferences say otherwise.

**The Selected panel's width** is fixed by what it may show, not by what it
does. Choosing a lake showed its grade and flatten buttons, wider than the
rest, and the left column widened; a river's reason and buttons made the
panel taller than the column had room for, and the window paid in width.
Either way the map beside it jumped by 40 to 70 px - which CI found as a
lake's level label leaving the place a test read it. The panel is as wide
from the start as its widest selection, and scrolls a selection taller than
the room.

**Surface.** The three overlays are Unknown ground, Single-level ground and
Envelope, with the old wording and the requirement each is (R20, R21) in
their tooltips. Single-level ground is indented under Unknown ground and
greyed while it is off, as the View menu's has been since H6a. Show in JOSM
under them clicks the Shift+J action.

## H6d, the validation tree

The checks panel had grown to seven lists, each with a paragraph above it -
"No contour crosses another in this working set" for a check with nothing
to say. It is the Validation panel, one tree as JOSM's validator is, without
JOSM's severities: Danu's checks have none.

A node a check, in a fixed order (`checks_dock.CHECKS`): crossings, loops,
touches, spot heights; the files' three kinds; the rings' two; the surface's
four. The label is the check's name and its count; the tooltip says what it
means and what to do - the old headings' wording - with the breakdown the
summary lines gave ("2 nodes two levels share, 1 duplicate") above it. A
node with nothing under it is greyed. Nodes are not rows: choosing one does
nothing. They start folded, as JOSM's do - 179 bare rings on the gobras 3x3
would otherwise push every other check off the panel - and a node opened
stays open as the checks follow the edits.

`_fill` replaces one node's rows, keeping the row chosen where its finding is
still listed, by the key each check kept before. Choosing a row sends what
the check's list sent: `chosen`, `loopChosen`, `touchChosen`, `spotChosen`, or
`findingChosen` for the files', rings' and surface's findings. Cut out loop
is enabled only while a loop is the row chosen.

A row flags a place, it is not a sentence: "the" and "it" are gone from the
rows - "150 m ring, way 4878968 - 18 ha, nothing inside", "Nate Peak 149 m -
below 150 m ring round it". The tooltips, which explain, keep theirs.

The surface's checks keep their state on their nodes: "(no build)" until a
build has said them, "(building…)" while one is running, and "stale" beside
the count once edits have been made since; the tooltip says when the build
was. The busy bar they had is gone. The first scan still shows a bar a check,
its text naming the check being found, in place of the tree.

## H6e, preferences

Everything below was in the INI and only there. `danu/ui/preferences.py` is a
dialog of three tabs, from File › Preferences…; it writes the settings, and
`MainWindow.apply_settings` puts them to use.

- **General**: the small and big steps - the Elevation panel's, set there too
  (the area bare rings were reported from went with them, 2026-11-01).
- **Keys**: every action under `[keys]`, listed in the menus' order by where
  it is in them (`MainWindow.action_labels`: "Edit › Water › Grade"), each
  edited in place with a `QKeySequenceEdit`, one key each, clearable. A key
  two actions would share, or one of the keys not rebound here - Open, Quit,
  Preferences, Rebuild - is refused on OK and said under the table. A key
  back at its default is taken out of the INI rather than written there, so
  a later change to the default reaches it. Defaults puts every one back.
  A key changed holds at once: on the action, in the map buttons' tooltips
  (`MapControls.retip`), and in the Elevation panel's "i".
- **Servers**: the OGF server, Overpass, the territories and their owners,
  the published DEM and JOSM's remote control, each a line empty for its
  default, which it shows; and the port the surface is served to JOSM on.
  `Settings.url` reads an address where it is used, so a change holds from
  the next import, fetch or copy. The defaults are read from their modules
  as asked (`default_url`), not copied at import: the UI tests point the
  territory module at files, and a copy taken at import was the real server
  - the guard against the suite reaching OGF's servers caught it.

## H6f, signing in to OGF

The username was typed in, "as the wiki has it" - and the wiki's is not the
server's: Wangi on the wiki, wangi on opengeofiction.net, and the territory
administration data holds the server's. A typed name was a guess at that,
and the check compared without case to forgive it. Danu signs in now, and the
name is the one the server gives; the comparison is exact, OGF's names being
case- and punctuation-sensitive.

`danu/ui/oauth.py` is the flow, on Qt's own networking:

1. `SignIn.start` listens on `127.0.0.1:8116` - the redirect registered for
   the public client `Danu`, so the port is fixed and not a preference - and
   opens the browser at `/oauth2/authorize` with a verifier's S256 challenge
   and a state, scope `read_prefs`.
2. The browser comes back to the listener. A request with another state is
   answered 400 and the listener kept, for the real one; an `error` is said;
   a code is answered with a page saying to close the tab, and the listener
   closed.
3. The code and verifier are exchanged at `/oauth2/token`, and
   `/api/0.6/user/details.json` with the token gives the display name and
   the roles.
4. Token, name and roles go into the INI - `ogf/token`, `user/name`,
   `user/roles` - and the INI is made its owner's alone (0600).

A browser not back in five minutes is given up. The port taken - another
sign-in, or anything else - is said rather than listened past.

**Signing out** forgets the three and posts the token to `/oauth2/revoke`,
not waiting on the answer. **At start** a kept token is asked who it is for:
refused (401), it is forgotten and the mapper told; the server not reached,
it is kept, Danu being usable offline; a name or roles changed on the server
are taken.

**Administrators.** An `administrator` among the roles is told so beside the
territory line - "(administrator)" - and warned off somebody else's ground
as anyone is, so as to see it. A moderator is no one special here.

The tests stand a thread in for the server's three ends, as
openstreetmap-website answers them, and play the browser with a GET to the
listener on a free port.

## H6f again: what is a territory

Signing in showed what a typed name had hidden: over gobras the status line
said "unknown territory (relation 304988)". `territory.json` holds more than
territories - 266 of its 1,103 relations carry a timezone, and 11 of those
are timezones alone, with no `ogf:id` and so no wiki record. 304988 is GOBRAS
PEN, +05:00, over all of Gobrassanya.

`TerritoryIndex.is_territory` says what is named under a square: a relation with a
record, whose status is not `outline`. An outline - AR047, Collab:Astrasian
Confederacy, owner admin - is split into the admin level 3 and 4
sub-territories it holds, which have the status and owner that matter
(AR047-03, Sainte-Agnès, open to all). None of the published files carry
`admin_level`, and outline says the same thing. Before the records are read
every polygon counts, said as unknown, as before.

Over the world, the 22,719 one-degree squares with a polygon under them all
still name a territory: none was under only a timezone or only an outline.
Gobras now reads "Gobrassanya (UL05a), collaborative"; its square to the
west adds "Alora (UL05c), owned by indyroads".

## H6g, importing squares

Danu read squares from a directory laid out as the server's
`dem/osm-squares` is, and left keeping one in step to the mapper.
`danu/core/mirror.py` mirrors a zone; `danu/ui/mirror.py` is File ›
Import… over it.

The server's directories are nginx autoindex pages: a link, a date to the
minute and a size in bytes. `zones` reads the subdirectories, `files` the
`.osm.xz` squares - EMPTY.osm.xz among them, which is mirrored like the rest.

**Two phases**, so the one question is asked on the UI thread:

1. `fetch`, on a worker: the zone's index, and each square the copy here
   does not match fetched beside it as `.part-<hex>`. Nothing in place is
   touched, a fetch that fails takes its parts with it, and parts a killed
   mirror left are cleared first.
2. `settle`, on the UI thread with the answer: the parts put in place by
   `os.replace`, and the manifest written.

**Changed here** is the manifest, `.danu-mirror.json` in the zone: each
square's SHA-256 as mirrored, its size and time here then, and the server's
size and date. A square whose size and time are as the manifest has them is
taken to hash as it says, and not read again. One that hashes as the
manifest says, with the server's size and date unchanged, is current and not
fetched - a second import of gobras is 0.6 s, the first
38 s for its 4 MB. One that hashes so but is newer there is replaced without
asking. One that does not, or that the manifest does not know, was changed
here, and the server's copy is fetched to compare: the same bytes are no
question; different, it is asked about in a dialog of boxes, each unticked,
and kept unless ticked. A square the server no longer has is left, and said -
one a mirror put there, not one of the mapper's own.

**The open set.** With unsaved edits, its squares are held back whatever
the server has - neither asked about nor replaced - and said apart from the
squares kept by the mapper's answer. Without, any replaced is read again: the set opened anew, and the
summary said once more when it has.

The parts are opened as any file is, not by `mkstemp`, whose files are their
owner's alone: the first real mirror put squares in place at 0600.

Open square starts at the import root, once it exists, until another root has
been opened from. The root is a preference (General), and so is the mirror's
address (Servers).

Then, from the review of H6g, the open dialog:

- A zone chosen as the root - the folder browser makes the slip easy - is
  taken for what it is: a directory holding squares and no zone of its own is
  a zone, the root is the directory above, and that zone is chosen, said
  under the list. A root that holds zones is a root though it holds a square
  too.
- The squares are a list of three columns, the name, the place and the file's
  size (344 B, 66 KB, 1.6 MB), in the order of their names as written -
  N18E088, N18E089, N19E088, N20E086: south to north, then west to east, as
  SRTM's tiles sort. They were sorted west to east first.

## The contour lines over the ground

A contour was stroked in its level's colour from the ramp, and the surface
under it is coloured by the same ramp: a line on ground of its own height was
the colour of that ground, and the mapper's complaint was that the lines
could be "real hard to see". Hard light was suggested; it does nothing for
a colour in the middle of the ramp, since a mid tone hard-lit over itself is
itself.

Six blends were compared over gobras N20E086's 3" surface, the surface and
the lines rendered apart and composited per pixel - Normal, Multiply, Colour
burn, Hard light, Difference, Divide (which Qt does not have) - in the ramp's
colours, a fixed dark and a fixed light, at z12, z14 and z16. Two read:

- **Dark**: lines `#202020` multiplied onto the ground - they read, and the
  shading shows through. Dark drawn plain buried the terrain at z12; the
  ramp's colours vanished.
- **Height colour**: each level in its own colour, colour-burned into the
  ground - darker than the ground, of the level's hue, so the line reads
  and the legend still says its height. Heavy where the lines pack tight.

The first build switched between them by zoom, dark to z13 and height
colour from z14. The mapper would rather choose: the surface panel's
Contours is a pair of radio buttons, Dark the default, kept by the session,
and `ContourLayer.set_style` puts it to the layer.

`ContourLayer.paint` sets the mode for the levels' pass and puts
`SourceOver` back after it: the active level, the spot heights, the labels
and their halos are drawn plain over the lines, their colours their own -
blended, Difference and Divide turned the labels pink. Water is drawn
before, plain. A test reads the painter: each line's mode, pen and width in
each style at z12 and z16, and the active level's plain.

**Width by zoom.** The lines were 1.0 px, an index contour 1.8, at every
zoom. `line_width` makes it 0.7 px up to z12, where the lines pack tight
and dark at 1.0 left steep ground solid black; 1.0 to z15; 1.2 from z16,
where they are few. An index contour stays 1.8 times the rest. A zoom
between two - the loupe's - goes to the nearer.

**The active level** was its own colour darkened, 3.2 px: a blue line on blue
ground, lost. It is black, 4 px, drawn plain over the rest in either style.

## What a click selects

z20 made the Water of Meeonoa's stream pickable apart from the outline of the
river area it runs in, 1.4 m off, by zooming in. Two things from the review
of H6 make it so at any zoom.

**A line before an outline.** The select tool's press gathers everything in
reach (`EditController._choices`): a spot height; a node; every contour
(`ContourLayer.pick_lines`) and every water way (`pick_waters`) within the
pick radius. The lines - contours, and water that runs as a line - come
nearest first; the outlines of water areas after them, nearest first.
`is_outline` is anything but an open waterway: a lake's ring, a river area,
a riverbank, a ring a relation names. It was the nearer of the nearest
contour and the nearest water before, so a click near both a stream and the
outline round it was the outline, being nearer.

**A click again for the next.** A press within 3 px (`CYCLE_PX`) of the last,
with the same things in reach and nothing dragged between, chooses the next
of them, and after the last the first. When more than one thing is in reach
the status line says "1 of 3 here - click again for the next". JOSM cycles
with alt and a click; on many Linux desktops alt and a drag moves the window,
so here it is the click alone. A drag of a node, or a press anywhere else,
starts from the first again, and so does a change of tool; carrying a
contour moves it, and with it what is in reach, so that starts again too.

The order is otherwise what it was: a spot height before anything, a node
before its line, shift the line.

## Phase 6 ends

On its three measures, on 2026-10-11:

- **The validation table.** Its ten rows are checks in the panel - the two
  long-way rows one, Ways too long, the finding's text saying which limit; a
  duplicate is Touching contours' - and `test_validation_places.py` reads the
  table out of this spec, so a row added without a check fails. Choosing a
  row of each kind was already tested through the panel for crossings,
  loops, touches, spot heights, an off-ladder value, a lake and sea level;
  the rest - a long way, an ele not a number, a bare ring, a river climbing
  or drawn backwards, unreached ground - are put through `_choose_finding`
  there, each selecting its way, or for a place alone ringing it, and
  bringing it into view from across the set.
- **Killed mid-edit.** The H4a run again on the build as it stands: the
  gobras 3x3 opened, edits in N20E086 and N20E087 - a contour drawn, a node
  moved, a way deleted, one cut short, an ele changed - and Danu killed by
  SIGKILL. The autosave had them 5.3 s after the last edit, the idle wait
  being 5 s, a flush 5.6 ms; the next start offered both squares and put
  them back exactly as they were when it was killed.
- **The surface in JOSM.** The mapper showed it in their own JOSM with
  Shift+J and it behaved as it should; until then H5 had been tried against
  a stand-in for JOSM's remote control only.

Beyond the plan, from the mapper's use of it: signing in showed timezones
and outlines named as territories, which they are not; the contours' blend
and width became the mapper's to choose; and a click near a stream and its
river area means the stream.


## What phase 7 starts from

A measurement of both passes, before any of it was built, on 2026-10-12. The
sets: gobras, tidied - its 3x3 and all eight squares at 3 arcseconds,
N20E086 and N20E087 at 1; and ellarca, not - eleven squares at 3, a 2x2 at 1.
The second pass is measured against an exact solve, a sparse direct one over
each region of free cells; its regions are independent, each depending only on
the cells around it.

**The second pass is not converged.** One coarse-to-fine pass of the pyramid,
24 sweeps a level, and no more:

| set | free cells | worst, as built | worst, solved to 1 cm |
|---|---|---|---|
| gobras, eight squares at 3" | 279,035 | 3.9 m | 0.02 m |
| gobras N20E086 at 1" | 1,471,608 | 12.2 m | 0.51 m |
| ellarca at 3" | 2,400,865 | 329 m | 0.13 m |
| ellarca 2x2 at 1" | 16,092,235 | 325 m | 1.04 m |

On gobras the error is at the drawn area's edge and never a pit: no region
anywhere goes outside the range of the ground around it by 2 m. On ellarca
twelve regions do by more than 5 m at 3", one a 54 m dent inside a closed 2350
m ring, plain in the hillshade. Its worst sit in the strips between the coast
and the drawn area's edge: its coast is a 0 contour, not `natural=coastline`
- five coastline ways in eleven squares - so no sea mask is made, and a strip
whose whole edge is 0 is filled to 100-329 m. That is in `dem.tif`. More
sweeps at the coarse levels change nothing; more at the finest do, and
over-relaxed (1.95) they converge in 90-260 sweeps where plain ones take
thousands. Swept a tile at a time, only where still moving, it adds 0.1-0.4 s.
A tolerance under a centimetre never stops, at single precision.

**The first pass is the time.** In the middle of N20E086 at 1" a cell has some
650 constraints in its radius and walks 13,800 steps of line of sight to them,
to see 65. The answer uses only the nearest visible cell of each level, so a
cell of a level already seen nearer cannot change it; skipping those leaves 280
walked and 3,900 steps. Visiting only the cells that carry a value, by a
next-in-row table, is the rest. Both give the same first pass to the bit on every
set: whole runs from 58.1 to 20.9 s on N20E086 at 1", 7.8 to 2.3 s on ellarca
at 3". Threads stop paying at about four on the machine measured, an i7-1360P
with four performance cores.

**A view on its own.** The second pass's regions close, so a view grown until
none crosses its edge is exact - and useless: on N20E086 every view grew to
about 2,500 cells a side, and on ellarca's 2x2 to the whole of it. Held at the
3" surface instead, the 1" view and a 32-cell margin are solved alone:

| view at 1" | first pass | second | worst against the whole 1" solve |
|---|---|---|---|
| 500x300, nine places on ellarca | 0.01-0.6 s | 0.0-0.5 s | 0.1 m |
| 1000x600, nine places on ellarca | 0.01-2.0 s | 0.0-1.4 s | 0.1 m |
| 500x300 and 1000x600 on gobras | 0.1-4.0 s | 0.03-0.4 s | 3.4 m |

That with the box's void taken from the 3" solve. Decided in the box, unreached
ground reaching its edge is held at 0, though in the whole it is enclosed, and
six of ellarca's nine views were 94-472 m out. At lat 20 a screen at z15 is
about 250x150 cells at 1"; the second pass there is the exact solve's, which
the tiled sweeps match or beat.

**Out of core.** `isofill` forced to band the second pass on ellarca at 3",
with `--max-mem` 150 and 60: 565,000 cells more than 25 m from the same raster
solved whole, the worst 1,933 m, all over rather than at the joins. The coarse
grid took 96,500 cells of enclosed unreached ground for void, and held them at
0.

## I1, the first pass faster

`isofill` 0.10.1: no line of sight walked to a constraint at a level already
seen nearer, nor to a new level farther than all sixty-four held, and only the
cells which carry a value visited. The same first pass to the bit - its own
test compares every cell against the walk it replaced, and the golden suite
here is unchanged.

The idle rebuild, `build_dem` over the gobras 3x3 with the library, after a
warming run: at 3" 3.2 s to 2.9, the fill a small part of it there; at 1" 103 to
107 s to 46 to 48. The spec's table said 5.6 and 114, measured through the
editor in phase 4; the table has these now.

## I2, the second pass solved

`isofill` 0.11.0: multigrid cycles after the pyramid, until a cycle moves no
cell by 3 mm or the cycles stall - see its changelog. Against an exact solve,
3.1 to 12.2 m out on gobras before and 1 to 2 mm after; 329 m on ellarca at 3"
before, 4 mm after.

The golden reference was rebuilt with it: 9,791 of the square's 1,442,401 cells
moved, by 3.931 m at most and 0.24 m lower on average, all in ground the first
pass declines, and in hillshade the two are not told apart. `params.lock` says
which isofill built it, and had said 0.5.0 since the reference was first made.

Two tests asserted that a box solved locally is exactly the whole raster's
answer, inside the patch and outside it. That held while the second pass ran a
fixed number of sweeps, the box and the whole doing the same arithmetic on the
same ground; to a tolerance, with a line search over the whole raster, where
they stop differs by 0.00015 m and 0.00009 m. Both hold to a millimetre now, as
the preview's other test already did.

**The preview, measured again.** Twelve contours deleted one at a time on the
gobras 3x3 at 3", three in each square that has any, each previewed by
`local.resolve` at the shipped radii and compared with a whole rebuild:

| | worst inside the patch | worst outside |
|---|---|---|
| 0.10.1 | 4.782 m | 0 |
| 0.11.0 | 0.0009 m | 0.0002 m |

The local solve was never the problem: the second pass stopping short was, a
box and the whole raster stopping short in different places. F3's 0.268 m and
the 0.777 m a later harness could not reconcile with it were both measuring
that. The spec's table says within a millimetre now.

What it costs is whole rasters, in the second pass: against 0.10.1, 1.5 times
at 3" on gobras and 4 at 1", and about 17 on ellarca's 2x2 at 1", where wide
flat basins converge slowly. A preview's box at 3" is a sixth of what it was,
and at 1" a third more. A tolerance of a centimetre rather than 3 mm would
about halve the whole-raster cost, and is there if it is needed.


## I3a, a view at 1 arcsecond

`danu/surface/fine.py`: the ground in a view solved at 1", from the 3" build
and the contours alone. I3b gives it tiles and a worker, I3c draws it.

The agreed shape of I3, before any of it was built: the surface checks stay on
the 3" working set; the WMS into JOSM serves 1" where it is cached and 3"
elsewhere; below z15 only the 3" surface shows, the 1" kept for coming back; no
whole 1" build in the editor, `--surface 1` staying on the command line; ground
outside the working set stays the published DEM.

**What it reads.** Every input is computed for the window rather than read off
a whole 1" raster:

- the constraints, burned at 1" from the preview's contour layer, which takes
  any geotransform;
- the drawn area, by `drawn_mask`'s rule - now `squares` and `envelope`, shared
  with the build - from each degree square's contours burned at 1", once a
  square;
- the sea, by `sea_mask`'s rule over the window grown by its reach, 122 cells:
  a cell is water only within 120 cells of a water seed and is decided by the
  nearer seed, so nothing further can decide it;
- the rim, the 3" fill brought up bilinearly. The two grids share their west
  and north degree lines, so a 1" centre is a 3" index over three, exactly;
- the clamp's sea, read off the 3" DEM, since which low ground is sea is
  decided over the whole raster.

On the golden square the burn and the drawn area come out as the whole 1"
build's, cell for cell.

**How far it reaches.** Measured against an exact whole 1" solve - 28 views of
gobras City and 50 of ellarca's 2x2, at a z15 screen (250 by 150 cells) and a
z14 one (500 by 300):

| margin beyond the view | gobras City | ellarca |
|---|---|---|
| none | 2.10 m | 2.71 m |
| one radius | 2.11 m | 0.05 m |
| a radius and a half | 0.02 m | 0.04 m |

Taking the void from the 3" solve, which the scratch work had needed, changed
none of these by a centimetre: holding the rim already stops a box flooding
void from its own edge.

The golden square disagreed. Fifty z15 views centred on its drawn ground - it
is 1% drawn, so evenly placed views compare nothing - were out by up to 138 m
at a radius and a half, in ten views. Every one was near the edge of the drawn
area, in ground the first pass left to the second, and the 3" fill there is
itself 111 m from the 1": a contour burned at 3" is three times as wide, closes
gaps the 1" burn leaves open, and seals a patch the finer grid drains to zero.
The rim brings the coarse topology in with it. Two radii left four views out;
two and a half, none, the worst 2 mm. That is the margin.

**The clamp.** Read off the 3" DEM alone, the sea decision took a cell at the
edge of the drawn area from 726 m to zero. It now offers the coarse decision
only what the clamp itself would offer - ground the fill left under half a
metre, not burned - so a decision the two grids take differently costs the
metre between sea and the lowest land. The fifty views are within 1.000 m on
the DEM, and that metre is all it is.

**What it costs.** The first pass over the view grown by two and a half radii;
the second is a few hundredths of a second. The radius beyond that, read for
its contours, is outside the mask the first pass searches, which takes a third
off it with the same answer. On the densest z15 view of gobras City, 22.5% of
it contour, it is 3.5 s, best of three, on a machine whose first pass over the
whole square took 37 to 40 s that hour against 21 s when I1 measured it - so
about 1.9 s at that speed; the median view is half. Inside the 2 s, narrowly,
at the worst place in gobras. I3b caches the first pass by tile, which is
exact - it depends on no rim - so a view that moves pays for the ground it
uncovers.

## I3b, the view's tiles

`danu/ui/fine.py`, the driver, and the keeping in `danu/surface/fine.py`. Once
the map comes to rest at z15 or closer, the view's tiles not yet solved are
solved on a worker and kept; below z15 nothing is solved and what is kept stays
for coming back. One solve at a time, the next for wherever the view is by
then. Nothing draws the tiles yet - I3c - and the usage log has how long each
view took.

**What is kept.** Tiles of 64 cells on the 1" grid, two kinds: the first pass,
which depends on the contours alone and so is exact wherever it was searched
whole, and the DEM with its fill. Both under one budget, 24 M cells, least
recently used first out. Every tile goes with a new build.

**What is solved.** The whole view, snapped to tiles, whenever any tile of it
is missing - not the missing tiles alone - and never less than 256 cells each
way. A pan leaves a strip of new tiles, and a strip on a rim of its own is not
the shape I3a measured: walked across the golden square a few dozen cells a
step, strips at 64-cell tiles came out 140 m from the whole build. Solved as a
view, the walk is within 2 mm. The second pass over a view is a few hundredths
of a second, and the first pass - the cost - is searched only where no tile
already holds it, which a test holds to the whole raster's first pass to the
bit.

The 256 is for the views a screen gives closer in, a few dozen cells at z17
and eight by four at z20. Solved as themselves they are the narrow shape
again: views 64 cells wide near the golden square's western edge were out by
up to 90 m with the smallest at 128 or 160 cells, in 8 and 4 places of 44, and
in none at 192, 256, 384 or 512. 192 is too near the edge of failing to
trust. A rule taking a solve to the raster's edge when its margin came near
it was tried on the way and measured to make no difference once views have a
floor, so it is not there.

**The measure.** The gobras 3x3 built at 3" in the window, a 1600 by 1000
window with the docks hidden - a z15 view of 247 by 139 cells - timed from the
view settling to its tiles arriving. The machine's yardstick, the whole gobras
City first pass at 1", read 14.6 to 15.2 s through it, against 13 s cool:

| place | z15 view | panned half a screen |
|---|---|---|
| gobras City, densest | 1.72 s | 0.93 s |
| gobras City, middle | 0.83 s | 0.24 s |
| gobras City, north-west | 0.18 s | 0.37 s |
| Artana, Havreg, Hope Island | 0.07 - 0.09 s | 0.03 s |

Back at a view already solved, at any zoom from 15 in, nothing is solved. The
tile size was measured on the densest view before the floor: 1.88 s at 128
cells, 1.46 at 64, 1.30 at 32 with nearly three times as many tiles to keep.
The floor costs that view a quarter of a second, since a z15 screen is 139
cells tall.

## I3c, the view drawn

`FineLayer` in `danu/ui/fine.py` draws the 1" tiles over the 3" surface at z15
and closer. It is a child of the surface's layer, so it fades and hides with
it, and it is coloured as the surface is - the same `compose`, mode, ramp and
colour stretch, the last whole recolour's - so the 1" ground is the 3" ground
sharpened and not a different map. Nothing is drawn in the difference mode
yet.

**The shading.** Done on the worker, after the solve, for the whole view at
once: `fine.pieces` runs `shade.shade_window` over the view and a halo of the
DEM the solve found beyond it, then cuts the result into a piece a tile, each
Mercator cell going to the tile its centre lies in. Every piece is on one
Mercator grid, 31 m cells from the projection's origin, wherever the view was.
It adds 0.02 to 0.04 s to a view: the densest z15 view of gobras City is up
shaded in 1.74 s, with the yardstick at 13.8 to 15.1 s.

**Seams.** Measured on the window's own renders, as the median step in grey
between neighbouring columns and rows, the largest anywhere against the
median:

- drawn a tile at a time, every tile edge was a line, 2 to 4 grey levels
  against a median of 0.33. A one-cell skirt of the neighbour's shading did
  not help: Qt smooths a pixmap drawn from a source rectangle without reading
  past it;
- drawn as one picture - the tiles in view pasted into one array on their one
  grid, composed once and drawn once - no tile edge stands out, the largest
  step 1.0 to 1.7, which is the ground's own;
- where a view is made of two solves' tiles, kept from two views either side
  of it and not solved again, the join does not stand out either: 1.33 at
  most.

Composing the picture as one rather than a tile at a time also keeps the
slope's gradient two-sided across tile edges, as the surface's is.

**Edits.** Until I4 works out which tiles an edit reaches, an edit drops every
tile and the view is solved again once the preview has patched the 3"
surface, which the new solve's rim is held on. A solve in flight was of the
old contours and its answer is dropped, so ground from before an edit is
never drawn at 1".

## I3d, what is read

What Danu reads off the ground follows what it draws. `SurfaceLayer.finest`
answers the 1" ground under a rectangle where the 1" view is showing - z15 and
closer, not in the difference mode - and every cell of the rectangle is
solved, and the 3" surface otherwise. Never part of one and part of the other:
a line measured half on each would read two grids as one. The tiles in view
are pasted by `fine.mosaic`, the one function the drawing uses too, so a
reading is of the array drawn.

- **The status line** reads the cell under the cursor through it, height or
  slope, and again when tiles come or go under a cursor that has not moved.
- **Measure and the profile** read along a line through it, over the line's
  box, a 1" cell apart where that is the ground read; a line measured before
  its tiles came is measured again when they do, and when the zoom changes
  what is drawn.
- **The loupe's cell lines** are the 1" cells where that is what is drawn
  under it.
- **The WMS** gives JOSM the 1" tiles kept wherever a requested pixel is finer
  than a 3" cell - whatever Danu itself is zoomed to, as was agreed - and the
  3" surface elsewhere and in the difference mode. It answers on a thread of
  its own, so the layer publishes the tiles as one tuple, replaced whole when
  tiles come or go; their revision is in the ETag, so JOSM asks again.

**Not changed**, as agreed: the colour stretch, the legend and the view
scaling are the 3" surface's, so the 1" ground is coloured as the ground
around it; the surface checks run on the 3" working set; the difference is
the 3" build's against the published DEM.

## I3d, the choice gone

The working set is built at 3", and there is no choice of resolution: the
surface panel's combo is gone, and its Rebuild asks for a rebuild and nothing
more. The ground in view is at 1" from z15 in, which is what the 1" build was
for.

The command line's `--surface` still builds at another resolution, for
comparing - a whole 1" build against what the editor shows - and the rebuilds
after it, Ctrl+R and the idle one, keep to it rather than changing the
surface's resolution under the mapper. A surface built at 1 has no 1" view
over it, since it is one.

The session records that a surface was built and not its resolution, and
builds again at 3; a file from before this, naming 1, reopens at 3 too.

## I4, edits at both resolutions

An edit is solved on the 3" surface by the preview, as it was, and the 1"
tiles it reaches go; the rest are kept. The preview says which boxes of its
grid it solved again - each edit grown by its cover - once it has patched the
3" surface, and `Fine.drop` takes them as 1" cells: the first pass of every
tile in them, since the first pass reaches a radius and the box is at least
that far round the edit, and the DEM of every tile within a radius more. The
view is solved again if it lost a tile, its first pass searched only where it
went and its rim held on the surface the preview has just patched; tiles
reached but out of view stay gone until a view needs them. A gesture the
preview skipped, or an edit on ground it cannot show, still drops every tile.

**Measured** against a whole 1" build after each edit, every tile kept
compared and the views around the edit solved again:

| | edits | tiles kept, worst | views solved again, fill / DEM |
|---|---|---|---|
| gobras City | 6 deletions, 6 drags of three nodes by 220 m; the ground moved 14 to 175 m | 4 mm, at any reach | 2 mm / 1.000 m |
| golden square | the one of sixteen deletions that moved the ground, 149 m | 1.6 cm at no reach and at half a radius, 1 mm at one | 1 mm / 1.000 m |

The DEM's metre is the clamp's, as in I3a. So the DEM goes a radius beyond
the patch: on gobras nothing needed it, and on the golden square it is the
difference between a centimetre and a millimetre.

Solving the view again after an edit took 0.2 to 1.8 s on gobras City, against
2.8 to 22 s to solve the same views from nothing - the first pass kept by
tile is what an edit does not have to pay for again.

## I5, the rebuild after an edit

The plan said rebuilding of its own accord had been turned off. It had not:
ten seconds after the drawing stops the preview asks for the exact rebuild,
and has since F5b. At 1 arcsecond it was off in effect, a whole build of the
set taking longer than the pause, so that every one was overtaken by the next
edit. At 3 arcseconds it is the seconds it is.

What it cost the 1" view was every tile: `FineDriver.adopt` dropped them all
on every build, so after each idle rebuild the 3" surface showed under the
view for a second or two and the first pass was searched again from nothing.
A build of the same grid and the same drawn area - which the idle rebuild
after an edit is - now keeps them, and `Fine.rehold` holds them on its bands
and the preview's new contour layer. They are still its answer: the first
pass depends on the contours alone, and the tiles an edit reached went when it
was previewed (I4); the DEM was held on a preview's surface within a
millimetre of the exact one. The drawn area is taken from the contours again,
and the sea, and if the sea moved every tile goes. A build of other ground -
another grid, a drawn area an edit moved, a working set opened - drops them
as before. In the window on gobras, a z15 view's 25 tiles came through a
rebuild kept, with nothing solved again and the picture drawn at once.

`Fine.clear`, which an edit on ground the preview cannot show still calls,
now takes the drawn area again too: such an edit can move it.

The status line said a build ran "the same stages the server runs", which read
as the same surface. It says what is built and at what, and that the view is
at 1" from z15.

## I6, the second pass out of core

`isofill` 0.12.0. The plan's candidate was the bands kept and mended: void
decided as connected regions across them, each band solved as I2 solves the
whole. What landed is no bands at all in the second pass. The same solve runs
over the same arrays, and those that will not fit in what is left of
`--max-mem` are kept in files beside the output, unlinked as they are made and
mapped into memory; every step of the solve reads rows in order or tiles of
them, so the kernel pages a pass over each file. The first pass is banded as
before, and was always exact.

Against the same raster solved whole:

| raster | banded, 0.11.0 | files, 0.12.0 | time: whole / banded / files |
|---|---|---|---|
| ellarca at 3", `--max-mem` 150 | 310,572 cells out by over 100 m, the worst 1,933 m | identical | 3.1 / 3.9 / 3.7 s |
| gobras at 1", `--max-mem` 500, in a cgroup capped at 1.2 GB against 2.1 GB of arrays | 294 cells over 100 m, the worst 218 m | identical | 45 / 56 / 74 s |
| zone-yuethon at 3" on util, `--max-mem` 512 | 18,402 cells over 1 m, the worst 145 m | identical | 9.9 / 13.4 / 13.8 s |

The time is the banded path's where memory is not short, and a third more
where it is. No zone takes the path on the server today, though narrowly: at the
build's 1" the largest second pass, zone-yuethon's, is 18,104 MB of
`max_mem_mb`'s 18,500. Danu calls the library, which solves in memory
always, so the golden surface is unchanged and `params.lock` still names the
0.11.0 that built it. `--pass2-margin` is accepted and ignored.

## Phase 7 ends

On its four measures, on 2026-10-13, each from its step's own measurement
above:

- **The second pass solved.** Within 1 to 2 mm of an exact solve on gobras
  and 4 mm on ellarca at 3", where it had been 3.1 to 12.2 m and 329 m (I2).
- **A z15 screen at 1" in 2 s.** The densest view of gobras City 1.72 s from
  settling, a pan half a screen 0.93 s (I3b). Against the whole 1" solve the
  fill is within 2 mm at the margin taken, and the DEM within 1.000 m: the
  clamp's metre, where the 1" and 3" grids decide a cell's sea differently
  and it goes from the lowest land to sea (I3a). The measure is a metre; that
  is on it, not inside it.
- **Edits at both resolutions.** Tiles kept through twelve edits on gobras
  City within 4 mm of a whole 1" build, the views solved again within 2 mm on
  the fill and the same metre on the DEM (I4); the rebuild of its own accord
  was always on, and now keeps the view's tiles (I5).
- **Out of core.** Identical to the whole solve on ellarca, gobras at 1" and
  zone-yuethon (I6).

Beyond the plan, from the mapper's use of it: elements keep the OGF version
they were imported with, so JOSM loads what Danu writes (#164); coastlines are
marked, shown with their direction, reversed and imported from the main map
(#165, #166); and the sea mask drops a seed its step carries across a
coastline, which took a cone of land behind two islets in N20E086 for sea
(#167).

## What phase 8 starts from

**The editor has no version.** `pyproject.toml` says 0.0.0; `danu-server` is
versioned by hand in `debian/changelog`, at 0.2.0-1.

**Nothing is packaged for the desktop.** `packaging/windows` and
`packaging/linux` are empty. A mapper runs `pip install -e '.[ui]'` and
`python -m danu.ui`, with GDAL from wherever they can get it and
`DANU_ISOFILL_LIB` or an `isofill` on `PATH` to find the library.

**Windows is proven in parts.** CI builds and runs `isofill` under MSYS2
UCRT64 against its GDAL, and runs the UI suite on Windows with PySide6 from
pip and no GDAL at all. CI has never run the surface on Windows: GDAL's
Python bindings and `libisofill` have not been in one Windows process there. On
2026-10-13 MSYS2 UCRT64 has PySide6 6.11.2, the version CI pins, and GDAL
3.13.3 with its Python bindings, on Python 3.14.

**Linux has the stack in Debian, not in Ubuntu's LTS.** Debian 13 has PySide6
6.8.2 and testing 6.11.2; the UI suite has only run on 6.11.2. A `.deb` reaches
Debian 13 and later, so the AppImage is what reaches everyone else.

**A settings UI exists.** Preferences (H6e): the steps, where an
import goes, the keys, the servers and the WMS port.

**A crash goes nowhere.** No exception hook, no fault handler. What there is:
the usage log (H4c), flushed a line at a time so it survives a crash, and the
autosave (H4), which puts the edits back at the next start.

**Signing.** Since June 2023 a code signing key must be held in hardware, and
since 2024 an EV certificate no longer skips SmartScreen's warning: signed or
not, the warning fades only with downloads. Unsigned, each release starts
again. Azure Artifact Signing takes individuals only in the US and Canada; an
OV certificate is roughly $220 to $440 a year; the SignPath Foundation signs
open source builds for nothing, under its own name, once a release exists.

**The Microsoft Store signs for nothing, but only MSIX.** Registration for an
individual has been free since September 2025, and the Store re-signs an MSIX
package after certification. An MSI or EXE submitted to it must already be
signed with a certificate of one's own. A packaged desktop app runs with full
trust - it may listen on and call localhost, which the WMS into JOSM and
JOSM's remote control need - and reads and writes folders the user chooses as
any program does; its writes to AppData are kept in a folder of the package's
own. The Store wants a privacy policy URL from an app that signs in or uses
the network, certifies every update, and names an individual account's holder
as the publisher; some machines, LTSC and locked-down ones, have no Store.

## J1, a version and a release

One version, in `danu/__init__.py`: `pyproject.toml` reads it from there,
`debian/changelog` repeats it and a test holds the two equal, and a release is
its tag. It is 0.2.0, where `danu-server` already was, rather than starting the
editor again at 0.1.0 beside a package of the same source at 0.2.0.

The window's title carries it, and Help › About gives it with what Danu runs
on - Python, Qt, PySide6, the platform, GDAL and isofill, each library's
absence said with why, and a button to copy the lot. The usage log's first
line carries all but the two libraries, which are not loaded to write it.
Asked of this machine, About said isofill was not available: the library in
`~/.local/lib` was a 0.11.0 left from before I6, which the version check
refuses, and nothing had said so until something asked.

`.github/workflows/release.yml`: a `v` tag that names the source's version
builds the wheel and `danu-server` with the `isofill` it depends on, on Debian
13 as util runs it; installs each - the wheel in a clean virtualenv, the two
packages with apt - and runs it from outside the source tree; and attaches
them to a draft GitHub Release. A pull request touching what a release is
made from runs the same, short of the release.

## J2a, the Windows stack

A CI job, `windows-stack`, puts together what the Windows packages will be
made of, before anything is packed: MSYS2 UCRT64's Python 3.14.8, PySide6
6.11.2, GDAL 3.13.3 with its bindings and numpy 2.5.4, and `isofill` built by
the same gcc against the same GDAL. Help › About, asked there, has GDAL and the
isofill 0.12.0 library loaded in the one process. On it the core suite and the
golden tests pass, 659 and 5 skipped - the editor's surface on Windows the
server's reference, cell for cell - and the UI suite, 792.

The five skipped run the server's pipeline, which is bash on the server. On a
Windows runner `bash` is WSL's, with no distribution to run, and the desktop
never runs the pipeline; they still run on Linux. The test of the machine's
memory read `/proc/meminfo` for its check; off Linux it now asks only that
`machine_mb` answers.

Three tests of the drawing tool - snapping onto a node, a crossing refused
on the click, a stroke over a contour - failed on some runs of this job and
not others. J2b found why; see there.

pytest and hypothesis are MSYS2's: hypothesis from PyPI now builds a Rust part,
and Rust has no target for MSYS2's Python. pytest-qt is pure Python and comes
from PyPI.

**A bug Windows found.** `_way_counts`, the scan for long ways and `ele`
tags, holds back the last few bytes of each full block for the next. A file
whose size is a whole number of blocks ends on a full block; the read after
it is empty, and the loop stopped there with the held-back bytes unread - the
square's last `</way>` among them. The fixture is a byte longer on Windows,
where `write_text` writes `\r\n`, and at a block of 7 that is a whole number.
On the server the block is 1 MiB: a square of an exact number of MiB had its
last way uncounted, a way too long for GDAL at the end of it unrefused. The
empty read is scanned now, and the test reads at every block from 1 to 40.

## J2b, the Windows installer

`packaging/windows/`. `build-tree.sh`, in MSYS2's UCRT64 shell, makes the
tree: Python and its standard library less what nothing uses, PySide6, GDAL's
bindings and numpy, the Qt plugins a window loads, GDAL's and PROJ's data,
`isofill` built against the same GDAL, Danu itself, and every DLL any of them
links, found by `ntldd` - 208 of them, in one pass - rather than a copy of
`/ucrt64/bin`. It is laid out as the prefix is, so Python finds its library
without being told; Qt does not, once moved, and said it could not find its
platform plugin until a `qt.conf` beside `python.exe` named them. 558 MB in
4,798 files.

`Danu.exe` is a launcher in C: it finds the tree it heads, puts the tree's
`bin` first on `PATH`, points GDAL and PROJ at their data, clears any
`PYTHONHOME` or `PYTHONPATH` meant for another Python, and starts the editor
with the tree's `pythonw`. It carries the icon, which `packaging/icon` draws -
an island and its contours - for the window too.

`danu.iss` packs the tree with Inno Setup: per user, no administrator rights,
into `%LOCALAPPDATA%\Programs\Danu`, with a Start menu entry and an
uninstaller. 122 MB.

The release workflow builds it, then installs it on a second runner as a
mapper's machine is - nothing of MSYS2 set up, `PATH` cut to Windows' own -
and there builds the golden square with the installed Python, GDAL and
isofill library: all 1,442,401 cells the reference's. Then `Danu.exe` is
started, offscreen, until the usage log's first line says danu 0.2.0 and Qt
6.11.2. If it never does, the same start with `python.exe` is made and what it
said is printed, since `pythonw` says nothing.

**The drawing tests that failed on Windows were right.** The crossing check
took a snapped node's position from `node_xy`, which projected with `math`,
and the contour's segments from the layer's arrays, projected with numpy -
which can differ in the last place, as `mercator` already noted. On MSYS2's
Python they do: the snapped point sat a millionth of a unit off its own
contour's line, and on views where the stroke met the line from the side the
error leant towards, a stroke snapped onto a node was refused as crossing
the contour. Which views those were moved with a pixel of where the view
centred, which is why the same tests passed on one run and failed on the
next. `node_xy` uses the array projection now, so the node and the end of its
segment are one point to the bit; a test pushes the two projections apart on
purpose and snaps anyway, and fails against the old `node_xy`.

## J2c, the MSIX

`packaging/windows/build-msix.ps1` packs the J2b tree with the Windows SDK's
`makeappx`, with `msix/AppxManifest.xml.in` and the tiles `packaging/icon`
draws at the Store's sizes. Danu is a full-trust desktop app in it, with a
`danu` command alias. The package is unsigned, as the Store wants it: the
Store signs what it certifies. 211 MB, to the installer's 122 - MSIX
compresses each file on its own where Inno compresses the tree as one.

The identity - name and publisher - was a stand-in, `OpenGeofiction.Danu` and
`CN=OpenGeofiction`, until Partner Center reserved the real one (J8); the
script takes both as parameters, and nothing else changes.

The release workflow installs it as the Store would, on a fresh runner:
signed with a throwaway certificate whose subject is the manifest's
publisher, trusted, and added with `Add-AppxPackage`. A package's files
cannot be run by path from `WindowsApps`, even by an administrator, so the
golden square is built inside the package's context through
`Invoke-CommandInDesktopPackage`: all 1,442,401 cells the reference's. The
editor is started through the alias, offscreen, and its usage log turns up
under `%LOCALAPPDATA%\Packages\<family>\LocalCache\Local\danu` - the
package's own copy of AppData, as the plan said it would be, and gone with
the package. Then the package is removed, and is gone.


## J3, the AppImage

`packaging/linux/build-appdir.sh` makes it from conda-forge, which has the
versions MSYS2 gives Windows - Python 3.14.8, PySide6 6.11.2, GDAL 3.13.3,
numpy 2.5.4, in `stack.txt` - and builds every one of its packages against
glibc 2.17. `isofill` is built beside them by conda-forge's compiler, against
that GDAL and on the 2.17 sysroot, so nothing in the image asks for a newer
glibc either: the oldest base it runs on is conda-forge's, and nothing has to
be built on an old distribution to get there. The compiler's own default
sysroot is 2.39, and with it the `isofill` binary asked for glibc 2.38 - which
the golden square passed on CentOS 7 regardless, since it went through the
library. Now the build asks every file it keeps which glibc it needs and
fails on anything past 2.17, and the check builds the golden square through
the binary too, as the editor does for a raster too big to hold; on Windows
as well.

The environment is 1.4 GB as installed. What is kept: the interpreter and
`isofill` of `bin`; the standard library less what Windows drops too; of
site-packages PySide6, shiboken6, osgeo and numpy, and of PySide6 the four
modules the editor imports, without which the rest of Qt - QML, and
PySide6's generator, which brought LLVM - stays out; the Qt plugins for X11
and Wayland, images, icons, TLS and the desktop's file dialogs; GDAL's and
PROJ's data; and of the environment's libraries the 136 that something kept
links, which `closure.py` finds by following `DT_NEEDED` from every program
and module, as `ntldd` does on Windows. 423 MB in 2,515 files, packed by
`appimagetool` into 139 MB.

`AppRun` starts the editor with the image's Python, and with `--python` runs
that Python on a script instead, for a check from outside. A conda
environment holds the path it was installed at in some of its libraries,
which in an image mounted somewhere new name nothing; for each the machine
has an answer of its own, `AppRun` points there:

- **Fonts.** Given only the machine's `fonts.conf`, the image's fontconfig
  read its `conf.d` against the directory it was built with, found none of
  the rules for the generic families, and "Sans Serif" was DejaVu Math TeX
  Gyre. `FONTCONFIG_PATH` beside the file, and it is Noto Sans, as Danu run
  from a virtualenv on the same machine has it.
- **CA certificates.** Python's TLS is told the machine's bundle, or the
  image's where the machine has none. Qt's reads the machine's certificate
  directories itself: a machine without them signs in, but draws no tiles.
- **OpenGL.** What Qt links is libglvnd, which only dispatches to the driver
  the machine names, and is kept: without it the image would not start in a
  container, nor on a machine with no GL. The driver's own libraries - DRM,
  GBM - are the machine's.

Run from the image: the golden square on CentOS 7, Debian 11, Rocky Linux 8
and Ubuntu 20.04, in containers with nothing installed, all 1,442,401 cells
the reference's - on CentOS 7 and Ubuntu 20.04 through the binary as well;
and the editor on X11 under Xvfb on Ubuntu 20.04, its usage
log saying danu 0.2.0, with tiles fetched over TLS where the container had
CA certificates. The release workflow builds the image, then on a fresh
runner mounts it with FUSE, builds the golden square and starts the editor
on X11 until the usage log says it is up, and builds the golden square once
more on CentOS 7.

The release step dropped nothing it downloaded, and so would have attached
the MSIX, which J2c meant to keep off the release; it now removes it.

## J4, the `.deb`

One source, now three packages: `python3-danu`, the code; `danu-server`, the
pipeline, as before; and `danu-editor` - `/usr/bin/danu`, the desktop entry
and the icon at each size `packaging/icon` draws - on Debian's own PySide6,
GDAL and numpy. Until now the code was in `danu-server`; `python3-danu` breaks
and replaces `danu-server` before 0.2.0-2, and an upgrade from the published
0.2.0-1 hands the files over - built and upgraded through in a Debian 13
container, then the editor started from the installed `danu`.

Debian 13 has PySide6 6.8.2 and GDAL 3.10.3, older than anything CI had run
the suites on, and both found something:

- **The sea level check (R32) asked for OGR's in-memory driver as `MEM`**, the
  name GDAL 3.11 gave it. On 3.10 that is `None`, and the check failed with
  an AttributeError. The rest of the code already asked by either name,
  through `land_clamp.ogr_memory_driver`; this one now does too. The golden
  job runs on Ubuntu's GDAL 3.8, but not the surface checks' tests.
- **Six UI tests failed on PySide6 6.8 with "Internal C++ object (QMenu)
  already deleted".** On 6.8 the wrapper `QAction.menu()` returns is lost
  with the action's own wrapper, so a one-liner that lets the action go -
  `next(a.menu() for a in bar.actions() ...)`, `bar.actions()[0].menu()` -
  holds a dead object. The menus are fine, and the editor holds each action
  while it walks its menu; the tests now find a menu by its title among its
  parent's children, through `conftest.menu`.

With those, the core suite and all 794 UI tests pass on Debian 13's packages.
CI gains a `debian` job that runs both there on every pull request. The
release's `deb` job builds the three, installs the latest published
`danu-server`, upgrades it with these, and starts the editor until its usage
log says it is up.

The desktop entry is in Science, Geography and Maps; with Graphics as well it
named two main categories, and `desktop-file-validate` warned that it would
appear twice in a menu.

## J5a, the start page

Danu starts by putting back the last session, or failing that by opening the
most recent square, so a mapper who has used it never sees a start page. One
who has not - or whose squares are gone from where they were - used to see a
map and a window of greyed-out panels, with nothing to say that File holds
the way in.

Now, while nothing is open and nothing is being read, a card sits in the
middle of the map (`danu/ui/start.py`): Danu and its version, a line on what
it is for, and the three steps - sign in to OGF, so Danu can say which
territories are yours; import your zone from the server; or open squares
already on this machine. Signed in, the first step says as whom. Each button
triggers the File menu's own action, so the card and the menu are one path
and the usage log names the step as it names the menu item. The map stays
live behind it, the tiles and the territories on it, so a mapper can look for
their zone before importing it. The card goes as soon as a square is being
read, and comes back if the read fails with nothing else open. The window does
not show it by itself: at start the session is put back after the window is
made, and `main` asks for the card only once it knows nothing is opening.

It narrows to fit the map, to no less than 260 px: on Windows' CI the window
came up at the platform's first size, the map between the docks was 68 px
wide, and a card of a fixed 420 was all but clipped away.

A card over the map rather than a dialog, which once closed is gone, or a
page in place of the map, which hides the territories the mapper is looking
for. Help's getting-started page (J5b) and a preference to show it again
(J5c) follow.

## J5b, Help

Help has three pages, then the wiki and About:

- **Getting started** - sign in, import, open, draw, see the ground, save -
  and **Layers** - the base maps, the squares, the ways the surface is shown,
  and the overlays - are Markdown in `danu/ui/help`, shipped as package data.
  They describe the Danu they came with, offline, and read the same on
  GitHub.
- **Keys** is not written down: `danu.ui.help.keys` makes it from the bindings
  as they are now, under the menu path each action has, so a key rebound in
  Preferences is the key Help gives. What no binding names - the wheel with
  each modifier, the right-button drag, Enter, Backspace and Escape while
  drawing - is listed beside it, from what `mapview` and `tools` do.
- **Danu on the OGF wiki** opens `OpenGeofiction:Danu`: what Danu is, where to
  get it, how to send squares in. That page is written in `docs-internal`
  and synced to the wiki each night; it changes rarely, so Help links to it
  rather than repeating it.

The three pages are one window, a `QTextBrowser` with each page's links to the
others along its top; a link out of Help goes to the browser.

Tests hold the pages to the code: every key getting started names is still
that action's default, every way the surface panel shows the surface and every
base map is on the layers page, every binding is on the keys page, and a
rebinding shows there. The release's wheel check asks for the help pages
among its package data.

## J5c, the preferences the release adds

**The theme.** Preferences › General › Theme: follow the desktop, the
default, or light or dark whatever the desktop is (`danu/ui/theme.py`). Qt
6.8 can be asked for a colour scheme, and where the platform theme honours
the request that is all it takes. Measured on Qt 6.11 under Wayland, GNOME's
honoured both; the portal theme the AppImage runs with honoured neither, and
nor does the offscreen platform the tests run on. There Danu sets the palette
itself: Fusion's light one, or a dark one of its own. GNOME's dark palette,
copied, made a poor fallback - its fields are the window's colour and
Fusion's outlines are darker still, and drawn by Fusion without the theme
behind it an unticked box, a radio button and a placeholder all but
vanished; the one written here has the fields darker than the window and the
lines lighter. It is applied in `main` before the first widget, and at once
from the preferences. The map's buttons and the Elevation panel's "i" are
drawn in the palette's colours, once, and so stayed in the old ones after a
change; they are drawn again on a palette change, which also covers a desktop
that turns dark while Danu runs.

**The applications menu.** An AppImage is one file nothing installs, so the
desktop's menu has no Danu in it. Run from one - `$APPIMAGE`, which the
runtime sets - the start page asks once whether to add it, and Preferences
has a box for it after (`danu/ui/desktop.py`): `danu.desktop` under
`$XDG_DATA_HOME/applications`, the packaged entry with Exec and TryExec the
AppImage's path, and the icon at each size under `icons/hicolor`. The path is
quoted as the Desktop Entry spec has it - a `%` doubled, `"`, `` ` ``, `$`
and `\` escaped inside the quotes, and the whole escaped again as a string
value - and a test reads it back the way the spec does. The entry carries
`X-Danu-AppImage`, the AppImage it runs: an entry the mapper wrote is never
removed or rewritten, and one naming an AppImage that is gone - moved, or a
newer one run and the old deleted - is taken over by the AppImage running.

**The start page, again.** Help › Start page shows it over whatever is open,
with a Close; and a preference shows it at every start, over the squares put
back from last time. Opening other squares closes it.

**A new square from nothing.** File › New blank square… needed a working set
open, for its zone; a mapper starting a territory has none. The start page
has it as a fourth step, and with nothing open it asks for the zone's folder
and offers the square in the middle of the map, then opens the set round it.
A square the zone has already, under any file name the build would read, is
refused.

**The portal's message.** Under the AppImage, Qt's portal theme says once a
run that it could not register the app id - the portal already knows the
connection by the desktop file. `danu.ui.messages` filters it, counted with
the network chatter.

## J6, a crash

`danu/ui/crash.py`. Measured on PySide6 6.11: an exception raised in a slot,
in a Python override of Qt's - a paint event - or in a `QRunnable` on the
thread pool goes to `sys.excepthook`, one on a Python thread to
`threading.excepthook`, and the editor goes on running. Both hooks write a
report under `crashes/` in the data directory, beside `usage/`: the versions
About gives, the trace with the thread it was raised on, and the last 40
lines of the usage log. A dialog, on the main thread whichever thread raised
it, says so; writes the autosave there and then if there are edits, and says
whether it could; and offers the issue. The same exception again from the
same line - a paint event's comes back at every paint - is counted, not
written or shown again.

A fault in C ends the process before Python can do anything. `faulthandler`
writes the Python stacks, and on 3.14 the C stack under them, to a `.fault`
file of the run's own, under a header naming its usage log; the run ending
as it should removes it. At the next start a fault file with more than its
header is renamed, which on Windows a file another Danu still has open
refuses, then made a report with that run's log and offered - once.

The issue is GitHub's new-issue link with the title and body in its query:
the mapper reads it in the browser, takes out what they like and submits it;
nothing leaves the machine before. The link is cut to under 7500 characters,
the log's oldest lines first, then a traceback's oldest - its end is where
it went wrong - or a fault dump's last, the C stack under the Python one. The
home directory is written `~`, in the report and the issue.

`danu --crash python|thread|fault`, not in `--help`, makes one on purpose,
to see a build report it. `packaging/smoke.py` segfaults a child of each
installed Python and has the next start find the report, so every package CI
builds is checked for it.

## J7, a newer release

`danu/ui/update.py`. At start, at most once a day, Danu asks GitHub for its
releases and takes the newest that is not a draft; one newer than the
running version is said in the status line, "Danu 0.3.0 is out", a link to
its page. GitHub's `releases/latest` leaves out a prerelease and every
release so far is one - v0.2.0's `releases/latest` is a 404 - so the list is
read instead. Tags compare as versions, `v0.3.0` above `v0.3.0rc1`; a page
not under Danu's own releases is not linked to.

The answer is kept in the settings with when it came, so the other starts
that day say it without asking, and a release installed since says nothing.
No answer - offline, GitHub down, a body that is not the list - leaves the
time unset and the next start asks again. Preferences › General turns it
off, which hides the link too. Installed from the Store it never asks and
the box is not there: a packaged process is one `GetCurrentPackageFullName`
gives a name to.

It starts in `main`, so no test's window asks; measured against GitHub, the
first start asked and found v0.2.0, not newer, and the second did not ask.

## J8, the Microsoft Store

Partner Center reserved Danu as `OpenGeofiction.Danu`, published by
`CN=8B656AD9-4FD8-43AC-8CE7-DAC62DE06D6C`, shown as OpenGeofiction; these
are now `build-msix.ps1`'s defaults, so the MSIX every release builds is the
one the Store takes. CI's install of it signs with a throwaway certificate
whose subject it reads from the manifest, so the real publisher changes
nothing there.

`PRIVACY.md` is the privacy policy the Store asks for, at its GitHub URL,
and linked from Help › About. It covers what Danu itself does: the
requests it makes, all to OpenGeofiction's servers but the daily release
check to GitHub; the listeners on 127.0.0.1; and what it keeps on the
machine. What OpenGeofiction keeps of an account is OpenGeofiction's own
policy, which it points to.

Writing it turned up that the requests did not say what made them: tiles
and the release check sent `Danu/0.2.0`, territories and the importer a
bare `danu`, and OAuth, JOSM, Overpass, the published DEM and the rivers
check nothing at all, Qt's or Python's default. Every request now carries
`danu.USER_AGENT`, `Danu/<version> (+<repository>)`, and a test counts the
requests built in the source against the headers set.

`packaging/windows/STORE.md` holds what the submission asks for: the
listing, the category, the age rating answers, the reason for
`runFullTrust`, and how a release's MSIX is taken from CI and submitted.
The submission itself is made in Partner Center, by hand.

## Phase 8 ends

On 2026-10-16, with v1.0.0 published on GitHub on 2026-10-15 (#188) and in
the Microsoft Store, https://apps.microsoft.com/detail/9NDV1LL172D3, the
next day. Each part of the end, and what showed it:

- **Windows, from the release.** The v1.0.0 tag's run installed the
  installer on a clean runner with PATH cut to Windows' own, built the golden
  square with the installed Python, GDAL and isofill - every cell the
  reference's - and started `Danu.exe` until its usage log said the window
  was up (J2b).
- **Windows, from the Store.** The same run installed the MSIX the Store was
  given, test-signed, on a clean runner, built the golden square inside the
  package and started the editor through its alias (J2c). Microsoft
  certified it. Nobody has yet installed it from the live listing on a
  Windows machine of their own: none was to hand.
- **Linux.** The AppImage on a clean runner and in CentOS 7, glibc 2.17
  (J3); the `.deb`s built, upgraded over `danu-server` 0.2.0-1 and the editor
  started in Debian 13 (J4). util runs `danu-server` 1.0.0-1 from the
  release; its first nightly run on it was clean, with no zone changed to
  build.
- **Signing in, importing, drawing, the surface.** The UI suite, 880 tests,
  on the two stacks the packages are made of: `windows-stack`, run as the
  installed Danu runs since #185, and `debian`, on Debian 13's own PySide6
  and GDAL. Sign-in is against a stand-in OAuth server and the import against
  a stand-in mirror; by hand they were first done on Linux against OGF's
  own, in H6f and H6g.
- **A crash.** Reported and offered as an issue (J6); and on every package of
  the v1.0.0 run, `smoke.py` segfaulted a child of the installed Python and
  found the report as the next start would.
- **A newer release.** Asked of GitHub as a version before 1.0.0 would ask,
  the check said v1.0.0 with its page, and kept it for the day's other
  starts.

Beyond the plan:

- **Every request says it is Danu**, `Danu/<version>`. Writing the privacy
  policy found five that said nothing of their own (J8).
- **CI cut back** to what each runner answers that no other does (#185), and
  `windows-stack` run without MSYS2's environment, under which its Python
  took / for the path separator where the installed Danu takes \.
- **The suite in one process again**, 242 s to 154 s (#186).
- **The wiki.** `Help:Danu`, what Danu is and where to get it, with
  squares sent in by email for now; and `Admin:Elevation process` installs
  the server's packages from the release and links to it.

Left as it is: the `.deb`s install on Debian 13 and Ubuntu 25.10, but not on
Ubuntu 26.04 LTS, whose GDAL 3.12 is `libgdal38` to the `libgdal36` isofill
is built against - an isofill built there is all it needs, measured - nor on
24.04, which has no PySide6. The AppImage covers both.

## After 1.0.0: building on Windows (#196, #197, #198)

The first reports from Windows mappers were two faults CI could not have
seen, both in how the editor's builds use the disk.

**A symlink, refused.** Staging a build symlinked each clean square into the
build's zone directory. Windows refuses a symlink to anyone not an
administrator and without Developer Mode, WinError 1314, and GitHub's
Windows runners are administrators; run as one, the mapper's first build
worked. Staging now copies where the link is refused - the build only reads
the squares, and a copy is the squares as they were when it started, which a
link was not. A build that cannot be staged now says so in the panel: it
raised out of the request, and since the crash dialog shows a repeated fault
once, every later Rebuild failed the same way and seemed to do nothing.

**An open file, kept.** One working directory served the session. The last
build delivered is open while the next is written - the preview's grids, the
1" view's inputs - and Windows will not remove or replace a file something
has open, where Linux will: `build.water_mask` removing the last build's
`water-mask.tif` failed with WinError 32 at every rebuild after the first,
the idle one after an import among them. The surface and DEM had been copied
aside for the preview for the same reason; the constraints, the drawn mask and
the water mask were not. Each build now has a directory of its own,
`build-<serial>`, and when one is delivered the ones before it are removed -
on Windows, those still open stay until the window closes.

`tests/golden/test_builds_in_a_row.py` builds the golden square twice, the
first's grids open, with a small island added so the build makes a water
mask - the golden square has no coastline. Run on `windows-stack` without the
fix it failed as the reports did, and the symlink test with WinError 1314.

## K1, the macOS stack (#194)

macOS was left under R34, "if it is free"; mappers on it asked, and an
unsigned app was agreed to, so it follows Windows and Linux - Apple Silicon
only, in three steps: the stack in CI, the app, the desktop.

`macos-stack` is `windows-stack`'s counterpart: conda-forge's Python 3.14,
PySide6 6.11.2, GDAL 3.13.3 and numpy at `stack.txt`'s versions, the
AppImage's, on `macos-latest`, which is macOS 26 on arm64; isofill built
against that GDAL by the system's clang, which has no OpenMP of its own,
with conda-forge's `llvm-openmp` through `-Xpreprocessor -fopenmp`; then the
core, golden and UI suites.

**The surface came out different.** The golden square's DEM, built on Apple
Silicon, differed from the reference in 4,829 of 1,442,401 cells, by up to
29.1 m, where Linux and Windows agree with it to the bit - and the AppImage
too, on the same conda-forge GDAL, so the difference was the processor.
Clang, like GCC, fuses `a*b + c` into one instruction that rounds once rather
than twice wherever the target has one, which arm64 always does and baseline
x86-64 never does; the fill's decisions turn on its arithmetic to the last
bit. Built with `-ffp-contract=off` the surface is the reference's, cell for
cell. isofill's Makefile now sets it on every compile, as `:=` beside
`OPENMP`, so nothing in the environment drops it (isofill #14), and at 0.12.0
still: on x86-64 nothing changes, the golden suite and the release's
packages built with it agree as before. GCC under `-march=native` on x86-64
would have fused too.

The rest was the platform's: the server's bash pipeline wants `nproc`, which
macOS has not, so its tests are Linux's, as the server is; macOS's maths
library and PROJ part by some 36 units in the last place of a near-polar
Mercator y, and the canvas projection test is held to micrometres rather than
nanometres; and Help's keys page already writes keys as macOS does, ⌘R for
Ctrl+R, which its tests now expect of whichever platform runs them.

## K2, the app (#194)

`packaging/macos/build-app.sh` makes `Danu.app` and packs it in a `.dmg`,
`danu-<version>-macos-arm64.dmg`, which the release workflow builds as the
`macos` job and attaches to the release beside the AppImage and the
installer. `stack.txt` moved to `packaging/`, which both read.

**The layout.** `Contents/Resources` is the conda-forge environment as it
lays itself out - `bin`, `lib`, `share` - cut as the AppImage's is, and every
library in it names the others `@rpath/NAME` and finds them by an rpath of
`@loader_path`, so it runs wherever the app is. What made it more than the
AppImage again is how macOS names an application: in the menu bar and the
Dock, after the bundle its *executable* sits in. Started as the bundled
`python3`, it would have been "python3". So `Contents/MacOS/Danu` is
`launcher.c`, which embeds the app's own `libpython` with `Resources` as its
home and runs the editor in its own process, with `sys.executable` still the
bundled interpreter, which multiprocessing spawns the sea mask's workers
with. `whoami.py`, run through it on a clean runner, asks NSBundle which app
the process is: `net.opengeofiction.danu`.

**The closure.** `closure.py` reads the Mach-O load commands itself, rather
than through `otool`, so it runs and is tested anywhere: 1.1 GB of
environment to 271 MB of app, 138 libraries kept of 630, the `.dmg` 123 MB.
Two things it found on the way. conda-forge's ncurses names its libraries by
the path it was built at, which no mapper's Mac has - only Python's `curses`
and `readline` load it, a terminal's, and they are left out. And
conda-forge's `libgcc_s` is universal: read as thin it loaded nothing, so it
is read by its arm64 slice, and a file it cannot read, a chain of links, or a
library named and not there stops the build rather than leaving an app that
does not start.

**Signed ad hoc.** Apple Silicon runs no code that is not signed, and an
unsigned app was agreed (#194), so `codesign --sign -`. Gatekeeper refuses
it on first opening until the mapper allows it - K3 says how.

The `macos-run` job mounts the `.dmg` read-only on a runner that did not
build it and runs the app from there: signature valid, taken for Danu, the
golden square built by the app's Python, GDAL and isofill - all 1,442,401
cells the reference's, as a library and as the binary - a fault in C found at
the next start, and the editor started until its usage log says it is up.
Two of its own faults along the way: the launcher named the editor by
`argv[1]`, NULL when it was given nothing, and Qt on macOS finds the home
directory from the system, not from `HOME`, so the usage log is in the
account's own `Library/Application Support`. When the editor does not start,
the job says why: what it printed, its crash files, macOS's own report of
the process, and the editor started again with the fault handler on.

## K3, macOS as a desktop (#194)

**The trackpad.** The map zoomed a level for every wheel event, and a
trackpad's two fingers send a stream of small ones: on a MacBook any scroll
raced through the zoom levels. On macOS two fingers now move the map and a
pinch zooms it, a level for each doubling of the pinch, about the fingers -
Apple's own Maps does both, and the map's zooms are tile levels, so whole
ones. A pinch of exactly half a level would have see-sawed, in and out
again, had the step been taken at half rather than past it. With a key held,
two fingers are still that key's wheel. Elsewhere a touchpad's scroll still
zooms, as Linux and Windows mappers have had it; but on every platform the
wheel now counts whole notches, 120 eighths of a degree, so a fine wheel or
a touchpad steps once a notch rather than once a sliver.

**The menus.** Preferences and Quit take their roles beside About's, so
macOS puts the three in the Danu menu, where its users look.

**The keys.** Help › Keys already wrote each binding as the platform does -
⌘R on macOS. Getting started now does too: its **Ctrl+S** is the same
rendering, and the mouse table writes its modifiers as macOS writes them, in
its order, ⇧⌘, and adds the trackpad's two.

The "Sans Serif" the K2 runs reported missing is not Danu's: nothing asks
for it. It is the offscreen platform's default, which CI runs on, and which
has no fonts configured; a Mac's Cocoa gives the system's.

## The update check, full releases only

J7 counted prereleases, because before 1.0 every release was one and
`releases/latest` skips them. 1.1.0, the first macOS build, was published
as a prerelease for a few mappers to try, and every 1.0.x install outside
the Store was told of it - the check those installs run counts prereleases,
and nothing now can change what they do. From 1.1.0 the check takes the
newest *full* release: a prerelease is shared with whoever is trying it,
not offered to everyone.

## M1, a redraw never forks (#201)

qhfreddy's two screenshots on #201 were the 200 m contour forking: three
branches of one level meeting at a node. A line begun on a node partway
along a contour, at its elevation, is a *redraw* of a stretch of it (R13),
and it rejoins when it is finished - Enter or a right click - within a few
pixels of one of the contour's nodes; clicks on those nodes on the way are
ordinary points, by design, so that a redraw can run alongside the old line.
Finished anywhere else, the line was kept, still holding the node it began
on. So were two other endings: a redraw the crossing check refused, which
undid the splice and then stopped drawing, and one ended on a different
contour of the same level, which joined it.

Now a redraw that has not come back stays open, and says so: brought back,
it is a redraw; Escape, another tool or another working set take it back, as
one step undo puts back. A line looping back to the node it began from still
closes, a ring hung there, as it always has.

The contours touching check (G8e) gains forks, so the ones already in the
squares are found: ways of one level at a node with an odd number of
branches, three or more. A level line meets itself in pairs - four branches
is an X, the level of a saddle exactly, as a ring hung off a contour is - so
an odd count is a fault and an even one is not.

Getting started has a section on changing a contour - the redraw, a node
dragged and Ctrl-dragged to join, Shift-drag for the whole contour, a double
click to insert a node, a click again for what else is there - and Help ›
Keys' mouse table the same.

## M2, picking many (#201)

In select mode the left button no longer moves the map. Dragged on nothing,
it draws a lasso - with alt, a rectangle - and the nodes inside are picked:
every way's, contours, rivers and coastlines alike, and the spot heights,
across the squares of the set. Shift adds to what is picked and ctrl takes
away; a click on nothing still clears. The right button moves the map in
every tool, as it already did, and on macOS two fingers.

What is picked is a set of nodes by square on the editor, beside the one
selection, and the two are one or the other: picking clears the selection and
selecting clears what is picked. The overlay draws the picked nodes as it
draws a selected one, and the selection panel says how many, and on what - so
many contours and their levels, the water, the spot heights. Delete deletes
them, one step across the squares - but a river's points, which are
upstream's and come back on the next import (G5a), and are said kept. An
undo that takes picked nodes away takes them from the picked too.

The test of what is inside is even-odd, edge by edge over all the candidate
nodes at once, those in the lasso's box: a lasso drawn over itself picks what
it went round once.

## M3, moving what is picked (#201)

A drag from a picked node moves everything picked; with shift and ctrl it
turns it about its middle - the middle of the box round it - by the angle the
drag sweeps there, and with ctrl and alt it scales it about the middle by how
much farther from it, or nearer, the drag ends. While the button is held
every way holding a picked node is drawn dashed where it would go; let go, the
move is one step across the squares, and what was picked stays picked, where
it now is.

It keeps the rule a carried contour keeps (G8b): contours that crossed
nothing may not be put down crossing something, which is refused and the
crossings ringed; ones that already crossed move freely, and the status says
whether they cross more, fewer or none. With many ways moving together the
question has two halves. Each contour's new course is held to everything not
moving by the layer's grid, `crossed_by` skipping all the moving ways; and to
the other moving contours where *they* will be, pairwise - measured against
the layer alone, two neighbours moved north together each crossed where the
other had been. Rivers' points and spot heights move with the rest; R16 is a
contour's, and a river crossing the contours is ordinary.

**The keys mid-drag, as JOSM's.** Asked on #210: the keys held are read at
every move of the mouse, and at every press or let-go of shift, ctrl or alt
with the mouse still, so a drag can go from a move to a turn to a scale. Each
change carries on from where things are then - the turn about the middle of
what is picked *there*, not where it began - and what is put down is the
whole drag, from where it began, as one step and one question of crossings;
the status names each of them, "moved and turned". Keys that say none of the
three, ctrl alone, leave the drag as it was. The pointer says which: four
arrows to move, a turning arrow to turn - drawn, Qt having none - and a
corner's to scale; over a picked node, before the press, it says what a drag
from there would do. The map view now hands the tool key releases as well as
presses.

## Picking by level (#201)

The last of #201: **Pick** in the Selected panel - *All*, as before; *At
the active elevation*; or *From - to*, a range, both ends in - remembered in
the settings. With a filter on, a lasso or a rectangle picks only the nodes
of contours whose level passes it: a node two contours share passes if
either does, a coastline with no level of its own is 0 - marked from a 0 m
contour, it has one, and that - a spot height is judged by its own
level and a lake flattened to one (G7a) by its outline's. A river has no one
level, and none on its way, so is left out - by its level, not for being
water: the first version left all water out, and a flattened lake's shore,
a 125 m contour in all but name, with it. The status bar says
the filter after what was picked - "5 nodes picked, at 125 m" - so one left
on is not taken for an odd lasso.

At the active elevation is the one that goes with drawing's keys: a lasso
round a hillside for its 150 m, W, and a shift-lasso for the 175 m. Changing
the filter does not change what is already picked; a ctrl-lasso takes nodes
away from what is picked.

## N1, who may upload a square (#190)

The data drop's first part, pure and in `danu.core`, so the service and the
editor ask the same questions of the same code (`docs/data-drop.md`).

**Permission.** `TerritoryIndex.permission(bounds, user)` - yes where all
the territory in a square is the user's, partial where some is, no where
none is - with the territories that are theirs and those that are another's.
Theirs is `Territory.editors`: the `;` separated owners and the delegates of
a `dem:` constraint, trimmed, matched exactly. Status is not asked. An
administrator is the caller's to know. A square with no territory at all,
open sea, is no for everyone, so admins only: 14 of today's squares, recovered
sea in roantra and tekan.

**Under, exactly.** `under` sampled nine points and looked for a vertex; a
permission can't be a sample. `shares` now cuts each territory's rings to
the box (Sutherland-Hodgman) and sums the areas, holes taken out by the
rings' nesting - judged at an edge's middle, as a hole often shares a
vertex with its outer ring - and `under` is the territories with a share, the one under
the centre first and then by share - so the status bar and the server agree.
A share has to be over `MIN_SHARE`, 1e-5 of the square, to count: a
neighbour's polygon reaching a few metres over a border that runs along a
degree line is not a claim. On 2026-10-18's 806 squares - 807 files, less
trent's, which the square pattern doesn't read - two shares fell
under it (2e-7 and 5e-6) and the next was 7e-5; the whole run took 0.06 s.
The best any owner gets is yes on 277 squares, partial on 305 and no on 224,
most of those under territories still available.

**Zones.** `danu.core.zones`. `Zones` reads the `zones` file - a zone, its
rectangles of squares from south-west to north-east, a note after a `#` -
answers `zone_of(square)`, refuses an overlap, and `put` changes one zone's
line and leaves every other line as it was. A zone across the antimeridian is a
rectangle each side: one written east to west is refused, a typing slip far
more often than a zone round most of the world. No zone crosses it today. `seed` draws one
rectangle round each zone's squares: today's bounding boxes don't overlap,
and `python -m danu.core.zones seed <osm-squares>` writes 31 zones -
trent's one square has dots in its label, which the square pattern refuses,
so it seeds empty until that file is renamed. `Inactive` is danu-build's
`inactive`: an entry set or cleared, and a changed reason changed in place,
the indented comments running on after an entry kept with it - checked on
the live file.

**Labels.** `LABEL`, `SquareName.filename(label)` and `label_of(file)`:
letters, digits, `_` and `-`, up to 64. `N20E086_Gobras_City.mine.osm.xz`,
the copy kept beside a refused upload, isn't a square file by the existing
pattern, so nothing lists or opens it as one.

## N2, the service (#190)

`danu.drop`, run by gunicorn from danu-server's `danu-drop.service` -
installed, not enabled, until N3 sets it up. Plain WSGI: ten calls, no
framework to package, and gunicorn is in Debian. The calls are listed at the
head of `danu/drop/app.py`.

**Who.** A token is asked of OGF's `user/details`, the editor's own call at
sign-in, and the answer kept five minutes under the token's hash. OGF
refusing it is 401; OGF not answering, 502. An administrator is the
`administrator` role.

**Whose.** The geometry is read from a path when it changes - on util,
`sync-to-ogf/utility/territory.json`, which util makes - or fetched from a
URL; the owners are fetched from the wiki every ten minutes. A failed read
keeps what was had, and with nothing ever had a permission is 503.

**The two copies.** `Store` reads the working copy, hashing each file once
for its size and time, and changes it under one `flock`, so two workers
can't both pass the version check: four uploads from one version at once,
one is taken and three are 412. A file is spooled under a name the build
doesn't read, read through - xz, then OSM XML, streamed: liberian's
N03E058, 24 MB and 271 MB of XML, in 6.5 s - outside the lock, and renamed
into place inside it. The published copy gets the same file with the same
time, so the nightly copy, which takes what is newer, leaves it alone. A
renamed square loses its old file first: the build may for a moment find no
file for it, never two. What a change replaces is kept under `drop/kept/`,
and each change is a line of `drop/log.jsonl`.

**The cap** is 64 MB, `DROP_MAX_MB`. The plan said 20 MB with the largest
square 1.7 MB; that was gobras' largest, and liberian's is 24 MB.

**Backup.** danu-backup takes `zones` and `drop/log.jsonl` with `inactive`,
each if it exists - before the drop is set up neither does, and a member
missing would fail the archive.

Checked with gunicorn 23 on the real liberian square: the listing, the
square's bytes with its hash as the ETag, an upload with no token refused,
and a forged token refused by the real OGF. The release workflow's deb job
runs the packaged app under the packaged gunicorn.

## N4, the editor sees (#190)

**The zone and the permission** come from the drop's API: `DropClient`
(`danu/ui/drop.py`) asks `GET /squares/<square>` for the open square, with
the token when signed in, when a square is opened, the territories arrive,
or the account changes - not again for the same square and token. The
answer is a line of its own in the status bar: the zone and yes, partial,
no, or as an administrator; signed out, the zone alone; in no zone, a
warning with a link to message the project's `admin` account on OGF. The API
not reached - it is not deployed until N3 - is said quietly, and nothing is
in the way. Its address is `drop/url` in the INI, by default
`https://data.opengeofiction.net/dem/api`.

**Whose ground** is drawn here from the territories the editor already
holds: `danu.core.ground` takes the square, the mapper's territories in it
and everyone else's, in metres about its centre, and with OGR buffers the
mapper's ground by 2 km - `near`, the neighbour's ground in reach, amber, and
`far`, beyond, red. `GroundItem` draws it over each square of the working
set, under the contours. An enclave works, the rings being even-odd. Shown
to an administrator as to anyone - their own ground clear - though they may
upload it all; nothing for nobody signed in. **Whose ground** in the
Surface panel turns it off, with the other overlays' boxes, in View as well,
and kept with the session. On 2026-10-18's squares it takes 5 ms at worst for any owner of any
square.

**View as…** (File, under signing in, an administrator's): the territory line, whose ground
and the upload mark for another mapper, named exactly, for the session. The
line and the shading take their name in place of the administrator's; the
drop answers only for who is signed in, so `DropClient.viewed` swaps the
permission in its answer for `TerritoryIndex.permission` of the territories
here - the function the server calls - keeping the zone. Uploads and the
zone buttons stay the administrator's. Signing out, or no longer an
administrator, ends it.

GDAL is imported where the shading is drawn, not with the window: the `ui`
CI job has no GDAL, and the editor's import doesn't need it.

**After N4: the finer polygons, and 10 km.** `territory.json` is the
territories simplified at 50 m, `_50`'s, and too coarse to say whose ground
a square's corner is; the editor and the drop read `territory_1.json` now,
simplified least. Measured on 2026-10-18's squares, 218k points to 64k: the
permissions of all 806 squares in 0.37 s against 0.15 s, the slowest
shading 14 ms against 5 ms, and five squares answered differently. The reach
into a neighbour's ground is 10 km, `REACH_M`, not 2.

## N5a, Import from the drop (#190)

File › Import reads the drop's API when it answers - `GET /zones`, and a
zone's `held` squares with each one's SHA-256 - and fetches the files from
it: the working copy, which the published copy can be a day behind. That is
what makes a refused upload's re-import (N5b) fetch what the server holds
now. The hash comes with the listing, so a square whose bytes are here
already - mirrored, or not - is not fetched at all.

A square is matched by its cell. Renamed on the server, the copy here under
the old name is replaced by the new, or, the bytes the same, renamed to it;
the old name leaves the manifest, and the summary counts it renamed rather
than gone. Changed here, it is asked about as any changed square is, and
kept, the old name stays. Open with unsaved edits, it is held, by either
name. The zone's `EMPTY.osm.xz`, which the drop doesn't list, is not said
gone.

The API not reached - until N3 deploys it, or whenever it is down - the
published copy's index is read as before. Nothing asks the mapper which.

## N5b, sending a square (#190)

**File › Upload square…, Rename square…, Delete square from server…** act on
the open square, signed in, on a worker (`danu/ui/send.py`), through
`danu.core.dropclient` - urllib, no Qt, tested against the drop's own WSGI
app in-process. Unsaved edits are saved first, if the mapper says so, and
the upload waits for the save to land: the file is what goes. Upload and
delete ask first.

**The version** an upload is made from is the mirror's: the manifest's
SHA-256 for the file, as imported, sent as `If-Match`. A square the server
doesn't hold goes with `If-None-Match: *`; one it holds that was never
imported here has no version to say, and is refused before anything is sent.
After a change the manifest says what the server holds - the bytes sent,
under the name the server gave - so the next upload is made from it and the
next import fetches nothing. A rename renames the file here as there, and
keeps the manifest's version, the server's bytes being as they were. A
delete leaves the copy here, the mapper's own, and the manifest forgets it.

**What waits** (`danu/ui/pending.py`): each square's grid name, on the open
set's frames and the zones map, is followed by `*` while it has unsaved
edits and `^` while its file is not the server's - `dropclient.unsent`, the
manifest's SHA-256 against the file, the stat matched first so an untouched
file is not read, and a square the manifest doesn't know counted as unsent.
The folders read are each zone's under the import folder and the open
set's, on a worker, when the window opens, a set loads, a save lands, and
after an import, upload or delete; `*` follows the edits as the title's
does. Too small for a name, a degree has its marks alone at its middle.
**File › Upload changed squares…** saves the open set first, as Upload
does, lists the open zone's `^` squares - its folder's alone, not other
zones' - and uploads them in turn; one refused - changed
there, or held there and never imported here - is left untouched and named,
for the open square's Upload to sort out. A square new to the server goes
up under its name here, not bare.

**Refused** - 412 - the mapper's file is copied beside it as
`<square>.mine.osm.xz`, which no listing reads as a square, and
`Importer.refresh` fetches the zone without a question, putting the server's
version of that square in place. The set opens again and `ReferenceItem`
draws the copy's ways over it, dashed magenta, not to be edited - shown
whenever the open square has a copy, until **File › Discard refused
version…**; **View › Refused version** hides it for a while.

An import that renames a square in place (N5a) now opens the set again too:
its file for the square was under the old name.

Help's getting started says how to upload in place of the email address;
Help:Danu on the wiki changes when the drop goes live (N3).

## N6, the zone map (#190)

**View › Zones** draws the drop's zones (`GET /zones`) for anyone, each
zone's squares outlined as one shape with its name at the middle; the
**Zones** panel lists them, and choosing one frames it. `ZonesItem` takes
the whole world as its rect, as the graticule does: a name is drawn at a
size in pixels and reaches past a small zone, and Qt cut it short at the
zone's own rect.

**An administrator** signed in gets the panel's buttons. **Edit squares**
puts a `ZonePainter` in the map's tool slot, the editor's put back after: a
press and a drag mark a rectangle of whole squares, added as the button lets
go - ctrl, taken away - and the squares another zone holds are shown red and
never taken. **Save** sends the squares as `zones.rects_for` writes them:
each row's runs, stacked where the rows above run alike, so a block is one
rectangle and an L two - and a zone across the antimeridian a rectangle each
side, as the file wants it. **New zone…** asks a name and starts it empty;
**Inactive…** a reason, from danu-build's, and a note. The server checks it
all again and its word is said. New zone waits for the zones to be read:
without them there is no overlap to judge by.

**The wiki's colours.** The topo layer's map on the wiki
(OpenGeofiction:Topo layer) styles zones and squares from the template
`danu.report.zones_to_multimap` writes; the styles are `danu.core.topo_style`
now, which the template and the editor both draw with - the template
checked the same as the one published. Zones as the wiki has them: blue, an
inactive one grey and filled. The working set's square frames take a
square's colour by the report's own test, `topo_style.square_class` - green
drawn, orange a coastline only, grey blank - and its line's weight and
opacity; not its fill, a 10% wash over every square colouring the ground and
the contours in their level's colour under it. The class is kept per square
and worked out again when its ways or nodes come or go.

## After 1.3.0: the first trial (#190, #226)

**The mapper's address in the drop's journal.** gunicorn logged the address
that reached it, which is always api's over the VPN. nginx sets
`X-Forwarded-For` to its client itself, so the access log is that header now:
`danu.drop.gunicorn`, a settings module the unit names with
`--config python:` - on the command line systemd would take each `%` for
one of its own specifiers.

**A square never imported here.** 1.2's Import kept a square changed here
without recording the version it came from, so a square edited before 1.3
has none to send, and its upload came back a conflict: the copy kept as
`.mine`, the server's imported over the mapper's work. That is right when
somebody else uploaded since, and nobody did. The refusal now says so -
`unimported`, with the server's copy - and the editor asks whether to
replace the server's copy, saying when it last changed. Yes sends that
copy's version as `If-Match`, so it is that one replaced and no later one;
the server keeps it in `drop/kept/`. A copy imported here and changed there
since is still a conflict, and still `.mine`.

**One Zones in View.** The layer had its own action beside the panel's. The
outlines go with the panel now: open - even tabbed behind another - or not.

**A new square goes into its zone (#226).** With nothing open, New blank
square asked for the zone's directory from the import root, which on a new
install doesn't exist, and the dialog started in a folder of the system's.
The square is asked for first now, and the drop which zone it is in: it is
written to `<import root>/<zone>/`, where Import mirrors that zone and
Upload looks, or - the drop holding it already - the zone is imported and
the square opened, rather than a blank written beside the server's. In no
zone, or the drop not reached, the directory is asked for as before, from
the import root, made first.

**The owner before the administrator.** The status line said an
administrator's square was theirs "as an administrator", the admin flag read
first, though the server works out the same permission for them as for
anyone. It reads the mapper's own first now: an administrator whose
territory it is is told it is theirs - "yours to upload: Gobrassanya" - and
"as an administrator" is said only of ground that is another's.

## The zones map as the way in (#190)

With the Zones panel open the map is a way to the squares, beside File ›
Import and Open: a click on a zone chooses it in the panel, whose **Import**
imports it (`Importer.import_zone`, File › Import's own once a zone is
chosen); a double-click on a square opens it from the import root - its
zone imported first if the square is not there, as a new square already on
the server is, and opened even if it is still blank on the server, as an
absent square opens.

Only outside the open set, or with nothing open. Inside it every press is
the editor's - a lasso, a node, a line - so the map view gives the zones map
(`MapView.browse`, a `ZoneBrowser`) only what can't be the editor's: each
release, offered before the tool - the select tool's marquee takes every
one, so offered after it the zones map would see none - and taken only as a
pick, of the square under the press, if it moved less than 4 px and is
outside the set; and a double-click outside the set, the zones map's
alone. A
lasso begun outside the set still sweeps into it. While a zone is painted
the painter has the map, and with the panel closed the editor has it all.

**Shown from the first run, and the start page's way in.** The Zones panel
opens tabbed with the surface panel, the surface in front, so the zones are
on the map from the start and its clicks are the zones map's - a tabbed
panel is open, as its action says; a saved layout puts back whatever the
mapper had. The start page leads with it: step 2, **Zones map**, puts the
card away, brings the panel in front and frames the map on every zone, read
first if need be; Import, Open and New are the "…or"s after it.

**Windows freed again (#229's slowdown).** With the Zones panel open from
the first run, every window reads the zones as it opens, on the global
QThreadPool. The pool keeps a reference to each job it ran - Job is not
auto-deleted - and the zones' jobs held the editor and its window through
their `fn` and their signals' slots: no window was ever freed, and each
test's teardown collected all of those before it. CI's ui job went from 2
minutes to 9, windows-stack from 8 to 17. `ZoneEditor.detach`, called as the
window closes beside the territories' and the tiles' aborts, drops every
such job's `fn` and connections; a test closes a window that has read the
zones and asks that it is gone. The UI suite is back to 2 minutes.

## Zones that keep their squares, and splits (#190)

**A square left in no zone.** A resize rewrote the rectangles and nothing
else, so a square outside them kept its file in `osm-squares/<zone>/`: built
still - the build reads the directory - but in no zone, so never uploaded
again. `PUT /zones/<zone>` now asks, of the squares the change takes out of
the zone and puts in no other, what each holds - the report's own
`classify_square`, so the drop, the editor and the wiki agree what *drawn*
is. Any with contours, the change is refused (409), the squares named. The
blank and the coastline-only are retired: moved to `drop/kept/<zone>/` from
both copies, and logged.

**Splits.** `POST /zones/<zone>/split` - an administrator's - makes some of a
zone's squares a new zone, under the lock: both zones' rectangles written
(`zones.rects_for`), the squares' files moved to the new zone's directory in
both copies, their times kept, and the old zone's inactive entry copied to
the new, "split from" it. Nothing leaves every zone, so nothing is refused
for contours; a name that is a zone, squares not all of the zone's, none of
them, or all of them, are. In the Zones panel, **Split…** asks the name and
paints the squares - a `ZonePainter` held `within` the zone, so nothing
outside it is taken.

**The squares on the zone map.** The drop's listings give each square's
class beside its hash, worked out once a file and cached by the hash, and
`GET /zones?held=1` every zone's squares. The zone map draws them outside
the open set in the wiki's colours for a square, fills and all - over the
open set its own frames do, without the fills.

## Moving the open set

From the open N21E086 to N20E086 the zones map couldn't help: inside the
open set a double-click is the editor's - a line finished, a node inserted
or picked - and free only on empty ground, which a drawn square hardly has.
So two of its own. **Ctrl and a double-click** opens the square under it
(`MapView.recentre`, offered before the zones map and the tool): one of the
open set's, drawn or absent, and the set moves onto it from this zone's
directory; another, the zones map's open, its zone imported first if need
be. **Alt and an arrow** moves the set a square west, east, north or south
(`view.set_*`, in View and rebindable, as every key is).

## Lakes held at their level (#191)

The water half of #191, without an isofill change. `collect` writes a `lake`
layer to the GeoPackage: each `natural=water` body with a numeric `ele` of its
own, not flowing, and no contour at another level inside it, as one polygon,
every ring a ring. `rasterise` burns it between the contours and the spot
heights, so a lake wins a cell from a contour crossing it and a spot height
wins its own. The fill never touches a burned cell, and the clamp leaves one
alone, so a lake at 0 m stays water with no mask (#282's goes).

`checks.inside.held` is the one rule, asked by the build and by the preview.
A lake with contours at other levels inside it is R33's report and is left to
them: roantra's N44E030 holds 34 ways of water at 0 m over hills up to 100 m,
which held would go to sea level. The preview loads the build's lake layer
and, when an edit touches a lake, puts it in again or takes it out by the same
rule, boxing the edited shore.

The `danu:fill` lines G7a drew are no longer drawn. Flattening takes out a
lake's old ones, and opening a set takes out every square's, one step
(`edits.drop_fill_lines`). A flatten that finds a lake already flat says so
to the gone dock, so a reshaped lake's row is struck through.

**Water held alongside the set.** A lake is held in one square of its zone
(#278), and a set it reaches into reads that square alongside (#279) - but
only to draw and edit its water. The build was staged with the set's squares
alone, so roantra's inland sea, held in N46E030, never reached N44E027's
build: nothing held it at 0 m, and land and sea were guessed from where the
contours stop and the fill reaches - surface over the sea, and land past the
fill taken for it. `SurfaceBuilder` now stages the squares alongside with the
set's and names them apart; `build_dem`'s `water_names` reads them in
`collect` for their held lakes alone, by the same `held`, their contours and
spot heights not, and the grid still the set's. The preview loads the lake
layer, so it has them too. The squares alongside are read after the set is on
screen; a surface built or building before they land is built again in auto,
and said to be out of date otherwise. On N44E027's set, 11 lakes come from
N46E030, and three points along the sea's shore come out as a build of the
set with N46E030 in it does: 0 m, 4.5 and 2.9 m against 0, 4.4 and 2.8, where
they were 13, 0 and 0.

## Turning and scaling a contour carried

A shift-drag of a contour turns and scales it as a drag of what is picked
does (M3): shift is the line already, so ctrl added turns it about the middle
of its box and ctrl and alt scale it there; the keys change it mid-drag, and
what is put down is the whole drag, one `TranslateWay` under the same rule
of crossings. The keys are a picked drag's, with shift.

## Merging by a drag

Ctrl and a drag of a node onto another contour's line at its level makes the
two one way (`edits.splice_ways`), one step with the drag. The node goes, and
each runs on through the other where it was: a ring dropped on a line opens at
the node and is laid into the segment; a line's node dropped on a ring is
replaced by the ring, from one end of the segment round to the other. Of the
two ways round, the one whose joins cross neither each other nor what is laid
in, then the shorter joins (#307). A node the receiving way already has is
not laid in again: a ring hung on the line at a node, as the tidy leaves a
loop, passed through it twice. And where the result would cross itself and a
segment beside the one dropped on would not, the nearest such takes it - not
refused, the mapper being mid-tidy, and said. One must be a ring - two lines meeting are not
one line. The open one keeps its id; of two rings, the one already on the
server, so an uploaded way is not deleted for one that never was.

E's absorb was tried first. Its hull bridges pieces apart; on roantra's N45E030,
w-49942840 dropped on w-50028975, the hull cut straight across the ring's
hollow side and through the contours beside it, and was refused for crossing.
Pieces already touching need no bridge, so the splice keeps every node. G8b's
rule holds: a contour that crossed nothing may not be made to cross.

**Where it would land is shown.** Tried in use, a drop had nothing to say
where it would take until it was let go. While a node is dragged with ctrl,
the contour it would join or merge with is haloed green - the end it would
join ringed - and the pointer is a link's. Only what would be done is shown:
the join or the splice is asked, not the crossings, which the drop still
weighs. Ctrl pressed or let go mid-drag shows or hides it.

Asked at every move, it first cost a move 62 ms on roantra's N45E030 set
against 1.6 ms without ctrl: each move of the node marks the layer's pick
arrays stale, and the pick built them again for all 1.2 million segments.
Only the node dragged has moved, and it and its contour are passed over, so
the hint picks from the arrays as they were at the press (`as_built`) - 14 ms.
What the node's own ways are, and whether a way or an end would take it, are
kept for the drag.

## A node move without building the set again

A plain node move took about 400 ms from release to done on roantra's N45E030
set; the usage log of a session of merges had 355-400 ms medians, a merge no
more. Profiled: 261 ms building the segment grid `crossed_by` reads, and 64 ms
building the flat arrays, both over the set's 1.2 million segments - for the
two segments either side of one node. Every edit made them stale, and the R16
question asked on release (did the contour already cross something) built
both again.

An edit that only moves points - every way it changed holding the same nodes
in the same order at the same level: a node dragged, nodes picked and moved,
turned or scaled, and their undos - now patches them in place
(`ContourLayer._patch_arrays`). Each way's slice of the arrays is written
again, and each of its segments that moved is taken out of the grid cells it
left and put in those it reached; stale arrays are not patched, but built
whole when next asked. Anything else - a node in or out, a way added,
deleted, split or joined - makes them stale as before. A release is about
50 ms now. The grid is built lazily, so the first crossing question after a
set opens still builds it once.

## Absorbing a touch from the Validation panel

A Touching contours row of two contours at one level - a small ring lying on
a larger one, as on roantra's N45E028, w-49890538 on w-49890386 - selects
the first and keeps the second as its partner (`EditController.partner`), so
E absorbs the pair with nothing lassoed; the status bar says so. Any other
selection forgets the partner. Picks, when there are any, are absorbed as
before.

## Not responding at startup

Restoring a session with the Validation panel open stalled the window for
8 s on roantra's N45E027 set - long enough for the desktop to say Danu was
not responding. Opening a set alone takes about 1.2 s on the UI thread; the
rest was the GIL. The checks scan started on its worker just before the set
was drawn, and every numpy or Qt call the UI thread made handed the GIL to
it for Python's whole 5 ms switch interval: projecting 19,488 ways one at a
time was 10 s beside a busy thread, and testing 16,205 labels against the
view with a `QPointF` each made the first paint 2-3 s though none was drawn.

Now `main` sets a 1 ms switch interval, the scan no slower for it (24.4 s,
25.1 s); the checks start once the set is drawn; `_project_all` projects a
square's ways in one call; spot heights are looked for only among nodes
tagged `ele`; and the labels are tested against the view in Python. The
longest stall restoring that session is about 1 s.

## Nodes at one place, and water relations' type

JOSM, given roantra's N44E026 with every Danu finding cleared, listed 1,206
places holding two to four nodes, 254 self-crossing ways and two relations
without a type. Danu's checks compare node ids, and the vectoriser's vertices
had rounded to one place, to the seventh decimal the file holds, as different
nodes: 877 a segment of no length, 138 one-cell knolls and pits whose four or
five nodes stood at one or two places, 86 a contour through one place twice,
70 two contours of a level meeting at a point.

Opening a set now tidies each square's contours (`edits.tidy_contours`), one
step after any recovery, said in the status bar and saved with the next save.
The nodes at each place are made one, a way laid through the node kept and a
node twice in a row taken once, and a way of the square's own that is then
no line - a ring of fewer than three places, a line of fewer than two - goes.
The node kept is the main map's, a tagged one, or one a relation names; a
place with two such is left, as is one on water or a coastline, and one where
two ways run together for a segment - Los Pizarrales's 39 contours copied
node on node, which the touches check lists as duplicates either way.

That done, JOSM still listed 34 ways containing a segment twice, 55
self-intersecting and 58 self-crossing. Each contour of the square's own
that comes back to itself is mended (`danu.core.mend`): a spike, out and
back over the same nodes or along the same line through others - a turn of
180 degrees within 5 cm - cut back to its root; a node standing on a segment
of its own contour put into it; and a loop round from a node to it again made
a ring of its own sharing the node, innermost first - a saddle at the level,
which the touches check allows, and nothing lost, as cutting it out, the
loops check's fix, would lose it. On N44E026: 1,499 nodes merged, 154 ways
removed, 118 spikes cut back, 38 loops made rings, and nothing JOSM lists
left but a main-map river. Two lines of a level meeting at a place share the
node: a join or a saddle.

The contours are tested at once in numpy, segments bucketed by cell, and only
a contour found is walked in Python: 0.14 s on N44E026, 0.33 s on N45E030,
roantra's largest. Clean, a square still costs 90 ms to ask, so the loader's
worker asks it as it reads the set and opening tidies only the squares it
found (`WorkingSet.untidy`).

The water import kept `natural`, `water`, `waterway`, `name` and `ele`, and
dropped the relation's `type=multipolygon`. It keeps `type` now, and opening a
set gives it to a water relation of outer and inner rings without one
(`edits.type_water_relations`).

## Squares outside the zone

A water import held each feature in the square of the set with most of its
nodes, and the set's neighbours beyond the zone's edge were candidates like
any other: around roantra's N44E031 it wrote rivers into N43E032, N44E032 and
N45E032, and a coastline import wrote coastlines into N47E031. Saved, each was marked ^, and
Upload changed squares offered them to a drop that refuses a square in no
zone - while the stretch of a river inside roantra was in no roantra file, so
not in its build.

The zone's rectangles are kept beside its squares, `.danu-zone.json`, from
the drop's listing of the zone on each import, from the zones list whenever
the Zones panel reads it, and asked for once on opening a set in a folder
imported before (`mirror.extent`, `record_extents`). With them:

- `overpass.homes(within=)` holds a feature only in the zone's squares; one
  held outside moves in, the coastline import's too, which otherwise moves
  nothing; one wholly outside is not imported. A new spot height outside is
  not imported, and said; one already held outside stays where it is - a
  spot height is a node of its square, not moved as a feature is.
- The marks give a square outside **X**, not ^; Upload changed squares
  leaves those out and names them, and Upload square refuses an open one.

Without an extent - a folder never imported, or the drop not reached -
nothing changes. On a copy of roantra, a water import around N44E031 wrote
none of N43E032, N44E032 and N45E032, and moved three rivers into the zone:
one from N44E032 into N44E031, and two from N45E032 into N46E031, a square
of the zone outside the set.

## An edit redraws what changed

A node moved on roantra's N44E029 set at z16 painted the map twice, the whole
view each time, 24 to 40 ms a paint here (offscreen, one pixel a point): once
for the edit and again 280 ms later when the checks' marks were refreshed,
though they had not changed.

Every redraw in Danu was of the whole view, whatever part was asked for. The
loupe followed the scene by `QGraphicsScene.changed`, and with a slot on that
signal Qt's view repaints the whole of itself for every update. It is
connected now only while the loupe is on.

With that, each part redraws what it changed:

- `ContourLayer.refresh` asks for the segments either side of the nodes that
  moved, where a way keeps its nodes, or the way as it was and is; its label
  as it was and is; and the water fills it rebuilt. A coastline is whole - its
  arrows are spaced from its start - and so is everything when the levels
  that are index ones change. `refresh_spots` asks for the spot heights that
  changed.
- `EditOverlay.update()` redraws what it showed and shows now - the
  selection's halo, the picked, the rubber band - from `extent()`; a grade
  proposed, a transform or a relation chosen is the whole, as before.
- The checks' marks redraw only those that went or came: an edit that
  changes none redraws nothing. A square's marks redraw its name.

Culling is by the part redrawn, padded by what is drawn in pixels round a
line (`LINE_PAD_PX`) or a point (`DRAWN_PAD_PX`, `OVERLAY_PAD_PX`), so a label
whose point is just outside the part is drawn into it, not cut off. Which
water levels are labelled is settled over the whole view, so a part redrawn
labels the same ones. `tests/ui/test_partial_paint.py` compares the window as
painted with a whole repaint, pixel for pixel.

A node moved now paints once, over a part of the view: 19 to 23 ms a move
against 50 or so. A paint's cost is still mostly fixed, whatever its size: a
rectangle test of every contour in Python and the zone outlines worked out
again.

## A paint's fixed costs

With an edit redrawing a part of the view, what a paint cost was mostly what
it did whatever its size: on roantra's N44E029 set at z16, 19 ms for a few
pixels.

- Each contour's rectangle was tested against the part in Python, a
  `QRectF.intersects` each: 33,000 a paint, 10 ms. The water's, the fill
  lines' and the water fills' were tested the same way. Now each is one
  array test (`ContourLayer._in`), the array built again when what it is of
  changed - the dicts count their own changes (`_Counted`).
- The zones' outlines worked out each square's rectangle afresh, twice, for
  784 squares: 4.4 ms. They are kept (`zones._cell_rect`).
- Roantra's sea, r470432, is one water fill of 113,963 points, and its
  rectangle is every view's: it was drawn whole, 6 ms, in every paint. A fill
  of more than `BIG_FILL` points is drawn cut to the view and a margin
  (`_cut_ring`, Sutherland-Hodgman in numpy), kept until the view moves.
  Inside the view it is the fill exactly; what the cut adds runs along the
  margin, outside it. Drawn both ways, pixels can differ by one unit of a
  channel - the rasteriser's sums over other edges: on roantra at five views,
  two pixels; `tests/ui/test_fill_cut.py`'s concave sea, 23 of 90,000, which
  is what that test allows.

At z16 a part redrawn for a node is now 5 ms, and a whole paint 9.4 ms
against 31.6; at z14 12.0 against 33.7, at z12 26.2 against 48.8.

## Fit to the coast

On roantra's N43E029 the low contours ran out past the coastline: 2,376
crossings of the coast, by 10 m (1,108), 20 m (962) and 30 m (254), and 40 m
and up nearly all inside it - the contours and the coastline from two sources
that do not agree at the shore. Pushing a contour back off the coast cannot
help where three levels have to fit, in order, in the strip below the fourth:
a quarter of the 40 m line is within 102 m of the coast.

Shift+K, on the coastline selected or every coastline with a node picked,
fits each island it is of (`danu.water.coastfit`):

- What goes: the island's contours crossing its coast, and those wholly at
  sea within 150 m of it, touching no coastline - the low ground run out
  past the shore. Nothing else: every contour inside it is kept, at whatever
  level, and is what the rest is laid against. The first version took every
  contour below the island's lowest clean level, and roantra's w1388 lost
  the 40 m ring of its west lobe - a hill that crossed nothing - with its
  lobes laid as low ground: all their height came from the one 50 m line.
- The band: the island's land reached from its coast without crossing a kept
  contour - regions of land and no kept line on the grid, 4-connected, that
  the coast touches.
- On a grid of 3.5 m cells - coarser for a big island, to 16 million cells -
  a height `lu * dc / (dc + du)`: `dc` the distance to the coast, `du` to the
  nearest kept contour bordering the band, and `lu` those contours' levels,
  each weighed by its nearness (to the fourth power), so a lobe is laid up
  to its own hill and the middle up to its own. An islet with nothing kept
  above what goes is laid up to its highest spot height, or the next level,
  at its point furthest from the shore: `top * dc / dc_max`. The levels that
  went are its contours, cut at the squares' edges; a level that is kept too
  is not laid within a cell and a half of its kept line.
- Where a kept contour comes too near the coast for the levels below it -
  w1388's 50 m at its neck - they stop either side; each such place is said,
  the ends within 60 m of each other one place.

The surface build was tried first and is the wrong tool: at 1" a cell is
22 by 31 m, wider than the band in places, and the build smooths. Laid from
it, the levels crossed the contours kept 3,136 times.

An island is a closed coastline ring in the open set, land on its left.
Fitting every island of N43E029 takes 20 s: 76 islands, 193 contours replaced
by 269, every island's crossing of its coast gone - 1,837 - and none between
contours made; the 417 left are on the mainland.

### The mainland, in a lasso

The mainland's coast does not close in the open set, and a contour crossing
it is one long way, right for nearly all its length: N43E029's 21 are 1,364
km. Three square-wide fits failed. As islands, over land faces of the set's
coastlines, the long ways went whole and the band ran up the valleys they had
run along, levels laid there from a coast kilometres away. Cutting the ways
within 300 m of the coast cut a 50 m line right 200 m inland to pieces. Each
excursion out to sea replaced by itself was safe, but found room for few:
the higher contours are pressed against the coast too, and 540 crossings
went to 526. Moving the right parts of the higher contours as well needs to
be told how far up and where, so the mapper says, with a lasso
(`danu.water.lassofit`):

- The upper level: the highest level the lasso picked. A range filter of 0
  to 40 m keeps it to 40; with none, the lasso's highest contour.
- What goes: every contour below it, inside the lasso, but a closed ring
  wholly inside, on land, touching no coast - a hill - and the islands
  wholly inside, which are fitted as islands first.
- The area: the land inside the lasso reached from the coast without crossing
  the upper level or a hill. Built from where the picked lines stopped
  instead, it lost the 10 and 20 m round a headland whose 30 m was a hill.
- A harmonic height in it: 0 on the coast, the upper level along it, a hill
  at its level, and along the lasso's edge linear between where the coast,
  the upper level and the contours that go cross it. Red-black
  over-relaxation (omega 1.9) from a guess by distance; numpy, no scipy. So
  each level laid leaves the lasso where its old line did, and is joined to
  what is kept of it there, within four cells. Joining further, to 60 m, made
  crossings of its own.
- An end that reaches no cut end is where the upper level comes down to the
  coast and there is no room, or where the lasso's edge cuts a V of one
  level, which crosses the edge twice close together; listed as pinched.

The lasso's shape is kept with what it picked; Shift or Ctrl adding or taking
away leaves no one shape, and drops it. On six stretches of N43E029's
mainland, lassoed 1.2 km along and 250 m in with the range filter to 30-50
m: 0.3 to 0.7 s each, and every crossing inside the lasso gone at five - 12,
13, 13, 16 and 8 - and 5 to 1 at the sixth, where the lasso cut a V.

## A valley fitted to its river

A recovered square holds thousands of small rings beside a line of their
level - a valley's contour stopping short, and its hollows up the river
beyond - and E took them one chain at a time. Absorbing them chain by chain
in one pass (`danu.core.absorb` for each) left the levels to argue: a 30 m
taken up the valley met the 40 m tip it should have gone under, and pushing
the 40 m out of the way bent the valley. Shift+E lays the levels picked
again off one surface instead (`danu.water.valleyfit`), the lasso fit's
solver, cut and chain:

- The corridor: within 50 m of the river, and 10 m round each splinter,
  inside the lasso. Outside it every line is held as drawn, so the valley's
  sides keep their shape; a line held for less than 80 m between stretches
  in it is taken in too, or the edge cuts it into pieces that do not meet.
- A splinter: a ring of a level picked under 20,000 m2, or under 100 m wide
  however long - twice its area over its perimeter, w-49978846 in N43E029 a
  30 m piece 600 m up its valley and 76 m across - whose nearest contour of
  another level outside is higher. Nearest lower, it is a knoll, held, and
  nothing is drawn inside it.
- The river's profile: each level placed at the furthest upstream it
  crosses the river - its splinters lie below it, so its line reaches that
  far up - kept in order up the levels, linear between, and on past the
  ends at the gradient next to them but never half way to the next level.
  The grader's `profile.grade_along` refuses a span that climbs, which a
  river through its splinters does all the way up. Without a floor, the
  throat of the valley came out raised - the 30 and 40 m carried across it
  between the sides - and a lasso with no river is refused.
- The lasso's edge: from the ground as drawn, a surface held to every
  contour, splinters and all, solved in a band 30 cells along the edge from
  a filled-in guess - over the whole box from a mean it took a minute.
  Linear between crossings, two of one level made the edge flat at it and a
  line ran along it to nowhere; with the river in it, levels crossed the
  edge where none of theirs did. The river is let go of within 4 cells of
  the edge, and no line is drawn within 1.5.
- Each level drawn over the whole lasso but within 2.5 cells of its own held
  lines, so it stops where it meets them; its ends joined to the cut ends
  of its old lines within 8 cells, then to one another, a scrap held between
  two pieces of one line, then to a held stretch of its level within 60 m -
  it left the corridor elsewhere than its line was cut - the stretch cut
  back there. A loop under 500 m2 is noise. A ring the river runs through
  is never a knoll.

On the Xoltzogo's valley in N43E029, four lassos from the mapper's session:
24, 24, 3 and 15 splinters gone, every end joined, no crossing made, 0.5 to
6.4 s. Swept along every river of N43E029, N44E029 and N45E030 - 45
stretches of 1.5 km lassoed 250 m either side, the lowest three levels each
crosses picked: all fitted, no crossing made, 4 ends joined to nothing, at
most 16 s.

The mapper's next session, along the rest of N43E029's rivers, found three
faults:
- **Whole lines re-added.** Every way through the corridor was deleted and
  added again, through new nodes at its old nodes' places: 26,953 of the
  28,837 new nodes in the saved square stood where one had been deleted, 4,100 km of contour
  rewritten to change 78 km. The ways are now laid again in place
  (`edits.RelayWays`): a point where a node of a way going was is that node,
  and each line laid takes the id of the way of its level it keeps most
  nodes of.
- **Too many nodes.** What was new was 32 m apart at the median, against
  78 m drawn: the surface's lines were thinned to a third of a cell only.
  Each line laid is now thinned to within 5 m. A stretch whose thinning
  would meet another level's line, or cross itself, is halved and each half
  tried again, down to keeping every point.
- **No limit on the lasso.** A lasso of 10 to 250 m over six streams took
  3.5 minutes, two of them on the lasso's edge. A lasso over a million cells
  (12 km2 at 3.5 m) is refused, saying its size. That one is 6 M.

The eight lassos of that session, replayed on the square as it was before it:
the seven under the limit touch 160 to 250 nodes each, not 7,700 to 18,700.
What is new is 68 to 116 m apart at the median. There are no crossings and
no loose ends, and the times are as before. An unnamed river is "a stream"
in the summary, not its way's id.

## B from Validation's climbing rivers

Validation's "Climbing rivers" said B burns a climb, but B read only a
climb chosen in a grade's list. A row chosen there selects its river and
nothing more, so B said to choose a climb. Now B, with no climb chosen and a
waterway selected, grades the waterway (G). It acts on the climb nearest the
place the row named, or on the worst climb if no row was chosen. The place
is kept with its way, so it is not used once another river is selected.

w37737 in roantra's N43E029 had no climb in its crossings for B to find.
G graded it to 162 m at 43.91181, 29.31604, between its 175 m crossing
930 m upstream and its 150 m crossing 820 m down. The 175 m runs 17 m beside
it there. The editor's surface is 3 arcseconds, 67 by 92 m a cell, so the
stream and the 175 m share cells. Sampled between its nodes, the stream
reads 175 m and climbs 12 m. G7c's steep check flags a contour more than
25 m off the river's level within 30 m, and this one is 13 m off.

`burn.plan_near` sets back what crowds a river where it crosses nothing. It
takes the stretch between the crossings either side of the place and burns
it as a run at the lower crossing's level. Each contour above that level is
kept its setback from the river for each contour step, as a climb's run is.
The stretch stops short of a crossing above that level by twice that
contour's setback, because the contour has to come in there to cross. B
uses it in two cases:
- on a steep place from the grade with the contour above the river's level;
- on a Validation row whose river's grade finds nothing B can act on.

On w37737 it set the 175 m back 50 m. The rebuilt surface no longer lists
the stream, and no crossing was made.

## A burn's setback counted in contours, and narrowed where it crosses

The Urqueir in roantra's N43E029 climbs 40 to 50 m three times, and none of
the three burned. Each refused because "the 125 m contour would cross the
175 m". A contour's setback was the setback times its height over the run
divided by the interval the run's crossings showed: 10 m there, so the
125 m was 8.5 steps up and set back 425 m, onto the 175 m. Above 50 m the
ladder is 25 m, and the 125 m is four contours above the run: 50, 75, 100,
125. The setback now counts the levels the contours about the river hold
between the run's and the contour's own. That is what the burn's rule says:
the first contour above is set back once, the next twice. On a regular
ladder the two are the same. All three Urqueir climbs burn, with no
crossing made.

A run whose rims still cross a contour or the river is tried again at half
the setback, then a quarter. A narrower notch is better than none, and the
proposal lists each run burned narrower, and where.

## A river graded down to the sea

A span between two crossings longer than 5 km is left ungraded: it is
ground nobody contoured. A river across roantra's plain runs 19 km from its
20 m to the coast, so it was graded down to 20 m and no further, and the
build had nothing to hold the plain low. A river's end within 50 m of a
coastline is now its mouth, known at 0 m, and the span down to it is graded
whatever its length. The Eunadxo network grades 299.4 to 0 m and levels
2,431 of its 3,795 points, against 1,924 before. A span between two
contours is still limited, wherever it is.

A lake with a level counts the same way. A river's end within 50 m of the
shore of a lake with a level, or inside it, is known at that level, and
a span with a known end at either end is graded however long. The Genolbazho
runs through lake w19536 on its way to the sea. With the lake levelled by
hand to 10.9 m, the network grades 646.1 to 0 m. Before, it stopped at the
20 m either side of the lake, which nothing could level.

So does a confluence. In a network grade, a stem's end on a stem graded
before it takes that stem's level there. A span down to it is graded
however long: a tributary's last stretch across a plain to its river is
known at both ends, like one to the sea.

## A span graded however long

The 5 km limit is gone (`profile.MAX_SEGMENT_M`, from the first water
constraints in September). A river crosses no contour between two crossings,
so all the contours say of the ground along it is that it lies between their
two levels, and a straight grade does. A long span is only a gentle one.
Ezintro, across roantra's plain, has 10 km between two 17.5 m contours: it
lies at 17.5 m the whole way, which the limit left ungraded.

A climb is still left ungraded, and it is now the only kind. The grey "far"
span is gone from the summary, the list, the profile and the map, and the
water ends of the last section are known levels only, no longer exempt from
anything.

## The surface's time in the usage log

With automatic rebuilds on, the surface felt slower while grading roantra's
rivers, and the usage logs of that session could not say why: each build's
time went to the status line and nowhere else. The log now has it. Each build
is a `build` line: its total and each stage - the staging, the server's own
stages from `build_dem`, the classes, the shading, the rasters and the
surface checks - with what asked for it (`asked`, `idle`, `auto on`,
`session`, `command line`; empty from any caller that does not say), how many requests it stands for, how long the
oldest of them waited, and whether it was already out of date when it
finished. A `build shown` line follows with the editor's own time taking it
in, on the UI thread. Each preview is a `preview` line: the edits and pieces,
the cells solved and the time preparing, solving, repainting and recolouring.
And the rebuild mode as the run starts and each time it changes.

## Auto, local and manual

Rebuild automatically (#239) was on or off, and it was two things at once:
the preview of each edit, and the whole rebuild once the drawing stopped.
Off lost both. Now it is three ways, as Surface › Rebuild and as radio
buttons under the panel's Rebuild surface. Auto is on as it was. Manual is
off as it was. Local keeps the preview, with the close view solved again
behind it, and leaves the whole rebuild to Ctrl+R: drawing stays responsive on
a large set, and the ground under the edits still moves.

In local, every edit leaves the surface out of date, previewed or not, since
only a rebuild brings back the checks and the unknown ground. So going back to
auto rebuilds, as turning it on did. The preview's line ends "Ctrl+R for
exact" in place of "exact on idle". A session restored in local, like one in
manual, waits for Ctrl+R: the whole build is what both leave to be asked for.

The setting is `surface/rebuild_mode`. Where only the old
`surface/auto_rebuild` is set, on reads as auto and off as manual. The usage
log's `auto_rebuild` line, added in the section before, is `rebuild_mode` with
the mode's name.

## A contour's square and id together

The first session measured with the build times in the usage log (#329) was
roantra's 3x3 at N43E029, and it had no preview line in forty minutes. The
preview had refused the set as each build landed: 604 contours there shared a
way id with a contour in another square, and the contour layer kept them by id
alone. In auto every edit waited for a 31 s rebuild; in local nothing moved
until Ctrl+R. The reason went to the status line only.

The ids are the editor's own. `IdAllocator` mints below the lowest id in the
squares a working set has open, which keeps a set's new ids apart; two sets
that share some squares and not others mint the same ids in the squares they
do not share. Across roantra, 973 ids were in more than one square; the
604 were the contours among them inside that one working set. Unique
within a square's file is all OSM asks of them, and nothing should ask more.

So `collect` writes each contour's, spot height's and held lake's square, as
`square`, by the fid its square's append began after, and the preview keys
each by square and id. A GeoPackage from before keys by id alone and is found
that way still. On roantra the preview is live again: a node moved settles in
34 ms. The usage log has a `preview unavailable` line with the reason, so a
refused set shows there.

## Rasterise striped, and each square read once

Two costs in roantra's 31 s builds, from the usage log and a profile of the
same 3x3:

- **Rasterise, 10 s.** The constraints were burned straight into the tiled,
  DEFLATE-compressed `cont.tif`, and GDAL works tile by tile per feature
  there: the 40,680 spot heights took 7.4 s and the contours 2.5. Burned into
  a plain striped file and compressed once with `Translate`, the whole stage
  is 0.4 s, identical cell for cell. On disk, not in memory, since the server
  builds whole zones.
- **Collect, 12 s.** Its own Python reading of every square - the way counts,
  the held lakes, the backwards coasts - ran on every square for every build,
  though an edit changes one square. Now kept by each square's name and
  contents (`_square_facts`): a clean square is a link to its `.osm.xz`, an
  edited one is written afresh, and either is read again only when its bytes
  change.

A build with one square edited is 12 s where it was 31. The reading was also
what made drawing beside a build painful: pure Python, it held the GIL, and a
thread making GIL-releasing calls, as the editor's does with every PySide
call, ran batches of them at up to 30 times their idle time during collect,
and at their idle time in rasterise, interpolate and clamp, where GDAL and
isofill let go of it. What is left of collect is GDAL's own translate of each
square, 2.9 s, which releases it, and the Python reading of the edited square.

## The contour layer loaded on the worker

With the preview back and builds shorter, the usage log's next cost was the
editor standing still as each build landed: `build shown` at 3.2 s median on
roantra's 3x3, 22 times in 21 minutes. Nearly all of it was `preview.adopt`
loading the build's contour layer - 15,000 contours and 40,000 spot heights,
a feature at a time through OGR's Python bindings, half of that OGR looking
each field up by name for every feature.

The fields are now looked up once a layer (`_indices`), which takes the load
from 2.45 s to 0.8, and the load runs on the build's worker with the grids it
already opens there: `Rasters.contours` carries the layer, or what stopped it.
`build shown` is 0.27 s under the profiler, from 6.6.

## The edited square read once, its coast votes in one pass

What #332 left of collect's own reading is the square that was edited, read
again every build: on roantra's N43E029 0.83 s to parse, then `held` 0.64 s
and `backwards_coasts` 0.63 s - each building its own `inside._Square`, and
each `_Square` working out every contour's votes on the open coast, which
only the backwards coasts want. All of it Python, holding the GIL.

The build now makes one `_Square` a square (`build._read`) and asks it both
(`held_of`, `backwards_of`); a `_Square` works out the votes when they are
first wanted; and `_Sides.votes_many` works every contour's vertices in one
pass, grouped by cell, instead of a contour at a time. A cell's candidate
segments are the cell's whoever's vertex is in it, so each vertex is judged
exactly as before - the same votes on all 14 of roantra's coastal squares
checked, in 2.16 s where they took 4.10. The edited square: 2.3 s to 1.2,
0.83 of it the parse. The Validation panel's scan has the same votes.

## Each square's translated constraints kept

The rest of collect was GDAL's reading of each square's OSM file, twice a
square - its lines, then its points - for every build: 2.9 s on roantra's
3x3, and each clean square decompressed for it first, though an edit changes
one square. `collect` now takes a `cache`, and the editor gives it one beside
its builds: each square's `contour` and `spot` layers, as the translate makes
them, in a GeoPackage of their own (`_piece`) named by the square and its
contents. A square whose contents were translated and read before is appended
from its piece and not decompressed at all. The piece is written whole or not
at all, and a square's earlier piece goes when it gets a new one.

The GeoPackage is the same either way - every row of all three layers, FID,
fields and geometry, checked on roantra - and collect of the 3x3 with no
square changed is 0.78 s, where it was 9.8 cold and about 6 with each
square's reading kept. The server passes no cache and builds as before.

## The editor's shading written uncompressed

Shading roantra's 3x3 was 2.3 s, all of it GDAL - a smoothing, two warps
and a hillshade - and half of it writing each intermediate DEFLATE-compressed,
as the shell's pipeline does. The editor reads them back as arrays and has no
other use for them, so `shade_dem` writes them tiled and uncompressed
(`SCRATCH`) and removes them once read: 1.1 s, the same arrays. Tiled still -
striped, the warp comes out different in the last place. Uncompressed they
are 115 MB a build at 3", in a temporary directory that is memory on many a
machine, which is why they go. A multithreaded warp saved 0.17 s more and was
left out: the 1" view is solving beside the build.

## A minute's pause, and a stale rebuild given up

Today's sessions on roantra's 3x3 (2026-11-07), auto all day: a build every
minute or so, a build running 30 to 50% of the time, and in one session 43 of
83 builds already out of date when they landed - 1,005 s of building the
drawing had overtaken. Every one of them took cores from the drawing and the
1" view, and that contention, not any one stage, was what the mapper felt.

Two changes. The pause before auto rebuilds is a minute, not ten seconds
(`preview.IDLE_MS`): ten was a build in every pause to read the ground, and the
preview shows each edit meanwhile. And an edit gives up a rebuild auto started
(`idle`, `auto on`) at its next stage: `SurfaceBuilder.abandon` sets the
running job's flag, the `Stopwatch` the build names its stages to raises
`Abandoned` when it is set, and the builder removes the build's directory and
goes on to anything asked for behind it. Nothing is delivered - the surface
shown stays as it was, the preview carrying the edits. A stage under way
finishes first, isofill being a C call with nothing to stop it. A build asked
for - Ctrl+R, the panel's button - runs to the end. The usage log has a
`build abandoned` line: how long it ran, the stage it was given up at, and why
it had been started.

**A set opened is built, in auto.** Moving to a neighbour, or opening any set,
left the surface empty until an edit and a minute's pause, or Ctrl+R: the
usage log of 2026-11-09 has the mapper pressing the button after each move. In
auto, once a surface has been built in the session (`_arcsec` set), opening a
set asks for a build at its resolution, `why='opened'`. It waits for the water
alongside as any build asked for meanwhile does, and an edit gives it up as it
does `idle`'s. The session's first set is left to the session restore's build,
or to Ctrl+R: a set opened from nothing does not start a build nobody asked
for (c478fa8).

**Settled after a save, too.** The idle rebuild asked whether there were
unsaved edits, and a save ended them: on 2026-11-11 the mapper saved at 49
minutes, and the surface stayed the session's first build, with the previews
over it, for the rest of the hour. It asks `_edited_since_build` instead: set
by any edit, cleared when a build is asked for, set again when one is given up
- what it was to settle is still to settle - and cleared when a set opens. A
build that fails leaves it clear: tried again on every pause it would warn
every minute, so it waits for the next edit, however it came to be asked for.
The flag counts edits made in local or manual too, so turning auto on and
pausing builds them.

## Dry outside water at sea level

Roantra's inland sea is `natural=water` at 0 m, held whole in N46E030 and read
alongside the sets it reaches (#357): wet inside its rings, dry outside. The
build held the inside at 0 m, but nothing said the outside was land. Opened
from N43E026, the low strip outside w809152 - one 10 m contour across it -
filled to under half a metre, reached the set's east edge, and the clamp's
flood from the edge took it for sea: 2% of it land. From N44E027's set, with
N44E028's ground beyond the edge to lift it, 47%.

`sea_mask.lake_seeds` steps off every ring of the `lake` layer's bodies at
0 m as `seed_points` steps off a coastline, and sorts each seed by where it
lands - inside a body, burned even-odd onto the grid, or not - rather than by
the side it was stepped to, so a ring's direction and nesting do not matter
and an island in the sea is dry. The water seeds join the coastline's; the dry
ones are a third proximity pass, and `dry-mask.tif` is where a dry seed is
nearer than any water seed, within `MAX_CELLS`. `land_clamp.clamp` takes it
off the sea, so it reads 1 m at least, and the 1" view, which reads the sea
off the 3" surface, has it too. A coastline's land side is not made dry: one
drawn backwards would turn sea into land, and a ring cannot be backwards.

On N43E026's set the strip went from 2% land to all of it outside the rings;
the land and sea of that view lie on the sea's rings.


## A working set's edge is not the end of the drawn ground

isofill holds at zero the ground its first pass does not reach when it joins
up with ground nobody drew - the void - and took the raster's edge for that:
right for a zone, whose edge is the end of what anyone drew, and wrong for a
working set inside one. N45E027's valley floor, opened from N45E028's set,
ran to the set's west edge at 27 E, was held at zero, and the clamp made it
sea though N45E026 describes the ground beyond; N44E029 likewise.

isofill 0.13.0's `edge_void` 0 (`--no-edge-void`) takes the edge out of the
void's seeds and mirrors it in the solve, so the ground runs on level. The
editor's set build passes the zone's squares (`zone_squares`: the files
beside the set's, and the set's own and those alongside), and
`build.close_edges` decides, edge cell by edge cell, by the degree square
across. Where that square is not the zone's, the cell is taken out of the mask
given to isofill, and the void floods from there as it did; where it is, the
cell takes the drawn state of the cell inside it. A corner on two sides is
closed if either is. That
second half matters as much as the first: the drawn
area gives a cell on a shared degree line to the square south or east of it,
so a set's north row and east column belong to squares the set build does not
draw, and seeded the void along those edges whatever isofill was told. The
zone build passes nothing and is unchanged.

On N45E028's set, drawn ground held at zero: N45E027 16,822 cells to 2, N44E029
21,185 to 52, N45E029 12,224 to 877, N44E027 7,807 to 518; the N46 row, whose
north edge faces nothing, as it was.

## Graded waterways held, not read (#372)

Grading writes an `ele` onto a river's vertices, and the build read each one as
a spot height. Wherever the contours either side of a river are further apart
than the fill reaches, that spoiled the ground beside it: the river, a few
metres below the contour beside it, was the steepest pair in sight, so the
first pass filled the ground between nearly flat out to the edge of its reach,
and the ground stepped up there to the contour beyond. On castellan at
65.360 E, a plain at 56-58 m ending in a 13 m cliff 2 km from the river. A
wider reach moves the step rather than removing it, and costs ten times the
fill at 5 km.

So a graded waterway is not a constraint (R36, R48). `held.graded` says which
nodes are its - those carrying a height on a waterway that runs as a line,
river, stream, canal, ditch or drain - and `held.runs` what line they make:
each stretch of graded vertices, a stretch of one a point. `collect` reads
them in the same Python pass of the square as the lakes, keeps them out of
the spot layer and writes them as the `held` layer, Z the height;
`rasterise_held` burns that with GDAL's `-3d`, which interpolates the Z along
each segment, into a Float32 `held.tif`. isofill holds it (`--held`, 0.14.0):
unseen by the first pass, written over its answer and kept by the second,
which runs the ground down to the river from the contours either side. A
build with nothing graded has no `held.tif` and is the build it was.

The prototype showed what 0.14.0 missed. Where the river was all that said
how low the ground went - castellan below 300 m round 36.2 N, 64.1 E - its
vertices as spot heights had put that ground in reach, and held instead it
flooded as void and came out at sea level with the river standing in it at
290 m: 31,727 cells of land. isofill 0.15.0 counts a held cell as reach: a
cell out of reach of every constraint but within the radius of a held cell is
solved rather than void. The editor's solves run the two passes apart, and
call isofill's own step between them, `isofill_hold`, so the rule has one
implementation.

The editor keeps the held layer in step as it keeps the spot heights.
`preview.Contours` loads it and burns a box of it (`burn_held`) as the build
burned the whole; `local.resolve_window` and `fine.solve` hold it before
their second pass. A node a command names goes to the held layer when it is a
vertex of a waterway of those kinds, graded or not yet - `_graded_index` keeps
the square's by node, so a river graded for the first time is found - and to
the spot heights otherwise; a way edited, deleted or retagged has its runs put
in again from the square. The overlay of unreached ground is the first pass's,
which never sees the river, so it still marks the ground only a river
describes.

Castellan at 1", against the build today: 1.52% of the land moves more than a
metre; the profile at 65.360 E is a valley, 92 m down to the river at 58 m and
up to 89, where it was the plain and the cliff; the library and the binary
give the same surface to the bit, and no land is at zero.

## Saddles read as passes, sinkholes as pits (#191)

A spot height is a point, and a point can only ever be a peak or a pit: the
fill takes it for the top or the bottom of the ground round it. Castellan's
504 m saddle between two 500 m contours (#370) came out a one-cell pit in a
pass the fill had made a hump of, 500, 507, 510, 508, 504, 508, 512, 512, 508,
502 across it.

`saddle.lines` reads a `natural=saddle` from the contours round it: 72 rays,
the first contour each meets within 3 km, and the directions whose contour is
lower than the saddle make the pass, those higher the ridge. Two sectors of
each is a saddle, and the pass is burned as two lines with the constraints,
from the saddle down to the nearest contour of each lower sector - `collect`
reads them with the square's other facts (`saddle_lines`) into the `saddle`
layer, and `rasterise` burns it with `-3d` after the lakes and before the
spot heights, so the saddle still wins its own cell. Across the same pass now:
500, 501, 502, 502, 503, 504, 503, 503, 502, 501, 501. A saddle the contours
do not show as one - fewer than 48 of the rays meeting a contour, or not two
sectors down and two up - stays a spot height alone, and the build says how
many: two of castellan's ten.

Lines up the ridge as well were tried and left out: they fixed nothing the
pass lines had not, drew a crease down each ridge, and moved the ground up to
61 m against 15. A fan of a line along every ray was worse: flat facets and
wedges. The editor keeps the saddle layer as it keeps the spot heights - a
saddle edited, moved or re-tagged has its pass worked out again from the
square's contours as they are; a contour edited near a saddle leaves its pass
to the rebuild on idle.

A `natural=sinkhole` is a pit by definition, so R38 says nothing of one lower
than its ground allows, however deep - only of one too high. The surface was
already right: a point below the ring round it digs a pit.

The selection panel gives a spot height a kind - plain, peak, volcano,
saddle, sinkhole - as its `natural`, one step on the history (R49). A kind
the list does not offer, a hill or a spring, is shown and kept.

## Ridges and valleys held as rivers are (#191)

A landform drawn as a line - OSM's `natural=valley`, `gully` and `gorge`, the
low line of the ground, and `ridge` and `arete`, its high line - carries its
heights on its vertices, and they are held as a graded river's are (R48):
`held.graded_way` takes them, so the build leaves their vertices out of the
spot heights and burns their runs into `held.tif`, and the second pass runs
the ground down to a floor and up to a crest from the contours either side.

The editor draws them with the water - picked, levelled at a point, graded -
dashed in the ground's brown (`_Piece.landform`). G grades a floor as a river,
descending, its direction found; a crest by `profile.grade_crest`, straight
between each pair of contours it crosses whichever way, since a ridge rises
to a summit and falls to a saddle. Each is the way alone: the river network's
chains are of rivers.

## Dry lakes and plateaus held flat (#191)

OSM's `natural=dry_lake` - a playa, a salt flat - and `natural=plateau` drawn
as an area (the wiki prefers a node, and allows an area where the edges are
sharp, a mesa) are flat by nature. With an `ele` of their own they are held
at it as a lake is (R50): `flat_tags` is the one test, and `water_bodies`,
`checks.inside`'s bodies - so `held`, the lake layer, R33 - the build's byte
guard and the preview's lake edits all ask it in place of `natural=water`.
Flatten (R26) takes one as it takes a lake, and does not reshape another
flat area's outline as if it were a contour. A sinkhole area is left alone:
its outline is the rim and its `ele` the floor. Sand, bare rock, scree and
dunes describe the surface's cover, not its height.

The editor draws a flat area's outline as the contour its level makes; one
whose level is on the relation alone is not drawn. Both are for the hands-on
pass to judge.

## A cliff's top and foot (#191)

OSM draws a cliff (`natural=cliff`, and the smaller `earth_bank`) along its top
edge with the ground below on the way's right, and gives its drop as `height`;
nothing gives the top a height. Where a mapper has given it `ele` as well
(R51), the top edge is the contour that `ele` already makes it, and the foot is
burned beside it on the right at `ele - height` - a cell and a half of the
grid away (`cliff.foot`), made for the grid it is burned on, so the editor at
3 arcseconds and the server at 1 each draw the face as steep as they can and
the two lines never share a cell. `collect` keeps such cliffs in the `cliff`
layer; `rasterise` and `Contours.burn` both make the feet with
`cliff.burn_feet`, after the lakes and before the saddles, and the editor puts
a cliff in again when its way is edited.

A cliff with no `ele` or no `height` burns no line of its own, and is still
a wall - below.

## A contour made a landform (R55)

The Selected panel's What is a box of kinds for a landform and a spot height,
in place of the label; for a contour too, as Contour, and for a landform way
with an `ele`, Contour among its kinds. A point on a ridge keeps the label. `edits.contour_landform`
retags the way, one step, other tags kept; the contour's `ele` goes where the
kind has a place for it. A cliff or an earth bank keeps it as its top's
(R51), and is turned round in the same step when the contours beside it -
`checks.landforms.square_votes`, R56's rays - say its right is the high
side, so a contour drawn either way becomes a cliff the right way round. A
dry lake or a plateau keeps it as its level (R50), and an open contour is
refused one. A ridge, an arete, a valley, a gully or a gorge drops it: one
height along a crest or a floor says nothing, and G grades it. Made a
contour again, a landform loses `natural` and a cliff's `height`; one with
no `ele`, or a flat area's relation, is refused. Only the way selected is
retagged: a contour that runs on into the next square keeps that square's
part.

## Landforms imported from the main map (#191)

Edit › Landforms › Import (Ctrl+Alt+Shift+I) brings the main map's landforms
into the squares as the coastline import brings coastlines (R52): fetched over
the working set, each feature whole into the square holding most of it under
its OSM id and version, one step on the history; a second import reconciles,
upstream owning what each is and its name, the heights set here kept, and one
held that upstream no longer names reported, not deleted. `water/landforms.py`
asks for the lines (`held.LANDFORMS`), the cliffs and earth banks, and the dry
lakes and plateaus as ways or relations; `overpass.parse` keeps a cliff's
`height` here, which water's import has no use for. A vertex's tags are left
behind - a peak on a ridge is the spot heights' import's, which takes
sinkholes now as well (R41).

An import of its own and not part of water's: the main map holds 14,785 ridges
and 38,011 cliffs, 9 and 34 of them with an `ele` (2026-11-21). They land as
lines to grade and cliffs to give heights to, and change the surface only as
they are.

## Every cliff a wall (#191)

Without a height a cliff says only that the ground drops there, and the fill
smoothed it away: a cell on the high side and a contour on the low side are a
pair like any other. isofill 0.16's `--wall` makes it a wall (R53): the first
pass does not see past it, and the second does not diffuse across it, a wall
cell's neighbours leaving it out of their mean - so each side is filled from
its own contours and the drop lands at the cliff. A wall cell takes the
highest of its neighbours, the top, where OSM draws a cliff.

Every cliff is kept in the `cliff` layer now, its foot's level empty where it
has no heights; `build.rasterise_wall` burns them all into `wall.tif`, passed
to the library and the binary alike, and `Contours.burn_wall` burns the same
for a window, which `local.resolve_window` and `fine.solve` give both passes.

0.16.0's wall dug a trench: the cells beside a wall see nothing past it or
along it, came out of reach, and the void's flood ran along the cliff from
the raster's edge and took them - 115, 92, 69, 46, 23, 0, 0, 0 across the test
cliff. 0.16.1 stops the flood at a wall and declines those cells. On the test
cliff, 300 m ground to the north and 200 m to the south: about 296 on the high
side, an 89 m drop at the cliff, about 204 below - the sides meeting a little
round the cliff's ends, which stop short of the raster's edge. The editor's
box solve with the wall is within a few metres of that, against tens of
metres without it; the rebuild on idle settles the rest.

## The thin plate, and the lines it holds (#408)

The slope map showed a staircase down every steep face and the hillshade
streaks. Two causes, both at the contour cells. The fill holds each one at
its level at the cell's centre, though its line may run half a cell off it,
and Laplace creases at every cell it holds. isofill 0.17.0's thin plate,
after the second pass, is the surface that bends least through the contours,
and with the lines (`plate_lines.read`, from the build's GeoPackage through
GDAL's Arrow stream) holds each contour cell at its line's level carried to
the cell's centre along the slope - clipped at 12.5 m, 0 m lines left as
drawn.

`[plate]` in `elevation.toml` sets it: tension 0.1, solved within 240 m of a
contour (8 cells at 1", 3 at 3"), held where the second pass kinks by more
than 40 m (a cliff's top, which the plate threw 680 m up over ellarca's
edge), at most 10 steps. The library and the binary take the same settings
and agree to the bit, in core and out of it.

Its six vectors are committed only where written - the tiles beside a free
cell - so on util at 1" the plate's peak is ellarca 5.5 GB against 5.4
without it, roantra 13.4 against 11.0, yuethon 12.8 against 12.8, where the
first pass is the peak. The budget counts them the same way
(`build._plate_mb`, isofill's `isofill_plate_mb` over the tiles within two of
a constraint or a held value), and a zone above it goes to the binary, which
runs the plate out of core on the second pass's surface: no zone is built
without it.

The in-core reckoning was the first pass's arrays alone, 13 bytes a cell,
about half the peak: kofuku, asperika and rhododactylia ran in core at 21 to
28 GB under an 18,500 MB budget, held up only by util's balloon. isofill's
`isofill_core_mb` counts what is held - the caller's arrays, and the larger
of the first pass's own and the plate's - and the build adds GDAL's block
cache (1.9 GB on util) and takes a fifth more (`ISOFILL_MB_MARGIN`); the
binary decides to band the same way. Against measured peaks at 1", before
the margin, it was 8% under (roantra with the plate, 12.2 GB reckoned, 13.2
measured) to 22% over (ellarca, 6.4 and 5.3); with it, 10% to 46% over. `max_mem_mb` is 22,000, and `MEM_SHARE` three quarters of the
machine: 45 of the 50 zones in core, and asperika, kofuku, makaska, muinon
and rhododactylia banded - the same surface, the first pass a band at a
time.

The clamp no longer puts every burned cell back: a contour cell the plate
holds within 12.5 m of its level keeps the plate's value
(`isofill_lib.plate_kept`). The rest go back - a contour at zero, a burned
cell inside a lake, since a shore cell whose centre is in the water could
have been carried below it, and anything the surface does not hold near its
level. The lakes are burned once, into `lake-cells.tif`, which the
constraints take them from and the clamp reads.

The slope a cell is moved along is the ground's: cells held at zero and
walls are left out of it, or a contour drawn along the edge of the drawn
ground took the whole 12.5 m from the drop to the void beyond.

The editor's box solves run it too, through isofill's `isofill_diffuse_plate`
(`Isofill.diffuse_plate`): the second pass and the plate over the box, the
rim held two cells deep since the plate is fourth order, and the lines read
off the editor's contour layer as it is now (`Contours.lines`), so a line
just drawn is among them. A box around an edit on the golden square is
within 0.006 m of the whole raster's plate; a 1" view held at the 3" plate's
surface within 0.081 m of the whole 1" build. `clamp_patch` follows the
clamp's rules, the lakes burned for the window (`Contours.burn_lakes`).

It is on. Measured with isofill af993c5 (December 2026): the editor's 3x3
roantra set at 3" on a laptop built in 15.2 s without it and 16.2 s with
(+7%: the plate's 10 steps 0.9 s, the lines 0.05 s, read 0.1 s); on util,
ellarca at 1" 72.6 s to 79.0 s and 5.4 to 7.3 GB, roantra 264 s to 272 s
and 11.0 to 15.6 GB. The golden reference was rebuilt with it: 3,825 of
1,442,401 cells moved, half by under 0.31 m.

The tests that hold a box or a view to the whole build to a millimetre
(`test_local_solve`, `test_preview`, `test_fine_view`'s `both`) run the
second pass alone, which is local; the plate's boxes and views have tests
of their own, to 5 and 20 cm.

## Sea seeds all along a coastline segment

`seed_points` laid one pair of seeds per coastline segment, at its middle.
That is enough where the coast is drawn finely, as the main map's mostly is,
and fails where it is drawn with a node every few kilometres. The mask sorts a
cell by its nearer seed within `MAX_CELLS`, so along a long segment the cells
beside it are either out of reach of both seeds or decided by seeds of the
segments round its ends.

Cosperica's coast has segments up to 15 km long. A 1" build of it (December
2026) had 93 km2 of low land behind the shore at 0 m, in wedges with straight
edges, and blocks of the fill's overshoot standing seaward of the coast as
land a few metres high. The same squares with a node every 100 m along the
coastline, its shape unchanged, had neither.

The seeds are now laid every `DENSE_STEP` cells along each segment, both
sides, each one still dropped if the step to it crosses a coastline. The water
side had been laid this way since November for the dry seeds to be weighed
against (`dense_water_seeds`, the line closing roantra's inland sea); that
pass now takes the mask's own water seeds. The golden surface is unchanged.
