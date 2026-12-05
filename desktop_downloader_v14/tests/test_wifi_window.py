"""The 'Saved Wi-Fi passwords' window: off Windows it explains itself; on Windows it lists and reveals."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_wifi


class WifiWindowTests(unittest.TestCase):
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
        import time
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)

    def _walk(self, widget):
        yield widget
        for child in widget.winfo_children():
            yield from self._walk(child)

    def test_off_windows_it_explains_itself_instead_of_pretending_to_work(self):
        with mock.patch.object(site_wifi, "is_supported", return_value=False):
            self.app.open_wifi_passwords()
        self.assertEqual(len(self.popups), 1)
        self.assertEqual(self.popups[0][0], "showinfo")
        self.assertIn("Windows", self.popups[0][1][1])

    def test_on_windows_it_lists_networks_and_reveals_one_password_on_request(self):
        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi, "list_profile_names", return_value=["Home Network", "Office Guest"]), \
                mock.patch.object(site_wifi, "reveal_password",
                                  return_value=site_wifi.WifiNetwork("Home Network", "correct horse battery staple")):
            self.app.open_wifi_passwords()
            self._pump(0.2)
            dialog = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
            tree = [w for w in self._walk(dialog) if w.winfo_class() == "Treeview"][0]
            self.assertEqual(list(tree.get_children()), ["Home Network", "Office Guest"])
            self.assertNotIn("correct horse", tree.set("Home Network", "password"))
            tree.selection_set("Home Network")
            show = [w for w in self._walk(dialog) if w.winfo_class() == "TButton" and str(w.cget("text")) == "Show"][0]
            show.invoke()
        self.assertEqual(tree.set("Home Network", "password"), "correct horse battery staple")
        self.assertIn("(click", tree.set("Office Guest", "password"))

    def test_a_netsh_failure_while_listing_is_reported_not_a_crash(self):
        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi, "list_profile_names", side_effect=site_wifi.WifiUnavailable("boom")):
            self.app.open_wifi_passwords()
        self.assertEqual(self.popups[0][0], "showerror")


if __name__ == "__main__":
    unittest.main()
