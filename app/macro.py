"""Fetch external macro data: INE IPC, BCU expectations and UFEX USD futures."""

from __future__ import annotations

import csv
import io
import json
import logging
import os
import re
import ssl
import tempfile
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import certifi
import httpx
from bs4 import BeautifulSoup
from openpyxl import load_workbook

LOG = logging.getLogger("dolardo.macro")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
TZ = ZoneInfo(os.environ.get("TZ", "America/Montevideo"))

INE_IPC_URL = (
    "https://www5.ine.gub.uy/documents/Estad%C3%ADsticasecon%C3%B3micas/"
    "SERIES%20Y%20OTROS/IPC/Base%20Octubre%202022%3D100/"
    "IPC%20gral%20y%20variaciones_base%202022.xlsx"
)
BCU_DOCS_HANDLER = "https://www.bcu.gub.uy/_layouts/15/BCU.Portal2016/BCUDocumentosHandler.ashx"
BCU_REFERER = "https://www.bcu.gub.uy/Politica-Economica-y-Mercados/Paginas/Expectativas-de-los-agentes.aspx"
BCU_SITE = "https://www.bcu.gub.uy/Politica-Economica-y-Mercados/"
BCU_LIBRARY = "Expectativas para la inflación y la economía"
UFEX_API = "https://apicem.matbarofex.com.ar/api/v2"

CACHE_VERSION = 1
BCU_CHAIN_PATH = os.path.join(os.path.dirname(__file__), "certs", "bcu-chain.pem")


def _bcu_ssl_context() -> ssl.SSLContext:
    """Verify BCU TLS using certifi roots plus BCU's missing intermediate chain."""
    context = ssl.create_default_context(cafile=certifi.where())
    context.load_verify_locations(cafile=BCU_CHAIN_PATH)
    return context


def parse_es_number(value: Any) -> float | None:
    """Parse a Spanish-formatted number (comma decimal, unicode minus)."""
    if value is None:
        return None
    text = str(value).strip().replace("\u2212", "-").replace("\xa0", "")
    if not text or text in {"-", "—"}:
        return None
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def _as_number(value: Any, digits: int = 4) -> float | None:
    number = parse_es_number(value)
    return round(number, digits) if number is not None else None


def parse_ine_xlsx(content: bytes) -> list[dict]:
    """Parse INE's historical IPC spreadsheet (sheet IPC_Cua 2.0)."""
    workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    sheet = workbook.worksheets[0]
    points: list[dict] = []
    for row in sheet.iter_rows(values_only=True):
        if not row:
            continue
        first = row[0]
        if not isinstance(first, (datetime, date)):
            continue
        index = parse_es_number(row[1] if len(row) > 1 else None)
        if index is None:
            continue
        point = {
            "date": date(first.year, first.month, 1).isoformat(),
            "index": round(index, 4),
            "monthly": _as_number(row[2] if len(row) > 2 else None),
            "ytd": _as_number(row[3] if len(row) > 3 else None),
            "annual_12m": _as_number(row[4] if len(row) > 4 else None),
        }
        points.append(point)
    if not points:
        raise ValueError("INE IPC spreadsheet contained no data rows")
    points.sort(key=lambda item: item["date"])
    return points


def parse_bcu_csv(text: str) -> list[dict]:
    """Parse BCU's historical inflation expectations CSV (IEES05I2.csv)."""
    columns = {
        "month": "infla_mes_median",
        "six_months": "infla_6m_median",
        "current_year": "infla_t_median",
        "next_12m": "infla_12m_median",
        "next_year": "infla_t1_median",
        "next_24m": "infla_24m_median",
        "year_after_next": "infla_t2_median",
        "five_years": "infla_5a_median",
    }
    reader = csv.DictReader(io.StringIO(text))
    points: list[dict] = []
    for row in reader:
        raw_date = (row.get("fecha") or "").strip()
        if not raw_date:
            continue
        point = {"date": raw_date[:10]}
        for key, column in columns.items():
            value = parse_es_number(row.get(column))
            if value is not None:
                point[key] = value
        points.append(point)
    points.sort(key=lambda item: item["date"])
    return points


