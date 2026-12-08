"""Scenario tests for the saved Wi-Fi auto-connect manager."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

import wifi_autoconnect_manager as manager


class WifiAutoConnectManagerTests(unittest.TestCase):
    def test_normalizes_known_modes(self):
        self.assertEqual(manager.normalize_mode("Auto"), "auto")
        self.assertEqual(manager.normalize_mode("Connect automatically"), "auto")
        self.assertEqual(manager.normalize_mode("Connect manually"), "manual")
        self.assertEqual(manager.normalize_mode("Manual"), "manual")
        self.assertEqual(manager.normalize_mode("unexpected"), "unknown")

    def test_rejects_empty_or_control_character_profile_names(self):
        for value in ("", "  ", "bad\nname", "x" * 257):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    manager.validate_profile_name(value)

    def test_list_profiles_reports_modes_without_passwords(self):
        overview = SimpleNamespace(networks=[
            SimpleNamespace(name="Home", connection_mode="Auto"),
            SimpleNamespace(name="Guest", connection_mode="Manual"),
        ])
        with patch.object(manager.platform, "system", return_value="Windows"), \
             patch.object(manager.site_wifi, "get_network_overview", return_value=overview):
            profiles = manager.list_profiles()
        self.assertEqual([(p.name, p.mode) for p in profiles],
                         [("Home", "auto"), ("Guest", "manual")])

    def test_enable_auto_connect_uses_argument_list_and_existing_profile(self):
        with patch.object(manager.platform, "system", return_value="Windows"), \
             patch.object(manager.site_wifi, "list_profile_names", return_value=["Home WiFi"]), \
             patch.object(manager, "_run_netsh") as run:
            manager.set_auto_connect("Home WiFi", True)
        run.assert_called_once_with([
            "wlan", "set", "profileparameter", "name=Home WiFi", "connectionmode=auto"
        ])

    def test_disable_auto_connect_sets_manual_mode(self):
        with patch.object(manager.platform, "system", return_value="Windows"), \
             patch.object(manager.site_wifi, "list_profile_names", return_value=["Home"]), \
             patch.object(manager, "_run_netsh") as run:
            manager.set_auto_connect("Home", False)
        self.assertEqual(run.call_args.args[0][-1], "connectionmode=manual")

    def test_unknown_profile_is_not_changed(self):
        with patch.object(manager.platform, "system", return_value="Windows"), \
             patch.object(manager.site_wifi, "list_profile_names", return_value=["Other"]), \
             patch.object(manager, "_run_netsh") as run:
            with self.assertRaisesRegex(manager.AutoConnectManagerError, "not saved"):
                manager.set_auto_connect("Missing", True)
        run.assert_not_called()

    def test_non_boolean_setting_rejected(self):
        with patch.object(manager.platform, "system", return_value="Windows"):
            with self.assertRaises(ValueError):
                manager.set_auto_connect("Home", "yes")

    def test_non_windows_is_rejected(self):
        with patch.object(manager.platform, "system", return_value="Linux"):
            with self.assertRaises(manager.AutoConnectManagerError):
                manager.list_profiles()


if __name__ == "__main__":
    unittest.main()
