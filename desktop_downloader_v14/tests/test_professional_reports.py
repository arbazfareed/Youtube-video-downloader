import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import professional_reports
from history_store import DownloadHistory
from site_scraper import Dataset, PageData, SiteData


class ProfessionalReportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.history = DownloadHistory(
            Path(self.temporary.name) / "history.sqlite3",
        )
        self.site = SiteData(
            start_url="https://example.test/catalog",
            pages=[
                PageData(
                    url="https://example.test/catalog",
                    title="Example catalog",
                    text="A sample catalog page.",
                ),
            ],
            datasets=[
                Dataset(
                    name="Products",
                    kind="table",
                    headers=["Name", "Price"],
                    rows=[["Widget", "$10"], ["Adapter", "$5"]],
                    confidence=0.9,
                    reason="consistent rows",
                ),
            ],
            fetched_at="2026-12-23",
            notes=["Collected for a customer report"],
        )

    def test_report_settings_round_trip_and_template_selection(self):
        settings = professional_reports.ProfessionalReportSettings(
            branding=professional_reports.ReportBranding(
                company_name="Northstar Retail",
                report_title="Northstar market report",
                primary_color="123ABC",
            ),
            selected_template="customer",
        )
        professional_reports.save_settings(self.history, settings)

        loaded = professional_reports.load_settings(self.history)

        self.assertEqual(loaded.branding.company_name, "Northstar Retail")
        self.assertEqual(
            professional_reports.selected_template(loaded).id,
            "customer",
        )

    def test_branded_docx_is_created(self):
        settings = professional_reports.ProfessionalReportSettings(
            branding=professional_reports.ReportBranding(
                company_name="Northstar Retail",
                report_title="Customer report",
                footer_text="Confidential customer report",
            ),
        )
        output = Path(self.temporary.name) / "report.docx"

        result = professional_reports.write_branded_docx(
            self.site,
            output,
            settings,
        )

        self.assertTrue(result.is_file())
        self.assertGreater(result.stat().st_size, 500)

    def test_excel_dashboard_is_created_with_chart_and_tables(self):
        settings = professional_reports.ProfessionalReportSettings()
        output = Path(self.temporary.name) / "report.xlsx"

        result = professional_reports.write_dashboard_xlsx(
            self.site,
            output,
            settings,
        )

        self.assertTrue(result.is_file())
        self.assertGreater(result.stat().st_size, 500)

    def test_pdf_report_is_created(self):
        settings = professional_reports.ProfessionalReportSettings()
        output = Path(self.temporary.name) / "report.pdf"

        result = professional_reports.write_pdf(
            self.site,
            output,
            settings,
        )

        self.assertTrue(result.is_file())
        self.assertGreater(result.stat().st_size, 500)
        self.assertEqual(output.read_bytes()[:4], b"%PDF")

    def test_combined_markdown_report_is_created(self):
        settings = professional_reports.ProfessionalReportSettings(
            branding=professional_reports.ReportBranding(
                company_name="Combined Customer",
                report_title="Combined site report",
            ),
        )
        output = Path(self.temporary.name) / "combined.md"
        report = {
            "address": "https://example.test",
            "summary": "A combined summary",
            "pages": [{"url": "https://example.test"}],
            "tables": [{"name": "Products"}],
        }

        result = professional_reports.write_combined_markdown(
            [("Example site", report)],
            output,
            settings,
        )

        text = result.read_text(encoding="utf-8")
        self.assertIn("Combined site report", text)
        self.assertIn("Combined Customer", text)
        self.assertIn("Example site", text)
