import struct
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

import growing_media as gm


def box(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


FTYP = box(b"ftyp", b"isom" + bytes(12))
MOOV = box(b"moov", bytes(400))
MDAT = box(b"mdat", bytes(range(256)) * 2000)


class ReadyTests(unittest.TestCase):
    def check(self, name, data):
        folder = Path(tempfile.mkdtemp())
        path = folder / name
        path.write_bytes(data)
        return gm.check_ready(path)[0]

    def test_mp4_with_index_first_is_ready_as_soon_as_the_index_is_in(self):
        full = FTYP + MOOV + MDAT
        self.assertEqual(self.check("a.mp4.part", full[:len(FTYP) + len(MOOV) + 10]), "ready")
        self.assertEqual(self.check("a.mp4.part", full[:len(FTYP) + 100]), "not_yet")

    def test_mp4_with_index_at_the_end_cannot_play_early(self):
        self.assertEqual(self.check("a.mp4.part", FTYP + MDAT), "unsupported")

    def test_just_started_is_not_ready(self):
        self.assertEqual(self.check("a.mp4.part", FTYP), "not_yet")
        self.assertEqual(self.check("a.mp4.part", b""), "not_yet")

    def test_mkv_and_webm_need_a_valid_header_and_a_little_data(self):
        header = b"\x1a\x45\xdf\xa3" + bytes(300 * 1024)
        self.assertEqual(self.check("a.webm.part", header), "ready")
        self.assertEqual(self.check("a.webm.part", header[:1000]), "not_yet")
        self.assertEqual(self.check("a.mkv.part", b"junk" * 5000), "unsupported")

    def test_other_formats_wait_for_half_a_megabyte(self):
        self.assertEqual(self.check("a.ts.part", bytes(1000)), "not_yet")
        self.assertEqual(self.check("a.ts.part", bytes(600 * 1024)), "ready")

    def test_missing_file(self):
        self.assertEqual(gm.check_ready(Path(tempfile.mkdtemp()) / "nope.mp4.part")[0], "not_yet")

    def test_names(self):
        self.assertEqual(gm.final_path_for(Path("/x/a.mp4.part")), Path("/x/a.mp4"))
        self.assertEqual(gm.final_path_for(Path("/x/a.mp4")), Path("/x/a.mp4"))


def get(url, rng=None):
    request = urllib.request.Request(url, headers={"Range": rng} if rng else {})
    with urllib.request.urlopen(request, timeout=10) as response:
        return response.status, dict(response.headers), response.read()


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.part = self.folder / "v.mp4.part"
        self.data = bytes(range(256)) * 4000          # ~1 MB
        self.downloading = True
        self.servers = []

    def tearDown(self):
        for server in self.servers:
            server.stop()

    def serve(self, wait=5.0):
        server = gm.GrowingServer(self.part, lambda: self.downloading, wait_seconds=wait)
        self.servers.append(server)
        return server

    def meta(self, total):
        self.part.with_name(self.part.name + ".meta").write_text('{"total": %d}' % total)

    def test_known_length_serves_ranges_like_a_normal_file(self):
        self.part.write_bytes(self.data[:600_000])
        self.meta(len(self.data))
        server = self.serve()
        status, headers, body = get(server.url, "bytes=1000-1999")
        self.assertEqual((status, body), (206, self.data[1000:2000]))
        self.assertEqual(headers["Content-Range"], f"bytes 1000-1999/{len(self.data)}")
        status, headers, body = get(server.url, "bytes=0-0")
        self.assertEqual(headers["Content-Range"], f"bytes 0-0/{len(self.data)}")

    def test_reading_past_what_is_downloaded_waits_for_the_download(self):
        self.part.write_bytes(self.data[:500_000])
        self.meta(len(self.data))
        server = self.serve()

        def writer():
            time.sleep(0.8)
            with self.part.open("ab") as handle:
                handle.write(self.data[500_000:])
        threading.Thread(target=writer).start()
        started = time.time()
        status, _headers, body = get(server.url, "bytes=400000-")
        self.assertEqual(body, self.data[400_000:])
        self.assertGreater(time.time() - started, 0.5)      # it really waited

    def test_download_finishing_mid_stream_switches_to_the_final_file(self):
        self.part.write_bytes(self.data[:500_000])
        self.meta(len(self.data))
        server = self.serve()

        def finish():
            time.sleep(0.6)
            final = gm.final_path_for(self.part)
            final.write_bytes(self.data)
            self.part.unlink()                  # renaming must never be blocked by the player
            self.downloading = False
        threading.Thread(target=finish).start()
        _status, _headers, body = get(server.url, "bytes=0-")
        self.assertEqual(body, self.data)

    def test_unknown_length_streams_until_the_download_ends(self):
        self.part.write_bytes(self.data[:300_000])
        server = self.serve()

        def finish():
            time.sleep(0.6)
            with self.part.open("ab") as handle:
                handle.write(self.data[300_000:])
            time.sleep(0.4)
            gm.final_path_for(self.part).write_bytes(self.data)
            self.part.unlink()
            self.downloading = False
        threading.Thread(target=finish).start()
        status, headers, body = get(server.url)
        self.assertEqual(status, 200)
        self.assertNotIn("Content-Length", headers)
        self.assertEqual(body, self.data)

    def test_the_file_is_not_held_open_between_reads(self):
        self.part.write_bytes(self.data)
        self.meta(len(self.data))
        server = self.serve()
        get(server.url, "bytes=0-99")
        self.part.unlink()                       # would fail on Windows if a handle were left open
        self.part.with_name(self.part.name + ".meta").unlink()

    def test_wrong_token_and_past_the_end(self):
        self.part.write_bytes(self.data)
        self.meta(len(self.data))
        server = self.serve()
        with self.assertRaises(Exception):
            get(server.url.replace(server.token, "nope"))
        with self.assertRaises(Exception):
            get(server.url, f"bytes={len(self.data) + 5}-")


if __name__ == "__main__":
    unittest.main()
