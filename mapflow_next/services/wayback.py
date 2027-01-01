"""Esri Wayback: the images at the search point of an area, and the dates of a chosen image over the whole area
(spec/002_G_esri_wayback.md). The rules are `core/wayback.py`'s; here are the requests, their tries, the queue and
the time. Answers are kept for the QGIS session, by point and zoom, and never stored."""
from __future__ import annotations

import json
import time
from functools import partial
from typing import Callable, Dict, List, Optional, Set, Tuple

from qgis.PyQt.QtCore import QObject, QTimer, pyqtSignal

from ..api.http import ApiError
from ..api.wayback import WaybackApi
from ..config import (WAYBACK_CHAIN_TIMEOUT_S, WAYBACK_MAX_METADATA_REQUESTS, WAYBACK_METADATA_RETRIES,
                      WAYBACK_QUIET_MS, WAYBACK_RELEASES_ATTEMPTS, WAYBACK_TILEMAP_ATTEMPTS)
from ..core.guard import guarded
from ..core.wayback import (AreaDate, Capture, Chain, EsriError, Release, WaybackImage, esri_rings, images_of,
                            read_capture, search_zoom, tile_of)
from ..qgis_bridge.wayback import date_shares

UNAVAILABLE = "Esri Wayback is not answering. Try again in a minute."
NO_DATES = "Esri Wayback sent none of the capture dates of its images here. Try again in a minute."

Point = Tuple[float, float]                     # (longitude, latitude), rounded as the search point is
ChainKey = Tuple[Point, int]                    # the point and the zoom of a chain
AreaKey = Tuple[int, int, str]                  # release, zoom, the area as JSON