def _parse_bcu_table(rows: list[Any], inflation: bool) -> tuple[list[dict], list[dict]]:
    """Parse the two gt tables in BCU's expectations monitor HTML."""
    if inflation:
        header_row = None
        for tr in rows:
            cells = tr.find_all(["th", "td"], recursive=False)
            if cells and cells[0].get_text(" ", strip=True) == "" and len(cells) > 2:
                header_row = tr
                break
        if header_row is None:
            raise ValueError("could not find BCU inflation table header")
        headers = [c.get_text(" ", strip=True) for c in header_row.find_all(["th", "td"], recursive=False)][1:]
        stat_keys = {
            "Mediana": "median",
            "Promedio simple": "mean",
            "Desvío estándar": "std",
            "Mínimo": "min",
            "Máximo": "max",
            "Cantidad de respuestas": "responses",
        }
        stats: dict[str, list[float | None]] = {}
        for tr in rows:
            cells = tr.find_all(["th", "td"], recursive=False)
            if len(cells) != len(headers) + 1:
                continue
            label = cells[0].get_text(" ", strip=True)
            key = stat_keys.get(label)
            if key:
                stats[key] = [parse_es_number(c.get_text(" ", strip=True)) for c in cells[1:]]
        horizons = []
        for idx, label in enumerate(headers):
            horizons.append(
                {
                    "label": label,
                    "median": _as_number(stats.get("median", [None] * len(headers))[idx]),
                    "mean": _as_number(stats.get("mean", [None] * len(headers))[idx]),
                    "std": _as_number(stats.get("std", [None] * len(headers))[idx]),
                    "min": _as_number(stats.get("min", [None] * len(headers))[idx]),
                    "max": _as_number(stats.get("max", [None] * len(headers))[idx]),
                    "responses": int(round(stats["responses"][idx]))
                    if stats.get("responses", [None] * len(headers))[idx] is not None
                    else None,
                }
            )
        return horizons, []

    # Economic expectations table: group headings + 7-column rows (label + 6 stats).
    exchange: list[dict] = []
    current_group = None
    for tr in rows:
        cells = tr.find_all(["th", "td"], recursive=False)
        if len(cells) == 1 and "gt_group_heading" in (cells[0].get("class") or []):
            current_group = cells[0].get_text(" ", strip=True)
            continue
        if current_group != "Tipo de cambio nominal" or len(cells) != 7:
            continue
        label = cells[0].get_text(" ", strip=True)
        values = [parse_es_number(c.get_text(" ", strip=True)) for c in cells[1:]]
        exchange.append(
            {
                "label": label,
                "median": _as_number(values[0]),
                "mean": _as_number(values[1]),
                "std": _as_number(values[2]),
                "min": _as_number(values[3]),
                "max": _as_number(values[4]),
                "responses": int(round(values[5])) if values[5] is not None else None,
            }
        )
    return [], exchange


def parse_bcu_monitor(html: str) -> dict:
    """Extract latest inflation and exchange-rate expectations tables."""
    clean = re.sub(r"<script.*?</script>|<style.*?</style>", "", html, flags=re.S | re.I)
    soup = BeautifulSoup(clean, "html.parser")
    tables = soup.find_all("table")
    inflation_table = next((t for t in tables if "EXPECTATIVAS DE INFLACIÓN" in t.get_text(" ", strip=True)), None)
    economic_table = next((t for t in tables if "Tipo de cambio nominal" in t.get_text(" ", strip=True)), None)
    if inflation_table is None or economic_table is None:
        raise ValueError("could not find BCU expectations tables in monitor HTML")
    inflation_horizons, _ = _parse_bcu_table(inflation_table.find_all("tr"), inflation=True)
    _, exchange_horizons = _parse_bcu_table(economic_table.find_all("tr"), inflation=False)
    rows = inflation_table.find_all("tr")
    survey_label = rows[1].get_text(" ", strip=True) if len(rows) > 1 else ""
    return {
        "survey_label": survey_label,
        "inflation_horizons": inflation_horizons,
        "exchange_horizons": exchange_horizons,
    }


