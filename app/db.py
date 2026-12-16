"""SQLite storage for BROU rates."""

from __future__ import annotations

import os
import sqlite3
import time

from .analytics import accumulated_trend

SCHEMA = """
CREATE TABLE IF NOT EXISTS rates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    currency TEXT NOT NULL,
    buy REAL NOT NULL,
    sell REAL NOT NULL,
    fetched_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS rates_currency_ts ON rates(currency, fetched_at);
"""


class Database:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with self.connect() as conn:
            conn.executescript(SCHEMA)

    def connect(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def add(self, rates: list[dict], fetched_at: int | None = None) -> None:
        ts = int(time.time()) if fetched_at is None else fetched_at
        with self.connect() as conn:
            conn.executemany(
                "INSERT INTO rates (currency, buy, sell, fetched_at) VALUES (?, ?, ?, ?)",
                [(r["currency"], r["buy"], r["sell"], ts) for r in rates],
            )

    def latest(self) -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT r.currency, r.buy, r.sell, r.fetched_at
                FROM rates r
                JOIN (
                    SELECT currency, MAX(fetched_at) AS ts FROM rates GROUP BY currency
                ) m ON m.currency = r.currency AND m.ts = r.fetched_at
                GROUP BY r.currency
                ORDER BY r.currency
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def latest_with_previous(self, currencies: list[str]) -> list[dict]:
        """Latest quote per currency plus the base of its current trend run."""
        results = []
        with self.connect() as conn:
            for currency in currencies:
                rows = conn.execute(
                    "SELECT buy, sell, fetched_at FROM rates "
                    "WHERE currency = ? ORDER BY fetched_at, id",
                    (currency,),
                ).fetchall()
                if not rows:
                    continue
                latest = rows[-1]

                def distinct_points(field: str) -> list[tuple[float, int]]:
                    points: list[tuple[float, int]] = []
                    for row in rows:
                        value = row[field]
                        if not points or abs(value - points[-1][0]) > 1e-12:
                            points.append((value, row["fetched_at"]))
                    return points

                buy_trend = accumulated_trend(distinct_points("buy"))
                sell_trend = accumulated_trend(distinct_points("sell"))
                has_buy_trend = buy_trend["base"] is not None and buy_trend["direction"] != "flat"
                has_sell_trend = sell_trend["base"] is not None and sell_trend["direction"] != "flat"
                results.append(
                    {
                        "currency": currency,
                        "buy": latest["buy"],
                        "sell": latest["sell"],
                        "fetched_at": latest["fetched_at"],
                        "prev_buy": buy_trend["base"] if has_buy_trend else None,
                        "prev_sell": sell_trend["base"] if has_sell_trend else None,
                        "prev_buy_at": buy_trend["base_at"] if has_buy_trend else None,
                        "prev_sell_at": sell_trend["base_at"] if has_sell_trend else None,
                    }
                )
        return results

    def history(self, currency: str, since: int) -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT buy, sell, fetched_at FROM rates WHERE currency = ? AND fetched_at >= ? ORDER BY fetched_at, id",
                (currency, since),
            ).fetchall()
        return [dict(row) for row in rows]

    def history_range(self, currency: str, since: int, until: int) -> list[dict]:
        """Rows with since <= fetched_at < until, oldest first."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT buy, sell, fetched_at FROM rates "
                "WHERE currency = ? AND fetched_at >= ? AND fetched_at < ? "
                "ORDER BY fetched_at, id",
                (currency, since, until),
            ).fetchall()
        return [dict(row) for row in rows]

    def last_fetch(self) -> int | None:
        with self.connect() as conn:
            row = conn.execute("SELECT MAX(fetched_at) AS ts FROM rates").fetchone()
        return row["ts"] if row else None
