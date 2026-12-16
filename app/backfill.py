"""Backfill historical BROU rates from INE's 'Cotización monedas' spreadsheet."""

from __future__ import annotations

import argparse
import io
import logging
import os
from datetime import date, datetime, time as dt_time, timedelta
from zoneinfo import ZoneInfo

import httpx
from openpyxl import load_workbook

from .db import Database

LOG = logging.getLogger("dolardo.backfill")
INE_BROU_URL = (
    "https://www5.ine.gub.uy/documents/Estad%C3%ADsticasecon%C3%B3micas/"
    "SERIES%20Y%20OTROS/Cotizaci%C3%B3n%20monedas/Cotizaci%C3%B3n%20monedas.xlsx"
)
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
TZ = ZoneInfo(os.environ.get("TZ", "America/Montevideo"))
CURRENCY_COLUMNS = {
    "Dólar": (2, 3),
    "Dólar eBROU": (4, 5),
    "Euro": (6, 7),
    "Peso Argentino": (8, 9),
    "Real": (10, 11),
}


def _parse_date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _parse_time(value) -> dt_time:
    if isinstance(value, datetime):
        return value.time()
    text = str(value or "").strip()
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).time()
        except ValueError:
            continue
    return dt_time(9, 0)


def _parse_number(value) -> float | None:
    if isinstance(value, (int, float)):
        return round(float(value), 6)
    text = str(value or "").strip().replace(",", ".")
    if not text or text in {"..", "-", "—"}:
        return None
    try:
        return round(float(text), 6)
    except ValueError:
        return None


def parse_ine_brou_xlsx(content: bytes, since: date, until: date | None = None) -> list[dict]:
    workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    sheet = workbook.worksheets[0]
    records: list[dict] = []
    for row in sheet.iter_rows(min_row=2, values_only=True):
        if not row or not row[0]:
            continue
        day = _parse_date(row[0])
        if day is None or day < since or (until is not None and day > until):
            continue
        hour = _parse_time(row[1] if len(row) > 1 else None)
        fetched_at = int(datetime.combine(day, hour, tzinfo=TZ).timestamp())
        for currency, (buy_index, sell_index) in CURRENCY_COLUMNS.items():
            if len(row) <= sell_index:
                continue
            buy = _parse_number(row[buy_index])
            sell = _parse_number(row[sell_index])
            if buy is None or sell is None:
                continue
            records.append(
                {
                    "day": day,
                    "fetched_at": fetched_at,
                    "currency": currency,
                    "buy": buy,
                    "sell": sell,
                }
            )
    return records


def fetch_ine_brou_xlsx(url: str = INE_BROU_URL) -> bytes:
    with httpx.Client(timeout=60.0, follow_redirects=True, headers={"User-Agent": UA}) as client:
        response = client.get(url)
        response.raise_for_status()
        return response.content


def store_records(db: Database, records: list[dict], dry_run: bool = False) -> tuple[int, int]:
    """Insert missing historical rows; existing dates/currencies are skipped."""
    inserted = 0
    skipped = 0
    by_day: dict[date, list[dict]] = {}
    for record in records:
        by_day.setdefault(record["day"], []).append(record)
    for day in sorted(by_day):
        rows = by_day[day]
        day_start = int(datetime.combine(day, dt_time.min, tzinfo=TZ).timestamp())
        day_end = int(datetime.combine(day + timedelta(days=1), dt_time.min, tzinfo=TZ).timestamp())
        with db.connect() as conn:
            existing = {
                row["currency"]
                for row in conn.execute(
                    "SELECT DISTINCT currency FROM rates WHERE fetched_at >= ? AND fetched_at < ?",
                    (day_start, day_end),
                )
            }
            missing = [row for row in rows if row["currency"] not in existing]
            skipped += len(rows) - len(missing)
            if missing and not dry_run:
                conn.executemany(
                    "INSERT INTO rates (currency, buy, sell, fetched_at) VALUES (?, ?, ?, ?)",
                    [(row["currency"], row["buy"], row["sell"], row["fetched_at"]) for row in missing],
                )
            inserted += len(missing)
    return inserted, skipped


def backfill(
    db_path: str,
    since: date,
    until: date | None = None,
    url: str = INE_BROU_URL,
    dry_run: bool = False,
) -> tuple[int, int]:
    content = fetch_ine_brou_xlsx(url)
    records = parse_ine_brou_xlsx(content, since, until)
    db = Database(db_path)
    return store_records(db, records, dry_run=dry_run)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Backfill historical BROU rates from INE")
    parser.add_argument("--db", default=os.environ.get("DB_PATH", "/var/lib/dolardo/dolardo.db"))
    parser.add_argument("--since", default="2026-01-01", help="start date YYYY-MM-DD")
    parser.add_argument("--until", default=None, help="optional end date YYYY-MM-DD")
    parser.add_argument("--url", default=INE_BROU_URL)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    since = date.fromisoformat(args.since)
    until = date.fromisoformat(args.until) if args.until else None
    inserted, skipped = backfill(args.db, since, until, args.url, args.dry_run)
    print(f"inserted={inserted} skipped={skipped} dry_run={args.dry_run}")


if __name__ == "__main__":
    main()
