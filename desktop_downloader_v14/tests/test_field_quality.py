"""Per-field (per-column) missing-value reporting for extracted tables.

A table's single overall confidence/"fill" score can look fine - say 90% of cells are
filled - while one column a user actually needs is empty in almost every row (a "Phone"
column scraped from a page that rarely lists one, for instance). The scraper's audit
flagged this as a confirmed, if small, gap: "Extraction quality reports: Each table gets
a trust score and the pages overview shows counts; no report of missing values per field."
site_scraper.field_quality() fills that gap, and site_export surfaces it as a "Field
quality" sheet in the Excel export, a field_quality list per table in the JSON export,
and a short "notable gaps" note in the Markdown report.
"""
import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_export
import site_scraper
from site_scraper import Dataset, SiteData, field_quality, score_dataset


class FieldQualityComputationTests(unittest.TestCase):
    def test_counts_blank_and_missing_cells_per_column(self):
        # "Price" is blank once and short a cell once (3 rows total); "Name" is always filled.
        dataset = score_dataset(Dataset("Products", "table", ["Name", "Price"], [
            ["Alpha", "$10"],
            ["Beta", "  "],       # blank price
            ["Gamma"],            # row has no price cell at all
        ]))

        report = field_quality(dataset)

        self.assertEqual(report[0], {
            "column": "Name", "rows": 3, "filled": 3, "missing": 0, "missing_percent": 0.0,
        })
        self.assertEqual(report[1], {
            "column": "Price", "rows": 3, "filled": 1, "missing": 2, "missing_percent": 66.7,
        })

    def test_a_fully_filled_table_reports_zero_missing_everywhere(self):
        dataset = score_dataset(Dataset("Products", "table", ["A", "B"], [["1", "2"], ["3", "4"]]))

        report = field_quality(dataset)

        self.assertTrue(all(field["missing"] == 0 for field in report))
        self.assertTrue(all(field["missing_percent"] == 0.0 for field in report))

    def test_an_empty_table_reports_without_dividing_by_zero(self):
        dataset = score_dataset(Dataset("Products", "table", ["A", "B"], []))

        report = field_quality(dataset)

        self.assertEqual([f["rows"] for f in report], [0, 0])
        self.assertEqual([f["missing_percent"] for f in report], [0.0, 0.0])

    def test_falls_back_to_recomputing_when_missing_by_column_is_stale_or_absent(self):
        # A Dataset built without going through score_dataset() (e.g. constructed directly in a
        # test, or by older code) should still get a correct report rather than an empty one.
        dataset = Dataset("Products", "table", ["Name", "Price"], [["Alpha", ""], ["Beta", "$5"]])
        self.assertEqual(dataset.missing_by_column, [])

        report = field_quality(dataset)

        self.assertEqual(report[1]["missing"], 1)
        self.assertEqual(report[1]["filled"], 1)


class ExportFieldQualityTests(unittest.TestCase):
    def _site(self):
        table = score_dataset(Dataset("Products", "table", ["Name", "Phone"], [
            ["Alpha", "+1 555 0100"],
            ["Beta", ""],
            ["Gamma", ""],
        ]))
        unrated = Dataset("Links", "links", ["Text", "URL"], [["Home", "http://x.test"]])
        return SiteData(start_url="http://x.test", datasets=[table, unrated], fetched_at="2026-01-01")

    def test_xlsx_gets_a_field_quality_sheet_for_rated_tables_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = site_export.write_xlsx(self._site(), Path(tmp) / "site.xlsx")
            from openpyxl import load_workbook
            workbook = load_workbook(path)
            self.assertIn("Field quality", workbook.sheetnames)
            sheet = workbook["Field quality"]
            rows = [[cell.value for cell in row] for row in sheet.iter_rows()]
            self.assertEqual(rows[0], ["Table", "Column", "Filled", "Missing", "Missing %"])
            # Only the rated "Products" table should appear; "Links" has confidence == -1 (not rated).
            tables_listed = {row[0] for row in rows[1:]}
            self.assertEqual(tables_listed, {"Products"})
            phone_row = next(row for row in rows[1:] if row[1] == "Phone")
            self.assertEqual(phone_row, ["Products", "Phone", "1", "2", "66.7%"])

    def test_xlsx_has_no_field_quality_sheet_when_nothing_is_rated(self):
        site = SiteData(start_url="http://x.test", datasets=[
            Dataset("Links", "links", ["Text", "URL"], [["Home", "http://x.test"]]),
        ])
        with tempfile.TemporaryDirectory() as tmp:
            path = site_export.write_xlsx(site, Path(tmp) / "site.xlsx")
            from openpyxl import load_workbook
            workbook = load_workbook(path)
            self.assertNotIn("Field quality", workbook.sheetnames)

    def test_json_export_includes_field_quality_per_rated_table(self):
        data = site_export.site_to_dict(self._site())
        products = next(t for t in data["tables"] if t["name"] == "Products")
        links = next(t for t in data["tables"] if t["name"] == "Links")
        self.assertEqual(links["field_quality"], [])
        phone = next(f for f in products["field_quality"] if f["column"] == "Phone")
        self.assertEqual(phone, {"column": "Phone", "rows": 3, "filled": 1, "missing": 2, "missing_percent": 66.7})

    def test_markdown_report_calls_out_fields_with_notable_gaps(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = site_export.write_markdown(self._site(), Path(tmp) / "site.md")
            text = path.read_text(encoding="utf-8")
            self.assertIn("Phone (66.7% missing)", text)

    def test_markdown_report_says_nothing_when_no_field_has_a_notable_gap(self):
        table = score_dataset(Dataset("Products", "table", ["Name", "Price"], [["Alpha", "$10"], ["Beta", "$5"]]))
        site = SiteData(start_url="http://x.test", datasets=[table])
        with tempfile.TemporaryDirectory() as tmp:
            path = site_export.write_markdown(site, Path(tmp) / "site.md")
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("notable gaps", text)


if __name__ == "__main__":
    unittest.main()
