import sys
import tempfile
import unittest
import gzip
import base64
import hashlib
import http.server
import threading
import requests
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import unique_features
import speed_schedule
from site_history import page_diffs_for_run
from history_store import DownloadHistory


class UniqueFeatureTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)

    def test_file_fingerprint_and_duplicate_detection(self):
        first = Path(self.temporary.name) / "first.bin"
        second = Path(self.temporary.name) / "second.bin"
        first.write_bytes(b"identical")
        second.write_bytes(b"identical")
        fingerprint = unique_features.file_fingerprint(first)
        record = type("Record", (), {
            "status": "Complete",
            "url": "https://example.test/first",
            "options": {
                "integrity_path": str(first),
                "integrity_sha256": fingerprint.sha256,
            },
        })()
        matches = unique_features.find_fingerprint_duplicates(second, [record])
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].sha256, fingerprint.sha256)

    def test_remote_hash_parser_rejects_non_digest_hints(self):
        digest = hashlib.sha256(b"same bytes").digest()
        encoded = base64.b64encode(digest).decode("ascii")
        self.assertEqual(
            unique_features.sha256_from_headers(
                {"Content-Digest": f"sha-256=:{encoded}:"}
            ),
            digest.hex(),
        )
        self.assertEqual(
            unique_features.sha256_from_headers(
                {"ETag": digest.hex(), "Content-Length": "9"}
            ),
            "",
        )

    def test_work_hours_window_is_applied_only_in_window(self):
        inside = unique_features.work_hours_limit(
            datetime(2026, 12, 23, 12, 0),
            9, 0, 18, 0, 1024 * 1024, None,
        )
        outside = unique_features.work_hours_limit(
            datetime(2026, 12, 23, 20, 0),
            9, 0, 18, 0, 1024 * 1024, None,
        )
        self.assertEqual(inside, 1024 * 1024)
        self.assertIsNone(outside)

    def test_work_hours_speed_schedule_preset(self):
        preset = speed_schedule.work_hours_window()
        self.assertEqual(speed_schedule.format_time(preset.start_minutes), "09:00")
        self.assertEqual(speed_schedule.format_time(preset.end_minutes), "18:00")

    def test_license_feature_preview_is_static_and_named(self):
        title, description = unique_features.preview_license_feature("professional exports")
        self.assertIn("report", title.lower())
        self.assertIn("Demo:", description)

    def test_page_diff_reports_added_removed_and_changed_text(self):
        previous = {
            "title": "Old title",
            "description": "Old description",
            "text": "One line.\nAnother line.",
            "headings": [(1, "Old heading")],
        }
        current = {
            "title": "New title",
            "description": "New description",
            "text": "One line.\nA third line.",
            "headings": [(1, "New heading")],
        }
        diff = unique_features.page_diff(previous, current)
        self.assertTrue(diff["added"] or diff["removed"] or diff["changed"])
        self.assertIn("last check", diff["diff"])
        self.assertIn("this check", diff["diff"])

    def test_page_diffs_for_run_exist_in_history_module(self):
        history = DownloadHistory(Path(self.temporary.name) / "history.sqlite3")
        self.assertTrue(callable(page_diffs_for_run))


class RealServerEdgeTests(unittest.TestCase):
    def test_prequeue_fingerprint_uses_explicit_remote_sha256(self):
        payload = b"the same downloaded bytes"
        digest = hashlib.sha256(payload).hexdigest()

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_HEAD(self):
                self.send_response(200)
                self.send_header("X-Checksum-SHA256", digest)
                self.end_headers()

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_address[1]}/archive.bin"

        with tempfile.TemporaryDirectory() as temporary:
            saved_file = Path(temporary) / "saved.bin"
            saved_file.write_bytes(payload)
            record = type("Record", (), {
                "status": "Complete",
                "url": "https://example.test/previous",
                "options": {
                    "integrity_path": str(saved_file),
                    "integrity_sha256": digest,
                },
            })()

            remote_digest = unique_features.probe_remote_sha256(url)
            matches = unique_features.find_remote_sha256_duplicates(remote_digest, [record])
            self.assertEqual(remote_digest, digest)
            self.assertEqual([match.path for match in matches], [str(saved_file.resolve())])

            saved_file.write_bytes(b"changed since download")
            self.assertEqual(
                unique_features.find_remote_sha256_duplicates(remote_digest, [record]),
                [],
            )

    def test_gzip_and_range_headers_work_against_a_local_http_server(self):
        plain = b"0123456789abcdef"
        payload = gzip.compress(plain)

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                range_header = self.headers.get("Range", "")
                start = 0
                end = len(plain) - 1
                if range_header.startswith("bytes="):
                    requested = range_header.removeprefix("bytes=").split("-", 1)[0]
                    try:
                        start = int(requested)
                    except ValueError:
                        start = 0
                ranged = bool(range_header.startswith("bytes="))
                body = plain[start:end + 1] if ranged else payload
                self.send_response(206 if ranged else 200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(body)))
                if ranged:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(plain)}")
                else:
                    self.send_header("Content-Encoding", "gzip")
                self.end_headers()
                self.wfile.write(body)

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_address[1]}/archive.bin"

        full = requests.get(url, timeout=5)
        partial = requests.get(url, headers={"Range": "bytes=4-"}, timeout=5)

        self.assertEqual(full.status_code, 200)
        self.assertEqual(full.headers.get("Accept-Ranges"), "bytes")
        self.assertTrue(full.headers.get("Content-Encoding") == "gzip")
        self.assertEqual(full.content, plain)
        self.assertEqual(partial.status_code, 206)
        self.assertEqual(partial.headers.get("Content-Range"), "bytes 4-15/16")
        self.assertEqual(partial.content, plain[4:])
