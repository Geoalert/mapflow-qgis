"""Numbers and dates the way the UI shows them. Pure Python."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional


def km2(value: float) -> str:
    if value >= 100:
        return f"{value:,.0f} km²"
    if value >= 0.1:
        return f"{value:,.2f} km²"
    return f"{value:,.3f} km²"


def credits(value: Optional[int]) -> str:
    return "—" if value is None else f"{value:,}"


def rate(value: float) -> str:
    """A price per km², rounded for reading. Mapflow derives imagery prices from tile counts, so they
    arrive as 2.1309329194574795 or 39.9999999999671: shown as 2.1 and 40."""
    if 0 < value < 0.01:
        return "<0.01"
    if value >= 10:
        text = f"{value:,.0f}"
    elif value >= 1:
        text = f"{value:.1f}"
    else:
        text = f"{value:.2f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def per_km2(value: float) -> str:
    return f"{rate(value)} cr/km²"


def when(moment: Optional[datetime], now: Optional[datetime] = None) -> str:
    if moment is None:
        return ""
    now = now or datetime.now(timezone.utc)
    local = moment.astimezone()
    days = (now.astimezone().date() - local.date()).days
    if days == 0:
        minutes = int((now - moment).total_seconds() // 60)
        if minutes < 1:
            return "just now"
        if minutes < 60:
            return f"{minutes} min ago"
        return f"today {local:%H:%M}"
    if days == 1:
        return f"yesterday {local:%H:%M}"
    if local.year == now.year:
        return f"{local.day} {local:%b}"
    return f"{local.day} {local:%b %Y}"


def size(num_bytes: int) -> str:
    value = abs(float(num_bytes))
    sign = "-" if num_bytes < 0 else ""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            precision = 0 if unit in ("B", "KB") else 1
            return f"{sign}{value:,.{precision}f} {unit}"
        value /= 1024
    return f"{num_bytes} B"


def size_limit(num_bytes: int) -> str:
    """A size limit as people say it: "2 GB", not "2.0 GB"."""
    return size(num_bytes).replace(".0 ", " ")


def cost_lines_by_source(titles: List[str], details) -> List[str]:
    """The cost of a processing with several sources, one line per source in index order (0 for a source the
    answer does not list), then the processing itself. `details` is a `CostDetails`."""
    lines = [f"{title}: {details.data_cost_by_source.get(index, 0):,} credits" for index, title in enumerate(titles)]
    lines.append(f"Processing: {details.processing_cost:,} credits")
    return lines
