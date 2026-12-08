"""Tests for encrypted Windows Wi-Fi profile backup archives."""
import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

import wifi_profile_backup as backup


SAMPLE_XML = """<?xml version="1.0"?>
<WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">
  <name>Example WiFi</name>
  <SSIDConfig><SSID><name>Example WiFi</name></SSID></SSIDConfig>
  <MSM><security><sharedKey><keyMaterial>ExampleSecret123</keyMaterial></sharedKey></security></MSM>
</WLANProfile>"""


class WifiProfileBackupTests(unittest.TestCase):
    def test_round_trip_encrypts_and_decrypts_profiles(self):
        profiles = [{"name": "Example WiFi", "xml": SAMPLE_XML}]
        blob = backup.encrypt_profiles(profiles, "correct horse battery staple")
        self.assertNotIn(b"ExampleSecret123", blob)
        self.assertEqual(backup.decrypt_profiles(blob, "correct horse battery staple"), profiles)

    def test_wrong_passphrase_rejected(self):
        blob = backup.encrypt_profiles([{"name": "Example WiFi", "xml": SAMPLE_XML}], "correct horse battery staple")
        with self.assertRaisesRegex(ValueError, "incorrect"):
            backup.decrypt_profiles(blob, "another wrong passphrase")

    def test_tampered_ciphertext_rejected(self):
        blob = bytearray(backup.encrypt_profiles([{"name": "Example WiFi", "xml": SAMPLE_XML}], "correct horse battery staple"))
        blob[-1] ^= 1
        with self.assertRaisesRegex(ValueError, "incorrect"):
            backup.decrypt_profiles(bytes(blob), "correct horse battery staple")

    def test_invalid_magic_rejected(self):
        with self.assertRaises(ValueError):
            backup.decrypt_profiles(b"not a backup file", "correct horse battery staple")

    def test_short_passphrase_rejected(self):
        with self.assertRaises(ValueError):
            backup.encrypt_profiles([{"name": "Example WiFi", "xml": SAMPLE_XML}], "short")

    def test_non_wlan_xml_rejected(self):
        with self.assertRaisesRegex(ValueError, "Windows WLAN"):
            backup.encrypt_profiles([{"name": "bad", "xml": "<root/>"}], "correct horse battery staple")

    def test_malformed_xml_rejected(self):
        with self.assertRaisesRegex(ValueError, "malformed"):
            backup.encrypt_profiles([{"name": "bad", "xml": "<WLANProfile>"}], "correct horse battery staple")

    def test_dtd_rejected(self):
        xml = '<!DOCTYPE WLANProfile [<!ENTITY x "y">]><WLANProfile>&x;</WLANProfile>'
        with self.assertRaisesRegex(ValueError, "invalid or too large"):
            backup.encrypt_profiles([{"name": "bad", "xml": xml}], "correct horse battery staple")

    def test_empty_archive_rejected(self):
        with self.assertRaises(ValueError):
            backup.encrypt_profiles([], "correct horse battery staple")

    def test_too_many_profiles_rejected(self):
        profiles = [{"name": str(i), "xml": SAMPLE_XML} for i in range(101)]
        with self.assertRaisesRegex(ValueError, "100"):
            backup.encrypt_profiles(profiles, "correct horse battery staple")

    def test_archive_has_random_salt_and_nonce(self):
        profiles = [{"name": "Example WiFi", "xml": SAMPLE_XML}]
        one = backup.encrypt_profiles(profiles, "correct horse battery staple")
        two = backup.encrypt_profiles(profiles, "correct horse battery staple")
        self.assertNotEqual(one, two)


if __name__ == "__main__":
    unittest.main()
