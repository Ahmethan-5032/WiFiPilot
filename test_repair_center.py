import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from repair_center import Config, config_command, parse_config, read_config, report, flush_dns, usable
from network_diagnostics import Probe
from latency_intelligence import Echo

GUID='12345678-1234-1234-1234-123456789abc'
GOOD=dict(dhcp='Enabled',addresses=['192.168.1.10'],gateways=['192.168.1.1'],dns=['1.1.1.1'],adapter_status='Up')

class RepairTests(unittest.TestCase):
    def test_parse(self): self.assertEqual(parse_config(json.dumps(GOOD)),Config('Enabled',('192.168.1.10',),('192.168.1.1',),('1.1.1.1',),'Up'))
    def test_empty(self): self.assertEqual(parse_config(json.dumps(dict(GOOD,dns=[]))).dns,())
    def test_duplicates(self): self.assertEqual(parse_config(json.dumps(dict(GOOD,dns=['1.1.1.1']*2))).dns,('1.1.1.1',))
    def test_bad_ip(self):
        with self.assertRaises(ValueError): parse_config(json.dumps(dict(GOOD,dns=['::1'])))
    def test_bad_array(self):
        with self.assertRaises(ValueError): parse_config(json.dumps(dict(GOOD,dns='1.1.1.1')))
    def test_bad_dhcp(self):
        with self.assertRaises(ValueError): parse_config(json.dumps(dict(GOOD,dhcp='Unknown')))
    def test_guid_validation(self):
        with self.assertRaises(ValueError): config_command("'; Remove-Item x")
    def test_read_only(self):
        cmd=config_command(GUID)[-1]; self.assertIn(GUID,cmd); self.assertIn('Get-NetRoute',cmd); self.assertNotIn('Set-Net',cmd)
    def test_read_failure(self):
        with self.assertRaises(RuntimeError): read_config(GUID,Mock(return_value=SimpleNamespace(returncode=1)))
    def test_read_success(self): self.assertEqual(read_config(GUID,Mock(return_value=SimpleNamespace(returncode=0,stdout=json.dumps(GOOD)))).dhcp,'Enabled')
    def test_apipa(self): self.assertIn('Kullanılabilir IPv4 yok',report(parse_config(json.dumps(dict(GOOD,addresses=['169.254.4.2']))),True))
    def test_static(self): self.assertIn('statik yapılandırma olabilir',report(parse_config(json.dumps(dict(GOOD,dhcp='Disabled'))),True))
    def test_no_gateway(self): self.assertIn('IPv4 varsayılan ağ geçidi yok',report(parse_config(json.dumps(dict(GOOD,gateways=[]))),True))
    def test_no_dns(self): self.assertIn('IPv4 DNS listesi boş',report(parse_config(json.dumps(dict(GOOD,dns=[]))),True))
    def test_disconnected(self): self.assertIn('Wi-Fi bağlantısı yok',report(parse_config(json.dumps(GOOD)),False))
    def test_unmeasured(self): self.assertIn('Ağ geçidi ICMP: Ölçülmedi',report(parse_config(json.dumps(GOOD)),True))
    def test_icmp_failure(self): self.assertIn('ICMP engellenebilir',report(parse_config(json.dumps(GOOD)),True,gateway=('192.168.1.1',Echo(11010))))
    def test_icmp_success(self): self.assertIn('3 ms',report(parse_config(json.dumps(GOOD)),True,gateway=('192.168.1.1',Echo(0,3))))
    def test_portal(self): self.assertIn('Giriş ekranı',report(parse_config(json.dumps(GOOD)),True,'Tamamlandı',http=Probe(302,1,1,False)))
    def test_https_success(self): self.assertIn('HTTPS 204 doğrulandı',report(parse_config(json.dumps(GOOD)),True,'Tamamlandı',https=Probe(204,1,1,True)))
    def test_usable(self):
        for ip in ['0.0.0.0','169.254.1.1','127.0.0.1','224.0.0.1','255.255.255.255']: self.assertFalse(usable(ip))
        self.assertTrue(usable('192.168.1.1'))
    def test_no_unapproved_flush(self):
        run=Mock()
        with self.assertRaises(PermissionError): flush_dns(run)
        run.assert_not_called()
    def test_flush_success(self):
        run=Mock(return_value=SimpleNamespace(returncode=0)); self.assertTrue(flush_dns(run,True)); run.assert_called_once_with(['ipconfig.exe','/flushdns'],12)
    def test_flush_failure(self): self.assertFalse(flush_dns(Mock(return_value=SimpleNamespace(returncode=1)),True))

if __name__=='__main__': unittest.main()
