"""Sort orders of the projects window and of the processings list: what each sends to Mapflow. Pure Python.

Both lists are paged on the server, so a sort order is a request parameter (`sortBy`, `sortOrder` of
POST /projects/page and POST /projects/{id}/processings/v2/page), never a sort of the rows already loaded.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, List, Optional, Sequence, Tuple, TypeVar

NEWEST = "newest"
DEFAULT_SORT = NEWEST


@dataclass(frozen=True)
class SortOrder:
    key: str                # the menu item's id (the order is not stored: spec/003)
    label: str              # the menu item
    sort_by: str            # Mapflow's sortBy
    sort_order: str         # ASC | DESC

    @property
    def body(self) -> dict:
        return {"sortBy": self.sort_by, "sortOrder": self.sort_order}


PROJECT_SORTS: Tuple[SortOrder, ...] = (
    SortOrder(NEWEST, "Newest first", "CREATED", "DESC"),
    SortOrder("oldest", "Oldest first", "CREATED", "ASC"),
    SortOrder("updated", "Recently updated", "UPDATED", "DESC"),
    SortOrder("name", "Name A–Z", "NAME", "ASC"),
)

PROCESSING_SORTS: Tuple[SortOrder, ...] = (
    SortOrder(NEWEST, "Newest first", "CREATED", "DESC"),
    SortOrder("oldest", "Oldest first", "CREATED", "ASC"),
    SortOrder("name", "Name A–Z", "NAME", "ASC"),
)

# My imagery collections (GET rasters/mosaic/page): `sort` and `order` query parameters, in Mapflow's own words
MOSAIC_SORTS: Tuple[SortOrder, ...] = (
    SortOrder(NEWEST, "Newest first", "created_at", "desc"),
    SortOrder("oldest", "Oldest first", "created_at", "asc"),
    SortOrder("name", "Name A–Z", "name", "asc"),
    SortOrder("largest", "Largest first", "size_in_bytes", "desc"),
)


def find(orders: Sequence[SortOrder], key: Optional[str]) -> SortOrder:
    """The order with this key; an unknown or missing key is the default, newest first."""
    return next((o for o in orders if o.key == key), orders[0])


T = TypeVar("T")
_OLDEST = datetime.min.replace(tzinfo=timezone.utc)


def _when(value: Optional[datetime]) -> datetime:
    if value is None:
        return _OLDEST
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def arrange(items: List[T], order: SortOrder, created: Callable[[T], Optional[datetime]],
            updated: Callable[[T], Optional[datetime]], name: Callable[[T], str]) -> List[T]:
    """Rows held here and not paged (the pinned projects), in the order the server applies to the rest.
    A row without a date goes last whichever way the dates run."""
    if order.sort_by == "NAME":
        return sorted(items, key=lambda i: (name(i) or "").casefold(), reverse=order.sort_order == "DESC")
    pick = updated if order.sort_by == "UPDATED" else created
    dated = [i for i in items if pick(i) is not None]
    undated = [i for i in items if pick(i) is None]
    return sorted(dated, key=lambda i: _when(pick(i)), reverse=order.sort_order == "DESC") + undated
