"""The area's side of the Esri Wayback search (spec/002_G): the point where dates are searched, the parts of the area,
and how much of the area each capture date covers. Geometry in WGS84, as the area is kept."""
from __future__ import annotations

from typing import Any, List, Optional, Tuple

from qgis.core import QgsGeometry, QgsPointXY

from ..core.wayback import AreaDate, area_dates, footprints
from .aoi import _calculator, _parts, _polygons, _unusable, geometry_from_geojson, union_parts


def search_point(area: dict) -> Optional[Tuple[float, float]]:
    """(longitude, latitude) inside the area, rounded to 6 decimals; None for an unusable area."""
    geometry = geometry_from_geojson(area)
    if geometry is None:
        return None
    point = geometry.pointOnSurface()
    if _unusable(point):
        return None
    at = point.asPoint()
    return round(at.x(), 6), round(at.y(), 6)


def part_bboxes(area: dict) -> List[Tuple[float, float, float, float]]:
    """(west, south, east, north) of each part of the area."""
    geometry = geometry_from_geojson(area)
    if geometry is None:
        return []
    return [(box.xMinimum(), box.yMinimum(), box.xMaximum(), box.yMaximum())
            for box in (part.boundingBox() for part in _parts(geometry))]


def date_shares(answer: Any, area: dict) -> List[AreaDate]:
    """The capture dates of the area query's answer, with the share of the area each covers. EsriError: Esri
    answered with an error."""
    found = footprints(answer)                  # first: Esri's error is raised before the area is looked at
    geometry = geometry_from_geojson(area)
    if geometry is None:
        return []
    geometry = union_parts(geometry)
    calculator = _calculator()
    total = calculator.measureArea(geometry)
    pieces = []
    for day, rings in found:
        inside = 0.0
        for ring, outer in rings:
            ring_geometry = QgsGeometry.fromPolygonXY([[QgsPointXY(x, y) for x, y, *_ in ring]])
            if not ring_geometry.isGeosValid():
                ring_geometry = ring_geometry.makeValid()
            part = ring_geometry.intersection(geometry)
            part = None if _unusable(part) else _polygons(part)
            measured = calculator.measureArea(part) if part is not None else 0.0
            inside += measured if outer else -measured
        pieces.append((day, inside))
    return area_dates(pieces, total)
