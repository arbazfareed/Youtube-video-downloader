"""The speed schedule feature: time-of-day windows that throttle (or lift the throttle
on) the shared download speed cap, and the management window for them.
"""
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import speed_schedule


class FixedDatetime:
    """A drop-in replacement for datetime.datetime whose .now() always returns a fixed,
    chosen local time, so tests never depend on the real wall clock."""

    def __init__(self, hour: int, minute: int) -> None:
        self._hour, self._minute = hour, minute

    def now(self):
        return self

    @property
    def hour(self) -> int:
        return self._hour

    @property
    def minute(self) -> int:
        return self._minute


class SpeedScheduleWindowTests(unittest.TestCase):
    def setUp(self):
        import os
        import tkinter as tk
        try:
            probe = tk.Tk()
            probe.destroy()
        except tk.TclError:
            self.skipTest("no display")
        # DownloadHistory prefers LOCALAPPDATA over XDG_DATA_HOME when both are set, so both
        # must be overridden for each test to get its own isolated history database on every OS.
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
        self.popups = []
        for name, answer in (("showerror", "ok"), ("showinfo", "ok"), ("showwarning", "ok"), ("askyesno", False)):
            patcher = mock.patch(f"tkinter.messagebox.{name}",
                                 side_effect=lambda *a, _n=name, _r=answer, **k: self.popups.append((_n, a)) or _r)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _close(self):
        try:
            self.root.destroy()
        except self.tk.TclError:
            pass

    def _pump(self, seconds=0.2):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)

    def _walk(self, widget):
        yield widget
        for child in widget.winfo_children():
            yield from self._walk(child)

    def _dialogs(self):
        return [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"]

    def _at(self, hour, minute):
        return mock.patch("app_speed_schedule.datetime", FixedDatetime(hour, minute))

    # -------------------------------------------------------------- applying the limit

    def test_with_no_schedule_the_manual_cap_is_used(self) -> None:
        self.app.global_max_speed.set("512 KB/s")
        self.app._apply_effective_bandwidth_limit()
        self.assertEqual(self.app.bandwidth_limiter._limit, 512 * 1024)

    def test_inside_a_window_its_cap_overrides_the_manual_one(self) -> None:
        self.app.global_max_speed.set("Unlimited")
        window = speed_schedule.SpeedWindow(start_minutes=9 * 60, end_minutes=17 * 60, limit=256 * 1024)
        self.app._speed_windows_save([window])
        with self._at(12, 0):
            self.app._apply_effective_bandwidth_limit()
        self.assertEqual(self.app.bandwidth_limiter._limit, 256 * 1024)

    def test_outside_every_window_the_manual_cap_applies_again(self) -> None:
        self.app.global_max_speed.set("2 MB/s")
        window = speed_schedule.SpeedWindow(start_minutes=9 * 60, end_minutes=17 * 60, limit=256 * 1024)
        self.app._speed_windows_save([window])
        with self._at(20, 0):
            self.app._apply_effective_bandwidth_limit()
        self.assertEqual(self.app.bandwidth_limiter._limit, 2 * 1024 * 1024)

    def test_a_window_spanning_midnight_applies_overnight(self) -> None:
        window = speed_schedule.SpeedWindow(start_minutes=22 * 60, end_minutes=6 * 60, limit=0)
        self.app._speed_windows_save([window])
        with self._at(2, 30):
            self.app._apply_effective_bandwidth_limit()
        self.assertEqual(self.app.bandwidth_limiter._limit, 0)

    def test_a_disabled_window_is_ignored(self) -> None:
        self.app.global_max_speed.set("1 MB/s")
        window = speed_schedule.SpeedWindow(start_minutes=9 * 60, end_minutes=17 * 60, limit=256 * 1024, enabled=False)
        self.app._speed_windows_save([window])
        with self._at(12, 0):
            self.app._apply_effective_bandwidth_limit()
        self.assertEqual(self.app.bandwidth_limiter._limit, 1024 * 1024)

    def test_changing_the_manual_cap_still_works_with_no_schedule_defined(self) -> None:
        """The existing preferences dropdown must keep working exactly as before when
        nobody has ever set up a speed schedule."""
        self.app.global_max_speed.set("5 MB/s")
        self._pump()
        self.assertEqual(self.app.bandwidth_limiter._limit, 5 * 1024 * 1024)

    # -------------------------------------------------------------- management window

    def test_adding_a_window_through_the_dialog_persists_and_applies_it(self) -> None:
        self.app.global_max_speed.set("Unlimited")
        self.app.speed_schedule_window()
        self.app._open_speed_window_dialog()
        dialog = self._dialogs()[-1]
        entries = [w for w in self._walk(dialog) if w.winfo_class() == "TEntry"]
        start_entry, end_entry = entries[0], entries[1]
        start_entry.delete(0, "end")
        start_entry.insert(0, "09:00")
        end_entry.delete(0, "end")
        end_entry.insert(0, "17:00")
        add_button = [w for w in self._walk(dialog)
                      if w.winfo_class() == "TButton" and str(w.cget("text")) == "Add"][0]
        add_button.invoke()
        windows = self.app._speed_windows()
        self.assertEqual(len(windows), 1)
        self.assertEqual((windows[0].start_minutes, windows[0].end_minutes), (9 * 60, 17 * 60))
        with self._at(12, 0):
            self.app._apply_effective_bandwidth_limit()
        self.assertEqual(self.app.bandwidth_limiter._limit, 256 * 1024)       # the dialog's default speed cap

    def test_an_invalid_time_is_reported_and_nothing_is_added(self) -> None:
        self.app.speed_schedule_window()
        self.app._open_speed_window_dialog()
        dialog = self._dialogs()[-1]
        entries = [w for w in self._walk(dialog) if w.winfo_class() == "TEntry"]
        entries[0].delete(0, "end")
        entries[0].insert(0, "not a time")
        add_button = [w for w in self._walk(dialog)
                      if w.winfo_class() == "TButton" and str(w.cget("text")) == "Add"][0]
        add_button.invoke()
        self.assertEqual(self.app._speed_windows(), [])
        self.assertTrue(dialog.winfo_exists())
        self.assertEqual(self.popups[0][0], "showerror")

    def test_the_management_window_lists_windows_and_can_remove_one(self) -> None:
        window = speed_schedule.SpeedWindow(start_minutes=60, end_minutes=120, limit=1024)
        self.app._speed_windows_save([window])
        self.app.speed_schedule_window()
        dialog = self._dialogs()[-1]
        tree = [w for w in self._walk(dialog) if w.winfo_class() == "Treeview"][0]
        self.assertEqual(list(tree.get_children()), [window.id])
        tree.selection_set(window.id)
        remove_button = [w for w in self._walk(dialog)
                         if w.winfo_class() == "TButton" and str(w.cget("text")) == "Remove"][0]
        remove_button.invoke()
        self.assertEqual(self.app._speed_windows(), [])
        self.assertEqual(list(tree.get_children()), [])

    def test_turning_a_window_off_from_the_management_window_stops_it_applying(self) -> None:
        window = speed_schedule.SpeedWindow(start_minutes=0, end_minutes=0, limit=0)   # all day
        self.app.global_max_speed.set("1 MB/s")
        self.app._speed_windows_save([window])
        self.app._apply_effective_bandwidth_limit()
        self.app.speed_schedule_window()
        dialog = self._dialogs()[-1]
        tree = [w for w in self._walk(dialog) if w.winfo_class() == "Treeview"][0]
        tree.selection_set(window.id)
        toggle_button = [w for w in self._walk(dialog)
                         if w.winfo_class() == "TButton" and str(w.cget("text")) == "Turn on/off"][0]
        self.assertEqual(self.app.bandwidth_limiter._limit, 0)
        toggle_button.invoke()
        self.assertFalse(self.app._speed_windows()[0].enabled)
        self.assertEqual(self.app.bandwidth_limiter._limit, 1024 * 1024)


if __name__ == "__main__":
    unittest.main()
