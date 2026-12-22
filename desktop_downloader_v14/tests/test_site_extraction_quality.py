"""Deep regression coverage for contact, entity, metadata, media, and export quality."""
import csv
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_export
import site_scraper


RICH_PAGE = """<!doctype html>
<html lang="en">
<head>
  <title>Example contact page</title>
  <meta name="description" content="Public contact details">
  <meta name="description" content="Second description">
  <meta name="publisher" content="Example Organization">
  <meta name="csrf-token" content="do-not-export-this">
  <meta itemprop="keywords" content="support, contacts">
  <meta property="og:site_name" content="Example Organization">
</head>
<body>
  <main>
    <h1>Contact</h1>
    <p>Phone: +1 (415) 555-2671. Updated 2026-12-21. Price $799.00.</p>
    <p>Write to team [at] example [dot] test for general help.</p>
    <a href="mailto:hello@example.test?subject=Support">Email us</a>
    <a href="tel:+1-800-555-0100">Call support</a>
    <a href="tel:+1-800-555-0198;ext=42">Sales extension</a>
    <a href="https://www.linkedin.com/company/example-org">LinkedIn</a>
    <a href="https://www.instagram.com/example_org">Instagram</a>
    <a href="/files/guide.pdf" download>Guide</a>
    <a href="/media/overview.mp4">Overview video</a>
    <address>123 Main Street, Springfield, CA 90210</address>
    <figure><img src="/logo.png" alt="Example Organization logo">
      <figcaption>Head office logo</figcaption></figure>
    <div itemscope itemtype="https://schema.org/Person">
      <span itemprop="name">Grace Example</span>
      <span itemprop="jobTitle">Support manager</span>
      <a itemprop="email" href="mailto:grace@example.test">Grace's email</a>
      <span itemprop="telephone">+1 212 555 0182</span>
    </div>
    <div itemscope itemtype="https://schema.org/PostalAddress">
      <span itemprop="streetAddress">45 Oak Avenue</span>
      <span itemprop="addressLocality">Riverton</span>
      <span itemprop="postalCode">10001</span>
    </div>
    <script type="application/ld+json">
    {
      "@context": "https://schema.org",
      "@graph": [
        {
          "@type": "Person",
          "name": "Ada Example",
          "jobTitle": "Director",
          "worksFor": {"@type": "Organization", "name": "Example Organization"},
          "email": "ada@example.test",
          "telephone": "+44 20 7946 0958",
          "sameAs": ["https://www.linkedin.com/in/ada-example"]
        },
        {
          "@type": "Organization",
          "name": "Example Organization",
          "url": "https://example.test/",
          "email": "contact@example.test",
          "faxNumber": "+1-800-555-0199",
          "address": {
            "@type": "PostalAddress",
            "streetAddress": "123 Main Street",
            "addressLocality": "Springfield",
            "addressRegion": "CA",
            "postalCode": "90210",
            "addressCountry": "US"
          },
          "contactPoint": {
            "@type": "ContactPoint",
            "contactType": "sales",
            "telephone": "+1-800-555-0101"
          }
        },
        {
          "@type": "ImageObject",
          "url": "/schema-logo.png",
          "caption": "Structured organization logo"
        }
      ]
    }
    </script>
  </main>
  <footer>Contact footer@example.test for accessibility support.</footer>
</body>
</html>"""


