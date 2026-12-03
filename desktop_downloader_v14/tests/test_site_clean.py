"""Cleaning, real numbers/dates and safe merging of repeated rows."""
import json
import sys
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_clean
import site_export
import site_scraper
from site_test_support import allow_local_test_servers

_proxy_allow_patch = None

def setUpModule():
    global _proxy_allow_patch
    _proxy_allow_patch = allow_local_test_servers()
    _proxy_allow_patch.start()

def tearDownModule():
    if _proxy_allow_patch is not None:
        _proxy_allow_patch.stop()

from site_scraper import Dataset


class NumberTests(unittest.TestCase):
    def test_common_price_styles(self):
        cases = {"$1,249.50": ("1249.50", "$"), "Rs 1,249": ("1249", "Rs"), "1.249,50 €": ("1249.50", "€"),
                 "12,5": ("12.5", ""), "1.234.567": ("1234567", ""), "(500)": ("-500", ""), "-3.5": ("-3.5", ""),
                 "799.00": ("799.00", ""), "PKR 2,500": ("2500", "PKR"), "£9.99": ("9.99", "£")}
        for text, (number, currency) in cases.items():
            self.assertEqual(site_clean.parse_number(text), (Decimal(number), currency), text)

    def test_things_that_are_not_quantities_are_left_alone(self):
        for text in ("16 GB", "00123", "+92 300 1234567", "abc", "9780140449136", "12 apples", "1-2", ""):
            self.assertIsNone(site_clean.parse_number(text), text)

    def test_dates(self):
        parse = site_clean.parse_date
        self.assertEqual(parse("March 5, 2024")[0].date(), date(2024, 3, 5))
        self.assertEqual(parse("5 Mar 2024")[0].date(), date(2024, 3, 5))
        self.assertEqual(parse("2024-03-05T10:30:00Z"), (parse("2024-03-05 10:30")[0], True))
        self.assertIsNone(parse("05/03/2024"))                          # ambiguous without proof
        self.assertEqual(parse("05/03/2024", "dmy")[0].date(), date(2024, 3, 5))
        self.assertEqual(parse("05/03/2024", "mdy")[0].date(), date(2024, 5, 3))
        self.assertEqual(site_clean._slash_order(["25/03/2024", "05/03/2024"]), "dmy")
        self.assertIsNone(site_clean._slash_order(["05/03/2024"]))


class CleanDatasetTests(unittest.TestCase):
    def make(self):
        return Dataset("Products", "items", ["Title", "Link", "Price", "Added", "Phone", "Notes"], [
            ["  Alpha 14 ", "http://x.test/a", "$1,249.50", "March 5, 2024", "+92 300 1234567", "N/A"],
            ["Beta &amp; Co", "http://x.test/b", "$999", "April 1, 2024", "+92 300 7654321", "-"],
            ["Alpha 14", "http://x.test/a", "$1,249.50", "March 5, 2024", "+92 300 1234567", ""],      # repeat of row 1
            ["Gamma", "http://x.test/c", "", "May 9, 2024", "+92 300 1111111", ""],
        ])

    def test_text_numbers_dates_and_repeats(self):
        cleaned, done = site_clean.clean_dataset(self.make())
        self.assertEqual(cleaned.headers, ["Title", "Link", "Price", "Added", "Phone", "Price currency"])  # Notes: all empty -> removed
        self.assertEqual([r[0] for r in cleaned.rows], ["Alpha 14", "Beta & Co", "Gamma"])
        self.assertEqual([r[2] for r in cleaned.rows], ["1249.50", "999.00", ""])
        self.assertEqual([r[3] for r in cleaned.rows], ["2024-03-05", "2024-04-01", "2024-05-09"])
        self.assertEqual(cleaned.rows[0][4], "+92 300 1234567")                    # phone untouched
        self.assertEqual([r[5] for r in cleaned.rows], ["$", "$", ""])
        self.assertEqual(cleaned.types, ["text", "text", "number:2", "date", "text", "text"])
        text = " ".join(done)
        self.assertIn("1 repeated row(s) merged", text)
        self.assertIn("'Price' became numbers", text)
        self.assertIn("'Added' became dates", text)
        self.assertGreaterEqual(cleaned.confidence, 0)

    def test_input_is_not_modified(self):
        data = self.make()
        before = [list(r) for r in data.rows]
        site_clean.clean_dataset(data)
        self.assertEqual(data.rows, before)

    def test_rows_that_contradict_are_never_merged(self):
        ds = Dataset("T", "items", ["Title", "Price"], [["Alpha", "10"], ["Alpha", "12"], ["Beta", "5"]])
        cleaned, _ = site_clean.clean_dataset(ds)
        self.assertEqual(len(cleaned.rows), 3)

    def test_compatible_rows_fill_each_others_gaps(self):
        ds = Dataset("T", "items", ["Title", "Link", "Price", "Brand"],
                     [["Alpha", "http://x/a", "10", ""], ["Alpha", "http://x/a", "", "Acme"], ["Beta", "http://x/b", "7", "Bolt"]])
        cleaned, _ = site_clean.clean_dataset(ds)
        self.assertEqual(cleaned.rows[0], ["Alpha", "http://x/a", "10", "Acme"])
        self.assertEqual(len(cleaned.rows), 2)

    def test_repeats_across_pages_ignore_the_source_page_column(self):
        ds = Dataset("T", "items", ["Title", "Link", "Source page"], [["A", "http://x/a", "http://x/1"], ["A", "http://x/a", "http://x/2"]])
        cleaned, _ = site_clean.clean_dataset(ds)
        self.assertEqual(len(cleaned.rows), 1)

    def test_id_like_columns_and_ambiguous_dates_are_left_as_text(self):
        ds = Dataset("T", "table", ["Order ID", "Day"], [["1001", "05/03/2024"], ["1002", "06/03/2024"], ["1003", "07/03/2024"]])
        cleaned, _ = site_clean.clean_dataset(ds)
        self.assertEqual(cleaned.types, ["text", "text"])
        self.assertEqual(cleaned.rows[0], ["1001", "05/03/2024"])

    def test_dedupe_can_be_switched_off(self):
        ds = Dataset("T", "table", ["A"], [["x"], ["x"]])
        self.assertEqual(len(site_clean.clean_dataset(ds, dedupe=False)[0].rows), 2)
        self.assertEqual(len(site_clean.clean_dataset(ds)[0].rows), 1)

    def test_pages_overview_is_not_touched(self):
        ds = Dataset("Pages", "pages", ["URL"], [["a"], ["a"]])
        self.assertIs(site_clean.clean_dataset(ds)[0], ds)


