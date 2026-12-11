"""The 'Edit video' window: builds its clip list, and runs every edit (trim, thumbnail, audio
removal, merge) on the background executor so a slow ffmpeg call never freezes the window."""
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import video_editor


class VideoEditWindowTests(unittest.TestCase):
    def setUp(self):
        import os
        import tkinter as tk
        try:
            probe = tk.Tk()
            probe.destroy()
        except tk.TclError:
            self.skipTest("no display")
        os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp()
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

    def _pump(self, seconds=0.3):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)

    def _pump_until(self, predicate, timeout=10, message="background video edit did not finish"):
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

    def _dialog(self):
        return [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]

    def _button(self, dialog, text):
        return [w for w in self._walk(dialog) if w.winfo_class() == "TButton" and str(w.cget("text")) == text][0]

    def test_opens_with_the_given_clip_already_listed(self):
        with TemporaryDirectory() as temp_dir:
            clip = Path(temp_dir) / "clip.mp4"
            clip.write_bytes(b"data")
            self.app.open_video_editor(initial_path=clip)
            dialog = self._dialog()
            listbox = [w for w in self._walk(dialog) if w.winfo_class() == "Listbox"][0]
            self.assertEqual(listbox.get(0, "end"), ("clip.mp4",))

    def test_a_slow_trim_does_not_freeze_the_window(self):
        """ffmpeg can take a while on a long clip; the window (and the app) must stay responsive
        the whole time, exactly like the Wi-Fi window and the Smart Player freeze fixes."""
        released = threading.Event()

        def slow_trim(source, destination, start, end):
            released.wait(timeout=5)
            Path(destination).write_bytes(b"trimmed")

        with TemporaryDirectory() as temp_dir:
            clip = Path(temp_dir) / "clip.mp4"
            clip.write_bytes(b"data")
            destination = Path(temp_dir) / "out.mp4"
            with mock.patch.object(video_editor, "trim_clip", side_effect=slow_trim), \
                    mock.patch("tkinter.filedialog.asksaveasfilename", return_value=str(destination)):
                self.app.open_video_editor(initial_path=clip)
                dialog = self._dialog()
                listbox = [w for w in self._walk(dialog) if w.winfo_class() == "Listbox"][0]
                listbox.selection_set(0)
                self._button(dialog, "Save trimmed clip…").invoke()

                # While the background trim is still running, the window must keep answering
                # ordinary Tk events (a frozen window would never process this at all).
                responded = []
                dialog.after(10, lambda: responded.append(True))
                self._pump_until(lambda: responded, timeout=3,
                                  message="the window stopped responding while ffmpeg ran")
                self.assertFalse(destination.exists())   # not finished yet
                released.set()
                self._pump_until(lambda: destination.exists())
                self.assertEqual(destination.read_bytes(), b"trimmed")

    def test_a_failed_edit_is_reported_not_a_crash(self):
        with TemporaryDirectory() as temp_dir:
            clip = Path(temp_dir) / "clip.mp4"
            clip.write_bytes(b"data")
            destination = Path(temp_dir) / "out.mp4"
            with mock.patch.object(video_editor, "trim_clip",
                                    side_effect=video_editor.VideoEditError("ffmpeg blew up")), \
                    mock.patch("tkinter.filedialog.asksaveasfilename", return_value=str(destination)):
                self.app.open_video_editor(initial_path=clip)
                dialog = self._dialog()
                listbox = [w for w in self._walk(dialog) if w.winfo_class() == "Listbox"][0]
                listbox.selection_set(0)
                self._button(dialog, "Save trimmed clip…").invoke()
                self._pump_until(lambda: self.popups, message="the failure was never reported")
        self.assertEqual(self.popups[0][0], "showerror")
        self.assertIn("ffmpeg blew up", self.popups[0][1][1])

    def test_replace_audio_runs_in_background_and_does_not_freeze_the_window(self):
        released = threading.Event()

        def slow_replace(source, audio_source, destination):
            released.wait(timeout=5)
            Path(destination).write_bytes(b"swapped")

        with TemporaryDirectory() as temp_dir:
            clip = Path(temp_dir) / "clip.mp4"
            new_audio = Path(temp_dir) / "new.mp3"
            clip.write_bytes(b"data")
            new_audio.write_bytes(b"audio")
            destination = Path(temp_dir) / "out.mp4"
            with mock.patch.object(video_editor, "replace_audio", side_effect=slow_replace), \
                    mock.patch("tkinter.filedialog.askopenfilename", return_value=str(new_audio)), \
                    mock.patch("tkinter.filedialog.asksaveasfilename", return_value=str(destination)):
                self.app.open_video_editor(initial_path=clip)
                dialog = self._dialog()
                listbox = [w for w in self._walk(dialog) if w.winfo_class() == "Listbox"][0]
                listbox.selection_set(0)
                self._button(dialog, "Replace audio track…").invoke()

                responded = []
                dialog.after(10, lambda: responded.append(True))
                self._pump_until(lambda: responded, timeout=3,
                                  message="the window stopped responding while ffmpeg ran")
                self.assertFalse(destination.exists())
                released.set()
                self._pump_until(lambda: destination.exists())
                self.assertEqual(destination.read_bytes(), b"swapped")

    def test_merge_runs_in_background_and_uses_the_listed_order(self):
        with TemporaryDirectory() as temp_dir:
            clip_a = Path(temp_dir) / "a.mp4"
            clip_b = Path(temp_dir) / "b.mp4"
            clip_a.write_bytes(b"a")
            clip_b.write_bytes(b"b")
            destination = Path(temp_dir) / "merged.mp4"
            seen_order = []

            def fake_merge(sources, dest):
                seen_order.extend(Path(p).name for p in sources)
                Path(dest).write_bytes(b"merged")

            with mock.patch.object(video_editor, "merge_clips", side_effect=fake_merge), \
                    mock.patch("tkinter.filedialog.askopenfilenames",
                               return_value=(str(clip_a), str(clip_b))), \
                    mock.patch("tkinter.filedialog.asksaveasfilename", return_value=str(destination)):
                self.app.open_video_editor()
                dialog = self._dialog()
                self._button(dialog, "Add clip(s)…").invoke()
                self._button(dialog, "Merge clips…").invoke()
                self._pump_until(lambda: destination.exists())
        self.assertEqual(seen_order, ["a.mp4", "b.mp4"])

    def test_merge_refuses_with_fewer_than_two_clips(self):
        with TemporaryDirectory() as temp_dir:
            clip = Path(temp_dir) / "a.mp4"
            clip.write_bytes(b"a")
            with mock.patch.object(video_editor, "merge_clips") as merge_mock:
                self.app.open_video_editor(initial_path=clip)
                dialog = self._dialog()
                self._button(dialog, "Merge clips…").invoke()
                self._pump_until(lambda: self.popups, message="no warning was shown")
            merge_mock.assert_not_called()
        self.assertEqual(self.popups[0][0], "showinfo")

    def test_escape_closes_the_window(self):
        """The window must close on Escape, the same way the Settings window already does,
        instead of only responding to a mouse click on the Close button. ``focus_force`` (rather
        than the ``focus_set`` the app itself uses) just makes the keyboard focus this depends on
        deterministic under a test runner with no window manager; it is not part of the thing
        being tested."""
        self.app.open_video_editor()
        dialog = self._dialog()
        self.assertIn(dialog, self.root.winfo_children())
        # A transient window mirrors its (hidden, in this test) parent's mapped state; make it
        # visible so it can actually receive the keyboard focus this test depends on.
        dialog.deiconify()
        dialog.focus_force()
        self._pump(0.1)
        dialog.event_generate("<Escape>")
        self._pump()
        self.assertNotIn(dialog, self.root.winfo_children())

    def test_add_clips_button_gets_initial_keyboard_focus(self):
        """So Tab immediately starts moving through the window's controls, the same way the main
        window gives its own controls a sensible starting focus, the window must ask the "Add
        clip(s)…" button to take focus as soon as it opens."""
        import app_video_edit

        with mock.patch.object(
            app_video_edit, "make_toplevel_accessible", wraps=app_video_edit.make_toplevel_accessible,
        ) as accessible:
            self.app.open_video_editor()
            dialog = self._dialog()
            add_clips_button = self._button(dialog, "Add clip(s)…")
            accessible.assert_called_once()
            self.assertIs(accessible.call_args.kwargs["initial_focus"], add_clips_button)

    def test_status_readout_is_focusable_for_assistive_technology(self):
        """A screen reader user tabbing through the window must be able to land on the status
        text, the same way the main window's progress status label already can (see app_ui.py);
        a plain ttk.Label defaults to not focusable."""
        self.app.open_video_editor()
        dialog = self._dialog()
        labels = [w for w in self._walk(dialog) if w.winfo_class() == "TLabel"]
        status_labels = [w for w in labels if str(w.cget("takefocus")) in ("1", "true", "True")]
        self.assertTrue(status_labels, "no focusable status label found in the Edit video window")


if __name__ == "__main__":
    unittest.main()
