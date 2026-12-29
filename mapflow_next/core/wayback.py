"""Esri Wayback: the release list, the images at a point of the area and their capture dates, the date sent with a
run (spec/002_G_esri_wayback.md). Pure Python: `services/wayback.py` makes the requests and keeps the time,
`qgis_bridge/wayback.py` measures the area."""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

ESRI_WAYBACK = "esri_wayback"       # the provider name Mapflow takes in `imagerySearch`

_SERVICE = "https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery"
# The release list. Not Esri's `waybackconfig.json` on S3: S3 is blocked from most Russian networks, this host is not
RELEASES_URL = f"{_SERVICE}/WMTS/1.0.0/WMTSCapabilities.xml"
# The tiles of a release, for QGIS: the row `{y}` comes before the column `{x}`
TILE_URL = f"{_SERVICE}/WMTS/1.0.0/default028mm/MapServer/tile/{{release}}/{{z}}/{{y}}/{{x}}"
# A tilemap request is tried on each of these in turn: a stalled connection to one, and a new one to the next
TILEMAP_HOSTS = ("wayback", "wayback-a", "wayback-b")

# Two releases in a row without any answer from Esri, before Esri answered anything: it is down
SILENT_RELEASES = 2
FALLBACK_ZOOM = 18                  # the model recommends no zoom
MAX_SEARCH_ZOOM = 17                # Esri's older images have no z18 (5 of 6 test points)
FAR_KM = 10                         # a part of the area farther than this from the search point is another place
MIN_SHARE = 0.001                   # less of the area than this is a touch of its edge, not a part of it

_MAX_METADATA_ZOOM, _MIN_METADATA_ZOOM = 23, 10
_EARTH_RADIUS_KM = 6371.0088


class EsriError(Exception):
    """Esri answered, with an error in its own format (HTTP 200 and `{"error": …}`)."""


@dataclass(frozen=True)
class Release:
    number: int
    released: str                   # YYYY-MM-DD, the day Esri published it
    metadata_service: str           # World_Imagery_Metadata_2018_r08: where its capture dates are

    @property
    def tile_url(self) -> str:
        return TILE_URL.replace("{release}", str(self.number))


_LAYER = re.compile(r"<Layer>(.*?)</Layer>", re.S)
_TITLE = re.compile(r"<ows:Title>([^<]*)</ows:Title>")
_IDENTIFIER = re.compile(r"<ows:Identifier>WB_(\d{4})_R(\d+)</ows:Identifier>")
_RESOURCE = re.compile(r"/MapServer/tile/(\d+)/")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def parse_releases(xml: str) -> List[Release]:
    """The releases of `WMTSCapabilities.xml`, newest first. A layer without a release date, an identifier or a
    release number is left out. A title reads "World Imagery (Wayback 2018-06-27)"; the identifier `WB_2018_R08`
    names the metadata service `World_Imagery_Metadata_2018_r08`."""
    releases = []
    for layer in _LAYER.findall(xml or ""):
        title, identifier, resource = _TITLE.search(layer), _IDENTIFIER.search(layer), _RESOURCE.search(layer)
        day = _DAY.search(title.group(1)) if title else None
        if not (day and identifier and resource):
            continue
        year, index = identifier.groups()
        releases.append(Release(int(resource.group(1)), day.group(0), f"World_Imagery_Metadata_{year}_r{index}"))
    return sorted(releases, key=lambda release: release.released, reverse=True)


def tile_of(longitude: float, latitude: float, zoom: int) -> Tuple[int, int]:
    """(row, column) of the Web Mercator tile with the point."""
    n = 2 ** zoom
    column = math.floor((longitude + 180) / 360 * n)
    rad = math.radians(latitude)
    row = math.floor((1 - math.log(math.tan(rad) + 1 / math.cos(rad)) / math.pi) / 2 * n)
    return row, column


def tilemap_url(host: str, release: int, zoom: int, row: int, column: int) -> str:
    return f"https://{host}.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tilemap/" \
           f"{release}/{zoom}/{row}/{column}"


def metadata_layer(zoom: int) -> int:
    """The metadata service's layer for a zoom: 0 for z23, 13 for z10 and coarser."""
    return min(_MAX_METADATA_ZOOM - zoom, _MAX_METADATA_ZOOM - _MIN_METADATA_ZOOM)


