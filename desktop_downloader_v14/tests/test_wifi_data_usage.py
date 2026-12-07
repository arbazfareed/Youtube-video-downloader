import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))
import wifi_data_usage as module


class DataUsageTests(unittest.TestCase):
    def test_parse_single_adapter_object(self):
        rows = module.parse_adapter_counters('{"Name":"Wi-Fi","ReceivedBytes":2048,"SentBytes":512}')
        self.assertEqual(rows[0]["name"], "Wi-Fi")
        self.assertEqual(rows[0]["received_bytes"], 2048)

    def test_parse_multiple_and_sort(self):
        rows = module.parse_adapter_counters('[{"Name":"Ethernet","ReceivedBytes":1,"SentBytes":2},{"Name":"Wi-Fi","ReceivedBytes":3,"SentBytes":4}]')
        self.assertEqual([row["name"] for row in rows], ["Ethernet", "Wi-Fi"])

    def test_invalid_rows_are_skipped(self):
        rows = module.parse_adapter_counters('[{"Name":"bad","ReceivedBytes":"x","SentBytes":1},{"Name":"ok","ReceivedBytes":4,"SentBytes":5}]')
        self.assertEqual([row["name"] for row in rows], ["ok"])

    def test_empty_output(self):
        self.assertEqual(module.parse_adapter_counters(""), [])

    def test_rates(self):
        before = [{"name":"Wi-Fi","received_bytes":1000,"sent_bytes":500}]
        after = [{"name":"Wi-Fi","received_bytes":3000,"sent_bytes":1500}]
        rates = module.calculate_rates(before, after, 2)
        self.assertEqual(rates["Wi-Fi"]["receive_bps"], 1000)
        self.assertEqual(rates["Wi-Fi"]["send_bps"], 500)

    def test_new_adapter_has_no_rate_until_next_sample(self):
        rows = [{"name":"Wi-Fi","received_bytes":20,"sent_bytes":10}]
        self.assertEqual(module.calculate_rates([], rows, 1), {})

    def test_counter_reset_never_reports_negative_rate(self):
        before = [{"name":"Wi-Fi","received_bytes":100,"sent_bytes":100}]
        after = [{"name":"Wi-Fi","received_bytes":10,"sent_bytes":20}]
        self.assertEqual(module.calculate_rates(before, after, 1)["Wi-Fi"]["receive_bps"], 0)

    def test_invalid_elapsed_time(self):
        with self.assertRaises(ValueError):
            module.calculate_rates([], [], 0)

    def test_report_discloses_limits(self):
        report = " ".join(module.build_report([{"name":"Wi-Fi","received_bytes":1024,"sent_bytes":512}]))
        self.assertIn("not ISP billing totals", report)
        self.assertIn("Nothing is stored", report)

    @patch.object(module.subprocess, "run")
    def test_reads_local_adapter_counters_with_timeout(self, run):
        run.return_value = Mock(returncode=0, stdout='{"Name":"Wi-Fi","ReceivedBytes":1,"SentBytes":2}', stderr="")
        self.assertEqual(len(module.read_adapter_counters()), 1)
        self.assertEqual(run.call_args.kwargs["timeout"], 12)
        self.assertIn("Get-NetAdapterStatistics", run.call_args.args[0][-1])

    @patch.object(module.subprocess, "run")
    def test_command_error(self, run):
        run.return_value = Mock(returncode=1, stdout="", stderr="permission denied")
        with self.assertRaisesRegex(RuntimeError, "permission denied"):
            module.read_adapter_counters()


if __name__ == "__main__":
    unittest.main()
