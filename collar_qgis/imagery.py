"""Esri World Imagery coverage checks for the QGIS XYZ provider.

QGIS fetches Collar-proxied Esri tiles itself, with its own connections, parallel
requests, proxy settings and tile cache. This module only asks which close zoom
levels exist near an area (GET requests for a few Collar tile URLs), so the
layer's zmax can stop at the deepest real level and QGIS enlarges it from there.
GET lets QGIS keep the tile in its own cache for the later map draw.
"""

from qgis.core import QgsNetworkAccessManager
from qgis.PyQt.QtCore import QEventLoop, QTimer, QUrl
from qgis.PyQt.QtNetwork import QNetworkRequest

from .esri_coverage import best_zoom, probe_keys, sample_points

PROBE_TIMEOUT_MS = 5000


def _attribute(name):
    enum = getattr(QNetworkRequest, 'Attribute', QNetworkRequest)
    return getattr(enum, name)


class ZoomProbe:
    """Check Esri coverage for (west, south, east, north) and call done(zoom or None) once.

    head(key, answer) may be injected for tests; it must eventually call
    answer(key, True | False | None).
    """

    def __init__(self, bounds, done, head=None):
        self.points = sample_points(*bounds)
        self.keys = probe_keys(self.points)
        self.results = {}
        self.replies = []
        self.done = done
        self.finished = False
        self.head = head or self._head
        self.timer = QTimer()
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._finish)

    def start(self):
        if not self.keys:
            self._finish()
            return self
        self.timer.start(PROBE_TIMEOUT_MS)
        for key in self.keys:
            if self.finished:
                break
            self.head(key, self._answer)
        return self

    def _head(self, key, answer):
        from .basemaps import esri_proxy_url

        z, x, y = key
        request = QNetworkRequest(QUrl(esri_proxy_url('satellite').format(z=z, x=x, y=y)))
        reply = QgsNetworkAccessManager.instance().get(request)
        self.replies.append(reply)
        reply.finished.connect(lambda: self._reply_finished(key, reply, answer))

    def _reply_finished(self, key, reply, answer):
        try:
            status = reply.attribute(_attribute('HttpStatusCodeAttribute'))
            reply.deleteLater()
        except RuntimeError:
            return
        status = int(status) if status is not None else None
        answer(key, True if status == 200 else False if status in (204, 404) else None)

    def _answer(self, key, available):
        if self.finished:
            return
        self.results[key] = available
        if len(self.results) >= len(self.keys):
            self._finish()

    def _stop_requests(self):
        self.timer.stop()
        replies, self.replies = self.replies, []
        for reply in replies:
            try:
                if reply.isRunning():
                    reply.abort()
            except RuntimeError:
                pass

    def _finish(self):
        if self.finished:
            return
        self.finished = True
        self._stop_requests()
        self.done(best_zoom(self.points, self.results))

    def cancel(self):
        self.finished = True
        self._stop_requests()


def probe_zoom(bounds, head=None):
    """Blocking coverage check for a layer being added; returns a zoom or None."""
    outcome = []
    loop = QEventLoop()

    def done(zoom):
        outcome.append(zoom)
        loop.quit()

    probe = ZoomProbe(bounds, done, head).start()
    if not outcome:
        loop.exec()
    probe.cancel()
    return outcome[0] if outcome else None