def metadata_url(relay: str, release: Release, zoom: int) -> str:
    """The query of a release's capture dates, through Mapflow's relay, which takes Esri's own path."""
    return f"{relay.rstrip('/')}/{release.metadata_service}/MapServer/{metadata_layer(zoom)}/query"


def point_query(longitude: float, latitude: float) -> Dict[str, str]:
    """The capture date at a point, as `@esri/wayback-core` asks for it (`getMetadata`)."""
    point = f'{{"spatialReference":{{"wkid":4326}},"x":{longitude},"y":{latitude}}}'
    return {"f": "json", "where": "1=1", "outFields": "SRC_DATE2,NICE_DESC,SRC_DESC,SAMP_RES,SRC_ACC",
            "geometry": point, "returnGeometry": "false", "geometryType": "esriGeometryPoint",
            "spatialRel": "esriSpatialRelIntersects"}


def area_query(rings: List[Any]) -> Dict[str, str]:
    """The capture dates over the area, with their footprints. Simplified on Esri's side (~5 m): whole footprints
    weigh 1.2 MB per km², simplified 170 KB."""
    return {"f": "json", "where": "1=1", "outFields": "SRC_DATE2", "returnGeometry": "true", "outSR": "4326",
            "maxAllowableOffset": "0.00005", "geometryPrecision": "6", "geometryType": "esriGeometryPolygon",
            "spatialRel": "esriSpatialRelIntersects", "inSR": "4326",
            "geometry": json.dumps({"rings": rings}, separators=(",", ":"))}


def esri_rings(geometry: dict) -> List[Any]:
    """The rings of a GeoJSON Polygon or MultiPolygon, as Esri's `rings` take them: every ring of every part."""
    if geometry.get("type") == "Polygon":
        return list(geometry.get("coordinates") or [])
    if geometry.get("type") == "MultiPolygon":
        return [ring for part in geometry.get("coordinates") or [] for ring in part]
    return []


def day_text(day: Optional[str]) -> str:
    """YYYY-MM-DD → "14 Oct 2013", as the form and the card name a capture date; "" for no date."""
    try:
        when = datetime.strptime(day or "", "%Y-%m-%d")
    except ValueError:
        return ""
    return f"{when.day} {when:%b %Y}"


def capture_date(milliseconds: float) -> str:
    """`SRC_DATE2` (milliseconds UTC) → YYYY-MM-DD. Not `fromtimestamp`: Windows refuses the dates before 1970."""
    return (datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=milliseconds)).date().isoformat()


def _checked(answer: Any) -> dict:
    if not isinstance(answer, dict):
        raise EsriError("Esri answered with something other than JSON")
    if answer.get("error"):
        error = answer["error"]
        raise EsriError(str(error.get("message") or error) if isinstance(error, dict) else str(error))
    return answer


@dataclass(frozen=True)
class Capture:
    """What the metadata says of a release at the search point."""
    date: str                       # YYYY-MM-DD
    resolution: Optional[float]     # metres per pixel
    provider: str


def read_capture(answer: Any) -> Optional[Capture]:
    """The point query's answer; None: the release has no metadata there. EsriError: Esri's error."""
    features = _checked(answer).get("features") or []
    first = features[0] if features and isinstance(features[0], dict) else {}
    attributes = first.get("attributes") or {}
    when = attributes.get("SRC_DATE2")
    if not isinstance(when, (int, float)):
        return None
    resolution = attributes.get("SAMP_RES")
    return Capture(capture_date(when), float(resolution) if isinstance(resolution, (int, float)) else None,
                   str(attributes.get("NICE_DESC") or ""))


def footprints(answer: Any) -> List[Tuple[str, List[Tuple[List[Any], bool]]]]:
    """The area query's answer: (date, [(ring, outer)]) per footprint. Esri's outer rings run clockwise, its holes
    the other way. A ring of fewer than 4 points is no ring."""
    found = []
    for feature in _checked(answer).get("features") or []:
        if not isinstance(feature, dict):
            continue
        when = (feature.get("attributes") or {}).get("SRC_DATE2")
        if not isinstance(when, (int, float)):
            continue
        rings = ((feature.get("geometry") or {}).get("rings")) or []
        found.append((capture_date(when), [(ring, _signed_area(ring) < 0) for ring in rings if len(ring) >= 4]))
    return found


def _signed_area(ring: Sequence[Sequence[float]]) -> float:
    return sum(x1 * y2 - x2 * y1 for (x1, y1, *_), (x2, y2, *_) in zip(ring, list(ring[1:]) + [ring[0]]))


