"""Danu's surface as a WMS on the loopback - H5, so the ground JOSM shows
under the water and the peaks being fixed there is the ground Danu built.

``http://127.0.0.1:<port>/wms``: GetCapabilities, and GetMap in PNG for one
layer, ``danu``, in EPSG:3857 - what JOSM's Mercator asks for - and
EPSG:4326. JOSM's remote control adds it with ``/imagery`` (``J`` with shift,
or the Edit menu); the port is ``josm/wms_port`` in the INI, 8115 unless said,
so a layer JOSM keeps from one day to the next finds Danu again.

**What a tile shows is what the map shows**: the surface the layer draws,
coloured by its style and over the colour scale its last whole recolour
worked out, so a tile matches the map beside it - preview patches included,
since they are in the surface the layer holds. The rendering, capabilities
and GetMap reading are ``danu.surface.wms``, without Qt, so the published
ground's WMS (#397) answers as this one does; this is the socket.

Served from a thread of its own, reading the layer's surface and style as
they stand; nothing on the UI thread waits for JOSM. Each answer carries an
ETag of what the layer has drawn - its revision, which every new surface,
recolour and preview patch counts up - and the style, and ``no-cache``, so
JOSM asks again and is told 304 until the map has changed.

Loopback only: the server binds 127.0.0.1, and nothing is served to anything
else.
"""

from __future__ import annotations

import http.server
import threading
from urllib.parse import parse_qs, urlparse

from ..surface.wms import LAYER, WmsError, capabilities, etag, exception, getmap, png, render

# render and png are danu.surface.wms's, re-exported for the editor's callers and tests
__all__ = ['LAYER', 'PORT', 'SurfaceServer', 'getmap_url', 'png', 'render']

PORT = 8115


# ------------------------------------------------------------------ serve

def getmap_url(base: str) -> str:
    """The GetMap template JOSM is given, its placeholders JOSM's own."""
    return (f'{base}?SERVICE=WMS&VERSION=1.1.1&REQUEST=GetMap&LAYERS={LAYER}&STYLES=&FORMAT=image/png'
            '&TRANSPARENT=TRUE&SRS={proj}&WIDTH={width}&HEIGHT={height}&BBOX={bbox}')


class SurfaceServer:
    """The WMS, over whatever ``snapshot()`` answers - (shaded, style,
    stretch, revision) as the layer has them, and the 1 arcsecond tiles'
    shading as a fifth where there is a 1 arcsecond view."""

    def __init__(self, snapshot, port: int = PORT):
        self.snapshot = snapshot
        self.requests = 0
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                outer.requests += 1
                code, headers, body = outer.answer(self.path, self.headers.get('If-None-Match'))
                self.send_response(code)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        try:
            self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', port), Handler)
        except OSError:
            # the port is taken - another Danu, as a rule: one of its own
            self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.base = f'http://127.0.0.1:{self.port}/wms'
        self._thread = threading.Thread(target=self.httpd.serve_forever, name='danu-wms', daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def answer(self, path: str, etag_asked: str | None = None):
        """(status, headers, body) for a request path - the server's whole
        logic, apart from the socket."""
        u = urlparse(path)
        if u.path.rstrip('/') != '/wms':
            return 404, {'Content-Type': 'text/plain'}, b'not here: /wms\n'
        q = {k.upper(): v[-1] for k, v in parse_qs(u.query, keep_blank_values=True).items()}
        snap = self.snapshot()
        shaded, style, stretch, revision = snap[:4]
        fine = snap[4] if len(snap) > 4 else ()
        req = q.get('REQUEST', '').lower()
        if req == 'getcapabilities':
            return 200, {'Content-Type': 'application/vnd.ogc.wms_xml'}, capabilities(self.base, shaded).encode()
        if req != 'getmap':
            return 400, {'Content-Type': 'application/vnd.ogc.se_xml'}, exception('REQUEST is GetCapabilities or GetMap')
        try:
            g = getmap(q)
        except WmsError as e:
            return 400, {'Content-Type': 'application/vnd.ogc.se_xml'}, exception(str(e))
        tag = self.etag(revision, style, stretch)
        headers = {'ETag': tag, 'Cache-Control': 'no-cache'}
        if etag_asked == tag:
            return 304, headers, b''
        rgba = render(shaded, style, stretch, g.bbox, g.width, g.height, g.srs, fine)
        return 200, {**headers, 'Content-Type': 'image/png'}, png(rgba)

    @staticmethod
    def etag(revision, style, stretch) -> str:
        """What is drawn and how it is coloured: the layer's revision, which
        a new surface, a recolour and a preview's patch each count up, and the
        style and scale."""
        return etag((revision, style, stretch))
