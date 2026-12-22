import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from history_store import DownloadHistory
from license_manager import (
    LICENSE_SETTING_KEY,
    activate_license,
    has_premium_feature,
    issue_license,
    private_key_pem,
    public_key_pem,
    read_status,
    remove_license,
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


if __name__ == "__main__":
    unittest.main()
