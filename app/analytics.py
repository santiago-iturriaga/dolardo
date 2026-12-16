"""Daily aggregation and trend metrics for exchange-rate history."""

from __future__ import annotations

import statistics
from datetime import datetime
from zoneinfo import ZoneInfo


def aggregate_daily(rows: list[dict], tz: ZoneInfo) -> list[dict]:
    """Group rows by local calendar day.

    Each point keeps the latest snapshot of the day and the intraday min/max
    for both buy and sell rates.
    """
    days: dict[str, dict] = {}
    for row in rows:
        day = datetime.fromtimestamp(row["fetched_at"], tz).date().isoformat()
        entry = days.get(day)
        if entry is None:
            entry = {
                "date": day,
                "buy": row["buy"],
                "sell": row["sell"],
                "min_buy": row["buy"],
                "max_buy": row["buy"],
                "min_sell": row["sell"],
                "max_sell": row["sell"],
                "count": 0,
                "fetched_at": row["fetched_at"],
            }
            days[day] = entry
        else:
            entry["buy"] = row["buy"]
            entry["sell"] = row["sell"]
            entry["min_buy"] = min(entry["min_buy"], row["buy"])
            entry["max_buy"] = max(entry["max_buy"], row["buy"])
            entry["min_sell"] = min(entry["min_sell"], row["sell"])
            entry["max_sell"] = max(entry["max_sell"], row["sell"])
            entry["fetched_at"] = row["fetched_at"]
        entry["count"] += 1
    return [days[day] for day in sorted(days)]


def accumulated_trend(points: list[tuple[float, int]]) -> dict:
    """Accumulate consecutive same-direction changes in a distinct-value series.

    ``points`` are distinct sequential ``(value, fetched_at)`` pairs, oldest
    first. Flat/repeated polls must already be removed. The base is the value
    at the last trend reversal, so the change covers the whole current run.
    """
    if not points:
        return {"direction": "flat", "base": None, "base_at": None, "change": 0.0, "change_pct": 0.0}
    latest_value, latest_at = points[-1]
    if len(points) < 2:
        return {
            "direction": "flat",
            "base": latest_value,
            "base_at": latest_at,
            "change": 0.0,
            "change_pct": 0.0,
        }
    delta = points[-1][0] - points[-2][0]
    if abs(delta) < 1e-12:
        return {
            "direction": "flat",
            "base": latest_value,
            "base_at": latest_at,
            "change": 0.0,
            "change_pct": 0.0,
        }
    direction = 1 if delta > 0 else -1
    idx = len(points) - 2
    while idx > 0:
        prev_delta = points[idx][0] - points[idx - 1][0]
        same_direction = (prev_delta > 0 and direction > 0) or (prev_delta < 0 and direction < 0)
        if not same_direction:
            break
        idx -= 1
    base_value, base_at = points[idx]
    change = latest_value - base_value
    return {
        "direction": "up" if direction > 0 else "down",
        "base": base_value,
        "base_at": base_at,
        "change": change,
        "change_pct": (change / base_value * 100) if base_value else 0.0,
    }


def _series_metrics(values: list[float]) -> dict | None:
    if not values:
        return None
    start = values[0]
    end = values[-1]
    change = end - start
    change_pct = (change / start * 100) if start else 0.0
    return {
        "start": start,
        "end": end,
        "change": change,
        "change_pct": change_pct,
        "min": min(values),
        "max": max(values),
        "avg": sum(values) / len(values),
        "median": statistics.median(values),
    }


def daily_metrics(points: list[dict]) -> dict:
    """Trend metrics over the daily-latest buy/sell series."""
    return {
        "days": len(points),
        "buy": _series_metrics([point["buy"] for point in points]),
        "sell": _series_metrics([point["sell"] for point in points]),
    }
