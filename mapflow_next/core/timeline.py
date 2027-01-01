"""The timeline of capture dates over the map (spec/002_G § Change detection): where a date sits on the scale, which
labels fit, and the pair of dates after a click, a drag or a step. Pure Python; `ui/wayback_timeline.py` draws it.
A date is its key, YYYY-MM-DD, as in `WaybackImage.captured`; a pair is always (older, newer)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .wayback import WaybackImage, default_pair

MAX_YEARS = 16                  # year labels at most
OLDER, NEWER = 0, 1             # the sides of a pair


def day_number(day: Optional[str]) -> Optional[int]:
    """Days since year 1; None for no date: an image of Run again may come without one."""
    try:
        return date.fromisoformat(day or "").toordinal()
    except ValueError:
        return None


def month_text(day: str) -> str:
    """YYYY-MM-DD → "Oct 2013", the short label of a date that is not chosen."""
    return f"{date.fromisoformat(day):%b %Y}"


@dataclass(frozen=True)
class Scale:
    """Whole years: from January 1 of the first date's year to January 1 after the last one's."""
    first_year: int
    end_year: int

    @property
    def _bounds(self) -> Tuple[int, int]:
        return date(self.first_year, 1, 1).toordinal(), date(self.end_year, 1, 1).toordinal()

    def share(self, number: float) -> float:
        """Where a day is on the scale, 0–1."""
        start, end = self._bounds
        return min(max((number - start) / (end - start), 0.0), 1.0)

    def number_at(self, share: float) -> float:
        """The day at a place on the scale, as a number of days."""
        start, end = self._bounds
        return start + min(max(share, 0.0), 1.0) * (end - start)

    def years(self, width: float, room: float) -> List[Tuple[int, float]]:
        """(year, its share) for the labels under a scale `width` px wide: every year, or every 2nd, 5th… so that
        each has `room` px and there are at most MAX_YEARS."""
        count = self.end_year - self.first_year
        for step in (1, 2, 5, 10, 20, 50, 100):
            years = range(self.first_year, self.end_year, step)
            if step >= count or (len(years) <= MAX_YEARS and width * step / count >= room):
                break
        return [(year, self.share(date(year, 1, 1).toordinal())) for year in years]


def scale_of(days: Iterable[str], today: Optional[date] = None) -> Scale:
    """The scale of the dates; with none yet, the years of Esri Wayback's archive: 2014 till now."""
    years = [date.fromisoformat(day).year for day in days if day_number(day) is not None]
    if not years:
        return Scale(2014, (today or date.today()).year + 1)
    return Scale(min(years), max(years) + 1)


def fit_labels(labels: Sequence[Tuple[float, float, bool]], width: float,
               gap: float = 6) -> Dict[int, Tuple[int, float]]:
    """Which labels fit in the two rows, above (0) and below (1) the line. `labels`: (x of its dot, its width,
    whether its date is chosen), in the order of time. Returns index → (row, left edge). The chosen dates go first,
    so both always fit; the others alternate between the rows, and one with no room in either is left out."""
    taken: List[List[Tuple[float, float]]] = [[], []]
    placed = {}
    for index in sorted(range(len(labels)), key=lambda i: not labels[i][2]):
        x, size, _chosen = labels[index]
        left = min(max(x - size / 2, 0.0), max(width - size, 0.0))
        for row in (index % 2, 1 - index % 2):
            if all(left >= end + gap or left + size + gap <= start for start, end in taken[row]):
                taken[row].append((left, left + size))
                placed[index] = (row, left)
                break
    return placed


def _allowed(days: Iterable[str], side: int, other: Optional[str]) -> List[str]:
    """The dates this side of the pair can take, oldest first: they never reach the other one."""
    known = sorted({day for day in days if day_number(day) is not None})
    if not other:
        return known
    return [day for day in known if (day < other if side == OLDER else day > other)]


def nearest(days: Iterable[str], number: float, side: int, other: Optional[str]) -> Optional[str]:
    """The date nearest to a place on the scale that this side can take: where a dragged date goes."""
    return min(_allowed(days, side, other), key=lambda day: abs(day_number(day) - number), default=None)


def neighbour(days: Iterable[str], day: str, step: int, side: int, other: Optional[str]) -> Optional[str]:
    """The date before (`step` -1) or after (1) `day` that this side can take; None at the end."""
    allowed = _allowed(days, side, other)
    if step < 0:
        return next((item for item in reversed(allowed) if item < day), None)
    return next((item for item in allowed if item > day), None)


def after_click(picked: Sequence[str], day: str) -> Optional[Tuple[str, ...]]:
    """The dates after a click on one: it replaces the nearer of two (the newer one when both are as near), joins a
    single one, or is the first. None: it is chosen already, and a click never clears a date."""
    if day in picked:
        return None
    if len(picked) < 2:
        return tuple(sorted((*picked, day)))
    older, newer = sorted(picked)
    at = day_number(day)
    if abs(at - day_number(older)) < abs(at - day_number(newer)):
        return day, newer
    return older, day


def partner(images: Sequence[WaybackImage], day: str, side: int) -> Optional[WaybackImage]:
    """The image that goes with a date chosen before the search was over, for the other `side`: the default one of
    that side, or the other default when that is the chosen date itself. None: there is no other image."""
    pair = default_pair(images)
    if pair is None:
        return None
    return next((image for image in (pair[side], pair[1 - side]) if image.captured != day), None)
