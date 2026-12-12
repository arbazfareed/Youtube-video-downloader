"""Safe nearby Wi-Fi discovery parser and command-boundary tests."""
import sys
import unittest
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_wifi


NETSH_NEARBY_OUTPUT = """
SSID 1 : Home Network
    Network type            : Infrastructure
    Authentication         : WPA2-Personal
    Encryption              : CCMP
    BSSID 1                 : 10:20:30:40:50:60
         Signal             : 92%
         Radio type          : 802.11ax
         Channel             : 36
    BSSID 2                 : 10:20:30:40:50:61
         Signal             : 88%
         Radio type          : 802.11ac
         Channel             : 149
SSID 2 : Cafe Guest
    Network type            : Infrastructure
    Authentication         : Open
    Encryption              : None
    BSSID 1                 : AA:BB:CC:DD:EE:FF
         Signal             : 54%
         Radio type          : 802.11n
         Channel             : 6
SSID 3 :
    Network type            : Infrastructure
    Authentication         : WPA2-Personal
    Encryption              : CCMP
    BSSID 1                 : 00:11:22:33:44:55
         Signal             : 30%
         Channel             : 11
"""


class NearbyWifiParserTests(unittest.TestCase):
    def test_password_audit_reports_character_counts_without_returning_secret(self):
        secret = "Abcdefghijk123! "
        result = site_wifi.audit_wifi_password(secret)
        self.assertEqual(result["length"], len(secret))
        self.assertEqual(result["uppercase"], 1)
        self.assertEqual(result["lowercase"], 10)
        self.assertEqual(result["digits"], 3)
        self.assertEqual(result["symbols"], 1)
        self.assertEqual(result["whitespace"], 1)
        self.assertNotIn("password", result)
        self.assertNotIn(secret, repr(result))

    def test_password_audit_flags_common_patterns_and_short_passwords(self):
        result = site_wifi.audit_wifi_password("password123")
        self.assertEqual(result["strength"], "Weak")
        self.assertTrue(any("common" in warning for warning in result["warnings"]))

    def test_security_advice_uses_broadcast_metadata_without_claiming_full_audit(self):
        open_advice = site_wifi.wifi_security_advice("Open", "None")
        self.assertTrue(any("unencrypted" in item for item in open_advice))
        secure_advice = site_wifi.wifi_security_advice("WPA2-Personal", "CCMP")
        self.assertTrue(any("reasonable baseline" in item for item in secure_advice))

    def test_parses_nearby_networks_security_signal_channels_and_bssids(self):
        networks = site_wifi.parse_nearby_networks(
            NETSH_NEARBY_OUTPUT, ["home network"]
        )
        self.assertEqual(len(networks), 3)

        home, cafe, hidden = networks
        self.assertEqual(home.name, "Home Network")
        self.assertEqual(home.authentication, "WPA2-Personal")
        self.assertEqual(home.encryption, "CCMP")
        self.assertEqual(home.signal, "92%")
        self.assertEqual(home.radio_type, "802.11ax")
        self.assertEqual(home.channel, "36")
        self.assertEqual(
            home.bssids,
            ("10:20:30:40:50:60", "10:20:30:40:50:61"),
        )
        self.assertTrue(home.saved_on_this_pc)
        self.assertFalse(cafe.saved_on_this_pc)
        self.assertEqual(cafe.authentication, "Open")
        self.assertEqual(cafe.encryption, "None")
        self.assertEqual(cafe.signal, "54%")
        self.assertEqual(hidden.name, "<Hidden network>")
        self.assertTrue(hidden.hidden)
        self.assertFalse(hidden.saved_on_this_pc)

    def test_saved_profile_matching_is_case_insensitive_and_whitespace_safe(self):
        networks = site_wifi.parse_nearby_networks(
            "SSID 1 : My Router\n    Authentication : WPA3-Personal\n",
            ["  my router  "],
        )
        self.assertTrue(networks[0].saved_on_this_pc)

    def test_scanner_reads_profile_names_and_broadcast_metadata_only(self):
        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi, "list_profile_names", return_value=["Home Network"]), \
                mock.patch.object(site_wifi, "_run", side_effect=[
                    NETSH_NEARBY_OUTPUT, "    Key Content            : never-display-this-secret"
                ]) as run:
            networks = site_wifi.scan_nearby_networks()

        self.assertEqual(len(networks), 3)
        self.assertEqual(run.call_args_list[0].args[0], ["wlan", "show", "networks", "mode=bssid"])
        self.assertEqual(run.call_args_list[1].args[0], ["wlan", "show", "profile", "name=Home Network", "key=clear"])
        self.assertTrue(networks[0].saved_password_available)
        self.assertFalse(networks[1].saved_password_available)
        self.assertNotIn("never-display-this-secret", repr(networks))
        self.assertFalse(any(hasattr(network, "password") for network in networks))

    def test_broadcast_scanner_falls_back_when_bssid_scan_fails(self):
        fallback = """SSID 1 : Guest\n    Authentication : WPA2-Personal\n    Encryption : CCMP\n"""
        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi, "_run", side_effect=[
                    site_wifi.WifiUnavailable("BSSID scan unsupported"), fallback
                ]) as run:
            networks = site_wifi.scan_broadcast_networks()
        self.assertEqual(len(networks), 1)
        self.assertEqual(networks[0].name, "Guest")
        self.assertEqual(networks[0].bssids, ())
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args_list[1].args[0], ["wlan", "show", "networks"])

    def test_broadcast_scanner_reports_actionable_error_when_both_commands_fail(self):
        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi, "_run", side_effect=[
                    site_wifi.WifiUnavailable("exit code 1"),
                    site_wifi.WifiUnavailable("adapter unavailable"),
                ]):
            with self.assertRaisesRegex(site_wifi.WifiUnavailable, "WLAN AutoConfig"):
                site_wifi.scan_broadcast_networks()

    def test_broadcast_scanner_preserves_saved_profile_metadata_on_fallback(self):
        fallback = """SSID 1 : Home
    Authentication : WPA2-Personal
    Encryption : CCMP
"""
        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi, "_run", side_effect=[
                    site_wifi.WifiUnavailable("BSSID scan unsupported"), fallback
                ]):
            networks = site_wifi.scan_broadcast_networks(saved_profile_names=["Home"])
        self.assertTrue(networks[0].saved_on_this_pc)

    def test_broadcast_scanner_accepts_empty_successful_scan(self):
        with mock.patch.object(site_wifi, "is_supported", return_value=True), \
                mock.patch.object(site_wifi, "_run", side_effect=["", ""]):
            self.assertEqual(site_wifi.scan_broadcast_networks(), [])

    def test_scanner_refuses_non_windows_platform(self):
        with mock.patch.object(site_wifi, "is_supported", return_value=False), \
                mock.patch.object(site_wifi, "_run") as run:
            with self.assertRaises(site_wifi.WifiUnavailable):
                site_wifi.scan_nearby_networks()
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
