import threading
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
from speed_intelligence import *
from wifipilot import Result, Current, choose, measure, curl_sample, HEALTH_URL

class SpeedTests(unittest.TestCase):
    ip='10.0.0.2'
    def line(self,size=10_000_000,first=.1,total=1.1,ip=None,mime='application/octet-stream',code=200):
        return f'{code}|{size}|{first}|{total}|{ip or self.ip}|{mime}'
    def test_full(self):
        self.assertAlmostEqual(parse_speed(self.line(),0,self.ip),80)
    def test_timed_out(self):
        self.assertAlmostEqual(parse_speed(self.line(1_000_000,.1,2.1),28,self.ip),4)
    def test_invalid_response(self):
        for line in [self.line(code=302),self.line(mime='text/html'),self.line(size=100_000),self.line(size=12_000_001),self.line(ip='10.0.0.3'),self.line(first=float('nan')),self.line(total=float('inf')),self.line(first=-1),self.line(total=.101),'broken']:
            self.assertIsNone(parse_speed(line,0,self.ip),line)
    def test_small_timeout(self):
        self.assertIsNone(parse_speed(self.line(200_000,.1,3),28,self.ip))
        self.assertIsNone(parse_speed(self.line(500_000,.1,.5),28,self.ip))
    def test_other_exit_code(self):
        self.assertIsNone(parse_speed(self.line(),60,self.ip))
    def test_two_distinct_https_endpoints(self):
        sample=Mock(side_effect=[80,40]); rows,interrupted=collect(sample,threading.Event(),lambda:True)
        self.assertFalse(interrupted); self.assertEqual(aggregate(rows),60)
        self.assertEqual([c.args[0] for c in sample.call_args_list],[s.url for s in SERVERS]); self.assertEqual(len(set(s.url.split('/')[2] for s in SERVERS)),2)
        self.assertTrue(all(s.url.startswith('https://') for s in SERVERS)); self.assertIn('2/2',describe(rows))
    def test_single_fallback(self):
        rows,interrupted=collect(Mock(side_effect=[None,33]),threading.Event(),lambda:True)
        self.assertFalse(interrupted); self.assertEqual(aggregate(rows),33); self.assertIn('1/2',describe(rows)); self.assertIn('EURONET: —',describe(rows))
    def test_none(self):
        rows,interrupted=collect(Mock(return_value=None),threading.Event(),lambda:True)
        self.assertFalse(interrupted); self.assertIsNone(aggregate(rows)); self.assertIn('0/2',describe(rows))
    def test_invalid_samples(self):
        rows,_=collect(Mock(side_effect=[float('nan'),-2]),threading.Event(),lambda:True); self.assertEqual(rows,())
    def test_cancel_between_servers(self):
        stop=threading.Event()
        def cancel(url): stop.set(); return 40
        sample=Mock(side_effect=cancel); self.assertEqual(collect(sample,stop,lambda:True),((),True)); sample.assert_called_once()
    def test_roam_between_servers(self):
        sample=Mock(return_value=40); self.assertEqual(collect(sample,threading.Event(),Mock(side_effect=[True,False])),((),True)); sample.assert_called_once()
    def test_common(self):
        self.assertEqual(common_speeds((('A',10),('B',100)),(('A',30),)),(10,30)); self.assertIsNone(common_speeds((('A',10),),(('B',99),)))
    def r(self,rows): return Result(90,20,2,0,aggregate(rows),'ok',server_samples=rows)
    def test_no_common_preserves_current(self):
        self.assertEqual(choose({b'a':self.r((('A',1),)),b'b':self.r((('B',150),))},b'a'),b'a')
    def test_common_can_switch(self):
        self.assertEqual(choose({b'a':self.r((('A',1),('B',150))),b'b':self.r((('A',120),))},b'a'),b'b')
    def test_common_prevents_false_upgrade(self):
        self.assertEqual(choose({b'a':self.r((('A',10),)),b'b':self.r((('A',10),('B',150)))},b'a'),b'a')
    def test_source_bound_curl(self):
        with patch('wifipilot.run_cmd',return_value=SimpleNamespace(stdout=self.line(),returncode=0)) as run:
            self.assertAlmostEqual(curl_sample(self.ip,SERVERS[0].url,True),80)
            args,timeout=run.call_args.args
            self.assertEqual(args[args.index('--interface')+1],self.ip); self.assertIn('%{content_type}',args[args.index('--write-out')+1]); self.assertNotIn('--location',args); self.assertNotIn('--insecure',args); self.assertEqual(timeout,21)
    def test_measure_integration(self):
        wlan=Mock(); wlan.current.return_value=Current(b'a',90,True,100,b'123456'); wlan.ipv4.return_value=self.ip
        stop=Mock(); stop.is_set.return_value=False
        def sample(ip,url,speed=False): return (80 if url==SERVERS[0].url else 40) if speed else 20
        with patch('wifipilot.curl_sample',side_effect=sample) as call:
            r=measure(wlan,b'a',90,stop)
        self.assertEqual(r.mbps,60); self.assertEqual(len(r.server_samples),2); self.assertIn('Serverius: 40.0',r.status); self.assertEqual(call.call_count,5)
    def test_light_no_download(self):
        wlan=Mock(); wlan.current.return_value=Current(b'a',90,True,100,b'123456'); wlan.ipv4.return_value=self.ip
        stop=Mock(); stop.is_set.return_value=False
        with patch('wifipilot.curl_sample',return_value=20) as call: r=measure(wlan,b'a',90,stop,False)
        self.assertIsNone(r.mbps); self.assertEqual(r.server_samples,()); self.assertTrue(all(c.args[1]==HEALTH_URL for c in call.call_args_list))

if __name__=='__main__': unittest.main()
