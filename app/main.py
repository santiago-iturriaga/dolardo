"""Dolardo — BROU exchange rates."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, time as dt_time, timedelta
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from . import scraper
from .analytics import aggregate_daily, daily_metrics
from .db import Database

LOG = logging.getLogger("dolardo")
DB_PATH = os.environ.get("DB_PATH", "/var/lib/dolardo/dolardo.db")
PORT = int(os.environ.get("PORT", "8000"))
INTERVAL = int(os.environ.get("FETCH_INTERVAL", "1800"))
TZ = ZoneInfo(os.environ.get("TZ", "America/Montevideo"))
CURRENCIES = ["Dólar", "Dólar eBROU", "Euro", "Peso Argentino", "Real"]

db = Database(DB_PATH)
templates = Jinja2Templates(directory=os.path.join(os.path.dirname(__file__), "templates"))


def store() -> int:
    rates = scraper.fetch_rates()
    db.add(rates)
    LOG.info("stored %s rates", len(rates))
    return len(rates)


async def poll_forever() -> None:
    while True:
        try:
            await asyncio.to_thread(store)
        except Exception:
            LOG.exception("failed to fetch BROU rates")
        await asyncio.sleep(INTERVAL)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    task = asyncio.create_task(poll_forever())
    yield
    task.cancel()


app = FastAPI(title="Dolardo", lifespan=lifespan)


def enrich_rates(rows: list[dict]) -> list[dict]:
    enriched = []
    for row in rows:
        item = dict(row)
        for side in ("buy", "sell"):
            previous = item.get(f"prev_{side}")
            if previous is None:
                change = 0.0
                change_pct = 0.0
                direction = "flat"
            else:
                change = item[side] - previous
                change_pct = (change / previous * 100) if previous else 0.0
                direction = "up" if change > 1e-12 else "down" if change < -1e-12 else "flat"
            item[f"{side}_change"] = change
            item[f"{side}_change_pct"] = change_pct
            item[f"{side}_dir"] = direction
        enriched.append(item)
    return enriched


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    rates = enrich_rates(db.latest_with_previous(CURRENCIES))
    last = db.last_fetch()
    today = datetime.now(TZ).date()
    context = {
        "rates": rates,
        "updated": datetime.fromtimestamp(last, TZ).strftime("%Y-%m-%d %H:%M") if last else "—",
        "default_start": (today - timedelta(days=29)).isoformat(),
        "default_end": today.isoformat(),
    }
    return templates.TemplateResponse(request=request, name="index.html", context=context)


@app.get("/api/rates")
async def api_latest():
    return {"rates": enrich_rates(db.latest_with_previous(CURRENCIES)), "updated": db.last_fetch()}


@app.get("/api/rates/{currency}")
async def api_history(currency: str, days: int = Query(90, ge=1, le=3650)):
    since = int(time.time()) - days * 86400
    rows = db.history(currency, since)
    if not rows:
        raise HTTPException(status_code=404, detail="no data for that currency")
    return {
        "currency": currency,
        "points": [
            {"t": row["fetched_at"], "buy": row["buy"], "sell": row["sell"]}
            for row in rows
        ],
    }


@app.get("/api/rates/{currency}/daily")
async def api_daily(
    currency: str,
    start: date | None = Query(None, description="YYYY-MM-DD"),
    end: date | None = Query(None, description="YYYY-MM-DD"),
):
    today = datetime.now(TZ).date()
    end_date = end or today
    start_date = start or (end_date - timedelta(days=29))
    if start_date > end_date:
        raise HTTPException(status_code=400, detail="start must be on or before end")
    start_dt = datetime.combine(start_date, dt_time.min, tzinfo=TZ)
    end_dt = datetime.combine(end_date + timedelta(days=1), dt_time.min, tzinfo=TZ)
    rows = db.history_range(currency, int(start_dt.timestamp()), int(end_dt.timestamp()))
    points = aggregate_daily(rows, TZ)
    return {
        "currency": currency,
        "start": start_date.isoformat(),
        "end": end_date.isoformat(),
        "points": points,
        "metrics": daily_metrics(points),
    }


@app.get("/health")
async def health():
    return {"status": "ok", "last_fetch": db.last_fetch()}


@app.post("/api/refresh")
async def refresh():
    try:
        count = await asyncio.to_thread(store)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"stored": count}
