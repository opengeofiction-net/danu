"""Distance rings round what is selected (#207, 3 of 3): View › Rings round
selection.

Up to five rings, the grid's spacing apart - the scale bar's length, so they
follow the zoom as the grid does. A spot height gets circles; a way - a
river, a coastline, a ridge, a contour, anything - gets outlines at those
distances either side of it; a lake chosen in the Gone panel, its rings'.
Many nodes picked by Pick or a lasso: circles round the spot heights among
them, outlines round the ways the rest are on. Several things ring together:
a ring is the distance from the nearest of them, so where two would cross
they merge.

Only the selection, so there is nothing to set: no feature classes, counts
or maximum distances. What to ring is chosen as anything else is, with a
click, Ctrl+F or Pick.

Traced off a distance field. What is ringed is drawn into a grid of cells
two pixels across, GDAL's proximity gives each cell its distance from the
nearest of it, and the rings are that field's contours at each spacing - in
scene units, so they are kept and drawn again as the map is panned, for the
view and half a view round it, until a pan off that, a zoom or another
selection traces them again. The cost is the cells: some 100 to 400 ms
for a large window, whatever is ringed - so traced on a thread of its own,
the rings last traced drawn until the new ones come. Being in scene units,
those are where they were: only the zoom's detail is wanting, for a moment.
On the window's thread, every zoom, click and edit with rings on stopped the
map for that long.

Two ways that were not: uniting strokes with ``QPainterPath.simplified`` is
worse than quadratic - one ring round a way of 3,000 vertices took 5 s, and
of 10,000, 96 s; and drawing each ring as a pen 2r wide less one a little
narrower, which is exact and simple, took 1 to 3 s round a 2,000 node
contour at z12, a pen of a thousand pixels filling a circle at every vertex.

Scene units are true in every direction at a latitude, Mercator being
conformal, and the spacing is taken at the middle of what is ringed: over
the few tens of kilometres five rings span, as true as the grid. Each ring's
distance is written above the ring's highest point in the view.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QGraphicsItem, QGraphicsObject

from ..core import geometry
from . import labels as labels_style
from . import mercator as m
from .mapview import visible_rect
from .scale import label, metres_per_scene_unit

COUNT = 5                  # rings
MOST = 200                 # spot heights and ways ringed at once; past this, none
CELL_PX = 2.0              # the distance field's cell, on screen
MAX_CELLS = 6_000_000      # a field past this has coarser cells
BAND_PX = 1.6              # a ring's line, on screen
THIN_PX = 0.5              # a way thinned to within this of itself, on screen
INK = QColor(200, 90, 0, 220)


@dataclass
class Sources:
    """What to ring, in scene units: points, and lines of two points or more."""
    points: list[tuple[float, float]] = field(default_factory=list)
    lines: list[list[tuple[float, float]]] = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.points) + len(self.lines)

    def _all(self) -> list[tuple[float, float]]:
        return self.points + [p for line in self.lines for p in line]

    def bounds(self) -> QRectF | None:
        pts = self._all()
        if not pts:
            return None
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))


def way_points(square, way) -> list[tuple[float, float]]:
    return [m.lonlat_to_scene(square.nodes[r].lon, square.nodes[r].lat) for r in way.refs if r in square.nodes]


def node_point(square, node_id: int) -> tuple[float, float]:
    n = square.nodes[node_id]
    return m.lonlat_to_scene(n.lon, n.lat)


def sources_of(editor) -> Sources:
    """What the editor has selected, as things to ring."""
    out = Sources()
    sel = editor.selection
    if sel is not None:
        if sel.relation is not None:
            for member in sel.relation.members:
                way = sel.square.ways.get(member.ref) if member.type == 'way' else None
                if way is not None:
                    out.lines.append(way_points(sel.square, way))
        elif sel.way is not None:
            out.lines.append(way_points(sel.square, sel.way))
        elif sel.node is not None and sel.node in sel.square.nodes:
            out.points.append(node_point(sel.square, sel.node))
    ws = editor.working_set
    if editor.picked and ws is not None:
        for name, ids in editor.picked.items():
            square = ws.squares.get(name)
            if square is None:
                continue
            on_ways = [way for way in square.ways.values() if not ids.isdisjoint(way.refs)]
            on_a_way = {r for way in on_ways for r in way.refs}
            out.points.extend(node_point(square, n) for n in ids if n in square.nodes and n not in on_a_way)
            out.lines.extend(way_points(square, way) for way in on_ways)
    out.lines = [line for line in out.lines if len(line) >= 2]
    return out


def step_for(metres: int, sources: Sources) -> float | None:
    """The spacing in scene units at the middle of what is ringed."""
    box = sources.bounds()
    if box is None or metres <= 0:
        return None
    _lon, lat = m.scene_to_lonlat(box.center().x(), box.center().y())
    return metres / metres_per_scene_unit(lat)


def describe(sources: Sources) -> str:
    n_p, n_l = len(sources.points), len(sources.lines)
    parts = []
    if n_p:
        parts.append(f'{n_p} point{"s" * (n_p != 1)}')
    if n_l:
        parts.append(f'{n_l} way{"s" * (n_l != 1)}')
    return ' and '.join(parts)


def available() -> bool:
    """Whether GDAL is here to trace with: every package has it, a bare
    checkout's test job not."""
    try:
        from osgeo import gdal, ogr  # noqa: F401
    except ImportError:
        return False
    return True


