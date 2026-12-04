"""Dolardo — BROU exchange rates."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from . import scraper
from .db import Database

LOG = logging.getLogger("dolardo")
DB_PATH = os.environ.get("DB_PATH", "/var/lib/dolardo/dolardo.db")
PORT = int(os.environ.get("PORT", "8000"))
INTERVAL = int(os.environ.get("FETCH_INTERVAL", "1800"))
TZ = ZoneInfo(os.environ.get("TZ", "America/Montevideo"))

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


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    latest = db.latest()
    last = db.last_fetch()
    context = {
        "rates": latest,
        "updated": datetime.fromtimestamp(last, TZ).strftime("%Y-%m-%d %H:%M") if last else "—",
    }
    return templates.TemplateResponse(request=request, name="index.html", context=context)


@app.get("/api/rates")
async def api_latest():
    return {"rates": db.latest(), "updated": db.last_fetch()}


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
