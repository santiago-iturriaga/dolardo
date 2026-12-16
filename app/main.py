"""Dolardo — BROU exchange rates and Uruguayan macro data."""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, time as dt_time, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.templating import Jinja2Templates
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, generate_latest

from . import scraper
from .analytics import aggregate_daily, daily_metrics
from .db import Database
from .macro import MacroCache, fetch_bcu_expectations, fetch_ine_inflation, fetch_ufex_futures

LOG = logging.getLogger("dolardo")
DB_PATH = os.environ.get("DB_PATH", "/var/lib/dolardo/dolardo.db")
MACRO_CACHE_PATH = os.environ.get("MACRO_CACHE_PATH", "/var/lib/dolardo/macro.json")
PORT = int(os.environ.get("PORT", "8000"))
INTERVAL = int(os.environ.get("FETCH_INTERVAL", "1800"))
INE_INTERVAL = int(os.environ.get("INE_INTERVAL", "21600"))
BCU_INTERVAL = int(os.environ.get("BCU_INTERVAL", "21600"))
UFEX_INTERVAL = int(os.environ.get("UFEX_INTERVAL", "1800"))
REFRESH_COOLDOWN = int(os.environ.get("REFRESH_COOLDOWN", "300"))
TZ = ZoneInfo(os.environ.get("TZ", "America/Montevideo"))
CURRENCIES = ["Dólar", "Dólar eBROU", "Euro", "Peso Argentino", "Real"]
JOB_INTERVALS = {"brou": INTERVAL, "ine": INE_INTERVAL, "bcu": BCU_INTERVAL, "ufex": UFEX_INTERVAL}

db = Database(DB_PATH)
macro_cache = MacroCache(MACRO_CACHE_PATH)
BASE_DIR = os.path.dirname(__file__)
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))
STATIC_DIR = os.path.join(BASE_DIR, "static")
refresh_lock = asyncio.Lock()
last_manual_refresh = 0.0

POLL_SUCCESS = Counter("dolardo_poll_success_total", "Successful polling runs", ["source"])
POLL_FAILURES = Counter("dolardo_poll_failures_total", "Failed polling runs", ["source"])
POLL_CONSECUTIVE = Gauge("dolardo_poll_consecutive_failures", "Consecutive polling failures", ["source"])
POLL_LAST_SUCCESS = Gauge("dolardo_poll_last_success_timestamp_seconds", "Last successful poll timestamp", ["source"])
POLL_LAST_ATTEMPT = Gauge("dolardo_poll_last_attempt_timestamp_seconds", "Last poll attempt timestamp", ["source"])
POLL_DURATION = Gauge("dolardo_poll_last_duration_seconds", "Duration of the last poll in seconds", ["source"])
POLL_INTERVAL = Gauge("dolardo_poll_interval_seconds", "Configured polling interval in seconds", ["source"])
MACRO_ITEMS = Gauge("dolardo_macro_items_count", "Number of items fetched from each source", ["source"])
MACRO_DATA_TIMESTAMP = Gauge("dolardo_macro_data_timestamp_seconds", "Latest data timestamp from each source", ["source"])
BROU_RATES_STORED = Gauge("dolardo_brou_rates_stored", "Number of rates returned by the last BROU scrape")

JOB_LOCK = threading.Lock()
JOB_CONSECUTIVE = {source: 0 for source in JOB_INTERVALS}

for _source, _interval in JOB_INTERVALS.items():
    POLL_INTERVAL.labels(source=_source).set(_interval)
    POLL_CONSECUTIVE.labels(source=_source).set(0)
    POLL_LAST_SUCCESS.labels(source=_source).set(0)


def _date_timestamp(value: str | None) -> float | None:
    if not value:
        return None
    text = value if len(value) > 7 else f"{value}-01"
    try:
        return datetime.fromisoformat(text[:10]).replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def update_macro_gauges(source: str, data: dict) -> None:
    if source == "ine":
        points = data.get("history") or []
        MACRO_ITEMS.labels(source="ine").set(len(points))
        timestamp = _date_timestamp(data.get("updated_at"))
    elif source == "bcu":
        horizons = data.get("inflation_horizons") or []
        MACRO_ITEMS.labels(source="bcu").set(len(horizons))
        timestamp = _date_timestamp(data.get("survey_month"))
    elif source == "ufex":
        contracts = data.get("contracts") or []
        MACRO_ITEMS.labels(source="ufex").set(len(contracts))
        timestamp = _date_timestamp(data.get("as_of"))
    else:
        return
    if timestamp is not None:
        MACRO_DATA_TIMESTAMP.labels(source=source).set(timestamp)


def run_poll(source: str, func):
    """Run one polling function while updating job health metrics."""
    POLL_LAST_ATTEMPT.labels(source=source).set(time.time())
    started = time.monotonic()
    try:
        result = func()
    except Exception:
        duration = time.monotonic() - started
        POLL_DURATION.labels(source=source).set(duration)
        POLL_FAILURES.labels(source=source).inc()
        with JOB_LOCK:
            JOB_CONSECUTIVE[source] += 1
            consecutive = JOB_CONSECUTIVE[source]
        POLL_CONSECUTIVE.labels(source=source).set(consecutive)
        LOG.exception("dolardo poll failed source=%s consecutive=%s", source, consecutive)
        return None
    duration = time.monotonic() - started
    POLL_DURATION.labels(source=source).set(duration)
    POLL_SUCCESS.labels(source=source).inc()
    with JOB_LOCK:
        JOB_CONSECUTIVE[source] = 0
    POLL_CONSECUTIVE.labels(source=source).set(0)
    POLL_LAST_SUCCESS.labels(source=source).set(time.time())
    if source == "brou":
        count = int(result or 0)
        BROU_RATES_STORED.set(count)
        MACRO_ITEMS.labels(source="brou").set(count)
    elif isinstance(result, dict):
        update_macro_gauges(source, result)
    LOG.info("dolardo poll ok source=%s duration=%.2fs", source, duration)
    return result