class Wayback(QObject):
    changed = pyqtSignal()              # the images, `searching` or `error` of the current search
    areaDatesChanged = pyqtSignal()     # the dates of a chosen image over the area arrived, or failed

    def __init__(self, api: WaybackApi, parent=None):
        super().__init__(parent)
        self.api = api
        self.now: Callable[[], float] = time.monotonic      # a test moves the time
        self.releases: Optional[List[Release]] = None
        self._releases_request = 0
        self._releases_failed = False
        self.point: Optional[Point] = None
        self.zoom = 0                                       # the model's zoom of the current search
        self._chains: Dict[ChainKey, Chain] = {}
        self._chain_requests: Dict[ChainKey, int] = {}
        self._chain_timers: Dict[ChainKey, QTimer] = {}
        self._captures: Dict[Tuple[int, Point, int], Optional[Capture]] = {}
        self._capture_pending: Set[Tuple[int, Point, int]] = set()
        self._capture_failed: Set[Tuple[int, Point, int]] = set()
        self._area_dates: Dict[AreaKey, List[AreaDate]] = {}
        self._area_pending: Set[AreaKey] = set()
        self._area_failed: Set[AreaKey] = set()
        self._area_waiting: List[Tuple[AreaKey, dict]] = []    # asked before the release list came
        self._queue: List[Tuple[bool, Callable[[], None]]] = []   # (urgent, start) of metadata queries
        self._active = 0                                    # metadata queries on their way
        self._requests: Set[int] = set()                    # every request on its way, for `stop`
        self._last_answer = 0.0
        self._quiet = QTimer(self)
        self._quiet.setSingleShot(True)
        self._quiet.timeout.connect(self.changed.emit)
        self._stopped = False

    # ---------- the search ----------

    def search(self, longitude: float, latitude: float, zoom: int) -> None:
        """The images at this point for a model on `zoom`. Another point or zoom replaces the search: the chains of
        the one before stop, what they found stays known."""
        point = (round(longitude, 6), round(latitude, 6))
        if (point, zoom) == (self.point, self.zoom):
            return
        for key in [key for key in self._chain_requests if key not in self._current_chains(point, zoom)]:
            self._end_chain(key, abort=True)
        self.point, self.zoom = point, zoom
        self._queue = [job for job in self._queue if job[0]]    # what the old point still waited for goes
        self._start()
        self.changed.emit()

    def retry(self) -> None:
        """Try again what failed: the release list, a chain Esri never answered, the dates that did not come."""
        if self._releases_failed:
            self._releases_failed = False
            self._load_releases()
        for key in self._current_chains():
            chain = self._chains.get(key)
            if chain is not None and (chain.unavailable or chain.failed_all):
                del self._chains[key]
        self._capture_failed = {key for key in self._capture_failed if key[1] != self.point}
        self._start()
        for key, chain in self._current_found().items():
            for release in chain:
                self._ask_capture(release, key)
        self.changed.emit()

    @property
    def images(self) -> List[WaybackImage]:
        """One per capture date, newest first: those whose date is known so far."""
        if self.point is None:
            return []
        searched = search_zoom(self.zoom)
        chain = self._chains.get((self.point, searched))
        if chain is None:
            return []
        captures = {release.number: self._captures.get((release.number, self.point, searched))
                    for release in chain.found}
        return images_of(chain.found, captures, self._detailed(), self.zoom, searched)

    @property
    def searching(self) -> bool:
        """Still looking: the release list, a chain, or a date that came less than WAYBACK_QUIET_MS after the last
        answer. Later answers still add their dates."""
        if self.point is None or self.error:
            return False
        if self.releases is None:
            return True
        if any(not self._chains.get(key, _ENDED).ended for key in self._current_chains()):
            return True
        searched = search_zoom(self.zoom)
        chain = self._chains.get((self.point, searched))
        waiting = chain is not None and any((release.number, self.point, searched) in self._capture_pending
                                            for release in chain.found)
        return waiting and (self.now() - self._last_answer) * 1000 < WAYBACK_QUIET_MS

    @property
    def error(self) -> str:
        """Why there are no images: Esri is unavailable, or it found images and sent none of their dates. "" otherwise,
        even with none found."""
        if self.point is None:
            return ""
        if self._releases_failed:
            return UNAVAILABLE
        searched = search_zoom(self.zoom)
        chain = self._chains.get((self.point, searched))
        if chain is None:
            return ""
        if chain.unavailable or chain.failed_all:
            return UNAVAILABLE
        keys = [(release.number, self.point, searched) for release in chain.found]
        if chain.ended and keys and all(key in self._capture_failed for key in keys):
            return NO_DATES
        return ""

    def _current_chains(self, point: Optional[Point] = None, zoom: Optional[int] = None) -> List[ChainKey]:
        """The chain at the search zoom, and the one at the model's zoom when that is finer."""
        point, zoom = (self.point, self.zoom) if point is None else (point, zoom)
        searched = search_zoom(zoom)
        return [(point, searched)] + ([(point, zoom)] if zoom != searched else [])

    def _current_found(self) -> Dict[ChainKey, List[Release]]:
        key = (self.point, search_zoom(self.zoom))
        chain = self._chains.get(key)
        return {key: list(chain.found)} if chain is not None else {}

    def _detailed(self) -> Optional[Set[int]]:
        """The releases on the model's zoom; None while that is unknown (or the same as the search zoom)."""
        if self.zoom == search_zoom(self.zoom):
            return None
        chain = self._chains.get((self.point, self.zoom))
        if chain is None or not chain.ended or chain.unavailable or chain.failed_all:
            return None
        return {release.number for release in chain.found}

    def _start(self) -> None:
        if self.point is None or self._stopped:
            return
        if self.releases is None:
            self._load_releases()
            return
        for key in self._current_chains():
            if key not in self._chains:
                self._chains[key] = Chain(self.releases)
                timer = QTimer(self)
                timer.setSingleShot(True)
                timer.timeout.connect(partial(self._chain_timed_out, key))
                timer.start(WAYBACK_CHAIN_TIMEOUT_S * 1000)
                self._chain_timers[key] = timer
                self._ask_tilemap(key, 0, False)

    # ---------- the release list ----------

    def _load_releases(self, attempt: int = 0) -> None:
        if self._releases_request or self._stopped:
            return

        def done(releases: List[Release]) -> None:
            self._finish(self._releases_request)
            self._releases_request = 0
            if not releases:                    # an answer without releases is no list
                failed(None)
                return
            self.releases = releases
            self._start()
            for key, area in self._area_waiting:
                self.ask_area_dates(key[0], key[1], area)
            self._area_waiting = []
            self.changed.emit()

        def failed(_error: Optional[ApiError]) -> None:
            self._finish(self._releases_request)
            self._releases_request = 0
            if attempt + 1 < WAYBACK_RELEASES_ATTEMPTS:
                self._load_releases(attempt + 1)
                return
            self._releases_failed = True
            for key, _area in self._area_waiting:
                self._area_failed.add(key)
            self._area_waiting = []
            self.changed.emit()
            self.areaDatesChanged.emit()

        self._releases_request = self._track(self.api.releases(done, failed))

    # ---------- chains ----------

    def _ask_tilemap(self, key: ChainKey, attempt: int, heard: bool) -> None:
        chain = self._chains.get(key)
        release = chain.asking if chain is not None else None
        if release is None:
            self._end_chain(key)
            return
        (longitude, latitude), zoom = key
        row, column = tile_of(longitude, latitude, zoom)

        def done(tilemap) -> None:
            if self._chains.get(key) is not chain:
                return
            self._finish(self._chain_requests.pop(key, 0))
            found = chain.answered(tilemap)
            if found is not None and zoom == search_zoom(zoom):
                self._ask_capture(found, key)         # its date at once, not at the end of the chain
            self._ask_tilemap(key, 0, False)

        def failed(error: ApiError) -> None:
            if self._chains.get(key) is not chain:
                return
            self._finish(self._chain_requests.pop(key, 0))
            answered = heard or error.status is not None
            if attempt + 1 < WAYBACK_TILEMAP_ATTEMPTS:
                self._ask_tilemap(key, attempt + 1, answered)
                return
            chain.failed(answered)
            self._ask_tilemap(key, 0, False)

        self._chain_requests[key] = self._track(self.api.tilemap(attempt, release.number, zoom, row, column,
                                                                 done, failed))

    @guarded
    def _chain_timed_out(self, key: ChainKey) -> None:
        chain = self._chains.get(key)
        if chain is not None and not chain.ended:
            chain.ended = True
            chain.unavailable = not chain.found     # what it found stands; nothing at all is Esri unavailable
            self._end_chain(key, abort=True)

    def _end_chain(self, key: ChainKey, abort: bool = False) -> None:
        request = self._chain_requests.pop(key, 0)
        if abort:
            self.api.abort(request)
            chain = self._chains.get(key)
            if chain is not None and not chain.ended:
                del self._chains[key]           # stopped half-way: the next search of this point starts again
        self._finish(request)
        timer = self._chain_timers.pop(key, None)
        if timer is not None:
            timer.stop()
            timer.deleteLater()
        self._heard()

    # ---------- capture dates at the point ----------

    def _ask_capture(self, release: Release, key: ChainKey) -> None:
        point, zoom = key
        capture_key = (release.number, point, zoom)
        if capture_key in self._captures or capture_key in self._capture_pending \
                or capture_key in self._capture_failed:
            return
        self._capture_pending.add(capture_key)

        def start(retries: int = WAYBACK_METADATA_RETRIES) -> None:
            request = [0]                           # set once sent; an answer can't come before that

            def done(answer) -> None:
                self._finish(request[0])
                try:
                    capture = read_capture(answer)
                except EsriError:
                    failed(None)
                    return
                self._captures[capture_key] = capture
                self._capture_pending.discard(capture_key)
                self._slot_free()

            def failed(_error: Optional[ApiError]) -> None:
                self._finish(request[0])
                if retries > 0 and not self._stopped:
                    start(retries - 1)              # the slot stays taken: a repeat answers fast
                    return
                self._capture_pending.discard(capture_key)
                self._capture_failed.add(capture_key)
                self._slot_free()

            request[0] = self._track(self.api.capture(release, zoom, point[0], point[1], done, failed))

        self._enqueue(False, start)

    # ---------- dates over the area ----------

    def ask_area_dates(self, release: int, zoom: int, area: dict) -> None:
        """The capture dates of a chosen image over the whole area (spec § The date sent with the run). It goes
        ahead of the queue: Run waits for it."""
        key = self._area_key(release, zoom, area)
        if key in self._area_dates or key in self._area_pending:
            return
        self._area_failed.discard(key)
        if self.releases is None:
            self._area_waiting.append((key, area))
            self._load_releases()
            return
        known = next((item for item in self.releases if item.number == release), None)
        if known is None:
            self._area_failed.add(key)
            self.areaDatesChanged.emit()
            return
        self._area_pending.add(key)

        def start(retries: int = WAYBACK_METADATA_RETRIES) -> None:
            request = [0]

            def done(answer) -> None:
                self._finish(request[0])
                try:
                    dates = date_shares(answer, area)
                except EsriError:
                    failed(None)
                    return
                self._area_dates[key] = dates
                self._area_pending.discard(key)
                self._slot_free(area=True)

            def failed(_error: Optional[ApiError]) -> None:
                self._finish(request[0])
                if retries > 0 and not self._stopped:
                    start(retries - 1)
                    return
                self._area_pending.discard(key)
                self._area_failed.add(key)
                self._slot_free(area=True)

            request[0] = self._track(self.api.area_captures(known, zoom, esri_rings(area), done, failed))

        self._enqueue(True, start)

    def area_dates(self, release: int, zoom: int, area: dict) -> Optional[List[AreaDate]]:
        """The dates of the image over the area, oldest first; None until they come (or when they failed)."""
        return self._area_dates.get(self._area_key(release, zoom, area))

    def area_dates_pending(self, release: int, zoom: int, area: dict) -> bool:
        key = self._area_key(release, zoom, area)
        return key in self._area_pending or any(waiting == key for waiting, _area in self._area_waiting)

    def area_dates_failed(self, release: int, zoom: int, area: dict) -> bool:
        return self._area_key(release, zoom, area) in self._area_failed

    def retry_area_dates(self) -> None:
        """Ask again for the dates that did not come; Run may wait for them again."""
        failed, self._area_failed = self._area_failed, set()
        self.areaDatesChanged.emit()
        for release, zoom, area in failed:
            self.ask_area_dates(release, zoom, json.loads(area))

    @staticmethod
    def _area_key(release: int, zoom: int, area: dict) -> AreaKey:
        return release, zoom, json.dumps(area, sort_keys=True, separators=(",", ":"))

    # ---------- the queue of metadata queries ----------

    def _enqueue(self, urgent: bool, start: Callable[[], None]) -> None:
        self._queue.append((urgent, start))
        self._pump()

    def _pump(self) -> None:
        while not self._stopped and self._active < WAYBACK_MAX_METADATA_REQUESTS and self._queue:
            at = next((i for i, (urgent, _start) in enumerate(self._queue) if urgent), 0)
            _urgent, start = self._queue.pop(at)
            self._active += 1
            start()

    def _slot_free(self, area: bool = False) -> None:
        self._active -= 1
        self._heard()
        (self.areaDatesChanged if area else self.changed).emit()
        self._pump()

    def _heard(self) -> None:
        """Esri answered (or a chain ended): the quiet wait starts again."""
        self._last_answer = self.now()
        self._quiet.start(WAYBACK_QUIET_MS)

    # ---------- requests ----------

    def _track(self, request: int) -> int:
        if request:
            self._requests.add(request)
        return request

    def _finish(self, request: int) -> None:
        self._requests.discard(request)

    def stop(self) -> None:
        """Unload: every request and timer ends, no callback runs."""
        self._stopped = True
        self._quiet.stop()
        for timer in self._chain_timers.values():
            timer.stop()
        self._chain_timers.clear()
        self._queue.clear()
        for request in list(self._requests):
            self.api.abort(request)
        self._requests.clear()


class _Ended:
    ended = True


_ENDED = _Ended()
