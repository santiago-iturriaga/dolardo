import os
import tempfile
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from app.analytics import accumulated_trend, aggregate_daily, daily_metrics
from app.db import Database

TZ = ZoneInfo("America/Montevideo")


def ts(year, month, day, hour=12):
    return int(datetime(year, month, day, hour, tzinfo=TZ).timestamp())


class AnalyticsTest(unittest.TestCase):
    def test_aggregate_daily_latest_and_min_max(self):
        rows = [
            {"buy": 40.0, "sell": 42.0, "fetched_at": ts(2026, 12, 1, 9)},
            {"buy": 40.5, "sell": 42.5, "fetched_at": ts(2026, 12, 1, 15)},
            {"buy": 40.2, "sell": 42.2, "fetched_at": ts(2026, 12, 2, 10)},
        ]
        points = aggregate_daily(rows, TZ)
        self.assertEqual([p["date"] for p in points], ["2026-12-01", "2026-12-02"])
        self.assertEqual(points[0]["buy"], 40.5)
        self.assertEqual(points[0]["sell"], 42.5)
        self.assertEqual(points[0]["min_buy"], 40.0)
        self.assertEqual(points[0]["max_buy"], 40.5)
        self.assertEqual(points[0]["min_sell"], 42.0)
        self.assertEqual(points[0]["max_sell"], 42.5)
        self.assertEqual(points[0]["count"], 2)
        self.assertEqual(points[1]["buy"], 40.2)

    def test_accumulated_trend_sums_same_direction_run(self):
        down_run = accumulated_trend([(40.0, 1), (41.0, 2), (40.5, 3), (40.0, 4), (39.5, 5)])
        self.assertEqual(down_run["direction"], "down")
        self.assertEqual(down_run["base"], 41.0)
        self.assertAlmostEqual(down_run["change"], -1.5)
        self.assertAlmostEqual(down_run["change_pct"], -1.5 / 41.0 * 100)
        up_run = accumulated_trend([(10.0, 1), (12.0, 2), (11.0, 3), (11.5, 4), (12.0, 5)])
        self.assertEqual(up_run["direction"], "up")
        self.assertEqual(up_run["base"], 11.0)
        self.assertAlmostEqual(up_run["change"], 1.0)
        flat = accumulated_trend([(0.02, 1)])
        self.assertEqual(flat["direction"], "flat")
        self.assertEqual(flat["change"], 0.0)

    def test_daily_metrics(self):
        points = [
            {"buy": 40.0, "sell": 42.0},
            {"buy": 41.0, "sell": 42.5},
            {"buy": 42.0, "sell": 43.0},
        ]
        metrics = daily_metrics(points)
        self.assertEqual(metrics["days"], 3)
        self.assertEqual(metrics["buy"]["start"], 40.0)
        self.assertEqual(metrics["buy"]["end"], 42.0)
        self.assertEqual(metrics["buy"]["change"], 2.0)
        self.assertAlmostEqual(metrics["buy"]["change_pct"], 5.0)
        self.assertEqual(metrics["buy"]["min"], 40.0)
        self.assertEqual(metrics["buy"]["max"], 42.0)
        self.assertEqual(metrics["buy"]["avg"], 41.0)
        self.assertEqual(metrics["buy"]["median"], 41.0)
        self.assertIsNone(daily_metrics([])["buy"])


class LatestWithPreviousTest(unittest.TestCase):
    def test_previous_distinct_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(os.path.join(tmp, "test.db"))
            db.add([{"currency": "Dólar", "buy": 40.0, "sell": 42.0}], fetched_at=100)
            db.add([{"currency": "Dólar", "buy": 40.5, "sell": 42.0}], fetched_at=200)
            db.add([{"currency": "Dólar", "buy": 40.5, "sell": 42.0}], fetched_at=300)
            rows = db.latest_with_previous(["Dólar", "Euro"])
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual(row["buy"], 40.5)
            self.assertEqual(row["prev_buy"], 40.0)
            self.assertIsNone(row["prev_sell"])
            self.assertEqual(row["prev_buy_at"], 100)


if __name__ == "__main__":
    unittest.main()
