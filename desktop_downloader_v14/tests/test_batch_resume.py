"""An interrupted batch of sites carries on instead of starting again."""
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_batch
import site_scraper

PAGE = """<html><head><title>Shop</title></head><body><main><h1>Shop</h1>
<div class="grid"><div class="card"><h3><a href="/p/1">Alpha</a></h3><span class="price">$10.00</span></div>
<div class="card"><h3><a href="/p/2">Beta</a></h3><span class="price">$20.00</span></div>
<div class="card"><h3><a href="/p/3">Gamma</a></h3><span class="price">$30.00</span></div></div></main></body></html>"""


def fake_site(url):
    page = site_scraper.parse_page(PAGE, url)
    return site_scraper.SiteData(url, pages=[page], datasets=list(page.datasets))


URLS = [f"https://site{i}.test" for i in range(1, 7)]


class BatchResumeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.batch = self.root / "website-batch-20261204-0900"
        self.progress = self.batch / site_batch.PROGRESS_NAME
        self.signature = site_batch.batch_signature(URLS, follow="none", max_pages=1)

    def run_batch(self, scrape, **kw):
        kw.setdefault("workers", 1)
        return site_batch.run_batch(URLS, self.batch / "sites", gap=0, formats=("json",), scrape_fn=scrape,
                                    progress_file=self.progress, signature=self.signature, **kw)

    def test_a_stopped_run_continues_with_only_the_sites_that_are_left(self):
        stop = threading.Event()
        first_calls = []

        def scrape_then_stop(url, **kw):
            first_calls.append(url)
            if len(first_calls) == 3:
                stop.set()                       # the person presses Stop while site 3 is being read
            return fake_site(url)

        first = self.run_batch(scrape_then_stop, cancelled=stop.is_set)
        self.assertEqual([r.status for r in first], ["ok", "ok", "ok", "cancelled", "cancelled", "cancelled"])
        self.assertFalse(json.loads(self.progress.read_text(encoding="utf-8"))["finished"])

        second_calls = []

        def scrape_rest(url, **kw):
            second_calls.append(url)
            return fake_site(url)

        second = self.run_batch(scrape_rest)
        self.assertEqual(second_calls, URLS[3:])                 # nothing was read twice
        self.assertEqual([r.status for r in second], ["ok"] * 6)
        self.assertEqual([r.url for r in second], URLS)
        for result in second[:3]:                                 # the earlier results keep their saved files
            self.assertTrue(result.folder and Path(result.folder).is_dir(), result)
            self.assertEqual(result.rows, 3)
        self.assertIn("Saved earlier", second[0].message)
        self.assertTrue(json.loads(self.progress.read_text(encoding="utf-8"))["finished"])
        self.assertEqual(len(site_batch.counts(second)), 1)

    def test_failed_sites_are_tried_again_but_saved_ones_are_not(self):
        def first(url, **kw):
            if url.endswith("2.test"):
                raise site_scraper.ScrapeError("The site is down.", "network")
            return fake_site(url)

        results = self.run_batch(first)
        self.assertEqual(results[1].status, "failed")
        calls = []

        def second(url, **kw):
            calls.append(url)
            return fake_site(url)

        results = self.run_batch(second)
        self.assertEqual(calls, [URLS[1]])
        self.assertEqual([r.status for r in results], ["ok"] * 6)

    def test_robots_skips_are_remembered_too(self):
        def first(url, **kw):
            if url.endswith("1.test"):
                raise site_scraper.RobotsDisallowed(url)
            return fake_site(url)

        self.run_batch(first)
        calls = []
        self.run_batch(lambda url, **kw: calls.append(url) or fake_site(url))
        self.assertEqual(calls, [])

    def test_different_options_never_reuse_old_results(self):
        self.run_batch(lambda url, **kw: fake_site(url))
        other = site_batch.batch_signature(URLS, follow="site", max_pages=50)
        self.assertEqual(site_batch.load_progress(self.progress, other), {})
        self.assertEqual(len(site_batch.load_progress(self.progress, self.signature)), 6)
        self.assertNotEqual(site_batch.batch_signature(URLS, follow="none", max_pages=1),
                            site_batch.batch_signature(URLS[:-1], follow="none", max_pages=1))
        self.assertEqual(site_batch.batch_signature(URLS, follow="none", max_pages=1),
                         site_batch.batch_signature(list(reversed(URLS)), follow="none", max_pages=1))

    def test_a_damaged_progress_file_is_ignored_not_fatal(self):
        self.batch.mkdir(parents=True)
        for junk in ("{not json", "[]", '{"signature": 5}', ""):
            self.progress.write_text(junk, encoding="utf-8")
            self.assertEqual(site_batch.load_progress(self.progress, self.signature), {})
            self.assertIsNone(site_batch.find_unfinished(self.root, self.signature))
        calls = []
        results = self.run_batch(lambda url, **kw: calls.append(url) or fake_site(url))
        self.assertEqual(len(calls), 6)
        self.assertEqual([r.status for r in results], ["ok"] * 6)

    def test_only_an_unfinished_run_of_the_same_job_is_offered(self):
        stop = threading.Event()
        count = []

        def scrape(url, **kw):
            count.append(url)
            if len(count) == 2:
                stop.set()
            return fake_site(url)

        self.run_batch(scrape, cancelled=stop.is_set)
        found = site_batch.find_unfinished(self.root, self.signature)
        self.assertEqual(found, (self.batch, 2))
        self.assertIsNone(site_batch.find_unfinished(self.root, "another-job"))
        self.run_batch(lambda url, **kw: fake_site(url))                  # finishes the job
        self.assertIsNone(site_batch.find_unfinished(self.root, self.signature))

    def test_without_a_progress_file_nothing_changes(self):
        calls = []
        results = site_batch.run_batch(URLS[:2], self.batch / "sites", gap=0, formats=("json",),
                                       scrape_fn=lambda url, **kw: calls.append(url) or fake_site(url))
        self.assertEqual([r.status for r in results], ["ok", "ok"])
        self.assertFalse(self.progress.exists())


if __name__ == "__main__":
    unittest.main()