class Chain:
    """The releases in which the image at one tile changed, newest first (spec § Finding the images, 2). It asks one
    release at a time: `asking`, then `answered` or `failed` for it. The tries on each host and the timeouts are the
    service's."""

    def __init__(self, releases: Sequence[Release]):
        self._releases = list(releases)
        self._index_of = {release.number: i for i, release in enumerate(self._releases)}
        self._index = 0
        self._by_size: Dict[int, int] = {}     # tile size → its place in `found`: one image
        self.found: List[Release] = []
        self.failures = 0
        self.heard = False                     # Esri answered something, if only an error
        self.ended = not self._releases
        self.unavailable = False               # it ended because Esri never answered

    @property
    def asking(self) -> Optional[Release]:
        return None if self.ended else self._releases[self._index]

    def answered(self, tilemap: Any) -> Optional[Release]:
        """The tilemap of `asking`. Returns the release where the tile last changed, None when the tile is gone and
        the chain ends. Of the releases with a tile of one size, the same image, the oldest is kept."""
        self.heard = True
        tilemap = tilemap if isinstance(tilemap, dict) else {}
        if not (tilemap.get("data") or [0])[0]:
            self.ended = True
            return None
        select = tilemap.get("select") or []
        try:
            changed = int(select[0]) if select else self._releases[self._index].number
        except (TypeError, ValueError):
            changed = self._releases[self._index].number
        at = self._index_of.get(changed, self._index)
        release = self._releases[at]
        size = (tilemap.get("size") or [0])[0] or 0
        same = self._by_size.get(size) if size else None
        if same is not None:
            self.found[same] = release
        else:
            if size:
                self._by_size[size] = len(self.found)
            self.found.append(release)
        self._index = max(at + 1, self._index + 1)
        self.ended = self._index >= len(self._releases)
        return release

    def failed(self, heard: bool) -> None:
        """Every try at `asking` failed. `heard`: Esri answered one of them, with an error status. A release that
        never answers is skipped: the next one points at the same image or an older one."""
        self.heard = self.heard or heard
        self.failures += 1
        if not self.heard and self.failures >= SILENT_RELEASES:
            self.ended = self.unavailable = True
            return
        self._index += 1
        self.ended = self._index >= len(self._releases)

    @property
    def failed_all(self) -> bool:
        """It ended with nothing found and a failure on the way: Esri is unavailable, not "no images"."""
        return self.ended and not self.found and self.failures > 0


@dataclass(frozen=True)
class WaybackImage:
    release: int
    captured: str                   # YYYY-MM-DD at the search point
    resolution: Optional[float]     # metres per pixel
    provider: str
    zoom: int                       # the zoom the model gets it on
    less_detail: bool               # the model's zoom has no such image: it goes on the search zoom


def images_of(found: Sequence[Release], captures: Dict[int, Optional[Capture]], detailed: Optional[Set[int]],
              zoom: int, search: int) -> List[WaybackImage]:
    """One image per capture date, newest first. `found`: the chain at the search zoom; `captures`: the dates known
    so far, by release; `detailed`: the releases the chain at the model's zoom found (None: not known yet, nothing is
    marked). Releases of one date are one image, the newest of them; when only an older one is on the model's zoom,
    that one goes, on the model's zoom."""
    by_date: Dict[str, WaybackImage] = {}
    for release in found:
        capture = captures.get(release.number)
        if capture is None:
            continue
        full = detailed is None or release.number in detailed
        known = by_date.get(capture.date)
        if known is None:
            by_date[capture.date] = WaybackImage(release.number, capture.date, capture.resolution, capture.provider,
                                                 zoom if full else search, not full)
        elif known.less_detail and full:
            by_date[capture.date] = replace(known, release=release.number, zoom=zoom, less_detail=False)
    return sorted(by_date.values(), key=lambda image: image.captured, reverse=True)


def model_zoom(requirements: Any) -> int:
    """The zoom the model gets Wayback images on: `requirements › sources › xyz › recommended › max_zoom`, else 18,
    within `required`. Models with only a required range ("General change detection 14zoom": 14–15) failed on 18."""
    sources = requirements.get("sources") if isinstance(requirements, dict) else None
    xyz = sources.get("xyz") if isinstance(sources, dict) else None
    xyz = xyz if isinstance(xyz, dict) else {}
    recommended = xyz.get("recommended") if isinstance(xyz.get("recommended"), dict) else {}
    required = xyz.get("required") if isinstance(xyz.get("required"), dict) else {}
    zoom = _int(recommended.get("max_zoom"), FALLBACK_ZOOM)
    low, high = _int(required.get("min_zoom"), zoom), _int(required.get("max_zoom"), zoom)
    return min(max(zoom, low), high)


