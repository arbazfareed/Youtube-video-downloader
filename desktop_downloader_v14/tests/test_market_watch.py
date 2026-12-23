"""Tests for Market Watch price parsing, history, and schedule compatibility."""

import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import market_watch
import site_schedule


class MarketWatchTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.database = Path(self.temporary.name) / market_watch.DB_NAME
        self.snapshot = {
            "tables": [{
                "name": "Products",
                "columns": ["SKU", "Name", "Price", "Availability"],
                "rows": [],
            }],
        }
        self.config = {
            "table": "Products",
            "product_field": "SKU",
            "price_field": "Price",
            "availability_field": "Availability",
            "currency": "USD",
            "target_price": "10",
        }

    def _snapshot(self, price, availability):
        snapshot = {
            "tables": [{
                **self.snapshot["tables"][0],
                "rows": [{
                    "SKU": "SKU-1",
                    "Name": "Widget",
                    "Price": price,
                    "Availability": availability,
                }],
            }],
        }
        return snapshot

    def test_parse_price_handles_common_grouping_and_decimal_formats(self):
        self.assertEqual(market_watch.parse_price("$1,299.50"), 1299.50)
        self.assertEqual(market_watch.parse_price("1.299,50 EUR"), 1299.50)
        self.assertEqual(market_watch.parse_price("(12.25)"), None)
        self.assertIsNone(market_watch.parse_price("not listed"))

    def test_availability_does_not_treat_unknown_as_out_of_stock(self):
        self.assertEqual(market_watch.classify_availability("unknown"), "unknown")
        self.assertEqual(market_watch.classify_availability("not in stock"), "out of stock")
        self.assertEqual(market_watch.classify_availability("Available now"), "in stock")

    def test_target_crossing_and_restock_are_recorded_once(self):
        config = market_watch.validate_config(self.config, self._snapshot("12", "Sold out"))
        initial = market_watch.record_snapshot(
            self.database, "schedule-1", config, self._snapshot("12", "Sold out"),
        )
        self.assertEqual(initial.events, ())
        self.assertEqual(initial.alerts, ())

        changed = market_watch.record_snapshot(
            self.database, "schedule-1", config, self._snapshot("9", "In stock"),
        )
        self.assertEqual(
            {event["kind"] for event in changed.events},
            {"price", "availability"},
        )
        self.assertEqual(len(changed.alerts), 2)
        self.assertTrue(any("target" in alert["detail"] for alert in changed.alerts))
        self.assertTrue(any("back in stock" in alert["detail"] for alert in changed.alerts))

        later = market_watch.record_snapshot(
            self.database, "schedule-1", config, self._snapshot("8", "In stock"),
        )
        self.assertEqual(later.alerts, ())

    def test_duplicate_product_identifiers_are_rejected(self):
        snapshot = self._snapshot("12", "In stock")
        snapshot["tables"][0]["rows"].append({
            "SKU": "SKU-1", "Name": "Duplicate", "Price": "11", "Availability": "In stock",
        })
        config = market_watch.validate_config(self.config, snapshot)

        with self.assertRaisesRegex(market_watch.MarketWatchError, "not unique"):
            market_watch.record_snapshot(self.database, "schedule-1", config, snapshot)

    def test_dashboard_escapes_product_names(self):
        snapshot = self._snapshot("12", "In stock")
        snapshot["tables"][0]["rows"][0]["Name"] = "<script>alert(1)</script>"
        config = market_watch.validate_config(
            {**self.config, "product_field": "Name"}, snapshot,
        )
        market_watch.record_snapshot(self.database, "schedule-1", config, snapshot)

        dashboard = market_watch.write_dashboard(
            self.database, "schedule-1", Path(self.temporary.name) / "watch.html",
        )
        content = dashboard.read_text(encoding="utf-8")
        self.assertNotIn("<script>alert(1)</script>", content)
        self.assertIn("&lt;script&gt;", content)

    def test_older_schedule_json_loads_with_market_watch_disabled(self):
        schedule = site_schedule.load(
            '[{"url":"https://example.test/","folder":".","formats":["json"],"every_minutes":60}]',
        )[0]

        self.assertEqual(schedule.market_watch, {})


if __name__ == "__main__":
    unittest.main()
