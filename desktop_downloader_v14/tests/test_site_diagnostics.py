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

    def test_report_includes_selector_drift_and_domain_health(self):
        site = site_scraper.SiteData(
            "https://example.test/",
            notes=[
                "Selector/schema drift: rule 'Products' field(s) Price were always empty.",
                "Fallback selector used: Price.",
            ],
        )
        report = site_diagnostics.dataset(site, {
            "domain": "example.test",
            "requests": 4,
            "successes": 3,
            "success_rate": 0.75,
            "average_latency_ms": 125.0,
            "retries": 1,
            "blocks": 1,
            "block_rate": 0.25,
        })
        findings = [dict(zip(report.headers, row)) for row in report.rows]

        self.assertTrue(any(row["Check"] == "Extraction schema drift" for row in findings))
        self.assertTrue(any(row["Check"] == "Selector fallback" for row in findings))
        health = next(row for row in findings if row["Check"] == "Domain health")
        self.assertEqual(health["Severity"], "Warning")
        self.assertIn("75% success rate", health["Finding"])
        self.assertIn("1 restricted/throttled response", health["Finding"])


if __name__ == "__main__":
    unittest.main()
