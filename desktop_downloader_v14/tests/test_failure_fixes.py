"""One-click fixes for failed downloads, and updating yt-dlp inside the running app."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from failure_actions import fix_actions


def _keys(message, **kw):
    return [a.key for a in fix_actions(message, **kw)[1]]


class PlannerTests(unittest.TestCase):
    def test_each_cause_gets_the_matching_fix(self):
        self.assertEqual(_keys("HTTP Error 401: Unauthorized"), ["cookies"])
        self.assertEqual(_keys("Sign in to confirm you're not a bot"), ["cookies"])
        self.assertEqual(_keys("403 Client Error: Forbidden"), ["fresh_link", "retry"])
        self.assertEqual(_keys("Insufficient disk space: this download needs"), ["folder"])
        self.assertEqual(_keys("HTTP Error 429: Too Many Requests"), ["retry"])
        self.assertEqual(_keys("Unsupported URL: https://x"), ["update", "fresh_link"])
        self.assertEqual(_keys("the link redirects in a loop"), ["fresh_link"])

    def test_drm_and_live_offer_no_fix(self):
        self.assertEqual(_keys("This video is DRM protected"), [])
        self.assertEqual(_keys("This live event will begin in 3 hours"), [])

    def test_packaged_app_never_offers_the_update_button(self):
        self.assertNotIn("update", _keys("Unsupported URL: https://x", can_update=False))
        self.assertNotIn("update", _keys("something odd", can_update=False))
        self.assertIn("update", _keys("something odd"))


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


class DialogTests(unittest.TestCase):
    def test_buttons_call_back_and_extra_failures_are_counted(self):
        from failure_dialog import FailureDialog
        tk, root = _tk()
        self.addCleanup(root.destroy)
        picked = []
        actions = fix_actions("HTTP Error 429: Too Many Requests")[1]
        dialog = FailureDialog(root, "Download failed", "cause", "step", "raw details", actions, picked.append)
        self.assertEqual(len(dialog.action_buttons), 1)
        dialog.add_more()
        dialog.add_more()
        self.assertIn("2 more", dialog._more.cget("text"))
        dialog.action_buttons[0].invoke()
        self.assertEqual(picked, ["retry"])
        self.assertFalse(dialog.winfo_exists())


class WholeAppFixTests(unittest.TestCase):
    def setUp(self):
        tk, root = _tk()
        root.destroy()
        os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp()
        import app as appmod
        self.tk = tk
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self._close)
        self.app = appmod.DownloaderApp(self.root)
        self.app.jobs.insert("", 0, iid="1", values=("Failed", "—", "boom", "/tmp", "https://x/y"))
        self.app.download_options["1"] = {
            "url": "https://x/y", "destination": Path("/tmp"), "browser_cookies": "none"}
        self.app._download_paths["1"] = Path("/tmp")
        self.submitted = []
        self.app._submit_download = self.submitted.append

    def _close(self):
        try:
            for after_id in self.root.tk.call("after", "info"):
                self.root.tk.call("after", "cancel", after_id)
            self.root.destroy()
        except self.tk.TclError:
            pass

    def test_retry_requeues_the_failed_download(self):
        self.app._run_failure_fix("1", "retry")
        self.assertEqual(self.submitted, ["1"])
        self.assertEqual(self.app.jobs.set("1", "status"), "Queued")

    def test_cookies_fix_stores_the_new_cookies_and_retries(self):
        def pick():
            self.app.browser_cookies.set("file:/tmp/c.txt")
        self.app._choose_cookies_file = pick
        self.app._run_failure_fix("1", "cookies")
        self.assertEqual(self.app.download_options["1"]["browser_cookies"], "file:/tmp/c.txt")
        self.assertEqual(self.submitted, ["1"])

    def test_cancelling_the_cookie_chooser_does_not_retry(self):
        self.app._choose_cookies_file = lambda: None
        self.app._run_failure_fix("1", "cookies")
        self.assertEqual(self.submitted, [])

    def test_folder_fix_changes_the_destination_and_retries(self):
        self.app._choose_folder = lambda: self.app.destination.set("/elsewhere")
        self.app._run_failure_fix("1", "folder")
        self.assertEqual(self.app.download_options["1"]["destination"], Path("/elsewhere"))
        self.assertEqual(self.submitted, ["1"])

    def test_fresh_link_fix_focuses_the_link_box(self):
        self.app._run_failure_fix("1", "fresh_link")
        self.assertEqual(self.submitted, [])
        self.assertIn("fresh link", self.app.progress_summary.get())

    def test_update_fix_updates_then_retries(self):
        class Now:
            def submit(self, fn, *a, **k):
                fn(*a, **k)
        self.app.executor = Now()
        with mock.patch("update_engine.update_ytdlp", return_value=("1.0", "2.0")) as updated:
            self.app._run_failure_fix("1", "update")
            self.root.update()
        self.assertTrue(updated.called)
        self.assertEqual(self.submitted, ["1"])

    def test_failed_update_shows_error_and_does_not_retry(self):
        class Now:
            def submit(self, fn, *a, **k):
                fn(*a, **k)
        self.app.executor = Now()
        with mock.patch("update_engine.update_ytdlp", side_effect=RuntimeError("no network")), \
                mock.patch("app_downloads.messagebox.showerror") as shown:
            self.app._run_failure_fix("1", "update")
            self.root.update()
        self.assertTrue(shown.called)
        self.assertEqual(self.submitted, [])

    def test_only_one_failure_window_at_a_time(self):
        self.app._show_failure_dialog("1", "HTTP Error 429: Too Many Requests")
        first = self.app._failure_dialog
        self.app._show_failure_dialog("1", "HTTP Error 429: Too Many Requests")
        self.assertIs(self.app._failure_dialog, first)
        self.assertIn("1 more", first._more.cget("text"))
        first.destroy()


class ReloadTests(unittest.TestCase):
    def test_reload_gives_the_engine_fresh_modules(self):
        import download_engine
        import update_engine
        old = download_engine.yt_dlp
        version = update_engine.reload_ytdlp()
        self.assertIsNot(download_engine.yt_dlp, old)
        self.assertEqual(version, download_engine.yt_dlp.version.__version__)
        self.assertIs(download_engine.yt_dlp, sys.modules["yt_dlp"])

    def test_packaged_app_refuses_the_in_place_update_clearly(self):
        import update_engine
        with mock.patch.object(sys, "frozen", True, create=True):
            self.assertTrue(update_engine.ytdlp_update_blocked())
            with self.assertRaises(update_engine.UpdateError) as raised:
                update_engine.update_ytdlp()
        self.assertIn("newest Smart Downloader release", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
