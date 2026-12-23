import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from fastapi.testclient import TestClient
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization

from admin_dashboard import create_app
from admin_store import AdminStore


class PrivateAdminDashboardTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.database = Path(self.temporary.name) / "admin.sqlite3"
        self.store = AdminStore(self.database)
        self.store.create_admin("admin", "a-long-admin-password")

        private_key = Ed25519PrivateKey.generate()
        self.private_key_path = Path(self.temporary.name) / "license-private.pem"
        self.private_key_path.write_bytes(
            private_key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        self.app = create_app(
            store=self.store,
            private_key_path=self.private_key_path,
            activation_token="activation-test-token",
        )
        self.client = TestClient(self.app)

    def tearDown(self):
        self.client.close()
        self.temporary.cleanup()

    def test_admin_analytics_and_license_transfer(self):
        customer_id = self.store.create_customer("Analytics Customer")
        old_id = self.store.create_license(
            customer_id=customer_id,
            device_id="0123456789abcdef0123456789abcdef",
            code="old-signed-code",
            expires=(date.today() + timedelta(days=7)).isoformat(),
            features=["*"],
            issued_by="admin",
            tier="monthly",
            price=29.99,
        )
        analytics = self.store.analytics(expiring_days=30)
        self.assertEqual(analytics["active"], 1)
        self.assertEqual(analytics["expiring"], 1)
        self.assertAlmostEqual(analytics["revenue_by_tier"]["monthly"], 29.99)

        new_id = self.store.transfer_license(
            old_id,
            new_device_id="fedcba9876543210fedcba9876543210",
            code="new-signed-code",
            expires="On activation",
            features=["*"],
            issued_by="admin",
            duration_seconds=30 * 86400,
            tier="monthly",
            price=29.99,
        )
        old = self.store.license(old_id)
        new = self.store.license(new_id)
        self.assertEqual(old["status"], "superseded")
        self.assertEqual(new["status"], "active")
        self.assertEqual(new["device_id"], "fedcba9876543210fedcba9876543210")

    def login(self):
        return self.client.post(
            "/admin/login",
            data={"username": "admin", "password": "a-long-admin-password"},
            follow_redirects=False,
        )

    def test_login_overview_logout_and_password_protection(self):
        anonymous = self.client.get("/admin", follow_redirects=False)
        self.assertEqual(anonymous.status_code, 303)
        login = self.login()
        self.assertEqual(login.status_code, 303)
        overview = self.client.get("/admin")
        self.assertEqual(overview.status_code, 200)
        self.assertIn("License administration", overview.text)
        logout = self.client.post("/admin/logout", follow_redirects=False)
        self.assertEqual(logout.status_code, 303)
        denied = self.client.get("/admin", follow_redirects=False)
        self.assertEqual(denied.status_code, 303)

    def test_customer_license_issue_view_renew_and_revoke(self):
        self.login()
        overview = self.client.get("/admin")
        csrf = overview.text
        marker = 'name="csrf" value="'
        csrf_value = csrf.split(marker, 1)[1].split('"', 1)[0]
        customer = self.client.post(
            "/admin/customers",
            data={
                "name": "Example Customer",
                "email": "admin@example.test",
                "notes": "Test account",
                "csrf": csrf_value,
            },
            follow_redirects=False,
        )
        self.assertEqual(customer.status_code, 303)
        customers = self.store.customers()
        customer_id = customers[0]["id"]

        licenses_page = self.client.get("/admin/licenses")
        csrf = licenses_page.text.split(marker, 1)[1].split('"', 1)[0]
        issued = self.client.post(
            "/admin/licenses/issue",
            data={
                "customer_id": str(customer_id),
                "device_id": "0123456789abcdef0123456789abcdef",
                "duration_amount": "30",
                "duration_unit": "days",
                "features": ["*"],
                "csrf": csrf,
            },
            follow_redirects=False,
        )
        self.assertEqual(issued.status_code, 303)
        licenses = self.store.licenses()
        self.assertEqual(len(licenses), 1)
        license_id = licenses[0]["id"]
        activated = self.store.record_activation(
            licenses[0]["code"],
            "0123456789abcdef0123456789abcdef",
            "Example Customer",
        )
        self.assertTrue(activated)
        activated_record = self.store.license(license_id)
        self.assertEqual(activated_record["activation_count"], 1)
        self.assertEqual(activated_record["duration_days"], 30)
        self.assertNotEqual(activated_record["expires"], "On activation")

        detail = self.client.get(f"/admin/licenses/{license_id}")
        self.assertEqual(detail.status_code, 200)
        self.assertIn("Example Customer", detail.text)
        self.assertIn("0123456789abcdef0123456789abcdef", detail.text)

        renew = self.client.post(
            f"/admin/licenses/{license_id}/renew",
            data={"duration_amount": "90", "duration_unit": "days", "csrf": csrf},
            follow_redirects=False,
        )
        self.assertEqual(renew.status_code, 303)
        renewed = self.store.licenses()[0]
        self.assertEqual(renewed["expires"], "On activation")
        self.assertEqual(renewed["duration_days"], 90)

        revoke = self.client.post(
            f"/admin/licenses/{renewed['id']}/revoke",
            data={"csrf": csrf},
            follow_redirects=False,
        )
        self.assertEqual(revoke.status_code, 303)
        revoked = self.store.license(renewed["id"])
        self.assertEqual(revoked["status"], "revoked")

    def test_administrator_password_change_requires_current_password(self):
        self.login()
        settings = self.client.get("/admin/settings")
        self.assertEqual(settings.status_code, 200)
        marker = 'name="csrf" value="'
        csrf = settings.text.split(marker, 1)[1].split('"', 1)[0]

        failed = self.client.post(
            "/admin/settings/password",
            data={
                "current_password": "incorrect-password",
                "new_password": "a-new-secure-password",
                "confirm_password": "a-new-secure-password",
                "csrf": csrf,
            },
            follow_redirects=False,
        )
        self.assertEqual(failed.status_code, 400)
        self.assertTrue(self.store.authenticate("admin", "a-long-admin-password"))

        changed = self.client.post(
            "/admin/settings/password",
            data={
                "current_password": "a-long-admin-password",
                "new_password": "a-new-secure-password",
                "confirm_password": "a-new-secure-password",
                "csrf": csrf,
            },
            follow_redirects=False,
        )
        self.assertEqual(changed.status_code, 303)
        self.assertTrue(self.store.authenticate("admin", "a-new-secure-password"))

    def test_activation_reporting_requires_token_and_records_audit(self):
        denied = self.client.post(
            "/api/v1/activations",
            json={
                "code": "A.valid-looking-code.signature",
                "device_id": "0123456789abcdef0123456789abcdef",
            },
        )
        self.assertEqual(denied.status_code, 401)

        unknown = self.client.post(
            "/api/v1/activations",
            headers={"X-Admin-Token": "activation-test-token"},
            json={
                "code": "invalid.code-which-is-long",
                "device_id": "0123456789abcdef0123456789abcdef",
            },
        )
        self.assertEqual(unknown.status_code, 400)


if __name__ == "__main__":
    unittest.main()
