# Dolardo

Cotizaciones de referencia del BROU. Reescrito en Python 3 (FastAPI + SQLite); el código Python 2
original quedó en el historial de git.

- Scrapea la tabla de cotizaciones de `portal.brou.com.uy` cada 30 minutos.
- Guarda compra/venta por moneda en SQLite.
- Dashboard con las monedas Dólar, Dólar eBROU, Euro, Peso Argentino y Real: variación acumulada desde el último cambio de tendencia, gráfico diario (último valor del día con mín/máx intradía en tooltip), rango de fechas configurable (últimos 30 días por defecto; presets de 6 meses, último año y año actual) y resumen del período (variación, mín/máx, promedio y mediana diarios). Paleta apta para daltonismo (Okabe-Ito).
- Inflación pasada (INE IPC, últimos 12/24 meses) y proyectada (encuesta de expectativas del BCU, horizontes e historial de medianas).
- El resumen del período compara la variación del precio con la inflación del mismo período (variación real y diferencia en pp) y muestra las expectativas a 6 meses de dólar e inflación (BCU + referencia UFEX).
- Dólar futuro: curva de futuros UFEX/CEM y expectativas de tipo de cambio de analistas del BCU.
- Backfill histórico BROU (incluido Dólar eBROU) desde el XLSX `Cotización monedas` del INE (`python -m app.backfill --since 2026-01-01`).
- `GET /api/rates`, `GET /api/rates/{currency}?days=90`, `GET /api/rates/{currency}/daily?start=YYYY-MM-DD&end=YYYY-MM-DD`, `GET /api/inflation`, `GET /api/futures/usd`, `GET /metrics`, `GET /health`, `POST /api/refresh`.

## Config

`/etc/itu/dolardo.env`:

```
DB_PATH=/var/lib/dolardo/dolardo.db
MACRO_CACHE_PATH=/var/lib/dolardo/macro.json
FETCH_INTERVAL=1800
INE_INTERVAL=21600
BCU_INTERVAL=21600
UFEX_INTERVAL=1800
TZ=America/Montevideo
```

Métricas Prometheus en `GET /metrics` (`dolardo_poll_*`, `dolardo_macro_*`).

## Deploy

```sh
cd /opt/dolardo
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
systemctl enable --now dolardo
```

URL: `http://dolardo.ituland.net` (nginx → `192.168.4.217:8000`).

## Notas

- No hay historial previo para migrar.
- Las credenciales viejas (MySQL/SMTP) estaban en el código Python 2; ya no existen en el árbol actual y
  conviene rotarlas si alguna sigue activa.
- Datos de referencia, no asesoramiento financiero.
