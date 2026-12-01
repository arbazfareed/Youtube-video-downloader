"""'Will it fit?' planner: sizes, time, disk room and the recommended quality."""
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

import fit_planner as fp

GIB = 1024 ** 3
INFO = {"title": "Demo", "duration": 600, "formats": [
    {"height": None, "vcodec": "none", "acodec": "mp4a", "abr": 128, "tbr": 128},
    {"height": 1080, "vcodec": "avc1", "acodec": "none", "filesize": 900_000_000},
    {"height": 720, "vcodec": "avc1", "acodec": "none", "tbr": 1500},
    {"height": 360, "vcodec": "avc1", "acodec": "none", "tbr": 400},
    {"height": 1080, "vcodec": "none", "acodec": "none", "format_note": "storyboard"},
]}


class PlanTests(unittest.TestCase):
    def test_everything_fits_picks_the_best_quality(self):
        plan = fp.build_plan(INFO, free=50 * GIB, speed=2_000_000)
        self.assertEqual(plan.recommended.label, "1080p (Full HD)")
        self.assertEqual([o.label for o in plan.options], ["1080p (Full HD)", "720p (HD)", "360p", "Audio only"])
        self.assertTrue(plan.message.startswith("Best quality fits"))
        top = plan.options[0]
        self.assertAlmostEqual(top.seconds, top.size / 2_000_000)
        self.assertEqual(top.size, 900_000_000 + 9_600_000)

    def test_tight_space_recommends_the_best_that_fits_and_says_why(self):
        plan = fp.build_plan(INFO, free=int(1.2 * GIB), speed=None)
        self.assertEqual(plan.recommended.label, "720p (HD)")
        self.assertIn("will not fit", plan.message)
        self.assertIsNone(plan.options[0].seconds)
        self.assertEqual(fp.human_time(None), "unknown speed")

    def test_nothing_fits(self):
        plan = fp.build_plan(INFO, free=100_000_000, speed=1_000_000)
        self.assertIsNone(plan.recommended)
        self.assertIn("Nothing fits", plan.message)
        self.assertIn("Audio only", plan.message)

    def test_playlist_sizes_are_multiplied(self):
        entry = dict(INFO)
        plan = fp.build_plan({"title": "Mix", "playlist_count": 10, "entries": [entry]}, free=500 * GIB, speed=1e6)
        single = fp.build_plan(INFO, free=500 * GIB, speed=1e6)
        self.assertEqual(plan.options[0].size, single.options[0].size * 10)
        self.assertIn("10 videos", plan.message)

    def test_combined_formats_without_separate_audio(self):
        info = {"duration": 100, "formats": [{"height": 720, "vcodec": "avc1", "acodec": "mp4a", "filesize": 50_000_000}]}
        plan = fp.build_plan(info, free=10 * GIB, speed=5e6)
        self.assertEqual(plan.options[0].size, 50_000_000)
        self.assertFalse(plan.options[0].estimated)

    def test_unknown_sizes_are_explained(self):
        plan = fp.build_plan({"formats": [{"height": 720, "vcodec": "avc1", "acodec": "mp4a"}]}, free=GIB, speed=None)
        self.assertIn("does not say how big", plan.message)

    def test_helpers(self):
        self.assertEqual(fp.human_size(1536), "2 KB")
        self.assertEqual(fp.human_size(5 * GIB), "5.0 GB")
        self.assertEqual(fp.human_time(95), "1 min")
        self.assertEqual(fp.human_time(3 * 3600 + 120), "3 h 2 min")
        self.assertEqual(fp.label_for(1000), "720p (HD)")
        self.assertIsNone(fp.average_speed([0, 5, 6]))
        self.assertEqual(fp.average_speed([0, 100, 200, 300]), 200)
        with tempfile.TemporaryDirectory() as tmp:
            self.assertGreater(fp.free_space(Path(tmp) / "not" / "made" / "yet"), 0)


class DirectLinkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        body = b"x" * 3_000_000

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_HEAD(self):
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()

        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_address[1]}/file.bin"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_a_plain_file_link_uses_its_content_length(self):
        info = fp.fetch_info(self.url)
        plan = fp.build_plan(info, free=GIB, speed=1_000_000)
        self.assertEqual(plan.options[0].size, 3_000_000)
        self.assertEqual(plan.options[0].label, "This file")
        self.assertAlmostEqual(plan.options[0].seconds, 3.0)


class WindowTests(unittest.TestCase):
    def setUp(self):
        import os
        import tkinter as tk
        try:
            tk.Tk().destroy()
        except tk.TclError:
            self.skipTest("no display")
        os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp()
        import app as appmod
        self.tk = tk
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self._close)
        self.app = appmod.DownloaderApp(self.root)

    def _close(self):
        try:
            for after_id in self.root.tk.call("after", "info"):
                self.root.tk.call("after", "cancel", after_id)
            self.root.destroy()
        except self.tk.TclError:
            pass

    def _pump(self, seconds):
        import time
        end = time.time() + seconds
        while time.time() < end:
            self.root.update()
            time.sleep(0.02)

    def test_button_reads_sizes_and_shows_the_recommendation(self):
        self.app.url_entry.insert(0, "https://example.com/watch?v=abc")
        with mock.patch("fit_planner.fetch_info", return_value=INFO), \
                mock.patch("fit_planner.free_space", return_value=int(1.2 * GIB)), \
                mock.patch.object(self.app, "_fit_plan_dialog") as dialog:
            self.app.will_it_fit()
            self._pump(1.5)
        plan = dialog.call_args[0][0]
        self.assertEqual(plan.recommended.label, "720p (HD)")
        self.assertIn("Best that fits", self.app.link_feedback_var.get())

    def test_use_this_quality_sets_the_resolution_box(self):
        plan = fp.build_plan(INFO, free=int(1.2 * GIB), speed=None)
        self.app._fit_plan_dialog(plan)
        self._pump(0.3)
        dialog = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
        button = [w for f in dialog.winfo_children() if f.winfo_class() == "TFrame" for w in f.winfo_children()
                  if str(w.cget("text")) == "Use this quality"][0]
        button.invoke()
        self.assertEqual(self.app.quality.get(), "720p (HD)")

    def test_errors_and_bad_links_are_explained(self):
        with mock.patch("tkinter.messagebox.showerror") as shown:
            self.app.url_entry.insert(0, "not a link")
            self.app.will_it_fit()
        self.assertTrue(shown.called)
        self.app.url_entry.delete(0, "end")
        self.app.url_entry.insert(0, "https://example.com/x")
        with mock.patch("fit_planner.fetch_info", side_effect=RuntimeError("blocked")), \
                mock.patch("tkinter.messagebox.showerror") as shown:
            self.app.will_it_fit()
            self._pump(1.5)
        self.assertIn("blocked", shown.call_args[0][1])


if __name__ == "__main__":
    unittest.main()
