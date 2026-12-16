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
