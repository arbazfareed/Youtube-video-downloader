"""Saved Wi-Fi passwords: parsing netsh output, and refusing cleanly off Windows or when netsh fails."""
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_wifi

PROFILES_OUTPUT = """
Profiles on interface Wi-Fi:

Group policy profiles (read only)
---------------------------------
    <None>

User profiles
-------------
    All User Profile     : Home Network
    All User Profile     : Office Guest
    All User Profile     : Neighbour's Hotspot
"""

PROFILE_WITH_KEY = """
Connectivity settings
----------------------
    Name                   : Home Network
Security settings
-------------------
    Key Content            : correct horse battery staple
"""

PROFILE_OPEN_NETWORK = """
Connectivity settings
----------------------
    Name                   : Office Guest
Security settings
-------------------
    Authentication         : Open
"""


def fake_result(stdout="", returncode=0, stderr=""):
    result = mock.Mock()
    result.stdout, result.returncode, result.stderr = stdout, returncode, stderr
    return result


class WifiParsingTests(unittest.TestCase):
    def test_lists_every_saved_network_name(self):
        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi.subprocess, "run", return_value=fake_result(PROFILES_OUTPUT)):
            self.assertEqual(site_wifi.list_profile_names(),
                              ["Home Network", "Office Guest", "Neighbour's Hotspot"])

    def test_reveals_the_saved_password_for_one_network(self):
        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi.subprocess, "run", return_value=fake_result(PROFILE_WITH_KEY)):
            network = site_wifi.reveal_password("Home Network")
        self.assertEqual(network.password, "correct horse battery staple")

    def test_an_open_network_has_no_password_to_show(self):
        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi.subprocess, "run", return_value=fake_result(PROFILE_OPEN_NETWORK)):
            network = site_wifi.reveal_password("Office Guest")
        self.assertIsNone(network.password)

    def test_only_the_named_network_is_queried_never_every_profile_at_once(self):
        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi.subprocess, "run", return_value=fake_result(PROFILE_WITH_KEY)) as run:
            site_wifi.reveal_password("Home Network")
        args = run.call_args[0][0]
        self.assertIn("name=Home Network", args)
        self.assertIn("key=clear", args)

    def test_refuses_cleanly_when_not_on_windows(self):
        with mock.patch.object(site_wifi, "is_supported", return_value=False):
            with self.assertRaises(site_wifi.WifiUnavailable):
                site_wifi.list_profile_names()
            with self.assertRaises(site_wifi.WifiUnavailable):
                site_wifi.reveal_password("Home Network")

    def test_a_netsh_error_is_reported_not_raised_as_a_crash(self):
        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi.subprocess, "run", return_value=fake_result("", 1, "access denied")):
            with self.assertRaises(site_wifi.WifiUnavailable) as caught:
                site_wifi.list_profile_names()
        self.assertIn("access denied", str(caught.exception))

    def test_network_overview_reports_connection_and_saved_profile_security_without_passwords(self):
        interface = """
    Name                   : Wi-Fi
    State                  : connected
    SSID                   : Home Network
    Signal                 : 92%
    Radio type             : 802.11ax
    Channel                : 36
    Receive rate (Mbps)    : 866
    Transmit rate (Mbps)   : 780
    Authentication        : WPA2-Personal
    Cipher                 : CCMP
"""
        profiles = "    All User Profile     : Home Network\n    All User Profile     : Office Guest\n"
        home = "    Authentication       : WPA2-Personal\n    Cipher                : CCMP\n"
        guest = "    Authentication       : WPA2-Enterprise\n    Cipher                : GCMP\n"
        with mock.patch.object(site_wifi, "is_supported", return_value=True) as supported, mock.patch.object(site_wifi, "_run", side_effect=[interface, profiles, home, guest]) as run:
            overview = site_wifi.get_network_overview()
        self.assertEqual(overview.connected_ssid, "Home Network")
        self.assertEqual(overview.signal, "92%")
        self.assertEqual(overview.channel, "36")
        self.assertEqual(overview.authentication, "WPA2-Personal")
        self.assertEqual([network.name for network in overview.networks],
                         ["Home Network", "Office Guest"])
        self.assertTrue(overview.networks[0].connected)
        self.assertFalse(overview.networks[1].connected)
        self.assertEqual(overview.networks[1].authentication, "WPA2-Enterprise")
        self.assertTrue(all(network.password is None for network in overview.networks))
        self.assertEqual(run.call_count, 4)
        self.assertTrue(all("key=clear" not in call.args[0] for call in run.call_args_list[2:]))

    def test_network_overview_reports_disconnected_state(self):
        with mock.patch.object(site_wifi, "is_supported", return_value=True):
            with mock.patch.object(
                site_wifi,
                "_run",
                side_effect=["    State : disconnected\n", ""],
            ):
                overview = site_wifi.get_network_overview()
        self.assertEqual(overview.state, "disconnected")
        self.assertEqual(overview.connected_ssid, "")
        self.assertEqual(overview.networks, [])

    def test_netsh_missing_or_timing_out_is_reported_not_raised_as_a_crash(self):
        with mock.patch.object(site_wifi, "is_supported", return_value=True):
            with mock.patch.object(site_wifi.subprocess, "run", side_effect=FileNotFoundError("no netsh")):
                with self.assertRaises(site_wifi.WifiUnavailable):
                    site_wifi.list_profile_names()
            with mock.patch.object(site_wifi.subprocess, "run",
                                   side_effect=subprocess.TimeoutExpired(cmd="netsh", timeout=15)):
                with self.assertRaises(site_wifi.WifiUnavailable):
                    site_wifi.list_profile_names()


if __name__ == "__main__":
    unittest.main()
