"""Pictures under the contours (#389): a sketch already fitted in JOSM's
PicLayer or QGIS, shown read-only.

File › Open picture… takes a PNG or JPG with a PicLayer ``.cal`` or a world
file beside it, or a GeoTIFF in any projection. Each is drawn over the tile
backdrop and under the surface and the contours, takes no clicks, and has a
row in the Layers popup to show or hide it and set its opacity. Danu has no
tools to move one: a picture is moved where it was fitted, and is read again
when it or its calibration changes on disk, so re-saving the sketch or
re-fitting it in JOSM is followed here. The session remembers which are open.

A picture is read on a worker, and kept as a few halvings so that one drawn
small is not shrunk from full size on every paint. One bigger than
``MAX_PIXELS`` is read smaller: a sketch is never that large, and a GeoTIFF
that is would cost a gigabyte to draw.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PySide6.QtCore import QFileSystemWatcher, QObject, QRectF, QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QImage, QImageReader, QPainter, QPixmap, QTransform
from PySide6.QtWidgets import (
    QCheckBox,
    QGraphicsItem,
    QGridLayout,
    QLabel,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core import picture as pc
from . import mercator as m
from .background import Job
from .mapview import visible_rect

MAX_PIXELS = 64 * 1024 * 1024       # 8,192 square: 256 MB as a pixmap, a third again for the halvings
SMALLEST = 256                      # the halvings stop when the long side is this or less
OPACITY = 60                        # % a picture opens at: the map shows through
SETTLE_MS = 500                     # a save in progress settles before it is read
SUFFIXES = ('.png', '.jpg', '.jpeg', '.tif', '.tiff')
FILTER = 'Pictures (*.png *.jpg *.jpeg *.tif *.tiff *.PNG *.JPG *.JPEG *.TIF *.TIFF)'


@dataclass
class Loaded:
    """A picture read and placed: ``levels[0]`` full size (or as large as
    ``MAX_PIXELS`` lets it be), each after it half the one before."""
    path: Path
    placement: pc.Placement                      # for levels[0]'s pixels
    levels: list[QImage]
    calibration: Path | None                     # None for a GeoTIFF placed by itself
    signature: tuple = field(default=())


def signature(path: Path) -> tuple:
    """What the picture's files are now: a change in any is a reason to read it again."""
    out = []
    for p in pc.watched(path):
        try:
            st = p.stat()
        except OSError:
            continue
        out.append((p.name, st.st_mtime_ns, st.st_size))
    return tuple(out)


