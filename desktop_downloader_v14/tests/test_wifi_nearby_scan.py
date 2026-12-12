"""Regression tests for the resilient nearby Wi-Fi scan path."""
import unittest
from unittest.mock import patch

import site_wifi


class NearbyWifiScanTests(unittest.TestCase):
    def test_uses_shared_broadcast_scanner_and_checks_local_key(self):
        network = site_wifi.WifiNearbyNetwork(name="Home", saved_on_this_pc=True)
        with patch.object(site_wifi, "is_supported", return_value=True), \
             patch.object(site_wifi, "list_profile_names", return_value=["Home"]), \
             patch.object(site_wifi, "scan_broadcast_networks", return_value=[network]) as scan, \
             patch.object(site_wifi, "has_saved_password", return_value=True):
            result = site_wifi.scan_nearby_networks()
        scan.assert_called_once_with(saved_profile_names=["Home"])
        self.assertEqual(result, [network])
        self.assertTrue(result[0].saved_password_available)

    def test_unmatched_network_is_not_checked_for_password(self):
        network = site_wifi.WifiNearbyNetwork(name="Neighbour")
        with patch.object(site_wifi, "is_supported", return_value=True), \
             patch.object(site_wifi, "list_profile_names", return_value=["MyNetwork"]), \
             patch.object(site_wifi, "scan_broadcast_networks", return_value=[network]), \
             patch.object(site_wifi, "has_saved_password") as check_key:
            result = site_wifi.scan_nearby_networks()
        check_key.assert_not_called()
        self.assertFalse(result[0].saved_password_available)

    def test_local_key_check_failure_is_reported_as_unknown(self):
        network = site_wifi.WifiNearbyNetwork(name="Home", saved_on_this_pc=True)
        with patch.object(site_wifi, "is_supported", return_value=True), \
             patch.object(site_wifi, "list_profile_names", return_value=["Home"]), \
             patch.object(site_wifi, "scan_broadcast_networks", return_value=[network]), \
             patch.object(site_wifi, "has_saved_password", side_effect=site_wifi.WifiUnavailable("access denied")):
            result = site_wifi.scan_nearby_networks()
        self.assertIsNone(result[0].saved_password_available)

    def test_non_windows_is_rejected(self):
        with patch.object(site_wifi, "is_supported", return_value=False):
            with self.assertRaises(site_wifi.WifiUnavailable):
                site_wifi.scan_nearby_networks()


if __name__ == "__main__":
    unittest.main()
