import io
import os
import tempfile
import unittest
from datetime import date

from openpyxl import Workbook

from app.backfill import parse_ine_brou_xlsx, store_records
from app.db import Database


class BackfillTest(unittest.TestCase):
    def test_parse_ine_brou_xlsx_maps_currencies(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["Fecha", "Hora.de.publicación", "Dólar.USA.Compra", "Dólar.USA.Venta",
                      "Dólar.eBROU.Compra", "Dólar.eBROU.Venta", "Euro.Compra", "Euro.Venta",
                      "Peso.Argentino.Compra", "Peso.Argentino.Venta", "Real.Compra", "Real.Venta"])
        sheet.append(["01-01-2026", "09:00", 38.0, 40.0, 38.5, 39.5, 43.0, 48.0, 0.02, 0.2, 6.5, 8.2])
        sheet.append(["02-01-2026", "09:00", 37.65, 40.15, 38.15, 39.65, 43.18, 48.53, 0.02, 0.2, 6.65, 8.35])
        buffer = io.BytesIO()
        workbook.save(buffer)
        records = parse_ine_brou_xlsx(buffer.getvalue(), date(2026, 1, 1))
        self.assertEqual(len(records), 10)
        dollar = next(r for r in records if r["currency"] == "Dólar" and r["day"] == date(2026, 1, 2))
        self.assertEqual(dollar["buy"], 37.65)
        self.assertEqual(dollar["sell"], 40.15)
        ebrou = next(r for r in records if r["currency"] == "Dólar eBROU" and r["day"] == date(2026, 1, 2))
        self.assertEqual(ebrou["buy"], 38.15)
        self.assertEqual(ebrou["sell"], 39.65)

    def test_store_records_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(os.path.join(tmp, "test.db"))
            records = [
                {"day": date(2026, 1, 2), "fetched_at": 1767358800, "currency": "Dólar", "buy": 37.65, "sell": 40.15},
                {"day": date(2026, 1, 2), "fetched_at": 1767358800, "currency": "Euro", "buy": 43.18, "sell": 48.53},
            ]
            inserted, skipped = store_records(db, records)
            self.assertEqual((inserted, skipped), (2, 0))
            inserted, skipped = store_records(db, records)
            self.assertEqual((inserted, skipped), (0, 2))
            with db.connect() as conn:
                count = conn.execute("SELECT COUNT(*) AS n FROM rates").fetchone()["n"]
            self.assertEqual(count, 2)


if __name__ == "__main__":
    unittest.main()
