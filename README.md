# Dolardo

Cotizaciones de referencia del BROU. Reescrito en Python 3 (FastAPI + SQLite); el código Python 2
original quedó en el historial de git.

- Scrapea la tabla de cotizaciones de `portal.brou.com.uy` cada 30 minutos.
- Guarda compra/venta por moneda en SQLite.
- Dashboard con tabla y gráfico de los últimos 90 días.
- `GET /api/rates`, `GET /api/rates/{currency}?days=90`, `GET /health`, `POST /api/refresh`.

## Config

`/etc/itu/dolardo.env`:

```
DB_PATH=/var/lib/dolardo/dolardo.db
FETCH_INTERVAL=1800
TZ=America/Montevideo
```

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