def _quote_url(url: str) -> str:
    return quote(url, safe=":/?&=%#")


def _fetch_bcu_documents(client: httpx.Client) -> list[dict]:
    data = {
        "siteUrl": BCU_SITE,
        "libraryName": BCU_LIBRARY,
        "viewName": "HTML",
        "viewAvanzada": "",
        "colorearNuevos": "false",
        "colorNuevo": "",
        "filters": "{}",
        "userSort": "false",
        "draw": "1",
        "start": "0",
        "length": "50",
        "search[value]": "",
    }
    response = client.post(
        BCU_DOCS_HANDLER,
        data=data,
        headers={"X-Requested-With": "XMLHttpRequest", "Referer": BCU_REFERER},
    )
    response.raise_for_status()
    payload = response.json()
    return payload.get("data") or []


def fetch_ine_inflation() -> dict:
    with httpx.Client(timeout=45.0, follow_redirects=True, headers={"User-Agent": UA}) as client:
        response = client.get(INE_IPC_URL)
        response.raise_for_status()
        points = parse_ine_xlsx(response.content)
    return {
        "source": "INE",
        "url": INE_IPC_URL,
        "updated_at": points[-1]["date"],
        "history": points,
    }


def fetch_bcu_expectations() -> dict:
    with httpx.Client(timeout=60.0, follow_redirects=True, headers={"User-Agent": UA}, verify=_bcu_ssl_context()) as client:
        documents = _fetch_bcu_documents(client)
        monitor_record = next(
            (
                rec
                for rec in documents
                if ((rec.get("DT_RowAttr") or {}).get("data-href") or "").lower().endswith(".html")
                and "Monitor" in str(rec.get("0", ""))
            ),
            None,
        )
        csv_record = next(
            (
                rec
                for rec in documents
                if ((rec.get("DT_RowAttr") or {}).get("data-href") or "").lower().endswith(".csv")
            ),
            None,
        )
        if monitor_record is None or csv_record is None:
            raise ValueError("BCU expectations documents were not found")
        monitor_url = _quote_url(monitor_record["DT_RowAttr"]["data-href"])
        csv_url = _quote_url(csv_record["DT_RowAttr"]["data-href"])
        monitor_response = client.get(monitor_url)
        monitor_response.raise_for_status()
        parsed = parse_bcu_monitor(monitor_response.text)
        csv_response = client.get(csv_url)
        csv_response.raise_for_status()
        history = parse_bcu_csv(csv_response.content.decode("utf-8-sig"))

    published = str(monitor_record.get("4") or "")
    try:
        published_at = datetime.strptime(published, "%d/%m/%Y").date().isoformat()
    except ValueError:
        published_at = None
    year = str(monitor_record.get("2") or "")
    month = str(monitor_record.get("3") or "")
    survey_month = f"{int(year):04d}-{int(month):02d}" if year.isdigit() and month.isdigit() else None
    return {
        "source": "BCU",
        "published_at": published_at,
        "survey_month": survey_month,
        "survey_label": parsed["survey_label"],
        "inflation_horizons": parsed["inflation_horizons"],
        "exchange_horizons": parsed["exchange_horizons"],
        "inflation_history": history,
    }


