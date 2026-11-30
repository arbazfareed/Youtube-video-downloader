"""A download that was cut off continues from where it stopped - right away, after a
restart, or weeks later - and never mixes two versions of a changed file."""
import hashlib
import http.server
import os
import random
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path

import download_engine

SIZE = 16 * 1024 * 1024


def content(version):
    return random.Random(version).randbytes(SIZE)


class State:
    version = 1
    cut = 0.0          # fraction of each response to send before dropping the connection
    sent = 0
    lock = threading.Lock()


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.serve(False)

    def do_GET(self):
        self.serve(True)

    def serve(self, send_body):
        data = content(State.version)
        etag = f'"v{State.version}"'
        start, end, status = 0, SIZE - 1, 200
        rng, if_range = self.headers.get("Range"), self.headers.get("If-Range")
        match = re.match(r"bytes=(\d+)-(\d*)", rng or "")
        if match and (if_range is None or if_range == etag):
            start = int(match.group(1))
            end = int(match.group(2)) if match.group(2) else SIZE - 1
            status = 206
        body = data[start:end + 1]
        self.send_response(status)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("ETag", etag)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(len(body)))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{SIZE}")
        self.end_headers()
        if not send_body:
            return
        limit = int(len(body) * State.cut) if (State.cut and len(body) > 1000) else len(body)
        try:
            self.wfile.write(body[:limit])
        except OSError:
            pass
        with State.lock:
            State.sent += limit
        if limit < len(body):
            self.close_connection = True
            try:
                self.connection.shutdown(2)
            except OSError:
                pass


class ResumeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}/movie.mp4"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        State.version, State.cut, State.sent = 1, 0.0, 0
        self.folder = Path(tempfile.mkdtemp())

    def fetch(self, parallel):
        # custom headers switch the parallel path off, leaving the single-stream path
        headers = {} if parallel else {"X-Test": "1"}
        return download_engine.download_url(
            self.url, self.folder, "direct file", "video", "best", "single video",
            threading.Event(), lambda *a: None, custom_headers=headers,
            retry_policy=download_engine.RetryPolicy(attempts=1, base_delay=0, max_delay=0))

    def age_everything(self, days=15):
        old = time.time() - days * 86400
        for path in self.folder.rglob("*"):
            if path.is_file():
                os.utime(path, (old, old))

    def names(self):
        return sorted(p.name for p in self.folder.rglob("*") if p.is_file())

    def check_resume(self, parallel):
        State.cut = 0.6
        with self.assertRaises(RuntimeError):
            self.fetch(parallel)
        kept = sum(p.stat().st_size for p in self.folder.rglob("*") if ".part" in p.name and not p.name.endswith((".meta", ".json")))
        self.assertGreater(kept, 0, self.names())
        if parallel:
            # the finished pieces must survive the drop (they used to be thrown away)
            self.assertTrue(any("segment" in name for name in self.names()), self.names())
        self.age_everything()                       # "two weeks later", internet is back
        State.cut, State.sent = 0.0, 0
        result = Path(self.fetch(parallel))
        self.assertEqual(hashlib.sha256(result.read_bytes()).digest(), hashlib.sha256(content(1)).digest())
        self.assertLess(State.sent, SIZE - kept + 8, f"fetched {State.sent}, kept {kept}")
        self.assertLess(State.sent, SIZE * 0.8)
        self.assertEqual(self.names(), ["movie.mp4"])   # no leftovers

    def check_changed_file(self, parallel):
        State.cut = 0.6
        with self.assertRaises(RuntimeError):
            self.fetch(parallel)
        State.version, State.cut = 2, 0.0           # the file was replaced meanwhile
        result = Path(self.fetch(parallel))
        self.assertEqual(result.read_bytes(), content(2))
        self.assertEqual(self.names(), ["movie.mp4"])

    def test_single_stream_continues_after_two_weeks(self):
        self.check_resume(parallel=False)

    def test_parallel_download_keeps_finished_parts_and_continues(self):
        self.check_resume(parallel=True)

    def test_single_stream_restarts_cleanly_when_the_file_changed(self):
        self.check_changed_file(parallel=False)

    def test_parallel_download_restarts_cleanly_when_the_file_changed(self):
        self.check_changed_file(parallel=True)


if __name__ == "__main__":
    unittest.main()
