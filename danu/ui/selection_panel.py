"""The selection panel: what is selected, and its elevation, editable.

A dock beside Elevation that says what the selection is - a contour, a point
on one, a spot height, a point on a river, a river, a river area, a lake, or a
lake ring two lakes share - its name, its
elevation, where it is, and its other tags. **Only `ele` is editable** - and a
spot height's kind, its `natural`, which says what the surface reads it as
(#191). Danu is not a general OSM editor; it edits elevation constraints. And on imported
water upstream owns `name` and the rest (G5a), so an edit to them here would
be undone by the next import.

The elevation field closes the gap phase 2 left: there was no way to change a
contour's elevation once drawn, and a spot height's was delete-and-place-again.
An edit goes through ``EditController.set_ele``, the rules L follows - one step
on the history, the same refusals: a river is levelled at points because it
descends, a river area not at all (R27), and a contour or spot height cannot
be left with no elevation, because then it is not one.

Enter commits, Escape puts the field back, and either hands the keys back to
the map: the tools are keys, and a mapper who typed a level should not then
find Q typed into the field.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDockWidget,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from ..core import edits
from ..core.chains import LINE_KINDS
from ..core.ladder import format_ele
from ..core.square import flat_tags, is_coastline, parse_ele
from ..surface import cliff, held
from ..water.overpass import flows
from . import icons
from .contours import landform_kind, water_tags
from .icons import PaintedButton
from .tools import LANDFORM_TOOL_KINDS
from .widgets import copy, unit


@dataclass(frozen=True)
class Info:
    """What the panel shows for one selection."""
    kind: str
    name: str = ''
    ele: float | None = None
    editable: bool = False
    why_not: str = ''            # why the elevation cannot be edited, when it cannot
    where: str = ''
    tags: str = ''               # the rest of the tags, read-only
    osm: tuple[str, int] | None = None   # the object, to copy its id - a local one's is negative
    # a cliff's or an earth bank's (#191): its elevation is its top's, and
    # its height the drop to its foot, the second thing it is given
    cliff: bool = False
    height: float | None = None

NOTHING = Info('Nothing selected', why_not='select something to see it here')


# what a spot height can be said to be, as its natural tag (#191)
SPOT_KINDS = (('Spot height', None), ('Peak', 'peak'), ('Volcano', 'volcano'),
              ('Saddle', 'saddle'), ('Sinkhole', 'sinkhole'))


def _ident(kind: str, i: int) -> str:
    # local, not "drawn here": a square is a JOSM file never uploaded, so a
    # contour drawn there years ago carries a negative id as surely as one
    # drawn in Danu this morning. What the sign says is that it was never
    # upstream - which is also why G5b never counts one as gone from there
    return f'{kind} {i}' + (' (local)' if i < 0 else '')


def _others(tags: dict, shown=('name', 'ele')) -> str:
    rest = [f'{k}={v}' for k, v in tags.items() if k not in shown]
    return '\n'.join(rest)


def _identified(kind: str, i: int | None) -> tuple[str, int] | None:
    """The object whose id Copy ID gives - a local one's too, negative, to
    name it in a message or an issue. Only a positive id has a page, which
    Copy URL asks of ``Info.osm`` itself."""
    return (kind, i) if i is not None else None


def _water_relation(sq, way_id: int):
    """The water relation a way is a ring of, if one is - a lake's id is the
    relation's, not its ring's."""
    for rel in sq.relations.values():
        if water_tags(rel.tags) and any(m.type == 'way' and m.ref == way_id for m in rel.members):
            return rel
    return None


def osm_ids(osm: tuple[str, int] | None, server: str) -> list[str]:
    """The forms an id is copied in: ``w633126``, and its page on the server."""
    if osm is None:
        return []
    kind, i = osm
    return [f'{kind[0]}{i}', f'{server}/{kind}/{i}']


def describe(sel, layer) -> Info:
    """The selection, as the panel shows it - with ``osm`` the object whose id
    is copied: the node chosen, else the relation for a ring of one, ahead
    of the way."""
    info = _describe(sel, layer)
    if sel is None or info is NOTHING:
        return info
    if sel.relation is not None:
        osm = _identified('relation', sel.relation.id)
    elif sel.node is not None:
        # a node chosen - a spot height, a point on water, or a contour's -
        # is what Where names last, and what is copied; the line clicked
        # between its nodes selects the way, for its id
        osm = _identified('node', sel.node)
    else:
        rel = _water_relation(sel.square, sel.way.id)
        osm = _identified('relation', rel.id) if rel is not None else _identified('way', sel.way.id)
    return replace(info, osm=osm)


def describe_picked(picked: dict, working_set, layer) -> Info:
    """Many nodes picked (#201): how many, and what they are on - the
    contours, with their levels, the rivers and the coastlines, and the spot
    heights among them."""
    n = sum(len(ids) for ids in picked.values())
    contours, levels, rivers, coasts, spots = set(), set(), set(), set(), 0
    for name, ids in picked.items():
        sq = working_set.square(name) if working_set is not None else None
        if sq is None:
            continue
        spots += sum((name, i) in layer.spots for i in ids)
        for wid, way in sq.ways.items():
            if not ids.intersection(way.refs):
                continue
            if (name, wid) in layer.water:
                rivers.add((name, wid))
            elif is_coastline(way):
                coasts.add((name, wid))
            elif way.ele is not None:
                contours.add((name, wid))
                levels.add(way.ele)
    parts = []
    if contours:
        span = (f'{format_ele(min(levels))} m' if len(levels) == 1
                else f'{format_ele(min(levels))}-{format_ele(max(levels))} m')
        parts.append(f'{len(contours):,} contour{"s" * (len(contours) != 1)}, {span}')
    if rivers:
        parts.append(f'{len(rivers):,} water way{"s" * (len(rivers) != 1)}')
    if coasts:
        parts.append(f'{len(coasts):,} coastline{"s" * (len(coasts) != 1)}')
    if spots:
        parts.append(f'{spots:,} spot height{"s" * (spots != 1)}')
    return Info(f'{n:,} node{"s" * (n != 1)} picked', where='on ' + '; '.join(parts) if parts else '',
                why_not='Delete deletes them; shift adds to them, ctrl takes away')


def _describe(sel, layer) -> Info:
    """The rest of it. No widgets - so every case is a test of a function
    rather than of a form."""
    if sel is None:
        return NOTHING
    sq = sel.square
    if sel.relation is not None:
        rel = sel.relation
        flowing = flows(rel.tags)
        members = sum(1 for mem in rel.members if mem.type == 'way')
        flat = landform_kind(rel.tags)
        return Info(kind='river area' if flowing else flat.replace('_', ' ') if flat
                    else rel.tags.get('water', 'lake'),
                    name=rel.tags.get('name', ''), ele=rel.ele, editable=not flowing,
                    why_not='a river area descends, so it has no one level (R27)' if flowing else '',
                    where=f'{sq.name} · {_ident("relation", rel.id)} · {members} ways',
                    tags=_others(rel.tags))
    if sel.spot:
        node = sq.nodes.get(sel.node)
        tags = node.tags if node else {}
        return Info(kind='spot height', name=tags.get('name', ''),
                    ele=parse_ele(tags.get('ele')), editable=node is not None,
                    where=f'{sq.name} · {_ident("node", sel.node)}', tags=_others(tags))
    way = sel.way
    if way is None:
        return NOTHING
    where = f'{sq.name} · {_ident("way", way.id)} · {len(way.refs)} nodes'
    if cliff.is_cliff(way):
        # whole, a vertex of it too: its heights are the way's, its top's
        # elevation and its drop - with or without either (#191)
        return Info(kind=way.tags['natural'].replace('_', ' '), name=way.tags.get('name', ''),
                    ele=way.ele, editable=True, where=where, cliff=True,
                    height=parse_ele(way.tags.get('height')),
                    tags=_others(way.tags, ('name', 'ele', 'height')))
    if (sq.name, way.id) in layer.water:
        name = way.tags.get('name', '')
        kind = (way.tags.get('waterway') or landform_kind(way.tags) or way.tags.get('water')
                or 'water').replace('_', ' ')
        if sel.node is not None and sel.node in sq.nodes:
            node = sq.nodes[sel.node]
            return Info(kind=f'point on a {kind}' if way.tags.get('waterway') or held.landform(way)
                        else 'point on water',
                        name=name, ele=parse_ele(node.tags.get('ele')), editable=True,
                        where=f'{sq.name} · {_ident("node", sel.node)} of way {way.id}',
                        tags=_others(node.tags))
        if way.closed and flows(way.tags):
            # a river area: closed, so a click never lands on one of its
            # points, and flowing, so there is no one level to give it
            return Info(kind='river area', name=name, editable=False,
                        why_not='a river area descends, so it has no one level (R27)',
                        where=where, tags=_others(way.tags))
        if flows(way.tags) or not way.closed:
            levelled = sum(1 for r in way.refs
                           if r in sq.nodes and 'ele' in sq.nodes[r].tags)
            return Info(kind=kind, name=name, editable=False,
                        why_not=(f'a {kind} rises and falls: select one of its points to set a level there'
                                 if held.landform(way) else
                                 'a river descends: select one of its points to set a level there'),
                        where=f'{where} · levels at {levelled} of {len(way.refs)} points',
                        tags=_others(way.tags))
        if not (water_tags(way.tags) or flat_tags(way.tags)):
            return Info(kind='lake ring', name=name, editable=False,
                        why_not='more than one water relation names this ring; '
                                'the level belongs to the lake',
                        where=where, tags=_others(way.tags))
        return Info(kind=kind, name=name, ele=way.ele, editable=True, where=where,
                    tags=_others(way.tags))
    # a contour, or a node of one, which is the contour
    node_note = f' · node {sel.node}' if sel.node is not None else ''
    if is_coastline(way):
        return Info(kind='coastline', name=way.tags.get('name', ''), ele=way.ele, editable=way.ele is not None,
                    where=where + node_note, tags=_others(way.tags))
    return Info(kind='contour', name=way.tags.get('name', ''), ele=way.ele, editable=True,
                where=where + node_note, tags=_others(way.tags))


# the profile's shading, the map's colours lighter: a climb red, a level a
# contour beside it contradicts orange
SPAN_FILL = {'climb': QColor(220, 40, 40, 60), 'steep': QColor(230, 120, 0, 70)}


class ProfileView(QWidget):
    """A river's grade, along it - G6b's "shown before it lands".

    Distance along the river across, elevation up. Where a contour crosses
    it, a dark dot at the contour's value; the proposed levels, amber, joined;
    the levels it has now, grey; and the spans left ungraded, shaded - red
    where the contours climb as the river is drawn, the thing a list of
    numbers hides and a line shows at once. A span says which on hover, and a click on one takes the
    map to it (G6d-3).
    """

    issueClicked = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.proposal = None
        self._x = None                    # metres along to pixels, as last painted
        self.setMouseTracking(True)
        self.setMinimumHeight(120)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def show_proposal(self, proposal) -> None:
        self.proposal = proposal
        self._x = None
        self.setVisible(proposal is not None and proposal.dist is not None)
        self.update()

    def spans(self) -> list:
        p = self.proposal
        return [i for i in (p.issues or ()) if i.span is not None] if p is not None else []

    def span_at(self, px: float):
        """The span under a pixel column - within 3 px, since a climb a
        hundred metres long on an 86 km river is one pixel wide."""
        if self._x is None:
            return None
        best = None
        for issue in self.spans():
            a, b = self._x(issue.span[0]) - 3, self._x(issue.span[1]) + 3
            if a <= px <= b and (best is None or b - a < best[0]):
                best = (b - a, issue)              # the narrowest, inside a wide one
        return best[1] if best else None

    def mouseMoveEvent(self, event):
        issue = self.span_at(event.position().x())
        if issue is None:
            QToolTip.hideText()
            self.unsetCursor()
        else:
            d0, d1 = issue.span
            QToolTip.showText(event.globalPosition().toPoint(),
                              f'{d0 / 1000:.1f} to {d1 / 1000:.1f} km along - {issue.text}. '
                              'Click to show it on the map.', self)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        issue = self.span_at(event.position().x())
        if issue is not None and event.button() == Qt.MouseButton.LeftButton:
            self.issueClicked.emit(issue)
            return
        super().mousePressEvent(event)

    def paintEvent(self, _event):
        p = self.proposal
        if p is None or not p.dist:
            return
        values = [e for _, e in p.known or ()] + [v for v in p.levels or () if v is not None] \
            + [v for v in p.current or () if v is not None]
        if not values:
            return
        lo, hi = min(values), max(values)
        pad = max(1.0, (hi - lo) * 0.08)
        lo, hi = lo - pad, hi + pad
        length = p.dist[-1] or 1.0
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(34, 6, -6, -16)
        painter.fillRect(r, self.palette().base())
        x = lambda d: r.left() + r.width() * d / length            # noqa: E731
        y = lambda e: r.bottom() - r.height() * (e - lo) / (hi - lo)  # noqa: E731
        self._x = x
        for issue in self.spans():
            d0, d1 = issue.span
            painter.fillRect(QRectF(x(d0), r.top(), max(1.0, x(d1) - x(d0)), r.height()),
                             SPAN_FILL[issue.kind])
        painter.setPen(QPen(QColor(150, 150, 150), 3.0))
        for d, v in zip(p.dist, p.current or (), strict=False):
            if v is not None:
                painter.drawPoint(QPointF(x(d), y(v)))
        pen = QPen(QColor(220, 140, 0), 2.0)
        painter.setPen(pen)
        path, open_ = QPainterPath(), False
        for d, v in zip(p.dist, p.levels or (), strict=False):
            if v is None:
                open_ = False
                continue
            if open_:
                path.lineTo(x(d), y(v))
            else:
                path.moveTo(x(d), y(v))
                open_ = True
        painter.drawPath(path)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(20, 70, 140))
        for d, e in p.known or ():
            painter.drawEllipse(QPointF(x(d), y(e)), 2.6, 2.6)
        painter.setPen(self.palette().text().color())
        painter.drawText(QRectF(0, r.top() - 6, 32, 14), Qt.AlignmentFlag.AlignRight,
                         f'{hi - pad:g}')
        painter.drawText(QRectF(0, r.bottom() - 8, 32, 14), Qt.AlignmentFlag.AlignRight,
                         f'{lo + pad:g}')
        painter.drawText(QRectF(r.left(), r.bottom() + 1, r.width(), 14),
                         Qt.AlignmentFlag.AlignRight, f'{length / 1000:.1f} km')
        painter.end()


def _mark(kind: str) -> QIcon:
    """A swatch in the colour the map and the profile give the kind: red a
    climb, orange a level a contour beside it contradicts, brown a gap - its ring's colour."""
    pix = QPixmap(12, 12)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    colour = {'climb': QColor(200, 30, 30), 'steep': QColor(230, 120, 0)}.get(kind, QColor(120, 60, 0))
    if kind in ('climb', 'steep'):
        painter.fillRect(1, 4, 10, 4, colour)
    else:
        painter.setPen(QPen(colour, 2.0))
        painter.drawEllipse(2, 2, 8, 8)
    painter.end()
    return QIcon(pix)


class SelectionPanel(QDockWidget):
    def __init__(self, editor, parent=None):
        super().__init__('Selected', parent)
        self.setObjectName('selected')
        self.editor = editor
        body = QWidget()
        form = QFormLayout(body)
        self.kind = QLabel()
        self.name = QLabel()
        self.ele = QLineEdit()
        self.ele.setPlaceholderText('no level')
        # why the elevation cannot be edited, said where it can be read - a
        # tooltip on a greyed field is found only by someone already hovering
        # over the thing they were told they could not use
        self.why = QLabel()
        self.why.setWordWrap(True)
        self.why.setStyleSheet('color: palette(placeholder-text);')
        self.where = QLabel()
        self.where.setWordWrap(True)
        self.tags = QLabel()
        self.tags.setWordWrap(True)
        self.tags.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        # copied from a right click (H6c): the name, and the id upstream as
        # w123 or its page on the server
        self.copy_name = QAction('Copy name', self)
        self.copy_name.triggered.connect(lambda: copy(self.info.name))
        self.copy_id = QAction('Copy ID', self)
        self.copy_id.triggered.connect(lambda: copy(osm_ids(self.info.osm, self.server)[0]))
        self.copy_url = QAction('Copy URL', self)
        self.copy_url.triggered.connect(lambda: copy(osm_ids(self.info.osm, self.server)[1]))
        for label, actions in ((self.name, [self.copy_name]), (self.where, [self.copy_id, self.copy_url])):
            label.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
            label.addActions(actions)
        self.settings = getattr(parent, 'settings', None)
        # hidden when the Kind box below says the same - a contour, a ridge -
        # and not for a point on a ridge, which the box does not say
        self.kind_label = QLabel('What')
        form.addRow(self.kind_label, self.kind)
        form.addRow('Name', self.name)
        form.addRow('Elevation', unit(self.ele))
        form.addRow('', self.why)
        # a cliff's height (#191): the drop from its top to its foot
        self.height = QLineEdit()
        self.height.setPlaceholderText('no height')
        self.height.setToolTip('How far the ground drops from its top to its foot, on its right. '
                               'Enter to set it; empty and Enter to clear it. Escape puts it back.')
        self.height.returnPressed.connect(self._commit_height)
        self.height.editingFinished.connect(lambda: self._commit_height(hand_back=False))
        self.height_label = QLabel('Height')
        self.height_row = unit(self.height)
        form.addRow(self.height_label, self.height_row)
        # a spot height's kind (#191): what the build reads it as
        self.spot_kind = QComboBox()
        for label, value in SPOT_KINDS:
            self.spot_kind.addItem(label, value)
        self.spot_kind.setToolTip('What the surface reads this spot height as: a summit, the top of a '
                                  'pass between two valleys, or a pit')
        self.spot_kind.activated.connect(self._kind_chosen)
        self.spot_kind_label = QLabel('Kind')
        form.addRow(self.spot_kind_label, self.spot_kind)
        # a landform's kind (#191): any made any other - a ridge an arete;
        # a contour any landform, and one with a height a contour (R55)
        self.landform_kind = QComboBox()
        for value in LANDFORM_TOOL_KINDS:
            self.landform_kind.addItem(value.replace('_', ' ').capitalize(), value)
        self.landform_kind.setToolTip('What this line is: a contour may be made any landform, any landform '
                                      'any other, and a cliff or a flat area with a height a contour')
        self.landform_kind.activated.connect(self._landform_chosen)
        self.landform_kind_label = QLabel('Kind')
        form.addRow(self.landform_kind_label, self.landform_kind)
        form.addRow('Where', self.where)
        form.addRow('Tags', self.tags)
        # what a lasso picks (#201): everything, or nodes on contours at the
        # active elevation, or in a range - remembered
        self.pick = QComboBox()
        for label, kind in (('All', 'all'), ('Active', 'active'), ('From - to', 'range')):
            self.pick.addItem(label, kind)
        self.pick.setToolTip('What dragging round nodes picks: everything, only nodes on contours at the '
                                'active elevation, or at the levels from - to')
        self.pick_from, self.pick_to = QDoubleSpinBox(), QDoubleSpinBox()
        for box in (self.pick_from, self.pick_to):
            box.setRange(-500.0, 9000.0)
            box.setDecimals(1)
            box.setKeyboardTracking(False)
        self.pick_range = QWidget()
        span = QHBoxLayout(self.pick_range)
        span.setContentsMargins(0, 0, 0, 0)
        span.addWidget(unit(self.pick_from)); span.addWidget(QLabel('to')); span.addWidget(unit(self.pick_to))
        kind, lo, hi = self.settings.pick_filter if self.settings is not None else ('all', 0.0, 0.0)
        self.pick.setCurrentIndex(self.pick.findData(kind))
        self.pick_from.setValue(lo); self.pick_to.setValue(hi)
        form.addRow('Pick', self.pick)
        form.addRow(self.pick_range)
        self.pick.currentIndexChanged.connect(self._pick_changed)
        self.pick_from.valueChanged.connect(self._pick_changed)
        self.pick_to.valueChanged.connect(self._pick_changed)
        self._pick_changed()
        # the actions on what is selected, findable without their keys - G6b:
        # drawn, the key in the tooltip, in a row across the panel: as named
        # buttons they set the left column's width
        keys = self.settings.key if self.settings is not None else None
        self.grade_btn = PaintedButton(icons.grade, 'Grade river from contours', 'edit.grade', keys)
        self.grade_btn.clicked.connect(editor.grade)
        self.network_btn = PaintedButton(icons.network, 'Grade river network', 'edit.grade_network', keys)
        self.network_btn.clicked.connect(editor.grade_network)
        # a 0 m line made the coastline, or not, and a coastline turned round
        self.coast_btn = PaintedButton(icons.coastline, 'Mark as coastline', 'edit.mark_coastline', keys,
                                       checkable=True)
        self.coast_btn.clicked.connect(editor.mark_coastline)
        self.reverse_btn = PaintedButton(icons.reverse, 'Reverse direction - a coastline, a cliff or an earth bank', 'edit.reverse_coastline', keys)
        self.reverse_btn.clicked.connect(lambda: editor.reverse_coastline())
        self.flatten_btn = PaintedButton(icons.flatten, 'Flatten lake', 'edit.flatten', keys)
        self.flatten_btn.clicked.connect(lambda: editor.flatten())
        self.action_btns = (self.grade_btn, self.network_btn, self.coast_btn, self.reverse_btn,
                            self.flatten_btn)
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        for b in self.action_btns:
            actions.addWidget(b)
        actions.addStretch(1)
        form.addRow(actions)
        self.proposal_box = QWidget()
        box = QVBoxLayout(self.proposal_box)
        box.setContentsMargins(0, 6, 0, 0)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.profile = ProfileView()
        buttons = QHBoxLayout()
        self.accept_btn = PaintedButton(icons.tick, 'Accept change (Enter)')
        self.drop_btn = PaintedButton(icons.cross, 'Discard change (Esc)')
        for b in (self.accept_btn, self.drop_btn):
            buttons.addWidget(b)
        buttons.addStretch(1)
        self.accept_btn.clicked.connect(editor.accept_proposal)
        self.drop_btn.clicked.connect(editor.cancel_proposal)
        # what the grade found, each a click from the map
        self.issues = QListWidget()
        self.issues.setWordWrap(True)
        self.issues.setMaximumHeight(140)
        self.issues.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.issues.itemClicked.connect(
            lambda item: editor.show_issue(item.data(Qt.ItemDataRole.UserRole)))
        self.profile.issueClicked.connect(editor.show_issue)
        # a flatten's strength: how far it draws contours back from the shore
        self.pull_back = QSpinBox()
        self.pull_back.setRange(0, 2000)
        self.pull_back.setSingleStep(25)
        self.pull_back.setToolTip('How far a contour crossing the shore at another level is '
                                  'drawn back from the water')
        self.pull_back.valueChanged.connect(self._pull_back_changed)
        self.pull_back_row = QWidget()
        row = QHBoxLayout(self.pull_back_row)
        row.setContentsMargins(0, 0, 0, 0)
        self.pull_back_label = QLabel('Draw back from the shore')
        self.pull_back_label.setWordWrap(True)          # the longest is 'Push back from the line crossed'
        row.addWidget(self.pull_back_label)
        row.addWidget(unit(self.pull_back))
        box.addWidget(self.summary)
        box.addWidget(self.pull_back_row)
        box.addWidget(self.issues)
        box.addWidget(self.profile)
        box.addLayout(buttons)
        form.addRow(self.proposal_box)
        # one width whatever is chosen. A lake's buttons widened the dock as
        # it was chosen, and a river's reason and buttons made it taller than
        # the column had room for, which the window paid for in width: the
        # map beside it jumped. Its minimum is the widest selection's, and a
        # selection taller than the room scrolls. Measured before refresh
        # hides the parts this selection does not use
        body.setMinimumWidth(body.minimumSizeHint().width())
        scroll = QScrollArea()
        scroll.setWidget(body)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(body.minimumWidth() + scroll.verticalScrollBar().sizeHint().width())
        self.setWidget(scroll)
        editor.proposalChanged.connect(self.refresh_proposal)
        self.info = NOTHING
        self.ele.returnPressed.connect(self._commit)
        # and on leaving it - Tab to a cliff's height lost the elevation typed;
        # Enter commits and hands the keys back to the map, leaving does not
        self.ele.editingFinished.connect(lambda: self._commit(hand_back=False))
        editor.selectionChanged.connect(self.refresh)
        editor.edited.connect(self.refresh)
        self.refresh()

    def retip(self, keys) -> None:
        """The actions' tooltips again, a key rebound in the preferences."""
        for b in self.action_btns:
            b.retip(keys)

    @property
    def server(self) -> str:
        """The server an id's page is on - read as it is copied, so one set
        in the preferences holds at once."""
        return self.settings.server_url if self.settings is not None else 'https://opengeofiction.net'

    def _pick_changed(self, *_args) -> None:
        f = (self.pick.currentData(), self.pick_from.value(), self.pick_to.value())
        self.pick_range.setVisible(f[0] == 'range')
        self.editor.pick_filter = f
        if self.settings is not None:
            self.settings.pick_filter = f

    def refresh(self) -> None:
        if self.editor.picked:
            self.info = info = describe_picked(self.editor.picked, self.editor.working_set, self.editor.layer)
        else:
            self.info = info = describe(self.editor.selection, self.editor.layer)
        self.kind.setText(info.kind)
        self.name.setText(info.name or '—')
        self.ele.setText(format_ele(info.ele) if info.ele is not None else '')
        self.ele.setEnabled(info.editable)
        self.why.setText(info.why_not if not info.editable else '')
        self.why.setVisible(bool(info.why_not) and not info.editable)
        self.ele.setToolTip(info.why_not or 'Enter to set it; empty and Enter to clear a '
                            "water level. Escape puts it back.")
        self.height.setText(format_ele(info.height) if info.height is not None else '')
        self.height_row.setVisible(info.cliff)
        self.height_label.setVisible(info.cliff)
        if info.cliff:
            self.ele.setToolTip('The elevation of its top. Enter to set it; empty and Enter to clear it.')
        self.where.setText(info.where or '—')
        self.copy_name.setEnabled(bool(info.name))
        self.copy_id.setEnabled(info.osm is not None)
        self.copy_url.setEnabled(info.osm is not None and info.osm[1] > 0)
        self.tags.setText(info.tags or '—')
        sel = self.editor.selection
        node = (sel.square.nodes.get(sel.node) if sel is not None and sel.spot and not self.editor.picked
                else None)
        self.spot_kind.setVisible(node is not None)
        self.spot_kind_label.setVisible(node is not None)
        while self.spot_kind.count() > len(SPOT_KINDS):
            self.spot_kind.removeItem(self.spot_kind.count() - 1)
        if node is not None:
            kind = node.tags.get('natural')
            i = self.spot_kind.findData(kind)
            if i < 0:
                # a kind the list does not offer - a hill, a spring: shown as
                # it is, and kept unless another is chosen
                self.spot_kind.addItem(kind, kind)
                i = self.spot_kind.count() - 1
            self.spot_kind.setCurrentIndex(i)
        feature = (None if sel is None or self.editor.picked else sel.relation if sel.relation is not None
                   else sel.way if not sel.spot else None)
        lf = landform_kind(feature.tags) if feature is not None else None
        # a contour may be made any landform, and a landform way with one
        # height a contour again (R55)
        contour = self.editor.selected_contour() is not None
        to_contour = contour or (lf is not None and sel.relation is None and feature.ele is not None)
        self.landform_kind.setVisible(lf is not None or contour)
        self.landform_kind_label.setVisible(lf is not None or contour)
        while self.landform_kind.count() > len(LANDFORM_TOOL_KINDS):
            self.landform_kind.removeItem(self.landform_kind.count() - 1)
        if to_contour:
            self.landform_kind.addItem('Contour', 'contour')
        if contour:
            self.landform_kind.setCurrentIndex(self.landform_kind.findData('contour'))
        elif lf is not None:
            kind = feature.tags.get('natural')
            i = self.landform_kind.findData(kind)
            if i < 0:
                self.landform_kind.addItem(kind.replace('_', ' '), kind)
                i = self.landform_kind.count() - 1
            self.landform_kind.setCurrentIndex(i)
        said = (not self.landform_kind.isHidden()
                and self.landform_kind.currentText().lower() == info.kind.lower())
        self.kind.setVisible(not said)
        self.kind_label.setVisible(not said)
        water = sel is not None and (
            (sel.relation is not None and water_tags(sel.relation.tags))
            or (sel.relation is None and sel.way is not None
                and (sel.square.name, sel.way.id) in self.editor.layer.water))
        # a cliff and a flat area are drawn as water is, and graded as none
        # is: a cliff is given its heights, a flat area flattened (#191)
        held_flat = sel is not None and (
            (sel.relation is not None and flat_tags(sel.relation.tags) and not water_tags(sel.relation.tags))
            or (sel.relation is None and sel.way is not None
                and (cliff.is_cliff(sel.way) or (flat_tags(sel.way.tags) and not water_tags(sel.way.tags)))))
        self.grade_btn.setVisible(water and not held_flat)
        self.flatten_btn.setVisible(
            sel is not None and (
                (sel.relation is not None and flat_tags(sel.relation.tags) and not flows(sel.relation.tags))
                or (sel.relation is None and sel.way is not None and sel.way.closed
                    and flat_tags(sel.way.tags) and not flows(sel.way.tags))))
        way = sel.way if sel is not None and sel.relation is None and not water else None
        coast = way is not None and is_coastline(way)
        self.coast_btn.setVisible(coast or (way is not None and way.ele == 0 and not sel.spot))
        self.coast_btn.setChecked(coast)
        self.reverse_btn.setVisible(coast or (sel is not None and sel.relation is None and sel.way is not None
                                              and edits.directed(sel.way) is not None))
        # a network is of lines: a river or a stream, not a lake
        self.network_btn.setVisible(
            sel is not None and sel.relation is None and sel.way is not None
            and sel.way.tags.get('waterway') in LINE_KINDS)
        self.refresh_proposal()

    def refresh_proposal(self) -> None:
        p = getattr(self.editor, 'proposal', None)
        self.proposal_box.setVisible(p is not None)
        if p is None:
            self.profile.show_proposal(None)
            return
        self.summary.setText(p.summary)
        self.pull_back_row.setVisible(p.pull_back_m is not None)
        self.pull_back_label.setText(p.strength_label or 'Draw back from the shore')
        if p.pull_back_m is not None and self.pull_back.value() != round(p.pull_back_m):
            self.pull_back.blockSignals(True)
            self.pull_back.setValue(round(p.pull_back_m))
            self.pull_back.blockSignals(False)
        self.issues.clear()
        for issue in p.issues or ():
            item = QListWidgetItem(_mark(issue.kind), issue.text)
            item.setData(Qt.ItemDataRole.UserRole, issue)
            item.setToolTip(issue.text + ' - click to show it on the map')
            self.issues.addItem(item)
        self.issues.setVisible(bool(p.issues))
        self.accept_btn.setEnabled(p.acceptable)
        self.profile.show_proposal(p)

    def _landform_chosen(self, _index: int) -> None:
        self.editor.set_landform(self.landform_kind.currentData())
        self.refresh()
        self._hand_back()

    def _kind_chosen(self, _index: int) -> None:
        self.editor.set_spot_kind(self.spot_kind.currentData())
        self.refresh()
        self._hand_back()

    def _pull_back_changed(self, value: int) -> None:
        """The flatten proposed again at the new distance - the strength
        tried before it is accepted."""
        p = getattr(self.editor, 'proposal', None)
        if p is None or p.pull_back_m is None:
            return
        if p.kind == 'burn':
            self.editor.burn(setback_m=value, again=True)
        elif p.kind == 'push':
            self.editor.push_crossings(push_m=value)
        else:
            self.editor.flatten(pull_back_m=value)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and (self.ele.hasFocus() or self.height.hasFocus()):
            self.refresh()
            self._hand_back()
            return
        super().keyPressEvent(event)

    def _commit(self, hand_back: bool = True) -> None:
        text = self.ele.text().strip()
        if text:
            value = parse_ele(text)
            if value is None:
                self.editor.message.emit(f'not an elevation: {text}')
                self.refresh()
                self._hand_back(hand_back)
                return
        else:
            value = None
        if (value is None and self.info.ele is None) or (
                value is not None and self.info.ele is not None
                and format_ele(value) == format_ele(self.info.ele)):
            self._hand_back(hand_back)                   # nothing changed: no step on the history
            return
        self.editor.set_ele(value)
        self.refresh()
        self._hand_back(hand_back)

    def _commit_height(self, hand_back: bool = True) -> None:
        text = self.height.text().strip()
        value = parse_ele(text) if text else None
        if text and (value is None or value <= 0):
            self.editor.message.emit(f'not a height: {text}')
        elif not (value is None and self.info.height is None) and not (
                value is not None and self.info.height is not None
                and format_ele(value) == format_ele(self.info.height)):
            self.editor.set_height(value)
        self.refresh()
        self._hand_back(hand_back)

    def _hand_back(self, really: bool = True) -> None:
        if not really:
            return
        self.editor.view.setFocus()
