"""The "Watch a channel/playlist" feature: adding a watch, the periodic check queuing
only videos it hasn't seen before, and the management window.

channel_watch.list_entries() is the only part that would otherwise touch the network
(through yt-dlp) or actually start a download (through the download engine), so both
are mocked here; everything else runs through the real Tk app, same as the other
window tests in this suite.
"""
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import channel_watch


class ChannelWatchWindowTests(unittest.TestCase):
    def setUp(self):
        import os
        import tkinter as tk
        try:
            probe = tk.Tk()
            probe.destroy()
        except tk.TclError:
            self.skipTest("no display")
        # DownloadHistory prefers LOCALAPPDATA over XDG_DATA_HOME when both are set (it picks
        # Windows's own convention first), so on Windows only setting XDG_DATA_HOME would leave
        # every test sharing one real, persistent history database - and with it, each other's
        # queued jobs and channel watches. Override both so each test gets its own, on every OS.
        # Restored afterwards: left set, LOCALAPPDATA especially would leak into later tests
        # (even in other test files, sharing the same process) and silently give them this
        # test's temp directory instead of their own fresh one, breaking their isolation.
        for _name in ("XDG_DATA_HOME", "LOCALAPPDATA"):
            _previous = os.environ.get(_name)
            self.addCleanup(lambda n=_name, v=_previous: (os.environ.pop(n, None) if v is None else os.environ.__setitem__(n, v)))
        os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp()
        os.environ["LOCALAPPDATA"] = tempfile.mkdtemp()
        import app as appmod
        self.tk = tk
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self._close)
        self.app = appmod.DownloaderApp(self.root)
        self.destination_folder = tempfile.mkdtemp()
        self.app.destination.set(self.destination_folder)
        self.popups = []
        for name, answer in (("showerror", "ok"), ("showinfo", "ok"), ("showwarning", "ok"), ("askyesno", False)):
            patcher = mock.patch(f"tkinter.messagebox.{name}",
                                 side_effect=lambda *a, _n=name, _r=answer, **k: self.popups.append((_n, a)) or _r)
            patcher.start()
            self.addCleanup(patcher.stop)
        # Never perform a real download: only check that one was queued.
        download_patcher = mock.patch("app_downloads.download_url", side_effect=AssertionError(
            "a watched video must only be queued, never actually downloaded, in this test"))
        download_patcher.start()
        self.addCleanup(download_patcher.stop)

    def _close(self):
        try:
            self.root.destroy()
        except self.tk.TclError:
            pass

    def _pump(self, seconds=0.3):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)

    def _pump_until(self, predicate, timeout=10, message="background channel-watch task did not finish"):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.root.update()
            if predicate():
                return
            time.sleep(0.01)
        self.root.update()
        self.assertTrue(predicate(), message)

    def _walk(self, widget):
        yield widget
        for child in widget.winfo_children():
            yield from self._walk(child)

    def _dialogs(self):
        return [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"]

    def _entries(self, ids):
        return [{"id": vid, "url": f"https://www.youtube.com/watch?v={vid}", "title": f"Video {vid}"}
                for vid in ids]

    # -------------------------------------------------------------- adding a watch

    def test_adding_a_watch_records_existing_videos_without_queuing_any_of_them(self):
        with mock.patch.object(channel_watch, "list_entries", return_value=self._entries(["a", "b", "c"])):
            self.app.open_channel_watch_dialog()
            dialog = self._dialogs()[-1]
            url_entry = [w for w in self._walk(dialog) if w.winfo_class() == "TEntry"][0]
            url_entry.insert(0, "https://www.youtube.com/@someone")
            add_button = [w for w in self._walk(dialog)
                          if w.winfo_class() == "TButton" and str(w.cget("text")) == "Add"][0]
            add_button.invoke()
            self._pump_until(lambda: not dialog.winfo_exists())
        watches = self.app._channel_watches()
        self.assertEqual(len(watches), 1)
        self.assertEqual(watches[0].url, "https://www.youtube.com/@someone")
        self.assertEqual(set(watches[0].known_ids), {"a", "b", "c"})
        self.assertIn("Watching 3 existing video(s)", watches[0].last_result)
        self.assertEqual(len(self.app.jobs.get_children()), 0)        # nothing queued yet

    def test_a_missing_link_is_reported_and_nothing_is_added(self):
        self.app.open_channel_watch_dialog()
        dialog = self._dialogs()[-1]
        add_button = [w for w in self._walk(dialog)
                      if w.winfo_class() == "TButton" and str(w.cget("text")) == "Add"][0]
        add_button.invoke()
        self.assertEqual(self.app._channel_watches(), [])
        self.assertTrue(dialog.winfo_exists())

    def test_a_failure_reading_the_link_is_reported_not_added(self):
        with mock.patch.object(channel_watch, "list_entries", side_effect=RuntimeError("could not reach that page")):
            self.app.open_channel_watch_dialog()
            dialog = self._dialogs()[-1]
            url_entry = [w for w in self._walk(dialog) if w.winfo_class() == "TEntry"][0]
            url_entry.insert(0, "https://www.youtube.com/@broken")
            add_button = [w for w in self._walk(dialog)
                          if w.winfo_class() == "TButton" and str(w.cget("text")) == "Add"][0]
            add_button.invoke()
            self._pump_until(lambda: "could not reach" in self._status_text(dialog))
        self.assertEqual(self.app._channel_watches(), [])
        self.assertTrue(dialog.winfo_exists())

    def _status_text(self, dialog):
        labels = [w for w in self._walk(dialog) if w.winfo_class() == "TLabel"]
        return " ".join(str(label.cget("text")) for label in labels)

    # -------------------------------------------------------------- checking a watch

    def _add_watch(self, known_ids, every_minutes=60):
        watch = channel_watch.ChannelWatch(
            url="https://www.youtube.com/@someone", folder=self.destination_folder,
            every_minutes=every_minutes, known_ids=list(known_ids))
        self.app._channel_watches_save(self.app._channel_watches() + [watch])
        return watch

    def test_checking_a_watch_queues_only_the_videos_not_seen_before(self):
        watch = self._add_watch(known_ids=["old1", "old2"])
        with mock.patch.object(channel_watch, "list_entries",
                               return_value=self._entries(["new1", "old1", "old2"])):
            self.app._channel_watch_run(watch)
            self._pump_until(lambda: self.app.jobs.get_children())
        self.assertEqual(len(self.app.jobs.get_children()), 1)
        updated = next(w for w in self.app._channel_watches() if w.id == watch.id)
        self.assertEqual(set(updated.known_ids), {"new1", "old1", "old2"})
        self.assertIn("Queued 1 new video(s)", updated.last_result)

    def test_checking_a_watch_with_nothing_new_queues_nothing(self):
        watch = self._add_watch(known_ids=["old1", "old2"])
        with mock.patch.object(channel_watch, "list_entries", return_value=self._entries(["old1", "old2"])):
            self.app._channel_watch_run(watch)
            self._pump_until(lambda: self.app._channel_watches()[0].last_result != "Not checked yet")
        self.assertEqual(len(self.app.jobs.get_children()), 0)
        self.assertEqual(self.app._channel_watches()[0].last_result, "No new videos")

    def test_a_failed_check_does_not_lose_the_previously_known_videos(self):
        watch = self._add_watch(known_ids=["old1"])
        with mock.patch.object(channel_watch, "list_entries", side_effect=RuntimeError("network blip")):
            self.app._channel_watch_run(watch)
            self._pump_until(lambda: self.app._channel_watches()[0].last_result != "Not checked yet")
        updated = self.app._channel_watches()[0]
        self.assertEqual(updated.known_ids, ["old1"])
        self.assertIn("Failed", updated.last_result)
        self.assertEqual(len(self.app.jobs.get_children()), 0)

    def test_the_new_video_is_saved_to_the_watchs_own_folder_not_whatever_the_form_currently_shows(self):
        watch_folder = tempfile.mkdtemp()
        watch = self._add_watch(known_ids=[])
        watch.folder = watch_folder
        self.app._channel_watches_save([watch])
        self.app.destination.set(tempfile.mkdtemp())      # a different folder selected in the main form
        with mock.patch.object(channel_watch, "list_entries", return_value=self._entries(["n1"])):
            self.app._channel_watch_run(watch)
            self._pump_until(lambda: self.app.jobs.get_children())
        records = [r for r in self.app.history.list_records(include_hidden=True)
                   if r.url == "https://www.youtube.com/watch?v=n1"]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].destination, watch_folder)

    def test_a_slow_check_does_not_freeze_the_window(self):
        released = threading.Event()

        def slow_list_entries(url):
            released.wait(timeout=5)
            return self._entries(["n1"])

        watch = self._add_watch(known_ids=[])
        with mock.patch.object(channel_watch, "list_entries", side_effect=slow_list_entries):
            self.app._channel_watch_run(watch)
            responded = []
            self.root.after(10, lambda: responded.append(True))
            self._pump_until(lambda: responded, timeout=3,
                             message="the app stopped responding while the channel was being checked")
            self.assertEqual(len(self.app.jobs.get_children()), 0)      # not back yet
            released.set()
            self._pump_until(lambda: self.app.jobs.get_children())

    def test_the_tick_checks_only_watches_that_are_due(self):
        due_watch = self._add_watch(known_ids=[])
        not_due_watch = channel_watch.ChannelWatch(
            url="https://www.youtube.com/@later", folder=self.destination_folder,
            every_minutes=60, next_run=time.time() + 10_000)
        self.app._channel_watches_save([
            w for w in self.app._channel_watches() if w.id != due_watch.id
        ] + [due_watch, not_due_watch])
        calls = []
        with mock.patch.object(channel_watch, "list_entries",
                               side_effect=lambda url: calls.append(url) or []):
            self.app._channel_watch_tick()
            self._pump_until(lambda: calls)
        self._pump(0.2)
        self.assertEqual(calls, [due_watch.url])

    # -------------------------------------------------------------- management window

    def test_the_management_window_lists_watches_and_can_remove_one(self):
        watch = self._add_watch(known_ids=["a"])
        self.app.channel_watch_window()
        window = self._dialogs()[-1]
        tree = [w for w in self._walk(window) if w.winfo_class() == "Treeview"][0]
        self.assertEqual(list(tree.get_children()), [watch.id])
        tree.selection_set(watch.id)
        stop_button = [w for w in self._walk(window)
                       if w.winfo_class() == "TButton" and str(w.cget("text")) == "Stop watching"][0]
        stop_button.invoke()
        self.assertEqual(self.app._channel_watches(), [])
        self.assertEqual(list(tree.get_children()), [])

    def test_check_now_from_the_management_window_updates_its_row(self):
        watch = self._add_watch(known_ids=[])
        self.app.channel_watch_window()
        window = self._dialogs()[-1]
        tree = [w for w in self._walk(window) if w.winfo_class() == "Treeview"][0]
        tree.selection_set(watch.id)
        with mock.patch.object(channel_watch, "list_entries", return_value=self._entries(["n1"])):
            check_button = [w for w in self._walk(window)
                           if w.winfo_class() == "TButton" and str(w.cget("text")) == "Check now"][0]
            check_button.invoke()
            self._pump_until(lambda: tree.set(watch.id, "last") != "Not checked yet")
        self.assertIn("Queued 1 new video(s)", tree.set(watch.id, "last"))


if __name__ == "__main__":
    unittest.main()
