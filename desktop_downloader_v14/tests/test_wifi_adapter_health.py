import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))
import wifi_adapter_health as module


class AdapterHealthTests(unittest.TestCase):
    def test_parse_and_match_driver(self):
        payload = {"Adapters":[{"Name":"Wi-Fi","InterfaceDescription":"Intel Wireless Adapter",
            "Status":"Up","LinkSpeed":"866.7 Mbps","MacAddress":"00-11-22-33-44-55"}],
            "Drivers":[{"DeviceName":"Intel Wireless Adapter","DriverVersion":"1.2.3",
            "DriverDate":"2025-01-01","Manufacturer":"Intel"}]}
        row = module.parse_adapter_inventory(json.dumps(payload))[0]
        self.assertEqual(row["driver_version"], "1.2.3")
        self.assertEqual(row["manufacturer"], "Intel")

    def test_multiple_adapters_sorted(self):
        payload = {"Adapters":[{"Name":"Ethernet"},{"Name":"Wi-Fi"}], "Drivers":[]}
        self.assertEqual([x["name"] for x in module.parse_adapter_inventory(json.dumps(payload))],
                         ["Ethernet", "Wi-Fi"])

    def test_single_object_adapter_and_driver(self):
        payload = {"Adapters":{"Name":"Wi-Fi","InterfaceDescription":"Wireless"},
                   "Drivers":{"DeviceName":"Wireless","DriverVersion":"9"}}
        self.assertEqual(module.parse_adapter_inventory(json.dumps(payload))[0]["driver_version"], "9")

    def test_missing_driver_is_explicit(self):
        payload = {"Adapters":[{"Name":"Wi-Fi","InterfaceDescription":"Device"}],"Drivers":[]}
        self.assertEqual(module.parse_adapter_inventory(json.dumps(payload))[0]["driver_version"],
                         "Not matched")

    def test_invalid_adapter_rows_skipped(self):
        payload = {"Adapters":[None,{"Name":""},{"Name":"Wi-Fi"}],"Drivers":[]}
        self.assertEqual(len(module.parse_adapter_inventory(json.dumps(payload))), 1)

    def test_empty_output(self):
        self.assertEqual(module.parse_adapter_inventory(""), [])

    def test_invalid_json_raises(self):
        with self.assertRaises(json.JSONDecodeError):
            module.parse_adapter_inventory("{")

    def test_report_discloses_read_only_limits(self):
        report = " ".join(module.build_report([{"name":"Wi-Fi","status":"Up"}]))
        self.assertIn("does not decide whether a driver is the latest", report)
        self.assertIn("No driver is installed", report)

    @patch.object(module.subprocess, "run")
    def test_reader_uses_timeout_and_powershell(self, run):
        run.return_value = Mock(returncode=0, stdout='{"Adapters":[],"Drivers":[]}', stderr="")
        self.assertEqual(module.read_adapter_inventory(), [])
        self.assertEqual(run.call_args.kwargs["timeout"], 15)
        self.assertIn("Get-NetAdapter -Physical", run.call_args.args[0][-1])

    @patch.object(module.subprocess, "run")
    def test_reader_propagates_command_error(self, run):
        run.return_value = Mock(returncode=1, stdout="", stderr="access denied")
        with self.assertRaisesRegex(RuntimeError, "access denied"):
            module.read_adapter_inventory()


if __name__ == "__main__":
    unittest.main()
