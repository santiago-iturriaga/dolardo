"""SQLite storage for BROU rates."""

from __future__ import annotations

import os
import sqlite3
import time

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
        """Latest quote per requested currency plus its last distinct values."""
        results = []
        with self.connect() as conn:
            for currency in currencies:
                row = conn.execute(
                    "SELECT currency, buy, sell, fetched_at FROM rates "
                    "WHERE currency = ? ORDER BY fetched_at DESC, id DESC LIMIT 1",
                    (currency,),
                ).fetchone()
                if row is None:
                    continue
                prev_buy = conn.execute(
                    "SELECT buy, fetched_at FROM rates "
                    "WHERE currency = ? AND fetched_at <= ? AND buy != ? "
                    "ORDER BY fetched_at DESC, id DESC LIMIT 1",
                    (currency, row["fetched_at"], row["buy"]),
                ).fetchone()
                prev_sell = conn.execute(
                    "SELECT sell, fetched_at FROM rates "
                    "WHERE currency = ? AND fetched_at <= ? AND sell != ? "
                    "ORDER BY fetched_at DESC, id DESC LIMIT 1",
                    (currency, row["fetched_at"], row["sell"]),
                ).fetchone()
                results.append(
                    {
                        "currency": row["currency"],
                        "buy": row["buy"],
                        "sell": row["sell"],
                        "fetched_at": row["fetched_at"],
                        "prev_buy": prev_buy["buy"] if prev_buy else None,
                        "prev_sell": prev_sell["sell"] if prev_sell else None,
                        "prev_buy_at": prev_buy["fetched_at"] if prev_buy else None,
                        "prev_sell_at": prev_sell["fetched_at"] if prev_sell else None,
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
