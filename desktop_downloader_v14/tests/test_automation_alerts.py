import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import automation_alerts
from history_store import DownloadHistory


class AutomationAlertTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.history = DownloadHistory(
            Path(self.temporary.name) / "history.sqlite3",
        )

    def test_config_is_persisted_and_loaded(self):
        config = automation_alerts.AlertConfig(
            email_enabled=True,
            email_host="smtp.example.test",
            email_port=587,
            email_from="sender@example.test",
            email_to=["one@example.test", "two@example.test"],
            telegram_enabled=True,
            telegram_chat_id="123",
            whatsapp_enabled=True,
            whatsapp_to="whatsapp:+15550000000",
        )
        automation_alerts.save_config(self.history, config)

        loaded = automation_alerts.load_config(self.history)

        self.assertTrue(loaded.email_enabled)
        self.assertEqual(loaded.email_to, ["one@example.test", "two@example.test"])
        self.assertTrue(loaded.telegram_enabled)
        self.assertTrue(loaded.whatsapp_enabled)

    def test_disabled_channels_send_nothing(self):
        sent, failures = automation_alerts.send_alert(
            self.history,
            "Test",
            "Nothing should be sent",
        )
        self.assertEqual(sent, [])
        self.assertEqual(failures, [])

    def test_email_failure_is_reported_without_hiding_other_results(self):
        config = automation_alerts.AlertConfig(
            email_enabled=True,
            telegram_enabled=False,
            whatsapp_enabled=False,
        )
        automation_alerts.save_config(self.history, config)

        sent, failures = automation_alerts.send_alert(
            self.history,
            "Test",
            "Failure test",
        )

        self.assertEqual(sent, [])
        self.assertTrue(failures)
        self.assertIn("Email:", failures[0])

    def test_all_channels_can_use_mocked_delivery_functions(self):
        config = automation_alerts.AlertConfig(
            email_enabled=True,
            telegram_enabled=True,
            whatsapp_enabled=True,
            email_host="smtp.example.test",
            email_from="sender@example.test",
            email_to=["user@example.test"],
            telegram_bot_token="bot",
            telegram_chat_id="chat",
            whatsapp_account_sid="sid",
            whatsapp_auth_token="token",
            whatsapp_from="whatsapp:+15550000001",
            whatsapp_to="whatsapp:+15550000000",
        )
        automation_alerts.save_config(self.history, config)
        with (
            mock.patch.object(automation_alerts, "_send_email", return_value=["Email"]),
            mock.patch.object(automation_alerts, "_send_telegram", return_value=["Telegram"]),
            mock.patch.object(automation_alerts, "_send_whatsapp", return_value=["WhatsApp"]),
        ):
            sent, failures = automation_alerts.send_alert(
                self.history,
                "Test",
                "All channels",
            )

        self.assertEqual(sent, ["Email", "Telegram", "WhatsApp"])
        self.assertEqual(failures, [])