def trace(lines: list[np.ndarray], points: np.ndarray, radii: list[float], region: QRectF,
          cell: float) -> list[tuple[int, list[tuple[float, float]]]]:
    """The rings, as (which, points) in scene units: the contours at each of
    ``radii`` of the distance from ``lines`` and ``points`` - scene units
    all - over ``region``, in cells ``cell`` across."""
    from osgeo import gdal, ogr
    gdal.UseExceptions()
    ogr.UseExceptions()
    nx, ny = int(np.ceil(region.width() / cell)), int(np.ceil(region.height() / cell))
    if nx < 2 or ny < 2:
        return []
    # what is ringed, a cell wide, into the grid
    image = QImage(nx, ny, QImage.Format.Format_Grayscale8)
    image.fill(0)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    p.setPen(QPen(QColor(255, 255, 255), 0))
    origin = np.array([region.left(), region.top()])
    for line in lines:
        q = (line - origin) / cell
        p.drawPolyline(QPolygonF([QPointF(float(x), float(y)) for x, y in q]))
    p.end()
    grid = np.frombuffer(image.constBits(), np.uint8).reshape(ny, image.bytesPerLine())[:, :nx].copy()
    if len(points):
        q = np.floor((points - origin) / cell).astype(int)
        keep = (q[:, 0] >= 0) & (q[:, 0] < nx) & (q[:, 1] >= 0) & (q[:, 1] < ny)
        grid[q[keep, 1], q[keep, 0]] = 255
    if not grid.any():
        return []
    ds = gdal.GetDriverByName('MEM').Create('', nx, ny, 2, gdal.GDT_Float32)
    ds.SetGeoTransform((region.left(), cell, 0.0, region.top(), 0.0, cell))
    ds.GetRasterBand(1).WriteArray(grid.astype(np.float32))
    gdal.ComputeProximity(ds.GetRasterBand(1), ds.GetRasterBand(2), ['VALUES=255', 'DISTUNITS=PIXEL'])
    # MEM holds vectors from GDAL 3.11, which calls 'Memory' deprecated; Debian 13 has 3.10
    drv = ogr.GetDriverByName('MEM')
    if drv is None or drv.GetMetadataItem('DCAP_VECTOR') != 'YES':
        drv = ogr.GetDriverByName('Memory')
    out_ds = drv.CreateDataSource('')
    layer = out_ds.CreateLayer('rings')
    layer.CreateField(ogr.FieldDefn('id', ogr.OFTInteger))
    layer.CreateField(ogr.FieldDefn('d', ogr.OFTReal))
    gdal.ContourGenerate(ds.GetRasterBand(2), 0, 0, [r / cell for r in radii], 0, 0, layer, 0, 1)
    out = []
    for feature in layer:
        k = 1 + min(range(len(radii)), key=lambda i: abs(radii[i] / cell - feature.GetField(1)))
        geom = feature.GetGeometryRef()
        parts = [geom.GetGeometryRef(i) for i in range(geom.GetGeometryCount())] if geom.GetGeometryCount() else [geom]
        for part in parts:
            pts = part.GetPoints() or []
            if len(pts) >= 2:
                out.append((k, [(x, y) for x, y, *_ in pts]))
    return out


