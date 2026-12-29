"""What the editor remembers between runs: where the squares are, what was
open last. QSettings in INI form at ~/.config/danu/danu.ini - the directory
the spec names, beside layers.toml. Nothing here is required to exist."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSettings

from ..core.square import SquareName

RECENT_MAX = 8

# Rebuild's key, which is not rebound - the menu and the preferences' clash
# check both read it here
REBUILD_KEY = 'Ctrl+R'
# how the surface keeps up with edits: auto previews each edit and rebuilds
# the set once the drawing stops; local previews and leaves the rebuild to
# Ctrl+R; manual does neither until Ctrl+R
REBUILD_MODES = ('auto', 'local', 'manual')

# the keys the spec gives, a column on a QWERTY keyboard: the left hand rests
# on w and s and reaches 2 up and x down. All rebindable, under [keys] in the
# INI, as Qt key sequences - 'Ctrl+Shift+E', 'PgUp', 'Space'
DEFAULT_KEYS = {
    'elevation.big_up': '2',
    'elevation.small_up': 'W',
    'elevation.small_down': 'S',
    'elevation.big_down': 'X',
    'elevation.pick_up': 'Space',
    'elevation.nudge_up': ']',
    'elevation.nudge_down': '[',
    'elevation.sea_level': '0',
    'tool.select': 'Q',
    'tool.draw': 'A',
    # Q, A, Z: the tools are a column under the left hand, as the
    # elevation keys are, and for the same reason
    'tool.spot': 'Z',
    # a ridge, a valley, a cliff, a dry lake drawn (#191)
    'tool.landform': 'D',
    # M for measure: a line, and the ground along it - H3b
    'tool.measure': 'M',
    'edit.undo': 'Ctrl+Z',
    'edit.redo': 'Ctrl+Shift+Z',
    'edit.delete': 'Delete',
    'edit.delete_way': 'Shift+Delete',
    # find an element of the open squares by its id: n, w or r and the number
    'edit.find': 'Ctrl+F',
    'edit.import_water': 'Ctrl+I',
    # and the main map's peaks and saddles with a height, as spot heights - G9
    # L for level: a lake's, or a river's at the point selected - G6a
    'edit.set_level': 'L',
    # G for grade: a level from the contours, proposed - G6b
    'edit.grade': 'G',
    # and the river network it belongs to - G6d-2
    'edit.grade_network': 'Shift+G',
    # and flatten a lake at its level, through the contours - G7a
    'edit.flatten': 'F',
    # burn a climb the grade found into the terrain, or every one - G7b
    'edit.burn': 'B',
    'edit.burn_all': 'Shift+B',
    # O for loop: a contour crossing itself, chosen in the Validation panel, the
    # loop cut out - G8c
    'edit.cut_loop': 'O',
    # P splits a contour at the node selected, as JOSM's does - G8d; the
    # surface's pinch, which had P, moves to C
    'edit.split': 'P',
    # U unglues a node contours of two levels share - G8e
    'edit.unglue': 'U',
    # E: the contour picked made to enclose the pieces picked beside it, as one
    'edit.absorb': 'E',
    # Shift+E: the levels a lasso picks laid again along its valley, off its river
    'edit.fit_valley': 'Shift+E',
    # Shift+P: the open square's contours straying over the line at the next
    # level pushed back off it
    'edit.push_crossings': 'Shift+P',
    # R reverses the coastline selected, the sea to its other side; and the
    # main map's coastlines imported, beside water's and the spot heights'
    'edit.reverse_coastline': 'R',
    # K marks the 0 m line selected as the coastline, or unmarks one
    'edit.mark_coastline': 'K',
    # and the low contours of its island laid again between it and the lowest
    # contour that keeps off it
    'edit.fit_coast': 'Shift+K',
    'edit.import_coastline': 'Ctrl+Alt+I',
    # and the main map's landforms: ridges, valleys, cliffs, dry lakes - #191
    'edit.import_landforms': 'Ctrl+Shift+I',
    # J for JOSM: the place shown, and what is selected, shown in JOSM by its
    # remote control - for the water and peaks fixed on the main map
    'view.josm': 'J',
    # and the surface, served as a WMS, added to JOSM as a layer - H5
    'view.josm_surface': 'Shift+J',
    # V for view closer: the loupe at the cursor, on and off - H3d
    'view.magnify': 'V',
    # the kilometre grid, the scale bar's length apart - #207
    'view.grid': 'Ctrl+G',
    # and rings at that spacing round what is selected - #207
    'view.rings': 'Ctrl+Shift+G',
    # the open set a square west, east, north or south: the arrows the map's
    # own keys are not, with Alt
    'view.set_west': 'Alt+Left',
    'view.set_east': 'Alt+Right',
    'view.set_north': 'Alt+Up',
    'view.set_south': 'Alt+Down',
    'file.save': 'Ctrl+S',
    'file.save_as': 'Ctrl+Shift+S',
    'surface.pinch': 'C',
}


# the addresses the preferences edit (H6e), as key: label
URLS = {'ogf/server': 'OGF server',
        'overpass/url': 'Overpass',
        'territory/geometry': 'Territories',
        'territory/owners': 'Territory owners',
        'published/dem': 'Published DEM',
        'josm/url': 'JOSM remote control',
        'squares/mirror': 'Squares to import',
        'drop/url': 'Data drop'}


def default_url(key: str) -> str:
    """The address Danu uses when the INI gives none - read from its module
    as it is asked for, so a test pointing a module elsewhere is heeded."""
    from ..core import mirror, published
    from ..water import overpass
    from . import drop, josm, territory
    return {'ogf/server': 'https://opengeofiction.net',
            'overpass/url': overpass.OVERPASS_URL,
            'territory/geometry': territory.GEOMETRY_URL,
            'territory/owners': territory.ATTRIBUTES_URL,
            'published/dem': published.URL,
            'josm/url': josm.DEFAULT_URL,
            'squares/mirror': mirror.URL,
            'drop/url': drop.URL}[key]


class Settings:
    def __init__(self, path: Path | None = None):
        if path is None:
            self.q = QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope, 'danu', 'danu')
        else:
            self.q = QSettings(str(path), QSettings.Format.IniFormat)

    @property
    def file(self) -> Path:
        return Path(self.q.fileName())

    # ----------------------------------------------------------- squares
    @property
    def squares_root(self) -> Path | None:
        v = self.q.value('squares/root', '')
        return Path(v) if v else None

    @squares_root.setter
    def squares_root(self, path: Path | None):
        self.q.setValue('squares/root', str(path) if path else '')

    @property
    def import_root(self) -> Path:
        """Where File › Import mirrors a zone's squares to (H6g), a zone a
        directory: ~/Documents/danu/osm-squares unless the INI says."""
        v = self.q.value('squares/import_root', '')
        if v:
            return Path(v)
        from PySide6.QtCore import QStandardPaths
        docs = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        return Path(docs or Path.home() / 'Documents') / 'danu' / 'osm-squares'

    @import_root.setter
    def import_root(self, path: Path | None):
        self.q.setValue('squares/import_root', str(path) if path else '')

    @property
    def picture_dir(self) -> Path | None:
        """The folder File › Open picture last opened one from, while it is
        still there."""
        v = self.q.value('pictures/dir', '')
        return Path(v) if v and Path(v).is_dir() else None

    @picture_dir.setter
    def picture_dir(self, path: Path | None):
        self.q.setValue('pictures/dir', str(path) if path else '')

    @property
    def size(self) -> int:
        try:
            n = int(self.q.value('squares/size', 3))
        except (TypeError, ValueError):
            return 3
        return n if n in (1, 3, 5) else 3

    @size.setter
    def size(self, n: int):
        self.q.setValue('squares/size', int(n))

    # --------------------------------------------------------- elevation
    def _metres(self, key: str, default: float) -> float:
        try:
            v = float(self.q.value(key, default))
        except (TypeError, ValueError):
            return default
        return v if v > 0 else default

    @property
    def small_step(self) -> float:
        return self._metres('elevation/small', 10.0)

    @small_step.setter
    def small_step(self, v: float):
        self.q.setValue('elevation/small', float(v))

    @property
    def big_step(self) -> float:
        return self._metres('elevation/big', 50.0)

    @big_step.setter
    def big_step(self, v: float):
        self.q.setValue('elevation/big', float(v))

    @property
    def user(self) -> str:
        """The mapper's OGF username, for 'is this mine to draw?' - the
        server's, from signing in (H6f). Empty means unknown, and then
        ownership is shown but never called wrong."""
        return str(self.q.value('user/name', '') or '')

    @user.setter
    def user(self, name: str):
        self.q.setValue('user/name', name.strip())

    @property
    def roles(self) -> list[str]:
        """The user's roles on the server, as signing in found them."""
        return [r for r in str(self.q.value('user/roles', '') or '').split(',') if r]

    @roles.setter
    def roles(self, roles: list[str]):
        self.q.setValue('user/roles', ','.join(roles))

    @property
    def admin(self) -> bool:
        """An OGF administrator - said beside the territory warning."""
        return 'administrator' in self.roles

    @property
    def token(self) -> str:
        """The OAuth 2 token signing in to OGF gave (H6f), or empty."""
        return str(self.q.value('ogf/token', '') or '')

    @token.setter
    def token(self, value: str):
        self.q.setValue('ogf/token', value)

    @property
    def wms_port(self) -> int:
        """The loopback port the surface is served on (H5), the same from
        one run to the next so a layer JOSM keeps finds it again."""
        from .wms import PORT
        try:
            return int(self.q.value('josm/wms_port', PORT))
        except (TypeError, ValueError):
            return PORT

    @wms_port.setter
    def wms_port(self, port: int):
        self.q.setValue('josm/wms_port', int(port))

    # ------------------------------------------------------------ the look
    @property
    def theme(self) -> str:
        """'auto', 'light' or 'dark' (J5c): the desktop's colour scheme, or
        light or dark whatever the desktop's is."""
        v = str(self.q.value('appearance/theme', 'auto') or 'auto')
        return v if v in ('auto', 'light', 'dark') else 'auto'

    @theme.setter
    def theme(self, v: str):
        self.q.setValue('appearance/theme', v)

    def _flag(self, key: str, default: bool) -> bool:
        # an INI holds 'true' and 'false' as text, which bool() takes as true
        v = self.q.value(key, default)
        return v if isinstance(v, bool) else str(v).lower() in ('true', '1', 'yes')

    @property
    def pick_filter(self) -> tuple[str, float, float]:
        """What a lasso picks (#201): 'all', 'active' - on contours at the
        active elevation - or 'range', with its two ends."""
        kind = str(self.q.value('pick/filter', 'all'))
        try:
            lo, hi = float(self.q.value('pick/from', 0.0)), float(self.q.value('pick/to', 0.0))
        except (TypeError, ValueError):
            lo = hi = 0.0
        return (kind if kind in ('all', 'active', 'range') else 'all'), lo, hi

    @pick_filter.setter
    def pick_filter(self, v: tuple[str, float, float]):
        kind, lo, hi = v
        self.q.setValue('pick/filter', kind)
        self.q.setValue('pick/from', float(lo))
        self.q.setValue('pick/to', float(hi))

    @property
    def start_always(self) -> bool:
        """The start page shown at every start (J5c), over the squares that
        open, rather than only when none do."""
        return self._flag('start/always', False)

    @start_always.setter
    def start_always(self, v: bool):
        self.q.setValue('start/always', bool(v))

    @property
    def rebuild_mode(self) -> str:
        """How the surface keeps up with edits, one of ``REBUILD_MODES``.
        Before the three, Rebuild automatically was on or off (#239): on is
        auto and off manual, so a setting from then is read as one of them."""
        v = self.q.value('surface/rebuild_mode')
        if v in REBUILD_MODES:
            return v
        return 'auto' if self._flag('surface/auto_rebuild', True) else 'manual'

    @rebuild_mode.setter
    def rebuild_mode(self, v: str):
        if v not in REBUILD_MODES:
            raise ValueError(f'rebuild mode {v!r} is not one of {REBUILD_MODES}')
        self.q.setValue('surface/rebuild_mode', v)

    @property
    def checks_centre_only(self) -> bool:
        """The Validation panel lists the centre square's findings only, not
        the whole set's."""
        return self._flag('checks/centre_only', False)

    @checks_centre_only.setter
    def checks_centre_only(self, v: bool):
        self.q.setValue('checks/centre_only', bool(v))

    @property
    def menu_offered(self) -> bool:
        """The start page has offered the AppImage a place in the
        applications menu, and been answered (J5c): it asks once."""
        return self._flag('start/menu_offered', False)

    @menu_offered.setter
    def menu_offered(self, v: bool):
        self.q.setValue('start/menu_offered', bool(v))

    # ------------------------------------------------------- a newer release
    @property
    def update_check(self) -> bool:
        """GitHub asked for a newer release at start, once a day (J7)."""
        return self._flag('update/check', True)

    @update_check.setter
    def update_check(self, v: bool):
        self.q.setValue('update/check', bool(v))

    @property
    def update_checked(self) -> float:
        """When GitHub last answered, in seconds since the epoch; 0 never."""
        try:
            return float(self.q.value('update/checked', 0))
        except (TypeError, ValueError):
            return 0.0

    @update_checked.setter
    def update_checked(self, v: float):
        self.q.setValue('update/checked', float(v))

    def label_style(self, kind: str):
        """How a kind of label is written (``labels.KINDS``): its size in
        points, held to what Preferences offers, and whether it has a box."""
        from .labels import PT_MAX, PT_MIN, LabelStyle, default
        d = default(kind)
        try:
            pt = int(self.q.value(f'labels/{kind}_pt', d.pt))
        except (TypeError, ValueError):
            pt = d.pt
        return LabelStyle(min(max(pt, PT_MIN), PT_MAX), self._flag(f'labels/{kind}_box', d.box))

    def set_label_style(self, kind: str, style) -> None:
        self.q.setValue(f'labels/{kind}_pt', int(style.pt))
        self.q.setValue(f'labels/{kind}_box', bool(style.box))

    @property
    def update_latest(self) -> tuple[str, str]:
        """The newest release it said, (tag, page), or empty strings."""
        return str(self.q.value('update/latest', '') or ''), str(self.q.value('update/url', '') or '')

    @update_latest.setter
    def update_latest(self, v: tuple[str, str]):
        self.q.setValue('update/latest', v[0])
        self.q.setValue('update/url', v[1])

    # ------------------------------------------------------------ the servers
    # Each read where it is used, so one changed in the preferences (H6e)
    # holds from the next use on. Empty, or absent, is the default.
    def url(self, key: str) -> str:
        """The address under ``key`` - one of URLS - or its default."""
        return str(self.q.value(key, '') or '').strip() or default_url(key)

    def set_url(self, key: str, value: str) -> None:
        value = value.strip()
        self.q.setValue(key, '' if value == default_url(key) else value)

    @property
    def server_url(self) -> str:
        """The OGF server: where an object's page is, by its id (H6c)."""
        return self.url('ogf/server').rstrip('/')

    @property
    def josm_url(self) -> str:
        """JOSM's remote control, which listens on the loopback only."""
        return self.url('josm/url')

    @property
    def overpass_url(self) -> str:
        return self.url('overpass/url')

    @property
    def ladders_file(self) -> Path:
        """The ladder overrides, beside the INI: ~/.config/danu/ladders.toml."""
        return self.file.parent / 'ladders.toml'

    # -------------------------------------------------------------- keys
    def key(self, action: str) -> str:
        """The key sequence bound to an action, the spec's default unless
        the INI says otherwise. An empty binding unbinds."""
        v = self.q.value(f'keys/{action}', None)
        return DEFAULT_KEYS[action] if v is None else str(v)

    def set_key(self, action: str, sequence: str):
        self.q.setValue(f'keys/{action}', sequence)

    # ------------------------------------------------------------ recent
    # One string, entries separated by newlines, rather than a QSettings list.
    # Qt's INI backend has been known to hand a list of one back as a plain
    # string, which a loop would walk character by character. Measured on
    # PySide6 6.11 it does not - a one-item list came back a list - but the
    # encoding here is under our control on every Qt and costs nothing, so it
    # does not lean on that
    def _entries(self) -> list[str]:
        raw = self.q.value('recent/squares', '')
        return [e for e in str(raw or '').split('\n') if e]

    def recent(self) -> list[tuple[Path, SquareName, int]]:
        out = []
        for entry in self._entries():
            try:
                d, name, size = entry.split('|')
                out.append((Path(d), SquareName.parse(name), int(size)))
            except ValueError:
                continue
        return out

    def remember(self, zone_dir: Path, name: SquareName, size: int):
        entry = f'{zone_dir}|{name}|{size}'
        items = [e for e in self._entries() if e != entry]
        self.q.setValue('recent/squares', '\n'.join([entry] + items[:RECENT_MAX - 1]))
        self.q.sync()
