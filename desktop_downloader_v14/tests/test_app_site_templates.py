"""The website-data dialog can save, apply, and delete reusable templates."""

import os
import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk
from types import MethodType, SimpleNamespace
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_profiles
import site_schedule
import site_task_scheduler
from app_site import SiteDataMixin
from history_store import DownloadHistory


class ExtractionTemplateDialogTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest("no display")
        self.root.withdraw()
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.addCleanup(self.root.destroy)
        self.history = DownloadHistory(
            Path(self.temporary.name) / "history.sqlite3",
        )
        self.dialog_owner = SimpleNamespace(
            root=self.root,
            history=self.history,
            _t=lambda text: text,
            _site_schedule_window=lambda: None,
        )

    def _walk(self, widget):
        yield widget
        for child in widget.winfo_children():
            yield from self._walk(child)

    def test_template_can_be_saved_applied_and_deleted(self):
        SiteDataMixin._site_options_dialog(
            self.dialog_owner,
            "https://example.test/catalog",
            Path(self.temporary.name),
        )
        dialog = next(
            widget for widget in self.root.winfo_children()
            if isinstance(widget, tk.Toplevel)
        )
        widgets = list(self._walk(dialog))
        template_box = [
            widget for widget in widgets
            if isinstance(widget, ttk.Combobox)
        ][2]
        template_row = template_box.master
        buttons = {
            str(button.cget("text")): button
            for button in template_row.winfo_children()
            if isinstance(button, ttk.Button)
        }
        scope_site = next(
            widget for widget in widgets
            if isinstance(widget, ttk.Radiobutton)
            and str(widget.cget("value")) == "site"
        )
        scope_none = next(
            widget for widget in widgets
            if isinstance(widget, ttk.Radiobutton)
            and str(widget.cget("value")) == "none"
        )
        scope_variable = str(scope_site.cget("variable"))

        scope_site.invoke()
        with mock.patch.object(simpledialog, "askstring", return_value="Catalog"):
            buttons["Save template"].invoke()

        saved = site_profiles.load_templates(
            self.history.get_setting(site_profiles.TEMPLATE_SETTING_KEY),
        )
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0].name, "Catalog")
        self.assertEqual(self.root.getvar(scope_variable), "site")

        scope_none.invoke()
        template_box.set("Catalog")
        buttons["Apply template"].invoke()
        self.assertEqual(self.root.getvar(scope_variable), "site")

        with mock.patch.object(messagebox, "askyesno", return_value=True):
            buttons["Delete template"].invoke()
        self.assertEqual(
            site_profiles.load_templates(
                self.history.get_setting(site_profiles.TEMPLATE_SETTING_KEY),
            ),
            [],
        )

    @unittest.skipUnless(os.name == "nt", "Windows Task Scheduler UI")
    def test_schedule_window_toggles_the_per_user_task(self):
        self.dialog_owner._site_schedule_fill = lambda: None
        self.dialog_owner._site_schedule_run_selected = lambda: None
        self.dialog_owner._site_schedule_remove_selected = lambda: None
        self.dialog_owner._site_schedule_task_changed = MethodType(
            SiteDataMixin._site_schedule_task_changed,
            self.dialog_owner,
        )
        with (
            mock.patch.object(site_task_scheduler, "is_task_registered", return_value=False),
            mock.patch.object(
                site_task_scheduler,
                "enable",
                side_effect=lambda history: history.set_setting(
                    site_schedule.TASK_ENABLED_KEY, "1",
                ),
            ) as enable,
            mock.patch.object(
                site_task_scheduler,
                "disable",
                side_effect=lambda history: history.set_setting(
                    site_schedule.TASK_ENABLED_KEY, "0",
                ),
            ) as disable,
            mock.patch(
                "license_manager.has_premium_feature",
                return_value=True,
            ),
        ):
            SiteDataMixin._site_schedule_window(self.dialog_owner)
            checkbutton = next(
                widget for widget in self._walk(self.dialog_owner._site_schedule_win)
                if isinstance(widget, ttk.Checkbutton)
                and "Run repeats while the app is closed" in widget.cget("text")
            )

            checkbutton.invoke()
            self.assertEqual(
                self.history.get_setting(site_schedule.TASK_ENABLED_KEY),
                "1",
            )
            enable.assert_called_once_with(self.history)

            checkbutton.invoke()
            self.assertEqual(
                self.history.get_setting(site_schedule.TASK_ENABLED_KEY),
                "0",
            )
            disable.assert_called_once_with(self.history)


if __name__ == "__main__":
    unittest.main()