_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='rings')


class RingsItem(QGraphicsObject):
    """The rings round ``sources``, ``step`` scene units apart."""

    _arrived = Signal(object)      # (which set_rings, scale, area, rings), from the worker

    def __init__(self):
        super().__init__()
        self._gen = 0                  # counts set_rings: a trace for an earlier one is dropped
        self._asked: tuple | None = None       # (scale, area) on its way
        self._arrived.connect(self._take)
        self.label_style = labels_style.default('rings')      # Preferences › Labels
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemUsesExtendedStyleOption)
        self.setZValue(104)            # over the contours, under the refused version and the squares
        self.sources = Sources()
        self.metres = 0
        self.step = 0.0
        self._lines: list[np.ndarray] = []
        self._points = np.zeros((0, 2))
        self._thin: dict[float, list[np.ndarray]] = {}       # by view scale: each way thinned for it
        self._rect = QRectF()
        self._traced: tuple[float, QRectF, list] | None = None   # (scale, scene area, its rings)

    def set_rings(self, sources: Sources, metres: int, step: float) -> None:
        self.prepareGeometryChange()
        self.sources, self.metres, self.step = sources, metres, step
        self._lines = [np.asarray(line, dtype=float) for line in sources.lines]
        self._points = np.asarray(sources.points, dtype=float).reshape(-1, 2)
        self._thin = {}
        self._traced = None
        self._gen += 1
        # and what was asked for forgotten: a trace for the old selection,
        # dropped by _take, would otherwise stand for one never coming
        self._asked = None
        box = sources.bounds()
        pad = (COUNT + 1) * step       # the outermost ring, and room above it for its label
        self._rect = box.adjusted(-pad, -pad, pad, pad) if box is not None and step > 0 else QRectF()
        self.update()

    def clear(self) -> None:
        self.set_rings(Sources(), 0, 0.0)

    @property
    def shown(self) -> bool:
        return bool(len(self.sources)) and self.step > 0

    def boundingRect(self) -> QRectF:
        return self._rect

    def thinned(self, scale: float) -> list[np.ndarray]:
        """Each way thinned to within ``THIN_PX`` of itself at this view
        scale - the last scale's kept, the zoom moving in whole steps."""
        key = round(scale, 12)
        if key not in self._thin:
            tol = THIN_PX / scale
            self._thin = {key: [line[geometry.simplify_mask(line, tol)] if len(line) > 2 else line
                                for line in self._lines]}
        return self._thin[key]

    @property
    def settled(self) -> bool:
        """No trace on its way."""
        return self._asked is None

    def traced(self, scale: float, area: QRectF) -> list[tuple[int, QPolygonF, np.ndarray]]:
        """The rings over a scene ``area`` at a view ``scale``, as (which,
        polyline in scene units, its points as an array) - here and now."""
        return self._trace_job(scale, area)()

    def _trace_job(self, scale: float, area: QRectF):
        """What ``traced`` does, as a function of nothing: what it reads of
        the item is read here, so the function can run on the worker while
        the item changes."""
        empty = lambda: []             # noqa: E731
        reach = COUNT * self.step                    # only what can ring into the area
        region = area.adjusted(-reach, -reach, reach, reach).intersected(self.boundingRect())
        if region.isEmpty():
            return empty
        cell = CELL_PX / scale
        cells = region.width() * region.height() / cell ** 2
        if cells > MAX_CELLS:
            cell *= float(np.sqrt(cells / MAX_CELLS))
        x0, y0, x1, y1 = region.left(), region.top(), region.right(), region.bottom()
        lines = [line for line in self.thinned(scale)
                 if line[:, 0].max() >= x0 and line[:, 0].min() <= x1
                 and line[:, 1].max() >= y0 and line[:, 1].min() <= y1]
        pts = self._points
        if len(pts):
            pts = pts[(pts[:, 0] >= x0) & (pts[:, 0] <= x1) & (pts[:, 1] >= y0) & (pts[:, 1] <= y1)]
        if not lines and not len(pts):
            return empty
        radii, tol = [k * self.step for k in range(1, COUNT + 1)], THIN_PX / scale

        def job():
            out = []
            for k, line in trace(lines, pts, radii, region, cell):
                # a field's contour has a point every cell or so; thinned
                # to half a pixel, it draws in a fraction of the time
                a = np.asarray(line, dtype=float)
                a = a[geometry.simplify_mask(a, tol)] if len(a) > 2 else a
                out.append((k, QPolygonF([QPointF(x, y) for x, y in a.tolist()]), a))
            return out
        return job

    def _ask(self, key: float, scale: float, area: QRectF) -> None:
        """Trace the rings for ``area`` on the worker, and come back."""
        self._asked = (key, area)
        job, gen = self._trace_job(scale, area), self._gen
        arrived = self._arrived

        def run():
            try:
                rings = job()
            except Exception:          # noqa: BLE001 - a ring not drawn, not a crash on a thread
                rings = []
            try:
                arrived.emit((gen, key, area, rings))
            except RuntimeError:       # the window went first
                pass
        _worker.submit(run)

    def _take(self, got) -> None:
        gen, key, area, rings = got
        if gen != self._gen:
            return                     # for what was selected before
        if self._asked is not None and self._asked[0] == key and self._asked[1] == area:
            self._asked = None
        self._traced = (key, area, rings)
        self.update()

    def paint(self, painter: QPainter, option, widget=None):
        if not self.shown:
            return
        rect = visible_rect(painter, option, self.boundingRect())
        if rect.isEmpty():
            return
        t = painter.worldTransform()
        scale = t.m11()
        if scale <= 0:
            return
        key = round(scale, 12)
        cached = self._traced
        if cached is None or cached[0] != key or not cached[1].contains(rect):
            asked = self._asked
            if asked is None or asked[0] != key or not asked[1].contains(rect):
                # the view and half of it round about
                view = t.inverted()[0].mapRect(QRectF(widget.rect())) if widget is not None else rect
                area = view.adjusted(-view.width() / 2, -view.height() / 2, view.width() / 2, view.height() / 2)
                self._ask(key, scale, area.united(rect))
            if cached is None:
                return                 # nothing yet: the first trace is on its way
        pen = QPen(INK, BAND_PX)
        pen.setCosmetic(True)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for _k, line, _pts in cached[2]:
            painter.drawPolyline(line)
        painter.restore()
        # each ring's distance, at screen size, above its highest point in
        # the view - the whole view's, not this paint's piece of it, so a
        # pan's strip puts a label where the rest of the view has it
        if widget is None:
            return
        view = t.inverted()[0].mapRect(QRectF(widget.rect()))
        style = self.label_style
        font = style.font()
        fm = QFontMetricsF(font)
        tall = fm.height()
        # in from the edges by half the widest label and its height, so none is cut off
        side = fm.horizontalAdvance(label(COUNT * self.metres)) / 2 + 8
        inset = view.adjusted(side / scale, (tall + 14) / scale, -side / scale, -10 / scale)
        painter.save()
        painter.resetTransform()
        painter.setFont(font)
        painter.setPen(INK)
        for k in range(1, COUNT + 1):
            best = None
            for kk, _line, pts in cached[2]:
                if kk != k:
                    continue
                keep = pts[(pts[:, 0] >= inset.left()) & (pts[:, 0] <= inset.right())
                           & (pts[:, 1] >= inset.top()) & (pts[:, 1] <= inset.bottom())]
                if len(keep):
                    top = keep[keep[:, 1].argmin()]
                    if best is None or top[1] < best[1]:
                        best = top
            if best is not None:
                at = t.map(QPointF(float(best[0]), float(best[1])))
                text = label(k * self.metres)
                wide = fm.horizontalAdvance(text)
                # above the ring's highest point, centred on it
                box = QRectF(at.x() - wide / 2, at.y() - 2 - tall, wide, tall)
                if style.box:
                    labels_style.box_behind(painter, box)
                painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()