class ExportTests(unittest.TestCase):
    def site(self):
        ds = Dataset("Products", "items", ["Title", "Price", "Added"], [["A", "$1,249.50", "March 5, 2024"], ["B", "$10", "April 1, 2024"]])
        site = site_scraper.SiteData("http://x.test/", datasets=[ds])
        site_clean.clean_site(site)
        return site

    def test_json_has_real_numbers_and_excel_has_real_cells(self):
        site = self.site()
        data = site_export.site_to_dict(site)
        self.assertEqual(data["tables"][0]["rows"][0]["Price"], 1249.5)
        self.assertEqual(data["tables"][0]["rows"][1]["Price"], 10.0)
        with tempfile.TemporaryDirectory() as tmp:
            path = site_export.write_xlsx(site, Path(tmp) / "a.xlsx")
            from openpyxl import load_workbook
            sheet = load_workbook(path)["Products"]
            self.assertEqual(sheet["B2"].value, 1249.5)
            self.assertEqual(sheet["B2"].number_format, "0.00")
            self.assertEqual(str(sheet["C2"].value)[:10], "2024-03-05")
            self.assertIsInstance(sheet["B2"].value, float)

    def test_csv_keeps_plain_numbers(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = site_export.write_csv_files(self.site(), Path(tmp))
            self.assertIn("1249.50", files[0].read_text(encoding="utf-8-sig"))

    def test_cleaning_notes_explain_what_changed(self):
        self.assertTrue(any("Cleaned 'Products'" in n for n in self.site().notes))

    def test_unclean_tables_export_exactly_as_before(self):
        ds = Dataset("T", "table", ["A", "B"], [["$5", "x"]])
        site = site_scraper.SiteData("http://x.test/", datasets=[ds])
        self.assertEqual(site_export.site_to_dict(site)["tables"][0]["rows"][0], {"A": "$5", "B": "x"})


class ScrapeIntegrationTests(unittest.TestCase):
    def test_scrape_option_cleans_the_tables(self):
        import http.server
        import threading
        from unittest import mock
        html = ("<html><body><table><tr><th>Item</th><th>Price</th></tr>"
                "<tr><td> Pen </td><td>$1,200.50</td></tr><tr><td>Ink</td><td>$30</td></tr><tr><td>pen</td><td>1200.50</td></tr></table></body></html>").encode()

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200 if self.path != "/robots.txt" else 404)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with mock.patch.object(site_scraper, "_validate_public_url", side_effect=lambda u: u):
                base = f"http://127.0.0.1:{server.server_address[1]}/"
                raw = site_scraper.scrape(base)
                cleaned = site_scraper.scrape(base, clean=True)
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(raw.datasets[0].rows[0][1], "$1,200.50")
        self.assertEqual(len(raw.datasets[0].rows), 3)
        self.assertEqual(cleaned.datasets[0].headers, ["Item", "Price", "Price currency"])
        self.assertEqual(cleaned.datasets[0].rows, [["Pen", "1200.50", "$"], ["Ink", "30.00", "$"]])


if __name__ == "__main__":
    unittest.main()
