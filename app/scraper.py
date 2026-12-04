"""Fetch BROU reference rates."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

import httpx
from bs4 import BeautifulSoup

URL = "https://www.portal.brou.com.uy/web/guest/cotizaciones"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def parse_number(text: str) -> float:
    cleaned = re.sub(r"[^\d.,-]", "", text.strip())
    if not cleaned:
        raise InvalidOperation(text)
    cleaned = cleaned.replace(".", "").replace(",", ".")
    return float(Decimal(cleaned))


def parse_rates(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    rates = []
    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if not any("moneda" in str(row) for row in rows):
            continue
        for row in rows:
            cells = [cell.get_text(" ", strip=True) for cell in row.find_all(["td", "th"])]
            if len(cells) < 5 or not cells[0]:
                continue
            name = cells[0].strip()
            if name.lower() in {"moneda", "cotizaciones"}:
                continue
            try:
                buy = parse_number(cells[2])
                sell = parse_number(cells[4])
            except (InvalidOperation, ValueError):
                continue
            rates.append({"currency": name, "buy": buy, "sell": sell})
        if rates:
            break
    if not rates:
        raise ValueError("no rates found in BROU page")
    return rates


def fetch_rates(url: str = URL, timeout: float = 20.0) -> list[dict]:
    with httpx.Client(timeout=timeout, headers={"User-Agent": UA}, follow_redirects=True) as client:
        response = client.get(url)
        response.raise_for_status()
        return parse_rates(response.text)