def store() -> int:
    rates = scraper.fetch_rates()
    db.add(rates)
    LOG.info("stored %s rates", len(rates))
    return len(rates)


def store_macro(source: str, fetcher) -> dict:
    data = fetcher()
    macro_cache.update(source, data)
    return data


async def poll_forever() -> None:
    while True:
        try:
            await asyncio.to_thread(run_poll, "brou", store)
        except asyncio.CancelledError:
            raise
        except Exception:
            LOG.exception("unexpected BROU poll loop error")
        await asyncio.sleep(INTERVAL)


async def macro_poll_forever(source: str, interval: int, fetcher) -> None:
    while True:
        try:
            await asyncio.to_thread(run_poll, source, lambda: store_macro(source, fetcher))
        except asyncio.CancelledError:
            raise
        except Exception:
            LOG.exception("unexpected %s poll loop error", source)
        await asyncio.sleep(interval)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    last_brou = db.last_fetch()
    if last_brou:
        POLL_LAST_SUCCESS.labels(source="brou").set(last_brou)
    macro_cache.load()
    for source, entry in macro_cache.snapshot().items():
        if source not in JOB_INTERVALS:
            continue
        fetched_at = entry.get("fetched_at")
        if fetched_at:
            POLL_LAST_SUCCESS.labels(source=source).set(fetched_at)
        if isinstance(entry.get("data"), dict):
            update_macro_gauges(source, entry["data"])
    tasks = [
        asyncio.create_task(poll_forever()),
        asyncio.create_task(macro_poll_forever("ine", INE_INTERVAL, fetch_ine_inflation)),
        asyncio.create_task(macro_poll_forever("bcu", BCU_INTERVAL, fetch_bcu_expectations)),
        asyncio.create_task(macro_poll_forever("ufex", UFEX_INTERVAL, fetch_ufex_futures)),
    ]
    yield
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(title="Dolardo", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/static/chart.umd.min.js", include_in_schema=False)
async def chart_js():
    return FileResponse(
        os.path.join(STATIC_DIR, "chart.umd.min.js"),
        media_type="application/javascript",
        headers={"Cache-Control": "public, max-age=86400"},
    )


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
    if (end_date - start_date).days > 3650:
        raise HTTPException(status_code=400, detail="date range must be at most 3650 days")
    if end_date >= date.max:
        raise HTTPException(status_code=400, detail="end date is out of range")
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


@app.get("/api/inflation")
async def api_inflation():
    snapshot = macro_cache.snapshot()
    ine = snapshot.get("ine")
    bcu = snapshot.get("bcu")
    ine_payload = None
    if ine and isinstance(ine.get("data"), dict):
        ine_payload = {"fetched_at": ine.get("fetched_at"), **ine["data"]}
    bcu_payload = None
    if bcu and isinstance(bcu.get("data"), dict):
        data = bcu["data"]
        bcu_payload = {
            "fetched_at": bcu.get("fetched_at"),
            "source": data.get("source"),
            "published_at": data.get("published_at"),
            "survey_month": data.get("survey_month"),
            "survey_label": data.get("survey_label"),
            "inflation_horizons": data.get("inflation_horizons") or [],
            "inflation_history": data.get("inflation_history") or [],
        }
    return {"ine": ine_payload, "bcu": bcu_payload}


@app.get("/api/futures/usd")
async def api_futures_usd():
    snapshot = macro_cache.snapshot()
    ufex = snapshot.get("ufex")
    bcu = snapshot.get("bcu")
    ufex_payload = None
    if ufex and isinstance(ufex.get("data"), dict):
        ufex_payload = {"fetched_at": ufex.get("fetched_at"), **ufex["data"]}
    bcu_payload = None
    if bcu and isinstance(bcu.get("data"), dict):
        data = bcu["data"]
        bcu_payload = {
            "fetched_at": bcu.get("fetched_at"),
            "source": data.get("source"),
            "published_at": data.get("published_at"),
            "survey_month": data.get("survey_month"),
            "survey_label": data.get("survey_label"),
            "exchange_horizons": data.get("exchange_horizons") or [],
        }
    return {"ufex": ufex_payload, "bcu": bcu_payload}


@app.get("/metrics")
async def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/api/refresh")
async def refresh():
    global last_manual_refresh
    async with refresh_lock:
        now = time.monotonic()
        if now - last_manual_refresh < REFRESH_COOLDOWN:
            retry = int(REFRESH_COOLDOWN - (now - last_manual_refresh)) + 1
            raise HTTPException(
                status_code=429,
                detail=f"refresh available in {retry}s",
                headers={"Retry-After": str(retry)},
            )
        last_manual_refresh = now
        count = await asyncio.to_thread(run_poll, "brou", store)
        if count is None:
            raise HTTPException(status_code=502, detail="failed to fetch BROU rates")
    return {"stored": count}
