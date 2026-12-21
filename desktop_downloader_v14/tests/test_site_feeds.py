"""Regression coverage for public RSS and Atom website feeds."""
import sys
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_scraper
from site_scraper import ScrapeError


RSS_FEED = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
  <channel>
    <title>Regression Feed</title>
    <description><![CDATA[Latest <em>updates</em> from the site.]]></description>
    <link>https://feeds.example/</link>
    <language>en</language>
    <item>
      <title>First story</title>
      <link>/stories/first</link>
      <pubDate>Tue, 19 May 2026 10:30:00 GMT</pubDate>
      <dc:creator>Alex Writer</dc:creator>
      <description><![CDATA[<p>A <strong>useful</strong> summary.</p>]]></description>
      <category>Research</category>
      <guid isPermaLink="false">story-1</guid>
    </item>
  </channel>
</rss>"""


ATOM_FEED = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xml:lang="en-GB">
  <title>Release Notes</title>
  <subtitle>Product updates</subtitle>
  <updated>2026-05-19T10:30:00Z</updated>
  <entry>
    <title>Version 2 release</title>
    <link rel="self" href="https://updates.example/entries/2"/>
    <link rel="alternate" href="/releases/2"/>
    <id>urn:release:2</id>
    <published>2026-05-19T10:00:00Z</published>
    <author><name>Ada Lovelace</name></author>
    <summary type="xhtml"><div xmlns="http://www.w3.org/1999/xhtml">
      A <strong>safer</strong> update
    </div></summary>
    <category term="release"/>
  </entry>
</feed>"""


class XMLFeedResponseTests(unittest.TestCase):
    def test_rss_response_becomes_readable_records_and_links(self):
        page = site_scraper._page_from_response(
            "https://feeds.example/frontpage.xml", 200,
            "application/rss+xml; charset=utf-8", RSS_FEED,
        )

        self.assertEqual(page.title, "Regression Feed")
        self.assertEqual(page.language, "en")
        self.assertEqual(page.description, "Latest updates from the site.")
        self.assertEqual(page.status, 200)
        self.assertEqual(page.meta["feed:type"], "RSS")
        dataset = page.datasets[0]
        self.assertEqual(dataset.name, "Feed items")
        self.assertEqual(dataset.kind, "structured")
        record = dict(zip(dataset.headers, dataset.rows[0]))
        self.assertEqual(record["title"], "First story")
        self.assertEqual(record["author"], "Alex Writer")
        self.assertEqual(record["summary"], "A useful summary.")
        self.assertEqual(record["categories"], "Research")
        self.assertEqual(record["id"], "story-1")
        self.assertIn("First story", page.text)
        self.assertIn("Alex Writer", [entity["name"] for entity in page.entities])
        self.assertEqual(page.links[0]["url"], "https://feeds.example/stories/first")
        self.assertEqual(page.links[0]["type"], "internal")

    def test_atom_response_reads_namespaced_entry_fields_and_xhtml_summary(self):
        page = site_scraper._page_from_response(
            "https://updates.example/feed", 200, "application/atom+xml", ATOM_FEED,
        )

        self.assertEqual(page.title, "Release Notes")
        self.assertEqual(page.language, "en-GB")
        self.assertEqual(page.description, "Product updates")
        self.assertEqual(page.meta["feed:type"], "Atom")
        record = dict(zip(page.datasets[0].headers, page.datasets[0].rows[0]))
        self.assertEqual(record["title"], "Version 2 release")
        self.assertEqual(record["author"], "Ada Lovelace")
        self.assertEqual(record["summary"], "A safer update")
        self.assertEqual(record["categories"], "release")
        self.assertEqual(record["id"], "urn:release:2")
        self.assertIn("Ada Lovelace", [entity["name"] for entity in page.entities])
        self.assertEqual(page.links[0]["url"], "https://updates.example/releases/2")

    def test_non_feed_xml_keeps_the_existing_page_parser(self):
        page = site_scraper._page_from_response(
            "https://catalog.example/catalog.xml", 200, "application/xml",
            "<catalog><title>Catalog</title><entry>One</entry></catalog>",
        )

        self.assertNotIn("feed:type", page.meta)

    def test_malformed_declared_feed_reports_a_parse_error(self):
        with self.assertRaises(ScrapeError):
            site_scraper._page_from_response(
                "https://feeds.example/broken.xml", 200, "application/rss+xml",
                "<rss><channel>",
            )


if __name__ == "__main__":
    unittest.main()
