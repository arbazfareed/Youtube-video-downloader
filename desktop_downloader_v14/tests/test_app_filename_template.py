"""The custom filename naming-pattern preference: the dialog that lets a person view,
edit, preview and save their own pattern, and that a saved pattern actually reaches
download_url as "filename_template".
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

import filename_template


class FilenameTemplateDialogTests(unittest.TestCase):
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

    # -------------------------------------------------------------- storage

    def test_default_template_is_used_before_anything_is_saved(self) -> None:
        self.assertEqual(self.app._filename_template(), filename_template.DEFAULT_TEMPLATE)

    def test_saving_a_valid_template_persists_it(self) -> None:
        self.app._filename_template_save("{uploader}/{title} [{id}]")
        self.assertEqual(self.app._filename_template(), "{uploader}/{title} [{id}]")

    def test_saving_an_invalid_template_raises_and_does_not_persist(self) -> None:
        with self.assertRaises(filename_template.InvalidFilenameTemplate):
            self.app._filename_template_save("../{title}")
        self.assertEqual(self.app._filename_template(), filename_template.DEFAULT_TEMPLATE)

    # -------------------------------------------------------------- dialog

    def test_dialog_shows_the_currently_saved_pattern_and_a_preview(self) -> None:
        self.app._filename_template_save("{uploader}/{title} [{id}]")
        self.app.open_filename_template_dialog()
        dialog = self._dialogs()[-1]
        entries = [w for w in self._walk(dialog) if w.winfo_class() == "TEntry"]
        self.assertEqual(entries[0].get(), "{uploader}/{title} [{id}]")
        labels = [str(w.cget("text")) for w in self._walk(dialog) if w.winfo_class() == "TLabel"]
        self.assertTrue(any("Example Channel/My Video Title" in text for text in labels))

    def test_editing_the_pattern_updates_the_preview_live(self) -> None:
        self.app.open_filename_template_dialog()
        dialog = self._dialogs()[-1]
        entry = [w for w in self._walk(dialog) if w.winfo_class() == "TEntry"][0]
        entry.delete(0, "end")
        entry.insert(0, "{id}")
        self._pump()
        labels = [str(w.cget("text")) for w in self._walk(dialog) if w.winfo_class() == "TLabel"]
        self.assertTrue(any(text == "dQw4w9WgXcQ.mp4" for text in labels))

    def test_saving_a_valid_pattern_from_the_dialog_persists_and_closes_it(self) -> None:
        self.app.open_filename_template_dialog()
        dialog = self._dialogs()[-1]
        entry = [w for w in self._walk(dialog) if w.winfo_class() == "TEntry"][0]
        entry.delete(0, "end")
        entry.insert(0, "{uploader}/{title} [{id}]")
        save_button = [w for w in self._walk(dialog)
                       if w.winfo_class() == "TButton" and str(w.cget("text")) == "Save"][0]
        save_button.invoke()
        self.assertEqual(self.app._filename_template(), "{uploader}/{title} [{id}]")
        self.assertFalse(dialog.winfo_exists())

    def test_saving_an_invalid_pattern_from_the_dialog_reports_an_error_and_keeps_it_open(self) -> None:
        self.app.open_filename_template_dialog()
        dialog = self._dialogs()[-1]
        entry = [w for w in self._walk(dialog) if w.winfo_class() == "TEntry"][0]
        entry.delete(0, "end")
        entry.insert(0, "../{title}")
        save_button = [w for w in self._walk(dialog)
                       if w.winfo_class() == "TButton" and str(w.cget("text")) == "Save"][0]
        save_button.invoke()
        self.assertEqual(self.app._filename_template(), filename_template.DEFAULT_TEMPLATE)
        self.assertTrue(dialog.winfo_exists())
        self.assertEqual(self.popups[0][0], "showerror")

    def test_reset_to_default_restores_the_original_pattern_in_the_entry(self) -> None:
        self.app._filename_template_save("{uploader}/{title} [{id}]")
        self.app.open_filename_template_dialog()
        dialog = self._dialogs()[-1]
        reset_button = [w for w in self._walk(dialog)
                        if w.winfo_class() == "TButton" and str(w.cget("text")) == "Reset to default"][0]
        reset_button.invoke()
        entry = [w for w in self._walk(dialog) if w.winfo_class() == "TEntry"][0]
        self.assertEqual(entry.get(), filename_template.DEFAULT_TEMPLATE)

    def test_cancel_closes_the_dialog_without_saving(self) -> None:
        self.app.open_filename_template_dialog()
        dialog = self._dialogs()[-1]
        entry = [w for w in self._walk(dialog) if w.winfo_class() == "TEntry"][0]
        entry.delete(0, "end")
        entry.insert(0, "{uploader}/{title} [{id}]")
        cancel_button = [w for w in self._walk(dialog)
                         if w.winfo_class() == "TButton" and str(w.cget("text")) == "Cancel"][0]
        cancel_button.invoke()
        self.assertEqual(self.app._filename_template(), filename_template.DEFAULT_TEMPLATE)
        self.assertFalse(dialog.winfo_exists())

    def test_reopening_the_dialog_while_open_just_raises_the_existing_one(self) -> None:
        self.app.open_filename_template_dialog()
        before = self._dialogs()
        first = before[-1]
        self.app.open_filename_template_dialog()
        after = self._dialogs()
        self.assertEqual(len(after), len(before))
        self.assertIs(after[-1], first)

    # -------------------------------------------------------------- wiring into a download

    def test_add_download_passes_the_saved_template_through_to_download_url(self) -> None:
        self.app._filename_template_save("{uploader}/{title} [{id}]")
        self.app.url_entry.insert(0, "https://example.com/video")
        with tempfile.TemporaryDirectory() as temp_dir:
            self.app.destination.set(temp_dir)
            with mock.patch("app_downloads.download_url", return_value="done") as mock_download:
                self.app.add_download()
                self._pump()
                self.assertTrue(mock_download.called)
                _, kwargs = mock_download.call_args
                self.assertEqual(kwargs.get("filename_template"), "{uploader}/{title} [{id}]")


if __name__ == "__main__":
    unittest.main()
