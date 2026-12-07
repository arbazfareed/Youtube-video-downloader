import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))
import wifi_adapter_performance_audit as module


class AdapterPerformanceAuditTests(unittest.TestCase):
    def test_parse_multiple_adapters_and_power_metadata(self):
        payload = {
            "Advanced": [
                {"Name": "Wi-Fi", "DisplayName": "Roaming Aggressiveness",
                 "DisplayValue": "Medium", "RegistryKeyword": "*RoamingAggressiveness"},
                {"Name": "Wi-Fi", "DisplayName": "Preferred Band",
                 "DisplayValue": "Prefer 5GHz", "RegistryKeyword": "*PreferredBand"},
                {"Name": "Wi-Fi 2", "DisplayName": "Transmit Power",
                 "DisplayValue": "Highest", "RegistryKeyword": "*TransmitPower"},
            ],
            "Power": [
                {"Name": "Wi-Fi", "AllowComputerToTurnOffDevice": "Disabled",
                 "SelectiveSuspend": "Unsupported"},
                {"Name": "Wi-Fi 2", "AllowComputerToTurnOffDevice": "Enabled"},
            ],
        }
        rows = module.parse_adapter_settings(json.dumps(payload))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["name"], "Wi-Fi")
        self.assertEqual(rows[0]["power_management"], "Disabled")
        self.assertEqual(rows[0]["properties"][0]["value"], "Medium")
        self.assertEqual(rows[1]["power_management"], "Enabled")

    def test_power_only_adapter_is_not_dropped(self):
        payload = {"Advanced": [], "Power": [{"Name": "Wireless", "AllowComputerToTurnOffDevice": "Enabled"}]}
        rows = module.parse_adapter_settings(json.dumps(payload))
        self.assertEqual(rows[0]["name"], "Wireless")

    def test_invalid_advanced_rows_are_skipped(self):
        payload = {"Advanced": [None, {"Name": ""}, {"Name": "Wi-Fi", "DisplayValue": "High"}], "Power": []}
        self.assertEqual(len(module.parse_adapter_settings(json.dumps(payload))), 1)

    def test_empty_output(self):
        self.assertEqual(module.parse_adapter_settings(""), [])

    def test_invalid_json_raises(self):
        with self.assertRaises(json.JSONDecodeError):
            module.parse_adapter_settings("{")

    def test_report_is_read_only_and_handles_unknown(self):
        report = " ".join(module.build_report([{"name": "Wi-Fi", "power_management": "Not reported"}]))
        self.assertIn("read-only", report)
        self.assertIn("not reported clearly", report)
        self.assertIn("unavailable", report)

    @patch.object(module.subprocess, "run")
    def test_reader_uses_powershell_and_timeout(self, run):
        run.return_value = Mock(returncode=0, stdout='{"Advanced":[],"Power":[]}', stderr="")
        self.assertEqual(module.read_adapter_settings(), [])
        self.assertEqual(run.call_args.kwargs["timeout"], 20)
        self.assertIn("Get-NetAdapterAdvancedProperty", run.call_args.args[0][-1])
        self.assertIn("Get-NetAdapterPowerManagement", run.call_args.args[0][-1])

    @patch.object(module.subprocess, "run")
    def test_reader_propagates_command_error(self, run):
        run.return_value = Mock(returncode=1, stdout="", stderr="access denied")
        with self.assertRaisesRegex(RuntimeError, "access denied"):
            module.read_adapter_settings()


if __name__ == "__main__":
    unittest.main()