def fetch_ufex_futures(today: date | None = None) -> dict:
    today = today or datetime.now(TZ).date()
    with httpx.Client(timeout=45.0, follow_redirects=True, headers={"User-Agent": UA}) as client:

        def get(path: str, **params: Any) -> dict:
            response = client.get(f"{UFEX_API}/{path}", params={"market": "UFEX", **params})
            response.raise_for_status()
            return response.json()

        symbols = get("symbols", pageSize=500).get("data") or []
        active = [
            item
            for item in symbols
            if item.get("product") == "UFEX - Dólar"
            and item.get("securityType") == "FUT"
            and (item.get("maturityDate") or "") >= today.isoformat()
        ]
        if not active:
            raise ValueError("no active UFEX dollar future contracts")

        active_symbols = {item["symbol"]: item for item in active}
        start = today - timedelta(days=14)
        closing = get(
            "closing-prices",
            **{"from": start.isoformat(), "to": today.isoformat(), "pageSize": 1000},
        ).get("data") or []
        latest: dict[str, dict] = {}
        for row in closing:
            symbol = row.get("symbol")
            if symbol not in active_symbols:
                continue
            if symbol not in latest or row.get("dateTime", "") > latest[symbol].get("dateTime", ""):
                latest[symbol] = row
        if not latest:
            raise ValueError("no recent UFEX dollar future closing prices")

        spot_rows = get(
            "spot-prices",
            **{"from": start.isoformat(), "to": today.isoformat(), "pageSize": 100},
        ).get("data") or []
        spot_rows = [row for row in spot_rows if row.get("spot") == "USD/UYU"]
        spot_row = max(spot_rows, key=lambda row: row.get("dateTime", "")) if spot_rows else None

        contracts = []
        for symbol, row in latest.items():
            settlement = _as_number(row.get("settlement"))
            previous = _as_number(row.get("previousClose"))
            change = _as_number(row.get("change"))
            if change is None and settlement is not None and previous is not None:
                change = round(settlement - previous, 4)
            change_pct = _as_number(row.get("changePercent"))
            if change_pct is None and change is not None and previous:
                change_pct = round(change / previous * 100, 4)
            contracts.append(
                {
                    "symbol": symbol,
                    "product": row.get("product") or "UFEX - Dólar",
                    "maturity": active_symbols[symbol].get("maturityDate"),
                    "as_of": (row.get("dateTime") or "")[:10],
                    "settlement": settlement,
                    "previous_close": previous,
                    "change": change,
                    "change_pct": change_pct,
                    "open_interest": _as_number(row.get("openInterest"), 2),
                    "volume": _as_number(row.get("volume"), 2),
                }
            )
        contracts.sort(key=lambda item: item["maturity"] or "")
        return {
            "source": "UFEX/CEM",
            "as_of": max((item["as_of"] for item in contracts), default=today.isoformat()),
            "spot": _as_number(spot_row.get("price")) if spot_row else None,
            "spot_date": (spot_row.get("dateTime") or "")[:10] if spot_row else None,
            "contracts": contracts,
        }


class MacroCache:
    """Thread-safe JSON cache of external macro snapshots."""

    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        self._sources: dict[str, dict] = {}

    def load(self) -> bool:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                payload = json.load(fh)
            if payload.get("version") != CACHE_VERSION:
                LOG.info("ignoring macro cache with old version %r", payload.get("version"))
                return False
            sources = payload.get("sources")
            if not isinstance(sources, dict):
                return False
            with self._lock:
                self._sources = sources
            LOG.info("loaded macro cache: %s", ", ".join(sorted(sources)))
            return True
        except FileNotFoundError:
            return False
        except Exception:
            LOG.exception("failed to load macro cache %s", self.path)
            return False

    def snapshot(self) -> dict:
        with self._lock:
            return {key: {"fetched_at": value.get("fetched_at"), "data": value.get("data")} for key, value in self._sources.items()}

    def update(self, source: str, data: dict) -> None:
        directory = os.path.dirname(self.path) or "."
        os.makedirs(directory, exist_ok=True)
        with self._lock:
            sources = {**self._sources, source: {"fetched_at": int(time.time()), "data": data}}
            fd, tmp_path = tempfile.mkstemp(prefix=".macro-", suffix=".json", dir=directory)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump({"version": CACHE_VERSION, "sources": sources}, fh, ensure_ascii=False, separators=(",", ":"))
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp_path, self.path)
            finally:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
            self._sources = sources
