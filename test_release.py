import dataclasses
import datetime
import json
from pathlib import Path
import queue
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
from wifipilot import Budget, Current, Network, Result, Worker, choose, load_approved, curl_sample, measure, HEALTH_URL
from release_check import check_system
from performance import ScanPacer

class ReleaseTests(unittest.TestCase):
    def result(self,**kwargs):
        return dataclasses.replace(Result(90,20,1,0,80,'ok'),**kwargs)
    def test_missing_baseline_not_permission(self):
        self.assertIsNone(choose({b'b':self.result()},b'a'))
    def test_invalid_metrics(self):
        for k,vals in {'failure':[-1,2,float('nan')],'latency':[-1,float('inf')], 'signal':[-1,101], 'jitter':[-1,float('nan')], 'mbps':[-1,float('inf'),10**1000]}.items():
            for v in vals:
                with self.subTest(k=k): self.assertIsNone(self.result(**{k:v}).score)
    def test_budget_corrupt_fail_closed(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'budget.json'
            for val in (float('inf'),float('nan'),-1,481,True,1.5,'0',None):
                p.write_text(json.dumps({'day':datetime.date.today().isoformat(),'used':val}))
                self.assertFalse(Budget(p).reserve(480))
    def test_budget_future_date(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'budget.json'; p.write_text(json.dumps({'day':'9999-12-31','used':0}))
            self.assertFalse(Budget(p).reserve(480))
    def test_budget_oversize(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'budget.json'; p.write_text(' '*5000)
            self.assertFalse(Budget(p).reserve(480))
    def test_budget_clock_rollback(self):
        b=Budget(); b.used=480; b.day=datetime.date(9999,12,31)
        self.assertFalse(b.reserve(480))
    def test_budget_rollover(self):
        b=Budget(); b.used=480; b.day=datetime.date(2000,1,1)
        self.assertTrue(b.reserve(480)); self.assertEqual(b.used,24)
    def test_approvals_require_valid_list(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'approved.json'
            with patch('wifipilot.settings_path',return_value=p):
                for data in ({'61':True},'61',['61',None],['61','aa bb'],['61','x'],['61',''],['61','ff'*33],['61','a']):
                    p.write_text(json.dumps(data)); self.assertEqual(load_approved(),set())
                p.write_text('["61","62"]'); self.assertEqual(load_approved(),{b'a',b'b'})
    def test_health_response_bounds(self):
        for line in ('204|1|.1|.2|10.0.0.2','204|0|.2|.1|10.0.0.2','204|0|.1|inf|10.0.0.2','204|0|nan|.1|10.0.0.2'):
            with patch('wifipilot.run_cmd',return_value=SimpleNamespace(stdout=line,returncode=0)):
                self.assertIsNone(curl_sample('10.0.0.2',HEALTH_URL))
        with patch('wifipilot.run_cmd',return_value=SimpleNamespace(stdout='204|0|.1|.2|10.0.0.2',returncode=0)) as run:
            self.assertEqual(curl_sample('10.0.0.2',HEALTH_URL),100)
            self.assertIn('--max-filesize',run.call_args.args[0])
    def test_changed_ip_invalidates_result(self):
        wlan=Mock(); wlan.current.return_value=Current(b'a',90,True,100,b'123456'); wlan.ipv4.side_effect=['10.0.0.2','10.0.0.3']
        stop=Mock(); stop.is_set.return_value=False
        with patch('wifipilot.curl_sample',return_value=20):
            self.assertFalse(measure(wlan,b'a',90,stop,False).online)
    def make_worker(self):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.wlan=Mock(); w.approved={b'a',b'b',b'c'}
        w.networks=[Network(b'a',90),Network(b'b',90),Network(b'c',90)]
        active=[Current(b'a',90,True,100,b'aaaaaa')]
        w.wlan.current.side_effect=lambda:active[0]
        def join(raw,token): active[0]=Current(raw,90,True,100,raw*6); return True
        w.wlan.connect.side_effect=join; w.save_result=Mock(); w.publish=Mock()
        return w,active
    def test_external_change_not_overwritten(self):
        w,active=self.make_worker()
        def sample(*args): active[0]=Current(b'c',90,True,100,b'cccccc'); return self.result()
        with patch('wifipilot.measure',side_effect=sample): w.compare()
        self.assertEqual(active[0].raw,b'c'); self.assertEqual(w.wlan.connect.call_count,1)
        self.assertFalse(w.testing.is_set())
        self.assertFalse(any(k=='switch_confirmed' for k,v in w.events.queue))
    def test_external_change_during_join(self):
        w,active=self.make_worker()
        def join(raw,token):
            active[0]=Current(b'c',90,True,100,b'cccccc'); return False
        w.wlan.connect.side_effect=join
        with patch('wifipilot.measure') as sample: w.compare()
        self.assertEqual(active[0].raw,b'c'); sample.assert_not_called()
        self.assertEqual(w.wlan.connect.call_count,1)
    def test_traffic_recheck_before_alternative(self):
        w,active=self.make_worker(); w.idle=Mock(side_effect=[True,False])
        with patch('wifipilot.measure',return_value=self.result()): w.compare(automatic=True)
        self.assertEqual(active[0].raw,b'a'); self.assertEqual(w.budget.used,24)
        self.assertEqual(w.idle.call_count,2)
        self.assertFalse(any(call.args[0]!=b'a' for call in w.wlan.connect.call_args_list))
    def test_simulated_eight_hours_scan(self):
        p=ScanPacer(); c=Current(b'a',90,True,100,b'aaaaaa'); n=[Network(b'a',90)]
        last=0; count=0
        for t in range(1,28801):
            if p.due(t,last,60,True,True):
                p.observe(c,n); last=t; count+=1
        self.assertLess(count,170); self.assertGreater(count,150)
        p.notice(None); self.assertTrue(p.due(28801,last,60,True,True))
    def test_budget_simulated_restarts(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'budget.json'
            accepted=sum(Budget(p).reserve(480) for _ in range(100))
            self.assertEqual(accepted,20); self.assertEqual(Budget(p).remaining(480),0)
    def test_preflight_report(self):
        with tempfile.TemporaryDirectory() as d:
            adapter=Mock(); adapter.adapters.return_value=[object()]
            self.assertEqual(check_system(d,lambda:0,lambda:adapter),0)
            text=(Path(d)/'system-check.txt').read_text(); self.assertIn('TEST EDİLMEDİ',text); self.assertIn('Ön kontrol başarılı',text)
            adapter.close.assert_called_once(); adapter.scan.assert_not_called(); adapter.connect.assert_not_called()
    def test_preflight_failure(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(check_system(d,lambda:1,Mock(side_effect=RuntimeError)),1)
            self.assertIn('Ön kontrol başarısız',(Path(d)/'system-check.txt').read_text())

if __name__=='__main__': unittest.main()
