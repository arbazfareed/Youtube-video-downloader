"""Scenario-based explanations for failed, empty, and low-confidence crawl results."""
import sys
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_diagnostics
import site_scraper


class CrawlDiagnosticsTests(unittest.TestCase):
    def test_report_explains_failures_empty_pages_and_low_confidence_tables(self):
        empty = site_scraper.PageData("https://example.test/app", notes=["JavaScript shell found"])
        article = site_scraper.PageData("https://example.test/article", text="Readable article text")
        weak = site_scraper.PageData(
            "https://example.test/products",
            datasets=[site_scraper.Dataset(
                "Products", "items", ["Name", "Price"], [["", ""]], confidence=0.2,
                reason="very few rows contain data")],
        )
        site = site_scraper.SiteData(
            "https://example.test/", pages=[empty, article, weak],
            failures=[{"url": "https://example.test/private", "reason": "robots",
                       "message": "robots.txt asks tools not to read this page"}],
            notes=["Wait selector '.products' was not found on the page.",
                   "Clicked the selected load-more button 2 time(s) on the page."],
        )

        report = site_diagnostics.dataset(site)
        findings = [dict(zip(report.headers, row)) for row in report.rows]

        self.assertEqual(report.name, "Crawl diagnostics")
        self.assertTrue(any(row["Check"] == "Page fetch" and "robots.txt" in row["Suggested next step"]
                            for row in findings))
        self.assertTrue(any(row["Check"] == "Readable content" and "JavaScript mode" in row["Suggested next step"]
                            for row in findings))
        self.assertTrue(any(row["Check"] == "Structured data" and "custom selectors" in row["Suggested next step"]
                            for row in findings))
        self.assertTrue(any(row["Check"] == "Table quality" and "20%" in row["Finding"]
                            for row in findings))
        self.assertTrue(any(row["Check"] == "JavaScript selector" for row in findings))
        self.assertTrue(any(row["Check"] == "Load-more action" for row in findings))


if __name__ == "__main__":
    unittest.main()
