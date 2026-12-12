"""The 'Saved Wi-Fi passwords' window: off Windows it explains itself; on Windows it lists and reveals
without freezing the window while netsh runs."""
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_wifi


def _fire_escape(widget) -> None:
    """Invoke whatever ``<Escape>`` is bound to on ``widget``, the same way Tk would on a real
    keypress - without depending on the widget actually holding OS keyboard focus, which a
    headless test runner (and, on some CI runners, even a "real" one) cannot reliably grant a
    freshly created Toplevel."""
    script = widget.bind("<Escape>")
    if not script:
        return
    match = re.search(r"\[(\S+) %#", script)
    if not match:
        return
    dummy = ["0", "0", "0", "0", "0", "0", "0", "0", "0", "0",
             "{}", "0", "Escape", "0", str(widget), "2", "0", "0", "0"]
    widget.tk.call(match.group(1), *dummy)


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
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)

    def _pump_until(self, predicate, timeout=10, message="background wifi task did not finish"):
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
            dialog = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
            tree = [w for w in self._walk(dialog) if w.winfo_class() == "Treeview"][0]
            self._pump_until(lambda: tree.get_children(), message="the network list never loaded")
            self.assertEqual(list(tree.get_children()), ["Home Network", "Office Guest"])
            self.assertNotIn("correct horse", tree.set("Home Network", "password"))
            tree.selection_set("Home Network")
            show = [w for w in self._walk(dialog) if w.winfo_class() == "TButton" and str(w.cget("text")) == "Show"][0]
            show.invoke()
            self._pump_until(lambda: tree.set("Home Network", "password") == "correct horse battery staple")
        self.assertIn("(click", tree.set("Office Guest", "password"))

    def test_network_manager_shows_connection_and_search_filters_saved_networks(self):
        overview = site_wifi.WifiOverview(
            networks=[
                site_wifi.WifiNetwork("Home Network", None, "WPA2-Personal", "CCMP", True),
                site_wifi.WifiNetwork("Office Guest", None, "WPA2-Enterprise", "GCMP", False),
            ],
            state="connected", connected_ssid="Home Network", signal="92%",
            radio_type="802.11ax", channel="36", receive_rate="866",
            transmit_rate="780", authentication="WPA2-Personal", cipher="CCMP",
        )
        with mock.patch.object(site_wifi, "is_supported", return_value=True), mock.patch.object(site_wifi, "get_network_overview", return_value=overview):
            self.app.open_wifi_manager()
            dialog = [w for w in self.root.winfo_children()
                      if w.winfo_class() == "Toplevel"][-1]
            tree = [w for w in self._walk(dialog) if w.winfo_class() == "Treeview"][0]
            self._pump_until(lambda: tree.get_children(), message="the Wi-Fi manager did not load")
            self.assertEqual(len(tree.get_children()), 2)
            self.assertIn("Home Network", tree.item(tree.get_children()[0], "values"))
            search = [w for w in self._walk(dialog) if w.winfo_class() == "TEntry"][0]
            search.insert(0, "office")
            self._pump()
            self.assertEqual(len(tree.get_children()), 1)
            self.assertIn("Office Guest", tree.item(tree.get_children()[0], "values"))

    def test_a_slow_netsh_call_does_not_freeze_the_window(self):
        """netsh itself can take a few seconds; the window (and the rest of the app) must stay responsive."""
        released = __import__("threading").Event()

        def slow_list():
            released.wait(timeout=5)
            return ["Home Network"]

        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi, "list_profile_names", side_effect=slow_list):
            self.app.open_wifi_passwords()
            dialog = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
            # While the background call is still running, the window keeps answering normal Tk events
            # (an unresponsive window would not process this at all).
            responded = []
            dialog.after(10, lambda: responded.append(True))
            self._pump_until(lambda: responded, timeout=3, message="the window stopped responding while netsh ran")
            tree = [w for w in self._walk(dialog) if w.winfo_class() == "Treeview"][0]
            self.assertEqual(list(tree.get_children()), [])        # not back yet
            released.set()
            self._pump_until(lambda: tree.get_children(), message="the network list never loaded")

    def test_a_netsh_failure_while_listing_is_reported_not_a_crash(self):
        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi, "list_profile_names", side_effect=site_wifi.WifiUnavailable("boom")):
            self.app.open_wifi_passwords()
            self._pump_until(lambda: self.popups, message="the error was never reported")
        self.assertEqual(self.popups[0][0], "showerror")


    def test_smart_wifi_finder_lists_nearby_networks_without_retrieving_passwords(self):
        nearby = [
            site_wifi.WifiNearbyNetwork(
                name="Home Network",
                authentication="WPA2-Personal",
                encryption="CCMP",
                signal="92%",
                channel="36",
                bssids=("10:20:30:40:50:60",),
                saved_on_this_pc=True,
                saved_password_available=True,
            ),
            site_wifi.WifiNearbyNetwork(
                name="Cafe Guest",
                authentication="Open",
                encryption="None",
                signal="54%",
                channel="6",
                bssids=("AA:BB:CC:DD:EE:FF",),
                saved_on_this_pc=False,
            ),
        ]
        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi, "scan_nearby_networks", return_value=nearby):
            self.app.open_wifi_finder()
            dialog = [
                w for w in self.root.winfo_children()
                if w.winfo_class() == "Toplevel"
            ][-1]
            tree = [
                w for w in self._walk(dialog)
                if w.winfo_class() == "Treeview"
            ][0]
            self._pump_until(
                lambda: len(tree.get_children()) == 2,
                message="nearby Wi-Fi scan results did not load",
            )
            rows = [tree.item(item, "values") for item in tree.get_children()]
            self.assertEqual(rows[0][0], "Home Network")
            self.assertEqual(rows[0][5], "Saved password found on this PC (hidden)")
            self.assertEqual(rows[1][0], "Cafe Guest")
            self.assertEqual(rows[1][5], "Not saved on this PC")

    def test_smart_wifi_finder_sorts_nearby_networks_strongest_signal_first(self):
        """netsh lists nearby broadcasts in whatever order it happened to observe them, which
        makes it hard to see at a glance which network is actually worth joining. The window
        should show the strongest signal first, and a network whose signal couldn't be read at
        all last - never ahead of a network with a known, if weak, signal."""
        nearby = [
            site_wifi.WifiNearbyNetwork(name="Weak", signal="12%"),
            site_wifi.WifiNearbyNetwork(name="Unknown-Signal", signal=""),
            site_wifi.WifiNearbyNetwork(name="Strong", signal="97%"),
            site_wifi.WifiNearbyNetwork(name="Medium", signal="55%"),
        ]
        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi, "scan_nearby_networks", return_value=nearby):
            self.app.open_wifi_finder()
            dialog = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
            tree = [w for w in self._walk(dialog) if w.winfo_class() == "Treeview"][0]
            self._pump_until(
                lambda: len(tree.get_children()) == 4,
                message="nearby Wi-Fi scan results did not load",
            )
            names_in_order = [tree.item(item, "values")[0] for item in tree.get_children()]
        self.assertEqual(names_in_order, ["Strong", "Medium", "Weak", "Unknown-Signal"])

    def test_smart_wifi_finder_can_reveal_a_saved_networks_password_on_request(self):
        """The nearby-networks list only says a password is saved; clicking "Show password"
        reveals it in place, the same way the dedicated "Saved passwords…" window does, instead
        of making the person reopen a separate window and re-find the same network there."""
        nearby = [
            site_wifi.WifiNearbyNetwork(
                name="Home Network", authentication="WPA2-Personal", encryption="CCMP",
                signal="92%", channel="36", bssids=("10:20:30:40:50:60",),
                saved_on_this_pc=True, saved_password_available=True,
            ),
            site_wifi.WifiNearbyNetwork(
                name="Cafe Guest", authentication="Open", encryption="None",
                signal="54%", channel="6", bssids=("AA:BB:CC:DD:EE:FF",),
                saved_on_this_pc=False,
            ),
        ]
        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi, "scan_nearby_networks", return_value=nearby), \
                mock.patch.object(site_wifi, "reveal_password",
                                  return_value=site_wifi.WifiNetwork("Home Network", "correct horse battery staple")) as reveal:
            self.app.open_wifi_finder()
            dialog = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
            tree = [w for w in self._walk(dialog) if w.winfo_class() == "Treeview"][0]
            self._pump_until(lambda: len(tree.get_children()) == 2, message="nearby Wi-Fi scan results did not load")
            show_password = [
                w for w in self._walk(dialog)
                if w.winfo_class() == "TButton" and str(w.cget("text")) == "Show password"
            ][0]

            # Nothing is selected yet, and a network with no saved password can't be revealed.
            self.assertEqual(str(show_password.cget("state")), "disabled")
            tree.selection_set("1")  # Cafe Guest: not saved on this PC
            self._pump()
            self.assertEqual(str(show_password.cget("state")), "disabled")

            tree.selection_set("0")  # Home Network: saved_password_available=True
            self._pump()
            self.assertEqual(str(show_password.cget("state")), "normal")
            show_password.invoke()
            self._pump_until(
                lambda: tree.set("0", "saved") == "Saved password: correct horse battery staple",
                message="the revealed password never appeared in the nearby-networks list",
            )
        reveal.assert_called_once_with("Home Network")
        # Revealing one row's password never touches the other row.
        self.assertEqual(tree.set("1", "saved"), "Not saved on this PC")

    def test_smart_wifi_finder_reports_a_netsh_failure_while_revealing_a_password(self):
        nearby = [site_wifi.WifiNearbyNetwork(
            name="Home Network", saved_on_this_pc=True, saved_password_available=True,
        )]
        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi, "scan_nearby_networks", return_value=nearby), \
                mock.patch.object(site_wifi, "reveal_password",
                                  side_effect=site_wifi.WifiUnavailable("netsh failed")):
            self.app.open_wifi_finder()
            dialog = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
            tree = [w for w in self._walk(dialog) if w.winfo_class() == "Treeview"][0]
            self._pump_until(lambda: len(tree.get_children()) == 1, message="nearby Wi-Fi scan results did not load")
            tree.selection_set("0")
            self._pump()
            show_password = [
                w for w in self._walk(dialog)
                if w.winfo_class() == "TButton" and str(w.cget("text")) == "Show password"
            ][0]
            show_password.invoke()
            self._pump_until(lambda: self.popups, message="the netsh failure was never reported")
        self.assertEqual(self.popups[0][0], "showerror")
        # The button is usable again rather than left disabled after the failure.
        self._pump_until(lambda: str(show_password.cget("state")) == "normal")

    def test_passwords_window_closes_on_escape(self):
        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi, "list_profile_names", return_value=[]):
            self.app.open_wifi_passwords()
            dialog = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
            self._pump_until(lambda: True, timeout=1)
            _fire_escape(dialog)
            self._pump()
            self.assertNotIn(dialog, self.root.winfo_children())

    def test_passwords_window_status_readout_is_focusable(self):
        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi, "list_profile_names", return_value=[]):
            self.app.open_wifi_passwords()
            dialog = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
            labels = [w for w in self._walk(dialog) if w.winfo_class() == "TLabel"]
            focusable = [w for w in labels if str(w.cget("takefocus")) in ("1", "true", "True")]
            self.assertTrue(focusable, "no focusable status label in the Saved Wi-Fi passwords window")

    def test_passwords_window_initial_focus_goes_to_the_network_list(self):
        import app_wifi

        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi, "list_profile_names", return_value=[]), \
                mock.patch.object(
                    app_wifi, "make_toplevel_accessible", wraps=app_wifi.make_toplevel_accessible,
                ) as accessible:
            self.app.open_wifi_passwords()
            dialog = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
            tree = [w for w in self._walk(dialog) if w.winfo_class() == "Treeview"][0]
            accessible.assert_called_once()
            self.assertIs(accessible.call_args.kwargs["initial_focus"], tree)

    def test_network_manager_closes_on_escape(self):
        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi, "get_network_overview") as overview_mock:
            overview_mock.return_value = site_wifi.WifiOverview(networks=[])
            self.app.open_wifi_manager()
            dialog = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
            self._pump_until(lambda: True, timeout=1)
            _fire_escape(dialog)
            self._pump()
            self.assertNotIn(dialog, self.root.winfo_children())

    def test_network_manager_overview_and_status_readouts_are_focusable(self):
        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi, "get_network_overview") as overview_mock:
            overview_mock.return_value = site_wifi.WifiOverview(networks=[])
            self.app.open_wifi_manager()
            dialog = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
            labels = [w for w in self._walk(dialog) if w.winfo_class() == "TLabel"]
            focusable = [w for w in labels if str(w.cget("takefocus")) in ("1", "true", "True")]
            self.assertGreaterEqual(
                len(focusable), 2,
                "expected both the connection overview and the status readout to be focusable",
            )

    def test_network_manager_initial_focus_goes_to_the_search_field(self):
        import app_wifi

        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi, "get_network_overview") as overview_mock, \
                mock.patch.object(
                    app_wifi, "make_toplevel_accessible", wraps=app_wifi.make_toplevel_accessible,
                ) as accessible:
            overview_mock.return_value = site_wifi.WifiOverview(networks=[])
            self.app.open_wifi_manager()
            dialog = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
            search_entry = [w for w in self._walk(dialog) if w.winfo_class() == "TEntry"][0]
            accessible.assert_called_once()
            self.assertIs(accessible.call_args.kwargs["initial_focus"], search_entry)


if __name__ == "__main__":
    unittest.main()