def _halvings(image: QImage) -> list[QImage]:
    levels = [image]
    while max(levels[-1].width(), levels[-1].height()) > SMALLEST:
        last = levels[-1]
        levels.append(last.scaled(max(1, last.width() // 2), max(1, last.height() // 2),
                                  Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation))
    return levels


def _rescaled(p: pc.Placement, sx: float, sy: float) -> pc.Placement:
    """The placement for the same picture read ``sx`` and ``sy`` times as many
    pixels across and down. Every placement read - a .cal's, a world file's,
    a GeoTIFF's - is for the pixels of the file as it is, so this applies once."""
    c, a, b, f, d, e = p
    return c, a / sx, b / sy, f, d / sx, e / sy


def _read_plain(path: Path) -> tuple[QImage, pc.Placement, Path]:
    cal = pc.calibration(path)
    if cal is None:
        raise pc.PictureError(f'{path.name} has no calibration beside it: save one from JOSM\'s PicLayer '
                              f'({path.name}.cal) or a world file ({path.stem}{pc.WORLD_EXTS.get(path.suffix.lower(), (".wld",))[0]})')
    reader = QImageReader(str(path))
    reader.setAutoTransform(False)          # an EXIF rotation would turn the picture under its calibration
    # Qt's own ceiling is 256 MB; MAX_PIXELS is the one meant here
    QImageReader.setAllocationLimit(max(QImageReader.allocationLimit(), 4 * MAX_PIXELS // (1 << 20) + 64))
    size = reader.size()
    if not size.isValid():
        raise pc.PictureError(f'{path.name} is not a picture Danu can read: {reader.errorString()}')
    w, h = size.width(), size.height()
    image = None
    if w * h > MAX_PIXELS:
        k = math.sqrt(MAX_PIXELS / (w * h))
        bw, bh = max(1, int(w * k)), max(1, int(h * k))
        # Qt reads a PNG whole before it scales it, and refuses one past its
        # allocation limit; GDAL reads it smaller row by row
        image = _read_smaller(path, bw, bh)
        if image is None:
            reader.setScaledSize(QSize(bw, bh))
    if image is None:
        image = reader.read()
    if image.isNull():
        if w * h > MAX_PIXELS:
            raise pc.PictureError(f'{path.name} is too large to read, {w} x {h} pixels: save it smaller, or as a GeoTIFF')
        raise pc.PictureError(f'{path.name} could not be read: {reader.errorString()}')
    text = cal.read_text(encoding='latin-1')
    placement = pc.from_cal(text, w, h) if cal.suffix.lower() == '.cal' else pc.from_world(text)
    return image, _rescaled(placement, image.width() / w, image.height() / h), cal


def _is_3857(srs) -> bool:
    from osgeo import osr
    web = osr.SpatialReference()
    web.ImportFromEPSG(3857)
    return bool(srs.IsSame(web))


def _read_geotiff(path: Path) -> tuple[QImage, pc.Placement, Path | None]:
    try:
        from osgeo import gdal
    except ImportError:
        raise pc.PictureError('a GeoTIFF needs GDAL, which this Danu does not have') from None
    gdal.UseExceptions()
    try:
        ds = gdal.Open(str(path))
    except RuntimeError as e:
        raise pc.PictureError(f'{path.name} could not be read: {e}') from None
    srs = ds.GetSpatialRef()
    gt = ds.GetGeoTransform(can_return_null=True)
    if gt is None and not ds.GetGCPCount():
        raise pc.PictureError(f'{path.name} has no placement: it is a TIFF, not a GeoTIFF')
    if gt is None and ds.GetGCPSpatialRef() is None:
        raise pc.PictureError(f'{path.name} is placed by control points that name no projection')
    if ds.RasterCount == 1 and ds.GetRasterBand(1).GetColorTable() is not None:
        ds = gdal.Translate('', ds, format='VRT', rgbExpand='rgba')
    if any(ds.GetRasterBand(i + 1).DataType != gdal.GDT_Byte for i in range(ds.RasterCount)):
        raise pc.PictureError(f'{path.name} is not an 8-bit picture - Danu shows sketches and maps, '
                              'not heights')
    # no projection named, as a bare world file: taken as 3857, as one is
    warped = gt is None or (srs is not None and not _is_3857(srs))
    if warped:
        ds = gdal.Warp('', ds, format='VRT', dstSRS='EPSG:3857', dstAlpha=True, resampleAlg='bilinear')
        gt = ds.GetGeoTransform()
    w, h = ds.RasterXSize, ds.RasterYSize
    k = min(1.0, math.sqrt(MAX_PIXELS / (w * h)))
    bw, bh = max(1, int(w * k)), max(1, int(h * k))
    return _pixels(ds, bw, bh), _rescaled(tuple(gt), bw / w, bh / h), None


def _read_smaller(path: Path, bw: int, bh: int) -> QImage | None:
    """A plain picture read at ``bw`` x ``bh`` through GDAL, or None where
    GDAL is not there or does not read it."""
    try:
        from osgeo import gdal
    except ImportError:
        return None
    gdal.UseExceptions()
    try:
        ds = gdal.Open(str(path))
        if ds.RasterCount == 1 and ds.GetRasterBand(1).GetColorTable() is not None:
            ds = gdal.Translate('', ds, format='VRT', rgbExpand='rgba')
        if any(ds.GetRasterBand(i + 1).DataType != gdal.GDT_Byte for i in range(ds.RasterCount)):
            return None
        return _pixels(ds, bw, bh)
    except RuntimeError:
        return None


def _pixels(ds, bw: int, bh: int) -> QImage:
    """An 8-bit GDAL dataset's pixels, read at ``bw`` x ``bh``."""
    from osgeo import gdal
    n = ds.RasterCount
    bands = [ds.GetRasterBand(i + 1).ReadAsArray(buf_xsize=bw, buf_ysize=bh) for i in range(n)]
    interp = [ds.GetRasterBand(i + 1).GetColorInterpretation() for i in range(n)]
    alpha = None
    if gdal.GCI_AlphaBand in interp:
        alpha = bands.pop(interp.index(gdal.GCI_AlphaBand))
    elif n in (2, 4):
        alpha = bands.pop()
    else:
        band = ds.GetRasterBand(1)
        if not band.GetMaskFlags() & gdal.GMF_ALL_VALID:
            alpha = band.GetMaskBand().ReadAsArray(buf_xsize=bw, buf_ysize=bh)
    if len(bands) == 1:
        bands *= 3
    rgba = np.empty((bh, bw, 4), np.uint8)
    for i in range(3):
        rgba[..., i] = bands[i]
    rgba[..., 3] = 255 if alpha is None else alpha
    return QImage(rgba.data, bw, bh, 4 * bw, QImage.Format.Format_RGBA8888).copy()


def read(path: Path) -> Loaded:
    """The picture at ``path``, read and placed; ``PictureError`` if it
    cannot be. Safe on a worker: QImage, not QPixmap."""
    sig = signature(path)
    if not path.is_file():
        raise pc.PictureError(f'{path} is not there')
    if path.suffix.lower() in ('.tif', '.tiff'):
        image, placement, cal = _read_geotiff(path)
    else:
        image, placement, cal = _read_plain(path)
    image = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    return Loaded(path, placement, _halvings(image), cal, sig)


class PictureItem(QGraphicsItem):
    """One picture on the map, in its own pixels: the item's transform is
    the placement onto the scene."""

    def __init__(self, loaded: Loaded):
        super().__init__()
        self.setZValue(45)               # over the tiles, under the surface and the contours
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemUsesExtendedStyleOption)
        self.setOpacity(OPACITY / 100)
        self.path = loaded.path
        self.loaded: Loaded | None = None
        self._pixmaps: list[QPixmap] = []
        self._rect = QRectF()
        self.take(loaded)

    def take(self, loaded: Loaded) -> None:
        """A (new) reading of the picture: drawn from now on."""
        self.prepareGeometryChange()
        self.loaded = loaded
        # made here, on the UI thread, where a pixmap may be
        self._pixmaps = [QPixmap.fromImage(i) for i in loaded.levels]
        top = loaded.levels[0]
        self._rect = QRectF(0, 0, top.width(), top.height())
        self.setTransform(QTransform(*pc.to_scene(loaded.placement, m.WORLD)))
        self.update()

    @property
    def name(self) -> str:
        return self.path.name

    def boundingRect(self) -> QRectF:
        return self._rect

    def scene_centre(self):
        return self.mapToScene(self._rect.center())

    def paint(self, painter: QPainter, option, widget=None):
        rect = visible_rect(painter, option, self._rect)
        if rect.isEmpty() or not self._pixmaps:
            return
        t = painter.worldTransform()
        # screen pixels to one of the picture's: under one, a halving drawn
        # bigger is as sharp and much cheaper than the whole shrunk
        across = math.sqrt(abs(t.determinant())) or 1.0
        level = max(0, min(len(self._pixmaps) - 1, int(math.floor(math.log2(1 / across))) if across < 1 else 0))
        pm = self._pixmaps[level]
        kx, ky = pm.width() / self._rect.width(), pm.height() / self._rect.height()
        # whole source pixels, so the halving is not resampled at a fraction
        src = QRectF(math.floor(rect.left() * kx), math.floor(rect.top() * ky), 0, 0)
        src.setRight(min(pm.width(), math.ceil(rect.right() * kx)))
        src.setBottom(min(pm.height(), math.ceil(rect.bottom() * ky)))
        target = QRectF(src.left() / kx, src.top() / ky, src.width() / kx, src.height() / ky)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawPixmap(target, pm, src)


class Pictures(QObject):
    """The open pictures: read, drawn, watched and forgotten. ``changed``
    whenever one is added, removed, shown, hidden or its opacity set."""

    changed = Signal()
    failed = Signal(str, bool)           # why a picture could not be read, and whether File › Open picture… asked
    opened = Signal(object)              # a PictureItem opened by File › Open picture…

    def __init__(self, scene, parent=None):
        super().__init__(parent)
        self.scene = scene
        self.items: list[PictureItem] = []
        self.runner = None               # a pool's start, or a test's lambda job: job.run(); None for the global pool
        self._jobs: set[Job] = set()
        self._reading: set[Path] = set()
        self.watcher = QFileSystemWatcher(self)
        self.watcher.fileChanged.connect(lambda _: self._settle.start())
        self.watcher.directoryChanged.connect(lambda _: self._settle.start())
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.setInterval(SETTLE_MS)
        self._settle.timeout.connect(self.recheck)

    def _run(self, job: Job) -> None:
        self._jobs.add(job)
        if self.runner is not None:
            self.runner(job)
        else:
            QThreadPool.globalInstance().start(job)

    def find(self, path: Path) -> PictureItem | None:
        path = path.resolve()
        return next((i for i in self.items if i.path == path), None)

    def open(self, path: Path, shown: bool = True, opacity: int = OPACITY, asked: bool = False) -> None:
        """Read ``path`` and put it on the map; one already open is read
        again. ``asked``: from File › Open picture…, so ``opened`` fires."""
        path = Path(path).resolve()
        if path in self._reading:
            return
        self._reading.add(path)
        job: Job | None = None

        def finish():
            self._reading.discard(path)
            self._jobs.discard(job)
            # let go of once its signal is out of the way: the pool holds a
            # job, and a job's slots hold this, and through it the window
            QTimer.singleShot(0, job.release)

        def done(loaded):
            finish()
            if isinstance(loaded, pc.PictureError):
                self.failed.emit(str(loaded), asked)
                return
            item = self.find(path)
            if item is None:
                item = PictureItem(loaded)
                item.setVisible(shown)
                item.setOpacity(max(0, min(100, opacity)) / 100)
                self.scene.addItem(item)
                self.items.append(item)
            else:
                item.take(loaded)
            self._watch()
            self.changed.emit()
            if asked:
                self.opened.emit(item)

        def failed(text: str):
            finish()
            self.failed.emit(f'{path.name} could not be read: {text.splitlines()[0]}', asked)

        job = Job(lambda: _read_or_say(path), done, failed)
        self._run(job)

    def release(self) -> None:
        """Every read still out let go of - for the window closing."""
        for job in list(self._jobs):
            job.release()
        self._jobs.clear()

    def remove(self, item: PictureItem) -> None:
        if item in self.items:
            self.items.remove(item)
            self.scene.removeItem(item)
            self._watch()
            self.changed.emit()

    def clear(self) -> None:
        for item in list(self.items):
            self.remove(item)

    def set_shown(self, item: PictureItem, on: bool) -> None:
        item.setVisible(on)
        self.changed.emit()

    def set_opacity(self, item: PictureItem, pct: int) -> None:
        item.setOpacity(pct / 100)
        self.changed.emit()

    def _watch(self) -> None:
        """The files and their folders: an editor that saves by replacing
        the file leaves a watch on the old one, and a calibration saved for
        the first time is a new file, both seen only by the folder's watch."""
        want = set()
        for item in self.items:
            want.add(str(item.path.parent))
            want.update(str(p) for p in pc.watched(item.path) if p.exists())
        have = set(self.watcher.files()) | set(self.watcher.directories())
        if have - want:
            self.watcher.removePaths(sorted(have - want))
        if want - have:
            self.watcher.addPaths(sorted(want - have))

    def recheck(self) -> None:
        """Each picture whose files have changed, read again; the old one stays
        drawn until the new one is read, or if it cannot be."""
        for item in self.items:
            if item.loaded is not None and signature(item.path) != item.loaded.signature:
                self.open(item.path)
        self._watch()

    def state(self) -> list[dict]:
        return [{'path': str(i.path), 'shown': i.isVisible(), 'opacity': round(i.opacity() * 100)}
                for i in self.items]

    def restore(self, state) -> None:
        for one in state or []:
            try:
                path = Path(one['path'])
            except (KeyError, TypeError):
                continue
            self.open(path, shown=bool(one.get('shown', True)), opacity=int(one.get('opacity', OPACITY)))


def _read_or_say(path: Path) -> Loaded | pc.PictureError:
    """``read``, or its refusal as the answer: a job's failure is a traceback."""
    try:
        return read(path)
    except pc.PictureError as e:
        return e


class PicturesChooser(QWidget):
    """The pictures' rows in the Layers popup: shown or not, how opaque, and
    × to close one. Rebuilt whenever the pictures change."""

    def __init__(self, pictures: Pictures, parent=None):
        super().__init__(parent)
        self.pictures = pictures
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.body = QWidget()
        self.grid = QGridLayout(self.body)
        self.grid.setColumnStretch(1, 1)
        outer.addWidget(self.body)
        self.rows: list[tuple[PictureItem, QCheckBox, QSlider, QLabel, QToolButton]] = []
        pictures.changed.connect(self.rebuild)
        self.rebuild()

    def rebuild(self) -> None:
        wanted = list(self.pictures.items)
        if [r[0] for r in self.rows] == wanted:
            for item, box, slider, pct, _ in self.rows:
                box.blockSignals(True)
                box.setChecked(item.isVisible())
                box.blockSignals(False)
                slider.blockSignals(True)
                slider.setValue(round(item.opacity() * 100))
                slider.blockSignals(False)
                pct.setText(f'{slider.value():3d}%')
            return
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        self.rows = []
        if not wanted:
            hint = QLabel('Pictures: File › Open picture…')
            hint.setEnabled(False)
            self.grid.addWidget(hint, 0, 0, 1, 4)
        for r, item in enumerate(wanted):
            box = QCheckBox(item.name)
            loaded = item.loaded
            box.setToolTip(f'{item.path}\nplaced by '
                           + (loaded.calibration.name if loaded and loaded.calibration else 'its own georeferencing'))
            box.setChecked(item.isVisible())
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(0, 100)
            slider.setMinimumWidth(80)
            slider.setValue(round(item.opacity() * 100))
            pct = QLabel(f'{slider.value():3d}%')
            close = QToolButton()
            close.setText('×')
            close.setAutoRaise(True)
            close.setToolTip(f'Close {item.name}')
            box.toggled.connect(lambda on, i=item: self.pictures.set_shown(i, on))
            slider.valueChanged.connect(lambda v, i=item, p=pct: (p.setText(f'{v:3d}%'), self.pictures.set_opacity(i, v)))
            close.clicked.connect(lambda _=False, i=item: self.pictures.remove(i))
            self.grid.addWidget(box, 2 * r, 0, 1, 4)
            self.grid.addWidget(slider, 2 * r + 1, 1, 1, 1)
            self.grid.addWidget(pct, 2 * r + 1, 2)
            self.grid.addWidget(close, 2 * r + 1, 3)
            self.rows.append((item, box, slider, pct, close))
        self.body.adjustSize()
        self.adjustSize()
