import sys, unittest
from pathlib import Path
from unittest.mock import patch, Mock
BASE=Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path: sys.path.insert(0,str(BASE))
import wifi_device_inventory as m
class Tests(unittest.TestCase):
 def test_parse_rows_and_normalize_mac(self):
  r=m.parse_arp_table("192.168.1.1 aa-bb-cc-dd-ee-ff dynamic\n192.168.1.2 11:22:33:44:55:66 static")
  self.assertEqual(r[0]["mac_address"],"AA:BB:CC:DD:EE:FF"); self.assertEqual(len(r),2)
 def test_numeric_sort(self):
  r=m.parse_arp_table("192.168.1.100 aa-bb-cc-dd-ee-01 dynamic\n192.168.1.9 aa-bb-cc-dd-ee-09 dynamic")
  self.assertEqual(r[0]["ip_address"],"192.168.1.9")
 def test_deduplicate(self):
  r=m.parse_arp_table("192.168.1.2 aa-bb-cc-dd-ee-01 dynamic\n192.168.1.2 aa-bb-cc-dd-ee-02 static")
  self.assertEqual(len(r),1); self.assertEqual(r[0]["entry_type"],"static")
 def test_filters_invalid_and_multicast(self):
  self.assertEqual(m.parse_arp_table("999.1.1.1 aa-bb-cc-dd-ee-01 dynamic\n224.0.0.1 aa-bb-cc-dd-ee-02 static"),[])
 def test_empty(self): self.assertEqual(m.parse_arp_table(""),[])
 def test_report_caveats(self):
  s=" ".join(m.build_report([])); self.assertIn("not a complete router client list",s); self.assertIn("No devices were probed",s)
 @patch.object(m.subprocess,"run")
 def test_reads_arp_with_timeout(self,run):
  run.return_value=Mock(returncode=0,stdout="192.168.1.1 aa-bb-cc-dd-ee-ff dynamic",stderr="")
  self.assertEqual(len(m.read_local_arp_cache()),1); self.assertEqual(run.call_args.kwargs["timeout"],10)
 @patch.object(m.subprocess,"run")
 def test_command_error(self,run):
  run.return_value=Mock(returncode=1,stdout="",stderr="access denied")
  with self.assertRaisesRegex(RuntimeError,"access denied"): m.read_local_arp_cache()
if __name__=="__main__": unittest.main()
