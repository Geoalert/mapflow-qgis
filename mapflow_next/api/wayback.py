"""Requests to Esri Wayback's hosts and to Mapflow Web's relay of its metadata (spec/002_G § The hosts). None of them
is the Mapflow API: no request carries Mapflow credentials."""
from __future__ import annotations

from typing import Any, Callable, List, Optional
from urllib.parse import urlencode

from ..config import WAYBACK_METADATA_TIMEOUT_S, WAYBACK_RELEASES_TIMEOUT_S, WAYBACK_TILEMAP_TIMEOUT_S
from ..core.wayback import (RELEASES_URL, TILEMAP_HOSTS, Release, area_query, metadata_url, parse_releases,
                            point_query, tilemap_url)
from .http import ApiError, Http

OnError = Callable[[ApiError], None]


class WaybackApi:
    def __init__(self, http: Http, relay: str):
        self.http = http
        self.relay = relay              # Config.wayback_relay_url

    def releases(self, on_done: Callable[[List[Release]], None], on_error: OnError) -> int:
        return self.http.get(RELEASES_URL, on_success=lambda xml: on_done(parse_releases(xml or "")),
                             on_error=on_error, parse="text", timeout=WAYBACK_RELEASES_TIMEOUT_S, authorize=False)

    def tilemap(self, attempt: int, release: int, zoom: int, row: int, column: int,
                on_done: Callable[[Any], None], on_error: OnError) -> int:
        """Try `attempt` (0, 1, …) goes to the host of that turn: a new connection instead of the stalled one."""
        host = TILEMAP_HOSTS[attempt % len(TILEMAP_HOSTS)]
        return self.http.get(tilemap_url(host, release, zoom, row, column), on_success=on_done, on_error=on_error,
                             timeout=WAYBACK_TILEMAP_TIMEOUT_S, authorize=False)

    def capture(self, release: Release, zoom: int, longitude: float, latitude: float,
                on_done: Callable[[Any], None], on_error: OnError) -> int:
        url = f"{metadata_url(self.relay, release, zoom)}?{urlencode(point_query(longitude, latitude))}"
        return self.http.get(url, on_success=on_done, on_error=on_error, timeout=WAYBACK_METADATA_TIMEOUT_S,
                             authorize=False)

    def area_captures(self, release: Release, zoom: int, rings: List[Any],
                      on_done: Callable[[Any], None], on_error: OnError) -> int:
        """A form, not JSON: a long area does not run into the length of an address."""
        return self.http.post(metadata_url(self.relay, release, zoom), form=area_query(rings), on_success=on_done,
                              on_error=on_error, timeout=WAYBACK_METADATA_TIMEOUT_S, authorize=False)

    def abort(self, request_id: Optional[int]) -> None:
        if request_id:
            self.http.abort(request_id)
