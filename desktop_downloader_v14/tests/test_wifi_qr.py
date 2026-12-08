"""Scenario tests for safe Wi-Fi QR payload generation."""
import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

import wifi_qr


class WifiQrTests(unittest.TestCase):
    def test_wpa_payload(self):
        self.assertEqual(
            wifi_qr.build_wifi_qr_payload("Home", "secret123", "WPA2-Personal"),
            "WIFI:T:WPA;S:Home;P:secret123;;",
        )

    def test_wpa3_maps_to_standard_wpa_qr_type(self):
        self.assertEqual(
            wifi_qr.build_wifi_qr_payload("Home", "secret", "WPA3-Personal"),
            "WIFI:T:WPA;S:Home;P:secret;;",
        )

    def test_open_network_has_no_password(self):
        self.assertEqual(
            wifi_qr.build_wifi_qr_payload("Guest", None, "Open"),
            "WIFI:T:nopass;S:Guest;P:;;",
        )

    def test_wep_network(self):
        self.assertEqual(
            wifi_qr.build_wifi_qr_payload("Legacy", "abc12345", "WEP"),
            "WIFI:T:WEP;S:Legacy;P:abc12345;;",
        )

    def test_reserved_characters_are_escaped(self):
        self.assertEqual(
            wifi_qr.build_wifi_qr_payload('A;B,C:"D\\E', 'p;,:"\\', "WPA2-Personal"),
            'WIFI:T:WPA;S:A\\;B\\,C\\:\\"D\\\\E;P:p\\;\\,\\:\\"\\\\;;',
        )

    def test_empty_ssid_rejected(self):
        with self.assertRaises(ValueError):
            wifi_qr.build_wifi_qr_payload("", "secret", "WPA2-Personal")

    def test_missing_saved_password_rejected_for_secure_network(self):
        with self.assertRaises(ValueError):
            wifi_qr.build_wifi_qr_payload("Home", None, "WPA2-Personal")

    def test_enterprise_security_is_not_misrepresented(self):
        with self.assertRaises(ValueError):
            wifi_qr.build_wifi_qr_payload("Office", "secret", "WPA2-Enterprise")

    def test_open_network_does_not_accept_password(self):
        with self.assertRaises(ValueError):
            wifi_qr.build_wifi_qr_payload("Guest", "unexpected", "Open")

    def test_image_is_generated_in_memory(self):
        payload = wifi_qr.build_wifi_qr_payload("Home", "secret", "WPA2-Personal")
        image = wifi_qr.make_wifi_qr_image(payload)
        self.assertGreater(image.width, 0)
        self.assertGreater(image.height, 0)

    def test_invalid_payload_rejected(self):
        with self.assertRaises(ValueError):
            wifi_qr.make_wifi_qr_image("not a Wi-Fi payload")


if __name__ == "__main__":
    unittest.main()
