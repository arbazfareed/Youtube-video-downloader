"""Scenario tests for the saved Wi-Fi profile priority manager."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))
import wifi_profile_priority as manager

class WifiProfilePriorityTests(unittest.TestCase):
    def test_parse_interfaces_deduplicates_case_insensitively(self):
        self.assertEqual(manager.parse_interfaces("Name : Wi-Fi\nName : Ethernet\nName : wi-fi\n"), ["Wi-Fi", "Ethernet"])

    def test_parse_profiles_preserves_windows_priority_order(self):
        output = "User profiles\n    All User Profile : Office\n    All User Profile : Home\n    All User Profile : Guest\n"
        self.assertEqual(manager.parse_profile_order(output), ["Office", "Home", "Guest"])

    def test_list_profiles_uses_selected_interface(self):
        with patch.object(manager.platform, "system", return_value="Windows"), \
             patch.object(manager, "_run", return_value="All User Profile : Home\n") as run:
            self.assertEqual(manager.list_profiles("Wi-Fi"), ["Home"])
        run.assert_called_once_with(["wlan", "show", "profiles", "interface=Wi-Fi"])

    def test_set_order_assigns_sequential_priorities(self):
        with patch.object(manager.platform, "system", return_value="Windows"), \
             patch.object(manager, "_run", side_effect=[
                 "All User Profile : Home\nAll User Profile : Guest\n", "", ""
             ]) as run:
            self.assertEqual(manager.set_profile_order("Wi-Fi", ["Guest", "Home"]), ["Guest", "Home"])
        self.assertEqual(run.call_args_list[1].args[0][-1], "priority=1")
        self.assertEqual(run.call_args_list[2].args[0][-1], "priority=2")

    def test_rejects_missing_or_extra_profile_before_writing(self):
        with patch.object(manager.platform, "system", return_value="Windows"), \
             patch.object(manager, "_run", return_value="All User Profile : Home\n") as run:
            with self.assertRaisesRegex(ValueError, "every saved profile"):
                manager.set_profile_order("Wi-Fi", ["Other"])
        run.assert_called_once()

    def test_rejects_duplicate_names(self):
        with patch.object(manager.platform, "system", return_value="Windows"), \
             patch.object(manager, "_run", return_value="All User Profile : Home\n") as run:
            with self.assertRaisesRegex(ValueError, "duplicate"):
                manager.set_profile_order("Wi-Fi", ["Home", "home"])
        run.assert_called_once()

    def test_rejects_control_characters(self):
        with self.assertRaises(ValueError):
            manager.list_profiles("Wi-Fi\nnetsh")

    def test_rolls_back_when_update_fails(self):
        with patch.object(manager.platform, "system", return_value="Windows"), \
             patch.object(manager, "_run", side_effect=[
                 "All User Profile : Home\nAll User Profile : Guest\n",
                 RuntimeError("simulated update failure"), "", ""
             ]) as run:
            with self.assertRaisesRegex(manager.WifiProfilePriorityError, "previous order was restored"):
                manager.set_profile_order("Wi-Fi", ["Guest", "Home"])
        self.assertEqual(run.call_count, 4)

    def test_non_windows_is_rejected(self):
        with patch.object(manager.platform, "system", return_value="Linux"):
            with self.assertRaises(manager.WifiProfilePriorityError):
                manager.list_interfaces()

if __name__ == "__main__":
    unittest.main()
