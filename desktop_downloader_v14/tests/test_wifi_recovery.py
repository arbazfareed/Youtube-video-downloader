"""Tests for owner-authorized Wi-Fi recovery target matching and status handling."""
import sys
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_wifi
import wifi_recovery as recovery


class WifiRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.networks = [
            site_wifi.WifiNearbyNetwork(
                name="Neighbour WiFi", channel="11", signal="80%",
                authentication="WPA2-Personal",
                bssids=("10:20:30:40:50:60", "10:20:30:40:50:61"),
            ),
            site_wifi.WifiNearbyNetwork(
                name="Other WiFi", channel="6", bssids=("aa:bb:cc:dd:ee:ff",),
            ),
        ]

    def test_manual_bssid_ssid_and_channel_match_same_access_point(self):
        target = recovery.WifiRecoveryTarget(
            ssid="Neighbour WiFi", bssid="10-20-30-40-50-60", channel="11"
        )
        matches = recovery.match_nearby_target(target, self.networks)
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].bssid, "10:20:30:40:50:60")
        self.assertEqual(matches[0].ssid, "Neighbour WiFi")

    def test_bssid_only_and_ssid_only_inputs_are_supported(self):
        self.assertEqual(len(recovery.match_nearby_target(
            recovery.WifiRecoveryTarget(bssid="10:20:30:40:50:61"), self.networks
        )), 1)
        self.assertEqual(len(recovery.match_nearby_target(
            recovery.WifiRecoveryTarget(ssid="Other WiFi"), self.networks
        )), 1)

    def test_invalid_bssid_channel_and_empty_target_are_rejected(self):
        for target in (
            recovery.WifiRecoveryTarget(bssid="not-a-bssid"),
            recovery.WifiRecoveryTarget(channel="999"),
            recovery.WifiRecoveryTarget(),
        ):
            with self.assertRaises(ValueError):
                target.normalized()

    def test_owner_authorization_is_required_and_recorded_without_secrets(self):
        with self.assertRaises(ValueError):
            recovery.RecoverySession(
                recovery.WifiRecoveryTarget(ssid="Neighbour WiFi"),
                "Neighbour", False,
            )
        session = recovery.RecoverySession(
            recovery.WifiRecoveryTarget(ssid="Neighbour WiFi"),
            "Neighbour", True, "Asked me to help",
        )
        self.assertTrue(session.owner_authorized)
        self.assertEqual(session.owner_name, "Neighbour")
        self.assertFalse(hasattr(session, "password"))

    def test_local_profile_check_returns_boolean_style_status_only(self):
        status = recovery.local_profile_source_status(
            recovery.WifiRecoveryTarget(ssid="Neighbour WiFi"),
            ["Neighbour WiFi"],
        )
        self.assertIn("hidden", status)
        self.assertNotIn("password:", status.casefold())

    def test_owner_confirmation_requires_both_retrieval_and_connection_test(self):
        self.assertEqual(
            recovery.recovery_status(
                authorized=True, match_count=1,
                credential_retrieved_by_owner=True,
            ),
            recovery.RecoveryStatus.VERIFICATION_REQUIRED,
        )
        self.assertEqual(
            recovery.recovery_status(
                authorized=True, match_count=1,
                credential_retrieved_by_owner=True,
                connection_verified_by_owner=True,
            ),
            recovery.RecoveryStatus.VERIFIED,
        )

    def test_connection_confirmation_without_retrieval_never_reports_success(self):
        self.assertEqual(
            recovery.recovery_status(
                authorized=True, match_count=1,
                connection_verified_by_owner=True,
            ),
            recovery.RecoveryStatus.SOURCE_REQUIRED,
        )

    def test_owner_confirmations_do_not_override_missing_or_ambiguous_target(self):
        for count, expected in (
            (0, recovery.RecoveryStatus.TARGET_NOT_FOUND),
            (2, recovery.RecoveryStatus.TARGET_AMBIGUOUS),
        ):
            self.assertEqual(
                recovery.recovery_status(
                    authorized=True, match_count=count,
                    credential_retrieved_by_owner=True,
                    connection_verified_by_owner=True,
                ),
                expected,
            )

    def test_status_distinguishes_missing_target_source_and_verification(self):
        self.assertEqual(
            recovery.recovery_status(authorized=False, match_count=1),
            recovery.RecoveryStatus.NEEDS_AUTHORIZATION,
        )
        self.assertEqual(
            recovery.recovery_status(authorized=True, match_count=0),
            recovery.RecoveryStatus.TARGET_NOT_FOUND,
        )
        self.assertEqual(
            recovery.recovery_status(authorized=True, match_count=1),
            recovery.RecoveryStatus.SOURCE_REQUIRED,
        )
        self.assertEqual(
            recovery.recovery_status(authorized=True, match_count=1, credential_found=True),
            recovery.RecoveryStatus.VERIFICATION_REQUIRED,
        )
        self.assertEqual(
            recovery.recovery_status(authorized=True, match_count=1, verified=True),
            recovery.RecoveryStatus.VERIFIED,
        )


if __name__ == "__main__":
    unittest.main()
