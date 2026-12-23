import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import advanced_extraction
from history_store import DownloadHistory


class AdvancedExtractionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.history = DownloadHistory(
            Path(self.temporary.name) / "history.sqlite3",
        )

    def test_reusable_selector_is_validated_saved_and_loaded(self):
        selector = advanced_extraction.upsert_selector(
            self.history,
            "Product title",
            "article .title",
            "",
            "Main product name",
        )

        loaded = advanced_extraction.load_selectors(self.history)

        self.assertEqual(selector.name, "Product title")
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0].css, "article .title")

    def test_invalid_reusable_selector_is_rejected(self):
        with self.assertRaises(ValueError):
            advanced_extraction.upsert_selector(
                self.history,
                "Bad",
                "[",
            )

    def test_builtin_and_custom_marketplace_rules_are_available(self):
        custom = advanced_extraction.MarketplaceRule(
            id="catalog",
            name="Catalog",
            category="ecommerce",
            description="Catalog records",
            rules_text="table: Catalog\nitems: .row\nName: .name\n",
        )
        advanced_extraction.install_marketplace_rule(self.history, custom)

        rules = advanced_extraction.load_marketplace(self.history)

        self.assertIn("ecommerce-products", {rule.id for rule in rules})
        self.assertIn("catalog", {rule.id for rule in rules})

    def test_marketplace_export_and_import_round_trip(self):
        custom = advanced_extraction.MarketplaceRule(
            id="custom-list",
            name="Custom list",
            category="custom",
            description="A custom reusable rule",
            rules_text="table: Items\nitems: .item\nTitle: h2\n",
        )
        advanced_extraction.install_marketplace_rule(self.history, custom)
        export = Path(self.temporary.name) / "marketplace.json"

        advanced_extraction.export_marketplace(self.history, export)
        empty = DownloadHistory(Path(self.temporary.name) / "other.sqlite3")
        imported = advanced_extraction.import_marketplace(empty, export)

        self.assertEqual(imported, 1)
        ids = {rule.id for rule in advanced_extraction.load_marketplace(empty)}
        self.assertIn("custom-list", ids)

    def test_form_and_api_discovery_is_read_only(self):
        html = """
        <html><body>
        <form method="post" action="/search">
          <input name="query" required>
          <select name="category"><option value="books">Books</option></select>
        </form>
        <script>const endpoint="/api/products?page=1";</script>
        <script type="application/ld+json">{"@type":"ItemList"}</script>
        </body></html>
        """
        discovered = advanced_extraction.discover_forms_and_apis(
            html,
            "https://example.test/catalog",
        )

        self.assertEqual(discovered["forms"][0]["method"], "post")
        self.assertEqual(discovered["forms"][0]["action"], "https://example.test/search")
        self.assertIn("query", [field["name"] for field in discovered["forms"][0]["fields"]])
        self.assertTrue(discovered["endpoints"])

    def test_duplicate_rows_uses_normalized_identity(self):
        result = advanced_extraction.duplicate_rows(
            ["Name", "SKU"],
            [
                ["Alpha", "A-1"],
                [" alpha ", "A-1"],
                ["Beta", "B-2"],
            ],
            ["Name"],
        )

        self.assertEqual(result["unique_rows"], 2)
        self.assertEqual(result["duplicate_rows"], 1)
        self.assertEqual(result["key_fields"], ["Name"])

    def test_cleaning_suggestions_cover_headers_duplicates_dates_and_empty_columns(self):
        suggestions = advanced_extraction.cleaning_suggestions(
            ["product_name", "publish_date", "unused"],
            [
                ["Alpha", "2026-12-23", ""],
                ["Beta", "2026-12-22", ""],
                ["Gamma", "2026-12-21", ""],
            ],
        )

        text = " ".join(suggestions)
        self.assertIn("Normalize column names", text)
        self.assertIn("empty column", text)
        self.assertIn("ISO dates", text)

    def test_duplicate_analysis_can_fall_back_to_whole_row(self):
        result = advanced_extraction.duplicate_rows(
            ["A", "B"],
            [["1", "2"], ["1", "2"], ["3", "4"]],
        )
        self.assertEqual(result["duplicate_rows"], 1)
        self.assertEqual(result["key_fields"], [])

    def test_snapshot_comparison_reports_added_rows(self):
        previous = {"tables": [{
            "name": "Products",
            "kind": "table",
            "columns": ["Name", "Price"],
            "rows": [{"Name": "Alpha", "Price": "10"}],
        }]}
        current = {"tables": [{
            "name": "Products",
            "kind": "table",
            "columns": ["Name", "Price"],
            "rows": [
                {"Name": "Alpha", "Price": "10"},
                {"Name": "Beta", "Price": "20"},
            ],
        }]}

        result = advanced_extraction.compare_snapshots(previous, current)

        self.assertTrue(result["changed"])
        self.assertIn("1 new", result["summary"])
