"""Data-used counter and the size / free-space note on big downloads."""
import http.server
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import download_engine
from history_store import DownloadHistory
from usage_meter import METER, UsageMeter, usage_text

GIB = 1024 ** 3


class MeterTests(unittest.TestCase):
    def test_counts_and_resets(self):
        meter = UsageMeter()
        meter.add(100)
        meter.add(50)
        meter.add(-5)
        meter.add(0)
        self.assertEqual(meter.drain(), 150)
        self.assertEqual(meter.drain(), 0)

    def test_many_threads_lose_nothing(self):
        meter = UsageMeter()
        threads = [threading.Thread(target=lambda: [meter.add(1) for _ in range(2000)]) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(meter.drain(), 16000)

    def test_text(self):
        self.assertEqual(usage_text(1536, 3 * 1024 ** 2), "Data used: 1.5 KB today · 3.0 MB this month")


class HistoryTotalsTests(unittest.TestCase):
    def test_today_month_and_lifetime(self):
        with tempfile.TemporaryDirectory() as folder:
            history = DownloadHistory(Path(folder) / "h.db")
            history.add_usage("2026-11-30", 100)
            history.add_usage("2026-11-30", 50)
            history.add_usage("2026-11-02", 1000)
            history.add_usage("2026-10-31", 5000)
            history.add_usage("2026-11-30", 0)
            self.assertEqual(history.usage_totals("2026-11-30"), (150, 1150, 6150))
            self.assertEqual(history.usage_totals("2026-12-01"), (0, 0, 6150))


class SizeNoteTests(unittest.TestCase):
    def note(self, total, free, downloaded=0):
        usage = mock.Mock(free=free)
        with mock.patch("download_engine.shutil.disk_usage", return_value=usage):
            return download_engine.size_note(Path("."), total, downloaded)

    def test_small_download_with_plenty_of_room_says_nothing(self):
        self.assertEqual(self.note(200 * 1024 ** 2, 50 * GIB), "")

    def test_big_download_shows_size_and_free_space(self):
        self.assertEqual(self.note(4 * GIB, 18 * GIB), "Size 4.0 GB · 18.0 GB free here")

    def test_tight_space_warns(self):
        text = self.note(4 * GIB, 5 * GIB)
        self.assertTrue(text.startswith("Low space:"), text)
        self.assertIn("1.0 GB left", text)

    def test_already_downloaded_part_is_not_counted_again(self):
        # 1 GiB still to come on a drive with 3 GiB free: plenty left, so no low-space warning
        self.assertFalse(self.note(4 * GIB, 3 * GIB, downloaded=3 * GIB).startswith("Low space"))

    def test_unknown_size_or_unreadable_drive_says_nothing(self):
        self.assertEqual(self.note(0, 5 * GIB), "")
        with mock.patch("download_engine.shutil.disk_usage", side_effect=OSError):
            self.assertEqual(download_engine.size_note(Path("."), 5 * GIB), "")


PAYLOAD = bytes(range(256)) * 600


class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(len(PAYLOAD)))
        self.end_headers()
        self.wfile.write(PAYLOAD)

    do_HEAD = do_GET


class EngineCountsBytesTests(unittest.TestCase):
    def test_a_real_direct_download_is_counted(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        METER.drain()
        details = []
        with tempfile.TemporaryDirectory() as folder:
            download_engine.download_url(
                f"http://127.0.0.1:{server.server_address[1]}/clip.mp4", Path(folder),
                "direct file", "video", "best", "single video", threading.Event(),
                lambda status, percent, text: details.append(text))
        self.assertEqual(METER.drain(), len(PAYLOAD))


def _tk():
    try:
        import tkinter as tk
        if not hasattr(tk.Label, "configure"):
            raise unittest.SkipTest("tkinter is stubbed")
        root = tk.Tk()
        root.withdraw()
        return tk, root
    except Exception as error:
        raise unittest.SkipTest(f"Tk display unavailable: {error}")


class WholeAppTests(unittest.TestCase):
    def test_label_and_statistics_show_data_used(self):
        tk, root = _tk()
        root.destroy()
        os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp()
        import app as appmod
        root = tk.Tk()
        root.withdraw()

        def close():
            try:
                for after_id in root.tk.call("after", "info"):
                    root.tk.call("after", "cancel", after_id)
                root.destroy()
            except tk.TclError:
                pass
        self.addCleanup(close)
        window = appmod.DownloaderApp(root)
        METER.drain()
        self.assertEqual(window.data_used_text.get(), "")
        METER.add(5 * 1024 ** 2)
        window._flush_usage(repeat=False)
        self.assertEqual(window.data_used_text.get(), "Data used: 5.0 MB today · 5.0 MB this month")
        METER.add(1024 ** 2)
        window._flush_usage(repeat=False)
        self.assertIn("6.0 MB today", window.data_used_text.get())
        window.open_statistics_dashboard()
        root.update()
        texts = []

        def walk(widget):
            for child in widget.winfo_children():
                try:
                    texts.append(str(child.cget("text")))
                except tk.TclError:
                    pass
                walk(child)
        walk(window._statistics_window)
        self.assertTrue(any("6.0 MB today" in t and "in total" in t for t in texts), texts)
        window._statistics_window.destroy()


if __name__ == "__main__":
    unittest.main()