def search_zoom(zoom: int) -> int:
    return min(zoom, MAX_SEARCH_ZOOM)


def _int(value: Any, default: int) -> int:
    try:
        return int(value) if value is not None else default
    except (TypeError, ValueError):
        return default


def far_parts(longitude: float, latitude: float,
              bboxes: Sequence[Tuple[float, float, float, float]]) -> Optional[Tuple[int, int]]:
    """(the part with the search point, km to the farthest part) when a part of the area is more than FAR_KM away
    (spec § One place); None when all parts are one place. `bboxes`: (west, south, east, north) of each part. The
    distance goes from the point to the nearest point of the part's bounding box."""
    if len(bboxes) < 2:
        return None
    distances = [_km(longitude, latitude, min(max(longitude, west), east), min(max(latitude, south), north))
                 for west, south, east, north in bboxes]
    farthest = max(distances)
    if farthest <= FAR_KM:
        return None
    return distances.index(min(distances)), round(farthest)


def _km(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """Great-circle distance, as turf's `distance` measures it."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * _EARTH_RADIUS_KM * math.atan2(math.sqrt(a), math.sqrt(1 - a))


@dataclass(frozen=True)
class AreaDate:
    date: str                       # YYYY-MM-DD
    share: float                    # of the area, 0–1


def area_dates(pieces: Iterable[Tuple[str, float]], total: float) -> List[AreaDate]:
    """(date, area inside the area) per footprint → each date's share of the area, oldest first."""
    by_date: Dict[str, float] = {}
    for day, inside in pieces:
        by_date[day] = by_date.get(day, 0.0) + inside
    return sorted((AreaDate(day, min(max(inside / total, 0.0), 1.0) if total > 0 else 0.0)
                   for day, inside in by_date.items()), key=lambda item: item.date)


def visible(dates: Optional[Sequence[AreaDate]]) -> List[AreaDate]:
    """The dates of a noticeable part of the area."""
    return [item for item in dates or [] if item.share >= MIN_SHARE]


def pair_dates(older: Optional[Sequence[AreaDate]],
               newer: Optional[Sequence[AreaDate]]) -> Tuple[Optional[str], Optional[str]]:
    """Change detection: the earliest date of the older image, the latest of the newer. Every real change then lies
    between them (decision of 14 Dec 2026)."""
    older, newer = visible(older), visible(newer)
    return (older[0].date if older else None), (newer[-1].date if newer else None)


def single_date(dates: Optional[Sequence[AreaDate]]) -> Optional[str]:
    """One image: its date when the area has one; with several, none (Fibery #9491)."""
    shown = visible(dates)
    return shown[0].date if len(shown) == 1 else None


def default_pair(images: Sequence[WaybackImage]) -> Optional[Tuple[WaybackImage, WaybackImage]]:
    """(older, newer): the newest image, and the oldest one in full detail, else the oldest. None: fewer than two."""
    if len(images) < 2:
        return None
    ordered = sorted(images, key=lambda image: image.captured)
    newer = ordered[-1]
    older = next((image for image in ordered if not image.less_detail and image is not newer), ordered[0])
    return older, newer


def default_single(images: Sequence[WaybackImage]) -> Optional[WaybackImage]:
    """The newest image in full detail, else the newest."""
    ordered = sorted(images, key=lambda image: image.captured, reverse=True)
    return next((image for image in ordered if not image.less_detail), ordered[0] if ordered else None)


def same_zoom(pair: Sequence[WaybackImage]) -> List[WaybackImage]:
    """Both images on the lower of their zooms: at different zooms, a difference in detail comes out as changes."""
    zoom = min(image.zoom for image in pair)
    return [image if image.zoom == zoom else replace(image, zoom=zoom) for image in pair]


def source_params(image: WaybackImage, acquisition_date: Optional[str] = None) -> dict:
    """What Mapflow takes for one Wayback image (spec § The source)."""
    params: Dict[str, Any] = {"dataProvider": ESRI_WAYBACK, "imageIds": [str(image.release)], "zoom": image.zoom}
    if acquisition_date:
        params["acquisitionDate"] = acquisition_date
    return {"imagerySearch": params}
