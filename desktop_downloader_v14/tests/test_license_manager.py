import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from history_store import DownloadHistory
from license_manager import (
    KNOWN_FEATURES,
    LICENSE_SETTING_KEY,
    activate_license,
    has_premium_feature,
    issue_license,
    issue_subscription,
    private_key_pem,
    public_key_pem,
    read_status,
    remove_license,
    start_trial,
    expiry_warning,
    verify_license,
)
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


class LicenseManagerTests(unittest.TestCase):
    def setUp(self):
        self.private_key = Ed25519PrivateKey.generate()
        self.private_pem = private_key_pem(self.private_key)
        self.public_pem = public_key_pem(self.private_key)
        self.device = "0123456789abcdef0123456789abcdef"
        self.expiry = (date.today() + timedelta(days=30)).isoformat()

    def issue(self, **overrides):
        arguments = {
            "target_device": self.device,
            "expires": self.expiry,
            "features": ("premium_monitoring", "advanced_exports"),
            "customer": "Test Customer",
        }
        arguments.update(overrides)
        return issue_license(self.private_pem, **arguments)

    def test_valid_license_is_verified_for_the_bound_device(self):
        code = self.issue()

        status = verify_license(
            code,
            target_device=self.device,
            public_key_pem=self.public_pem,
        )

        self.assertTrue(status.valid)
        self.assertEqual(status.customer, "Test Customer")
        self.assertTrue(status.has_feature("premium_monitoring"))
        self.assertFalse(status.has_feature("download_productivity"))

    def test_license_with_wildcard_feature_enables_every_feature(self):
        code = self.issue(features=("*",))
        status = verify_license(
            code,
            target_device=self.device,
            public_key_pem=self.public_pem,
        )
        self.assertTrue(status.has_feature("download_productivity"))

    def test_license_for_another_device_is_rejected(self):
        code = self.issue()
        status = verify_license(
            code,
            target_device="fedcba9876543210fedcba9876543210",
            public_key_pem=self.public_pem,
        )
        self.assertFalse(status.valid)
        self.assertIn("another computer", status.message)

    def test_expired_license_is_rejected(self):
        code = issue_license(
            self.private_pem,
            target_device=self.device,
            expires=(date.today() + timedelta(days=1)).isoformat(),
            features=("*",),
        )
        yesterday = date.today() - timedelta(days=1)
        status = verify_license(
            code,
            target_device=self.device,
            public_key_pem=self.public_pem,
            now=yesterday,
        )
        self.assertTrue(status.valid)
        tomorrow_status = verify_license(
            code,
            target_device=self.device,
            public_key_pem=self.public_pem,
            now=date.today() + timedelta(days=2),
        )
        self.assertFalse(tomorrow_status.valid)
        self.assertIn("expired", tomorrow_status.message)

    def test_tampered_code_has_invalid_signature(self):
        code = self.issue()
        payload, signature = code.split(".", 1)
        tampered = payload + "." + ("A" if signature[0] != "A" else "B") + signature[1:]
        status = verify_license(
            tampered,
            target_device=self.device,
            public_key_pem=self.public_pem,
        )
        self.assertFalse(status.valid)
        self.assertIn("signature", status.message)

    def test_activation_persistence_and_removal_use_history(self):
        code = self.issue()
        with tempfile.TemporaryDirectory() as temporary:
            history = DownloadHistory(Path(temporary) / "history.sqlite3")
            status = activate_license(
                history,
                code,
                public_key_pem=self.public_pem,
                target_device=self.device,
            )
            self.assertTrue(status.valid)
            self.assertEqual(history.get_setting(LICENSE_SETTING_KEY, ""), code)

            self.assertEqual(history.get_setting(LICENSE_SETTING_KEY, ""), code)
            remove_license(history)
            self.assertEqual(history.get_setting(LICENSE_SETTING_KEY, ""), "")
            self.assertFalse(has_premium_feature(history, "premium_monitoring"))

    def test_subscription_starts_on_first_activation_not_issue_time(self):
        code = issue_subscription(
            self.private_pem,
            target_device=self.device,
            duration_days=30,
            features=("*",),
            customer="Monthly Customer",
        )

        self.assertFalse(verify_license(
            code,
            target_device=self.device,
            public_key_pem=self.public_pem,
        ).valid)

        with tempfile.TemporaryDirectory() as temporary:
            history = DownloadHistory(Path(temporary) / "history.sqlite3")
            activated = activate_license(
                history,
                code,
                public_key_pem=self.public_pem,
                target_device=self.device,
            )
            self.assertTrue(activated.valid)
            activation_key = history.get_setting("premium_license_activated_at", "")
            self.assertTrue(activation_key)

            persisted = read_status(
                history,
                public_key_pem=self.public_pem,
                target_device=self.device,
            )
            self.assertTrue(persisted.valid)
            activation_datetime = datetime.fromisoformat(activation_key)
            expected = activation_datetime + timedelta(days=30)
            self.assertEqual(datetime.fromisoformat(persisted.expires), expected)

    def test_one_minute_subscription_starts_and_expires_by_exact_timestamp(self):
        code = issue_subscription(
            self.private_pem,
            target_device=self.device,
            duration_seconds=60,
            features=("*",),
        )
        with tempfile.TemporaryDirectory() as temporary:
            history = DownloadHistory(Path(temporary) / "history.sqlite3")
            activated = activate_license(
                history,
                code,
                public_key_pem=self.public_pem,
                target_device=self.device,
            )
            self.assertTrue(activated.valid)
            activation_text = history.get_setting(
                "premium_license_activated_at",
                "",
            )
            activation_time = datetime.fromisoformat(activation_text)
            before_expiry = verify_license(
                code,
                target_device=self.device,
                public_key_pem=self.public_pem,
                activated_at=activation_text,
                now=activation_time + timedelta(seconds=59),
            )
            after_expiry = verify_license(
                code,
                target_device=self.device,
                public_key_pem=self.public_pem,
                activated_at=activation_text,
                now=activation_time + timedelta(seconds=60),
            )
            self.assertTrue(before_expiry.valid)
            self.assertFalse(after_expiry.valid)
            self.assertIn("expired", after_expiry.message)

    def test_subscription_expiry_is_relative_to_saved_activation_date(self):
        code = issue_subscription(
            self.private_pem,
            target_device=self.device,
            duration_days=7,
            features=("*",),
        )
        activation_date = date.today() - timedelta(days=10)
        status = verify_license(
            code,
            target_device=self.device,
            public_key_pem=self.public_pem,
            activated_at=activation_date.isoformat(),
            now=date.today(),
        )
        self.assertFalse(status.valid)
        self.assertIn("expired", status.message)

    def test_advanced_extraction_feature_is_known_by_license_admin(self):
        self.assertIn("advanced_extraction", KNOWN_FEATURES)


    def test_free_trial_starts_once_and_expands_premium_features(self):
        with tempfile.TemporaryDirectory() as temporary:
            history = DownloadHistory(Path(temporary) / "history.sqlite3")
            first = start_trial(history, 7)
            second = read_status(history)
            self.assertTrue(first.valid)
            self.assertTrue(second.valid)
            self.assertTrue(second.trial)
            self.assertTrue(second.has_feature("*"))
            self.assertLessEqual(second.days_remaining, 7)

    def test_expiry_warning_is_returned_for_near_expiry(self):
        code = self.issue(expires=(date.today() + timedelta(days=5)).isoformat())
        status = verify_license(code, target_device=self.device, public_key_pem=self.public_pem)
        warning = expiry_warning(status, warning_days=7)
        self.assertIn("expires in", warning)

    def test_fixed_license_has_three_day_offline_grace_period(self):
        code = issue_license(
            self.private_pem,
            target_device=self.device,
            expires=(date.today() + timedelta(days=1)).isoformat(),
            features=("*",),
        )
        status = verify_license(
            code,
            target_device=self.device,
            public_key_pem=self.public_pem,
            now=date.today() + timedelta(days=2),
            grace_days=3,
        )
        self.assertTrue(status.valid)
        self.assertTrue(status.in_grace)

    def test_fixed_license_is_invalid_after_grace_period(self):
        code = issue_license(
            self.private_pem,
            target_device=self.device,
            expires=(date.today() + timedelta(days=1)).isoformat(),
            features=("*",),
        )
        status = verify_license(
            code,
            target_device=self.device,
            public_key_pem=self.public_pem,
            now=date.today() + timedelta(days=5),
            grace_days=3,
        )
        self.assertFalse(status.valid)
        self.assertFalse(status.in_grace)

    def test_advanced_license_lifecycle_features_are_known(self):
        self.assertIn("licensing", KNOWN_FEATURES)


if __name__ == "__main__":
    unittest.main()