class ExtractionQualityTests(unittest.TestCase):
    def setUp(self):
        self.page = site_scraper.parse_page(RICH_PAGE, "https://example.test/contact")

    def test_contacts_include_evidence_and_normalized_phone_values(self):
        self.assertIn("hello@example.test", self.page.contacts["emails"])
        self.assertIn("ada@example.test", self.page.contacts["emails"])
        self.assertIn("grace@example.test", self.page.contacts["emails"])
        self.assertIn("team@example.test", self.page.contacts["emails"])
        self.assertIn("footer@example.test", self.page.contacts["emails"])
        self.assertIn("+1 (415) 555-2671", self.page.contacts["phones"])
        self.assertIn("+44 20 7946 0958", self.page.contacts["phones"])
        self.assertIn("+1 212 555 0182", self.page.contacts["phones"])
        self.assertNotIn("+1 212 555 0182 45", self.page.contacts["phones"])
        self.assertIn("+1-800-555-0100", self.page.contacts["phones"])
        self.assertIn("+1-800-555-0198 ext 42", self.page.contacts["phones"])
        self.assertNotIn("2026-12-21", self.page.contacts["phones"])
        self.assertNotIn("$799.00", self.page.contacts["phones"])
        self.assertIn("+1-800-555-0199", self.page.contacts["faxes"])
        self.assertTrue(any("Springfield" in address for address in self.page.contacts["addresses"]))
        self.assertTrue(any("US" in address for address in self.page.contacts["addresses"]))
        self.assertEqual(len(self.page.contacts["addresses"]), 2)
        self.assertTrue(any("Riverton" in address for address in self.page.contacts["addresses"]))
        self.assertTrue(any(profile.endswith("/company/example-org") for profile in self.page.contacts["social_profiles"]))
        phone = next(detail for detail in self.page.contact_details
                     if detail["kind"] == "phone" and detail["value"] == "+1 (415) 555-2671")
        self.assertEqual(phone["normalized"], "+14155552671")
        self.assertEqual(phone["source"], "visible text")
        self.assertEqual(phone["confidence"], 0.96)
        extension = next(detail for detail in self.page.contact_details
                         if detail["value"] == "+1-800-555-0198 ext 42")
        self.assertEqual(extension["normalized"], "+18005550198x42")

    def test_phone_extraction_ignores_code_examples_and_date_noise(self):
        html = """<html><body>
          <pre>fib(0) = 0 >>> fib(1) = 1 >>> fib(10) = 55</pre>
          <p>PSF Grants Funding Round: May 1 - September 30, 2026.</p>
          <p>Copyright 2026-2027. Updated 2026-12-21. Version 3.14.2.</p>
          <p>(415) 555-2671</p>
        </body></html>"""
        page = site_scraper.parse_page(html, "https://example.test/")

        self.assertEqual(page.contacts.get("phones", []), ["(415) 555-2671"])

    def test_people_organizations_and_microdata_are_normalized(self):
        people = {str(entity["name"]): entity for entity in self.page.entities if entity["type"] == "Person"}
        organizations = [entity for entity in self.page.entities if entity["type"] == "Organization"]
        self.assertEqual(people["Ada Example"]["role"], "Director")
        self.assertEqual(people["Ada Example"]["organization"], "Example Organization")
        self.assertIn("Grace Example", people)
        self.assertEqual(people["Grace Example"]["email"], "grace@example.test")
        self.assertEqual(people["Grace Example"]["phone"], "+1 212 555 0182")
        organization = next(entity for entity in organizations if entity["name"] == "Example Organization")
        self.assertEqual(organization["email"], "contact@example.test")
        self.assertIn("Springfield", organization["address"])
        self.assertIn("JSON-LD", organization["source"])

    def test_metadata_keeps_descriptive_values_but_filters_secret_like_keys(self):
        self.assertEqual(self.page.meta["description"], "Public contact details")
        self.assertEqual(self.page.meta["description#2"], "Second description")
        self.assertEqual(self.page.meta["publisher"], "Example Organization")
        self.assertEqual(self.page.meta["itemprop:keywords"], "support, contacts")
        self.assertFalse(any("csrf-token" in key for key in self.page.meta))
        self.assertFalse(any("do-not-export-this" in value for value in self.page.meta.values()))

    def test_links_and_images_include_categories_platforms_and_captions(self):
        links = {link["text"]: link for link in self.page.links}
        self.assertEqual(links["LinkedIn"]["category"], "social profile")
        self.assertEqual(links["LinkedIn"]["platform"], "LinkedIn")
        self.assertEqual(links["Guide"]["category"], "document")
        self.assertEqual(links["Overview video"]["category"], "media")
        images = {image["url"]: image for image in self.page.images}
        self.assertEqual(images["https://example.test/logo.png"]["caption"], "Head office logo")
        self.assertEqual(images["https://example.test/logo.png"]["source"], "img element")
        self.assertEqual(images["https://example.test/schema-logo.png"]["caption"],
                         "Structured organization logo")
        self.assertEqual(images["https://example.test/schema-logo.png"]["source"], "JSON-LD")

    def test_json_and_table_exports_preserve_the_richer_fields(self):
        site = site_scraper.SiteData(self.page.url, pages=[self.page])
        exported = site_export.site_to_dict(site)["pages"][0]
        self.assertEqual(exported["contact_details"], self.page.contact_details)
        self.assertEqual(exported["entities"], self.page.entities)
        tables = {table.name: table for table in site_export._all_tables(site)}
        self.assertIn("Evidence source", tables["Contacts"].headers)
        self.assertIn("Social profiles", tables["People and organizations"].headers)
        self.assertIn("Category", tables["Links"].headers)
        self.assertIn("Caption", tables["Images"].headers)
        self.assertIn("Discovery source", tables["Images"].headers)
        phone_table = tables["Contacts"]
        phone_rows = [dict(zip(phone_table.headers, row)) for row in phone_table.rows]
        self.assertTrue(any(row["Normalized"] == "+14155552671" for row in phone_rows))

    def test_richer_contact_and_entity_data_survives_file_exports(self):
        site = site_scraper.SiteData(self.page.url, pages=[self.page])
        with tempfile.TemporaryDirectory() as temporary:
            _, files = site_export.export_site(
                site, Path(temporary), ("csv", "json", "md", "sqlite"),
            )
            json_path = next(path for path in files if path.suffix == ".json")
            data = json.loads(json_path.read_text(encoding="utf-8"))
            self.assertIn("contact_details", data["pages"][0])
            self.assertIn("entities", data["pages"][0])

            contacts_csv = next(path for path in files if "contacts" in path.stem)
            with contacts_csv.open(encoding="utf-8-sig", newline="") as handle:
                contact_rows = list(csv.DictReader(handle))
            self.assertTrue(any(row["Normalized"] == "+14155552671" for row in contact_rows))

            markdown_path = next(path for path in files if path.suffix == ".md")
            markdown = markdown_path.read_text(encoding="utf-8")
            self.assertIn("## Contacts", markdown)
            self.assertIn("## People and organizations", markdown)

            database = sqlite3.connect(next(path for path in files if path.suffix == ".sqlite"))
            try:
                tables = {row[1] for row in database.execute('SELECT * FROM "_tables"')}
                self.assertIn("People and organizations", tables)
                self.assertTrue(database.execute(
                    'SELECT 1 FROM "contacts" WHERE "Normalized" = ?',
                    ("+14155552671",),
                ).fetchone())
            finally:
                database.close()

    def test_page_export_tables_are_present_when_optional_page_fields_are_empty(self):
        url = "https://example.test/empty"
        site = site_scraper.SiteData(url, pages=[site_scraper.PageData(url)])
        expected = {"Pages", "Page details", "Headings", "Text blocks"}
        tables = {table.name: table for table in site_export._all_tables(site)}

        self.assertTrue(expected.issubset(tables))
        self.assertEqual(tables["Page details"].rows, [])
        self.assertEqual(tables["Headings"].rows, [])
        self.assertEqual(tables["Text blocks"].rows, [])

        with tempfile.TemporaryDirectory() as temporary:
            folder, files = site_export.export_site(site, Path(temporary), ("csv", "xlsx"))
            from openpyxl import load_workbook
            workbook = load_workbook(next(path for path in files if path.suffix == ".xlsx"))
            self.assertTrue(expected.issubset(set(workbook.sheetnames)))
            csv_names = {path.name for path in (folder / "csv").glob("*.csv")}
            for name in ("pages", "page-details", "headings", "text-blocks"):
                self.assertTrue(any(filename.endswith(f"-{name}.csv") for filename in csv_names), name)

    def test_crawl_coverage_distinguishes_known_and_unchecked_link_outcomes(self):
        source = site_scraper.PageData("https://example.test/")
        source.links = [
            {"url": "https://www.example.test/fetched/?utm_source=nav", "text": "Fetched", "type": "internal"},
            {"url": "https://example.test/broken", "text": "Broken", "type": "internal"},
            {"url": "https://example.test/later", "text": "Later", "type": "internal"},
            {"url": "https://outside.test/page", "text": "External", "type": "external"},
            {"url": "https://example.test/later", "text": "Later", "type": "internal"},
        ]
        fetched = site_scraper.PageData("http://www.example.test/fetched/", status=200)
        site = site_scraper.SiteData(
            source.url,
            pages=[source, fetched],
            failures=[{"url": "http://example.test/broken", "reason": "http", "message": "HTTP 404"}],
        )

        coverage = site_scraper.crawl_coverage_dataset(site)

        if coverage is None:
            self.fail("Expected coverage for pages with discovered links")
        self.assertEqual(coverage.name, "Crawl coverage")
        outcomes = {row[1]: row for row in coverage.rows}
        self.assertEqual(outcomes["Fetched"][4:6], ["Fetched", "200"])
        self.assertEqual(outcomes["Broken"][4], "Failed")
        self.assertIn("HTTP 404", outcomes["Broken"][6])
        self.assertEqual(outcomes["Later"][4], "Not attempted")
        self.assertEqual(outcomes["External"][4], "Not checked")
        self.assertEqual(len(coverage.rows), 4)

        site.datasets.append(coverage)
        exported = {table.name: table for table in site_export._all_tables(site)}
        self.assertIn("Crawl coverage", exported)
        self.assertEqual(exported["Crawl coverage"].rows, coverage.rows)


if __name__ == "__main__":
    unittest.main()
