"""What Qt says on the terminal, and what is worth saying.

Qt's network stack reports conditions a mapper cannot act on and we do not
cause. Two arrive in quantity while tiles are fetched::

    QIODevice::read (QSslSocket): device not open
    qt.network.http2: stream 21 error: "Received GOAWAY"
    qt.network.http2: stream 21 finished with error: "Remote host signaled shutdown"

GOAWAY is how a server says a connection has had its fill of requests; Qt
logs one per stream, and a session of panning brings dozens. Qt 6.12 says it
of the streams the server never began, and those tiles are sent again
(``TileFetcher.resent``)::

    qt.network.http2: stream 111 finished with error: "Server stopped accepting new streams before this stream was established"
 Neither is ours
to answer - the socket is read inside Qt, and the shutdown is the server's -
and together they bury the messages that are ours, and GDAL's.

A third is the desktop portal's, once a run, under the AppImage (J5c)::

    qt.qpa.services: Failed to register with host portal QDBusError(
        "org.freedesktop.portal.Error.Failed", "Could not register app ID:
        Connection already associated with an application ID")

The portal knows an application by the desktop file it was started from, and
refuses a second name for the same connection; Danu works the same either
way - the colour scheme is read from the portal all the same.

And Qt's Wayland text input, from 6.11 (qtbase 850a1343), as focus leaves a
field's window for another - a drop-down's list, a menu, a dialog, each a
surface of its own under Wayland - in an order Qt does not expect: with no
surface focused, or another already::

    qt.qpa.wayland.textinput: virtual void QtWaylandClient::QWaylandTextInputv3::disableSurface(wl_surface*) Trying to disable 0x31434aa0 but 0x0 is focused
    qt.qpa.wayland.textinput: virtual void QtWaylandClient::QWaylandTextInputv3::disableSurface(wl_surface*) Trying to disable 0x39236e80 but 0x43482030 is focused

Qt returns without doing anything, and the leave event that follows turns
the text input off as it should: nothing typed goes astray. Both, and the
``is enabled`` form of the same check, are filtered; the warnings of enabling
a surface are not, being unseen.

Turning HTTP/2 off would end the GOAWAY reports by ending HTTP/2. Measured
against tile.opengeofiction.net, 48 tiles at zoom 13: 0.92 s and 2.44 s over
HTTP/2, 2.28 s and 3.51 s over HTTP/1.1. A canvas asks for thirty tiles at
once, so the multiplexing is worth having and the reports are filtered
instead. It does not quieten the socket message, which is emitted either way
- measured over five runs each.

Nothing is filtered silently: whatever is filtered is counted and the count
reported as the application exits, and ``DANU_QT_MESSAGES=all`` leaves Qt's
own handler in place, which reports nothing because it filters nothing.

What is not filtered is printed as Qt prints it - measured: Qt's handler gives
a plain message for the default category and ``category: message`` for a named
one, so a line pasted into a bug report reads the same either way.
"""

from __future__ import annotations

import atexit
import os
import sys

from PySide6.QtCore import QtMsgType, qInstallMessageHandler

# matched whole, whatever the category: one message, named, rather than a
# substring that could quietly take something else with it
NOISE = frozenset({
    'QIODevice::read (QSslSocket): device not open',
})
# and these categories, but only for what they say about a connection ending.
# The wording is Qt's own, as it appeared in the review's terminal; a future
# Qt saying it differently means one line through, not a line lost
NOISY = {
    'qt.network.http2': ('GOAWAY', 'signaled shutdown', 'stopped accepting new streams'),
    'qt.qpa.services': ('Could not register app ID',),
    'qt.qpa.wayland.textinput': ('disableSurface(wl_surface*) Trying to disable',),
}

suppressed = 0


def is_noise(category: str, text: str) -> bool:
    if text.strip() in NOISE:
        return True
    return any(m in text for m in NOISY.get(category, ()))


def _report():
    if suppressed:
        print(f'danu: {suppressed} Qt message(s) not shown'
              ' - DANU_QT_MESSAGES=all to see them', file=sys.stderr)


def install() -> bool:
    """Filter the known chatter unless asked not to. True if installed."""
    if os.environ.get('DANU_QT_MESSAGES') == 'all':
        return False

    def handler(mode: QtMsgType, context, message: str):
        global suppressed
        category = getattr(context, 'category', '') or ''
        if is_noise(category, message):
            suppressed += 1
            return
        # as Qt formats it: bare for the default category, prefixed for a named one
        where = f'{category}: ' if category and category != 'default' else ''
        print(f'{where}{message}', file=sys.stderr)

    qInstallMessageHandler(handler)
    atexit.register(_report)
    return True
