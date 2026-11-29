import http.server
import os
import shutil
import threading
import unittest
from collections import namedtuple
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import yt_dlp
from yt_dlp.extractor.common import InfoExtractor

import download_engine
from download_engine import RetryPolicy, _check_stream_fits, _ensure_disk_space, format_size
from failure_explainer import explain_failure

Usage = namedtuple("Usage", "total used free")
MB = 1024 * 1024
FILE_SIZE = 3 * MB


class FormatSizeTests(unittest.TestCase):
    def test_reads_like_a_file_size(self):
        self.assertEqual(format_size(0), "0 bytes")
        self.assertEqual(format_size(900), "900 bytes")
        self.assertEqual(format_size(1536), "1.5 KB")
        self.assertEqual(format_size(320 * MB), "320.0 MB")
        self.assertEqual(format_size(int(1.4 * 1024 * MB)), "1.4 GB")
        self.assertEqual(format_size(250 * 1024 * MB), "250 GB")


class MessageTests(unittest.TestCase):
    def test_message_is_readable_and_says_what_to_do(self):
        with patch.object(shutil, "disk_usage", return_value=Usage(10, 0, 320 * MB)):
            with self.assertRaises(OSError) as raised:
                _ensure_disk_space(Path("/videos"), int(1.4 * 1024 * MB))
        text = str(raised.exception).replace("\\", "/")
        for part in ("Insufficient disk space", "1.4 GB", "320.0 MB", "/videos", "smaller quality"):
            self.assertIn(part, text)
        self.assertNotIn("bytes but only", text)

    def test_the_failure_helper_recognises_it(self):
        explanation, _ = explain_failure("Insufficient disk space: this download needs about 1.4 GB")
        self.assertIn("ran out of free space", explanation)

    def test_fits_exactly_is_allowed(self):
        with patch.object(shutil, "disk_usage", return_value=Usage(10, 0, 5 * MB)):
            _ensure_disk_space(Path("."), 5 * MB)


class StreamCheckTests(unittest.TestCase):
    def check(self, free, data, checked=None):
        with patch.object(shutil, "disk_usage", return_value=Usage(10, 0, free)):
            _check_stream_fits(Path("."), data, set() if checked is None else checked)

    def test_stops_when_the_rest_cannot_fit(self):
        with self.assertRaisesRegex(OSError, "Insufficient disk space"):
            self.check(100 * MB, {"filename": "a.mp4", "total_bytes": 500 * MB, "downloaded_bytes": 0})

    def test_counts_only_what_is_still_to_download(self):
        self.check(100 * MB, {"filename": "a.mp4", "total_bytes": 500 * MB, "downloaded_bytes": 450 * MB})

    def test_uses_the_estimate_when_the_exact_size_is_unknown(self):
        with self.assertRaises(OSError):
            self.check(1 * MB, {"filename": "a", "total_bytes_estimate": 50 * MB})

    def test_unknown_size_never_blocks(self):
        self.check(0, {"filename": "a"})

    def test_checks_each_stream_once(self):
        checked = set()
        self.check(100 * MB, {"filename": "a", "total_bytes": 1 * MB}, checked)
        self.check(0, {"filename": "a", "total_bytes": 999 * MB}, checked)       # same stream: skipped
        with self.assertRaises(OSError):
            self.check(0, {"filename": "b", "total_bytes": 999 * MB}, checked)   # new stream: checked

    def test_unreadable_drive_does_not_block(self):
        with patch.object(shutil, "disk_usage", side_effect=OSError("network share")):
            _check_stream_fits(Path("."), {"filename": "a", "total_bytes": 10 * MB}, set())


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(FILE_SIZE))
        self.end_headers()
        self.wfile.write(b"\0" * FILE_SIZE)

    def log_message(self, *args):
        pass


class _SizedSite(InfoExtractor):
    _VALID_URL = r"https?://sized\.test/(?P<id>\w+)"
    media_url = ""

    def _real_extract(self, url):
        return {"id": self._match_id(url), "title": "Sized video", "url": type(self).media_url, "ext": "mp4"}


_REAL_YOUTUBE_DL = yt_dlp.YoutubeDL


def _youtube_dl_with_site(options):
    downloader = _REAL_YOUTUBE_DL(options)
    downloader.add_info_extractor(_SizedSite())
    key = _SizedSite.ie_key()
    downloader._ies = {key: downloader._ies[key], **{k: v for k, v in downloader._ies.items() if k != key}}
    return downloader


class SiteDownloadEndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        _SizedSite.media_url = f"http://127.0.0.1:{cls.server.server_port}/video.mp4"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def run_download(self, free_bytes, folder):
        real_usage = shutil.disk_usage
        def fake_usage(path):
            return Usage(10**12, 0, free_bytes)
        with patch.dict(os.environ, {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}), \
             patch.object(yt_dlp, "YoutubeDL", _youtube_dl_with_site), \
             patch.object(download_engine.shutil, "disk_usage", fake_usage):
            return download_engine.download_url(
                "https://sized.test/abc", Path(folder), "auto", "video", "best", "single video",
                threading.Event(), lambda *_a: None, retry_policy=RetryPolicy(1, 0.0, 0.0))

    def test_a_full_disk_stops_the_download_with_a_clear_message_and_no_leftovers(self):
        with TemporaryDirectory() as folder:
            with self.assertRaises(Exception) as raised:
                self.run_download(1 * MB, folder)
            self.assertIn("Insufficient disk space", str(raised.exception))
            self.assertIn("3.0 MB", str(raised.exception))
            leftovers = [p for p in Path(folder).rglob("*") if p.is_file() and p.stat().st_size >= FILE_SIZE]
            self.assertEqual(leftovers, [])

    def test_enough_room_downloads_normally(self):
        with TemporaryDirectory() as folder:
            saved = Path(self.run_download(10 * 1024 * MB, folder))
            files = [saved] if saved.is_file() else [p for p in saved.rglob("*") if p.is_file()]
            self.assertTrue(any(p.stat().st_size == FILE_SIZE for p in files), files)


if __name__ == "__main__":
    unittest.main()
