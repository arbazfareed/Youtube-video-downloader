import sys, unittest
from pathlib import Path
BASE=Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path: sys.path.insert(0,str(BASE))
import wifi_gateway_dns_monitor as monitor

class GatewayDnsMonitorTests(unittest.TestCase):
    def test_parse_single_interface(self):
        rows=monitor.parse_configuration('{"InterfaceAlias":"Wi-Fi","IPv4Address":[{"IPAddress":"192.168.1.8"}],"IPv4DefaultGateway":[{"NextHop":"192.168.1.1"}],"DNSServer":{"ServerAddresses":["1.1.1.1","8.8.8.8"]}}')
        self.assertEqual(rows[0]["gateways"],["192.168.1.1"]); self.assertEqual(rows[0]["dns_servers"],["1.1.1.1","8.8.8.8"])
    def test_empty_and_invalid_json(self):
        self.assertEqual(monitor.parse_configuration(""),[])
        with self.assertRaises(ValueError): monitor.parse_configuration("{")
    def test_ignore_missing_interface(self): self.assertEqual(monitor.parse_configuration('[{"IPv4Address":[]}]'),[])
    def test_no_changes(self):
        a={"interface":"Wi-Fi","gateways":["192.168.1.1"],"dns_servers":["1.1.1.1"],"ipv4_addresses":["192.168.1.5"]}
        self.assertEqual(monitor.compare_configurations([a],[dict(a)])["changes"],[])
    def test_gateway_change(self):
        r=monitor.compare_configurations([{"interface":"Wi-Fi","gateways":["192.168.1.1"]}],[{"interface":"Wi-Fi","gateways":["192.168.1.254"]}])
        self.assertEqual(r["changes"][0]["kind"],"gateway_changed")
    def test_dns_change(self):
        r=monitor.compare_configurations([{"interface":"Wi-Fi","dns_servers":["1.1.1.1"]}],[{"interface":"Wi-Fi","dns_servers":["8.8.8.8"]}])
        self.assertEqual(r["changes"][0]["kind"],"dns_changed")
    def test_address_change(self):
        r=monitor.compare_configurations([{"interface":"Wi-Fi","ipv4_addresses":["192.168.1.5"]}],[{"interface":"Wi-Fi","ipv4_addresses":["192.168.1.9"]}])
        self.assertEqual(r["changes"][0]["kind"],"address_changed")
    def test_interface_added_removed(self):
        kinds={x["kind"] for x in monitor.compare_configurations([{"interface":"Ethernet"}],[{"interface":"Wi-Fi"}])["changes"]}
        self.assertEqual(kinds,{"interface_added","interface_removed"})
    def test_report_caveats(self):
        report=" ".join(monitor.build_report(monitor.compare_configurations([],[]))).casefold()
        self.assertIn("not proof of an attack",report); self.assertIn("does not inspect traffic",report); self.assertIn("memory only",report)
    def test_multiple_changes(self):
        a={"interface":"Wi-Fi","gateways":["192.168.1.1"],"dns_servers":["1.1.1.1"]}
        b={"interface":"Wi-Fi","gateways":["192.168.1.254"],"dns_servers":["8.8.8.8"]}
        self.assertEqual({x["kind"] for x in monitor.compare_configurations([a],[b])["changes"]},{"gateway_changed","dns_changed"})
if __name__=="__main__": unittest.main()
