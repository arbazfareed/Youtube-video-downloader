"""Every Wi-Fi tool window should offer the same keyboard baseline as the rest of the app:
Escape closes it, and keyboard focus lands somewhere sensible as soon as it opens.

``tests/test_wifi_window.py`` already proves this for the three Wi-Fi windows that had it from
the start (Saved Wi-Fi passwords, the Network manager, and Network Failure Intelligence). This
file proves the same baseline for the 33 Wi-Fi windows that did not call
``make_toplevel_accessible`` before this change - each one is opened here (with just enough
mocking of its backend data source to let the window build without touching a real Windows
machine), and checked for: it closes on Escape, and ``make_toplevel_accessible`` was called with
a real widget inside that window as its initial focus.

Nothing here opens, reads, or uses any network credential: ``site_wifi.is_supported`` is mocked
to let the window open on this non-Windows test machine, and any background call that would
otherwise shell out to a real ``netsh``/system tool is left to fail naturally (every one of these
windows already catches that failure and reports it in its own status area, exactly as it would a
real Windows error) - this file never stubs out what a window *does*, only whether it is allowed
to open here at all.
"""
import contextlib
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_wifi
import app_wifi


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


# (method name, whether it gates on site_wifi.is_supported())
WINDOWS = (
    ("open_wifi_password_strength_checker", True),
    ("open_wifi_qr_generator", True),
    ("open_wifi_password_audit", False),
    ("open_authorized_wifi_recovery", True),
    ("open_wifi_diagnostics", True),
    ("open_wifi_stability_monitor", True),
    ("open_wifi_channel_planner", True),
    ("open_wifi_internet_health_check", True),
    ("open_wifi_speed_latency_monitor", True),
    ("open_wifi_device_inventory", True),
    ("open_wifi_data_usage_monitor", True),
    ("open_wifi_security_audit", True),
    ("open_wifi_adapter_health", True),
    ("open_wifi_evil_twin_detection", True),
    ("open_wifi_device_change_alerts", False),
    ("open_wifi_gateway_dns_monitor", True),
    ("open_wifi_connection_security_monitor", True),
    ("open_wifi_auto_connect_privacy_audit", True),
    ("open_wifi_adapter_performance_audit", True),
    ("open_wifi_coverage_survey", True),
    ("open_wifi_roaming_monitor", True),
    ("open_wifi_problem_predictor", True),
    ("open_wifi_profile_backup_restore", True),
    ("open_wifi_disconnect_analyzer", True),
    ("open_wifi_dns_profile_manager", True),
    ("open_wifi_captive_portal_detector", False),
    ("open_wifi_path_mtu_diagnostic", True),
    ("open_wifi_threat_center", True),
    ("open_wifi_threat_watchtower", True),
    ("open_universal_network_doctor", False),
    ("open_wifi_environment_drift_intelligence", True),
    ("open_wifi_interference_intelligence", True),
)
# open_wifi_finder is covered in depth by tests/test_wifi_window.py already; it is intentionally
# left out of the generic sweep below and instead given its own two tests further down, since
# unlike the others its initial focus is a specific list rather than a button.


class WifiWindowAccessibilityTests(unittest.TestCase):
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
        # A few of these windows ask for an explicit yes/no go-ahead before opening at all (e.g.
        # "Read this computer's existing ARP cache?", "This test sends data to Cloudflare's public
        # speed-test service, continue?"). Answer "yes" so the window under test actually opens;
        # this file is about the window's own accessibility, not about re-proving those prompts.
        for name, answer in (("showerror", "ok"), ("showinfo", "ok"), ("showwarning", "ok"), ("askyesno", True)):
            patcher = mock.patch(f"tkinter.messagebox.{name}", side_effect=lambda *a, _r=answer, **k: _r)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _close(self):
        try:
            self.root.destroy()
        except self.tk.TclError:
            pass

    def _open(self, method_name: str, needs_windows: bool):
        """Open the named window (mocking only whether this counts as 'Windows', never any
        actual network data), and return (dialog, accessible_mock)."""
        with contextlib.ExitStack() as stack:
            accessible = stack.enter_context(mock.patch.object(
                app_wifi, "make_toplevel_accessible", wraps=app_wifi.make_toplevel_accessible))
            if needs_windows:
                stack.enter_context(mock.patch.object(site_wifi, "is_supported", return_value=True))
            before = set(self.root.winfo_children())
            getattr(self.app, method_name)()
            after = [w for w in self.root.winfo_children() if w not in before and w.winfo_class() == "Toplevel"]
        dialog = after[-1] if after else None
        return dialog, accessible

    def test_every_remaining_window_opens_accessibly(self):
        for method_name, needs_windows in WINDOWS:
            with self.subTest(window=method_name):
                dialog, accessible = self._open(method_name, needs_windows)
                self.assertIsNotNone(dialog, f"{method_name} did not open a window")
                accessible.assert_called_once()
                initial_focus = accessible.call_args.kwargs.get("initial_focus")
                self.assertIsNotNone(
                    initial_focus, f"{method_name} did not give make_toplevel_accessible an initial_focus"
                )
                self.assertTrue(
                    str(initial_focus) == str(dialog) or str(initial_focus).startswith(str(dialog)),
                    f"{method_name}'s initial focus widget is not inside its own window",
                )
                dialog.destroy()

    def test_every_remaining_window_closes_on_escape(self):
        for method_name, needs_windows in WINDOWS:
            with self.subTest(window=method_name):
                dialog, _ = self._open(method_name, needs_windows)
                self.assertIsNotNone(dialog, f"{method_name} did not open a window")
                _fire_escape(dialog)
                self.root.update()
                self.assertNotIn(
                    dialog, self.root.winfo_children(),
                    f"{method_name}'s window did not close on Escape",
                )

    def test_wifi_finder_closes_on_escape_and_focuses_its_search_field(self):
        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi, "scan_nearby_networks", return_value=[]), \
                mock.patch.object(
                    app_wifi, "make_toplevel_accessible", wraps=app_wifi.make_toplevel_accessible,
                ) as accessible:
            self.app.open_wifi_finder()
            dialog = [w for w in self.root.winfo_children() if w.winfo_class() == "Toplevel"][-1]
            search_entry = [
                w for w in self._walk(dialog) if w.winfo_class() == "TEntry"
            ][0]
            accessible.assert_called_once()
            self.assertIs(accessible.call_args.kwargs["initial_focus"], search_entry)
            _fire_escape(dialog)
            self.root.update()
            self.assertNotIn(dialog, self.root.winfo_children())

    def _walk(self, widget):
        yield widget
        for child in widget.winfo_children():
            yield from self._walk(child)


if __name__ == "__main__":
    unittest.main()
