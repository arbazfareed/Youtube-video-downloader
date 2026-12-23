"""Saving images/documents: duplicates, size budget, manifest, safe addresses."""
import http.server
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_assets
import site_render_proxy
import site_scraper

FILES = {"/a.png": b"\x89PNG-A" * 50, "/a-copy.png": b"\x89PNG-A" * 50, "/b.png": b"\x89PNG-B" * 50,
         "/big.pdf": b"%PDF" + b"0" * 5000}


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = FILES.get(self.path)
        if body is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/png" if self.path.endswith(".png") else "application/pdf")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class AssetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.patch = mock.patch.object(site_scraper, "_validate_public_url", side_effect=lambda u: u)
        cls.patch.start()
        cls.proxy_patch = mock.patch.object(site_render_proxy, "is_allowed", return_value=True)
        cls.proxy_patch.start()

    @classmethod
    def tearDownClass(cls):
        cls.patch.stop()
        cls.proxy_patch.stop()
        cls.server.shutdown()
        cls.server.server_close()

    def site(self, paths):
        page = site_scraper.PageData(url=self.base + "/", images=[
            {"url": self.base + p, "alt": "", "width": "", "height": ""} for p in paths if p.endswith(".png")],
            links=[{"url": self.base + p, "text": "", "type": "internal"} for p in paths if p.endswith(".pdf")])
        return site_scraper.SiteData(self.base + "/", pages=[page])

    def test_same_file_under_two_addresses_is_kept_once_and_listed(self):
        with tempfile.TemporaryDirectory() as tmp:
            saved, problems = site_assets.save_assets(self.site(["/a.png", "/a-copy.png", "/b.png"]), Path(tmp), images=True)
            self.assertEqual(len(saved), 2)
            self.assertTrue(any("same file" in p for p in problems))
            self.assertEqual(len(list((Path(tmp) / "images").iterdir())), 2)
            lines = (Path(tmp) / "assets.csv").read_text(encoding="utf-8-sig").splitlines()
            self.assertEqual(len(lines), 3)
            self.assertIn("SHA-256", lines[0])

    def test_total_size_budget_stops_further_downloads(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(site_assets, "MAX_TOTAL_BYTES", 5200):
            saved, problems = site_assets.save_assets(
                self.site(["/big.pdf", "/a.png", "/b.png"]), Path(tmp), images=True, documents=True)
            total = sum(p.stat().st_size for p in saved)
            self.assertLessEqual(total, 5200)
            self.assertTrue(any("too large" in p or "limit" in p for p in problems))

    def test_cancellation_during_stream_removes_partial_asset(self):
        calls = {"count": 0}

        def cancel_after_first_chunk():
            calls["count"] += 1
            return calls["count"] >= 2

        with tempfile.TemporaryDirectory() as tmp:
            saved, problems = site_assets.save_assets(
                self.site(["/a.png"]), Path(tmp), images=True, cancelled=cancel_after_first_chunk)
            self.assertEqual(saved, [])
            self.assertTrue(any("cancelled while downloading" in problem for problem in problems))
            image_dir = Path(tmp) / "images"
            self.assertTrue(image_dir.is_dir())
            self.assertEqual(list(image_dir.iterdir()), [])
            self.assertFalse((Path(tmp) / "assets.csv").exists())

    def test_unsafe_addresses_are_refused_not_fetched(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(site_scraper, "_validate_public_url", wraps=None) as v:
            v.side_effect = lambda u: (_ for _ in ()).throw(site_scraper.ScrapeError("Unsafe or invalid website address: private", "unsafe_url"))
            saved, problems = site_assets.save_assets(self.site(["/a.png"]), Path(tmp), images=True)
        self.assertEqual(saved, [])
        self.assertIn("Unsafe", problems[0])

    def test_low_free_space_skips_asset_before_network_request(self):
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(site_assets.shutil, "disk_usage", return_value=mock.Mock(
                 free=site_assets.MIN_FREE_SPACE_BYTES - 1)), \
             mock.patch.object(site_assets, "safe_get") as request:
            saved, problems = site_assets.save_assets(self.site(["/a.png"]), Path(tmp), images=True)

        self.assertEqual(saved, [])
        self.assertTrue(any("free disk space" in problem for problem in problems))
        request.assert_not_called()

    def test_disk_reserve_during_stream_removes_partial_asset(self):
        calls = {"count": 0}

        def disk_usage(_path):
            calls["count"] += 1
            free = (
                site_assets.MIN_FREE_SPACE_BYTES + len(FILES["/a.png"]) + 1
                if calls["count"] == 1
                else site_assets.MIN_FREE_SPACE_BYTES + len(FILES["/a.png"]) - 1
            )
            return mock.Mock(free=free)

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            site_assets.shutil, "disk_usage", side_effect=disk_usage,
        ):
            saved, problems = site_assets.save_assets(self.site(["/a.png"]), Path(tmp), images=True)

        self.assertEqual(saved, [])
        self.assertTrue(any("preserve" in problem for problem in problems))
        image_dir = Path(tmp) / "images"
        self.assertEqual(list(image_dir.iterdir()) if image_dir.exists() else [], [])

    def test_document_links_include_structured_text_and_archive_formats(self):
        page = site_scraper.PageData(
            url=self.base + "/",
            links=[
                {"url": self.base + "/data.json", "text": "", "type": "internal"},
                {"url": self.base + "/details.html", "text": "", "type": "internal"},
                {"url": self.base + "/backup.tar.gz", "text": "", "type": "internal"},
                {"url": self.base + "/report.tsv", "text": "", "type": "internal"},
            ],
        )
        site = site_scraper.SiteData(self.base + "/", pages=[page])

        jobs = site_assets.collect_urls(site, images=False, documents=True)

        self.assertEqual(
            jobs,
            [
                ("files", self.base + "/data.json"),
                ("files", self.base + "/details.html"),
                ("files", self.base + "/backup.tar.gz"),
                ("files", self.base + "/report.tsv"),
            ],
        )

    def test_links_over_the_site_asset_limit_are_reported(self):
        page = site_scraper.PageData(
            url=self.base + "/",
            links=[
                {"url": f"{self.base}/file-{index}.json", "text": "", "type": "internal"}
                for index in range(site_assets.MAX_FILES + 1)
            ],
        )
        site = site_scraper.SiteData(self.base + "/", pages=[page])
        executor = mock.MagicMock()
        executor.__enter__.return_value = executor
        executor.map.return_value = [None] * site_assets.MAX_FILES
        proxy = mock.MagicMock()
        proxy.__enter__.return_value = proxy

        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(site_assets, "ThreadPoolExecutor", return_value=executor),
            mock.patch.object(site_render_proxy, "SafeProxy", return_value=proxy),
        ):
            saved, problems = site_assets.save_assets(
                site, Path(tmp), images=False, documents=True,
            )

        self.assertEqual(saved, [])
        self.assertTrue(any("1 additional asset link(s) skipped" in item for item in problems))


if __name__ == "__main__":
    unittest.main()
