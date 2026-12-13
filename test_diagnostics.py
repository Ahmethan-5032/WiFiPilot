import queue
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, MagicMock, patch
from network_diagnostics import Probe, probe, portal_state, security_notes, summarize, load_sample
from wifipilot import AccessPoint, Current, Result, Worker, choose, mode_score


class DiagnosticTests(unittest.TestCase):
    def test_probe_source_and_no_redirect(self):
        run=Mock(return_value=SimpleNamespace(stdout='204|0.023|0.004|10.0.0.2',returncode=0))
        p=probe('10.0.0.2','https://example.test/204',run)
        self.assertEqual(p,Probe(204,23,4,True))
        args=run.call_args.args[0]
        self.assertEqual(args[args.index('--interface')+1],'10.0.0.2')
        self.assertNotIn('--location',args); self.assertNotIn('--insecure',args)
        self.assertIn('--max-filesize',args)
    def test_wrong_source(self):
        self.assertIsNone(probe('10.0.0.2','http://example.test',Mock(return_value=SimpleNamespace(stdout='204|.1|.01|10.0.0.3',returncode=0))))
    def test_bad_values(self):
        for line in ('204|NaN|.1|10.0.0.2','204|.1|-1|10.0.0.2','000|.1|.1|10.0.0.2','broken'):
            self.assertIsNone(probe('10.0.0.2','http://example.test',Mock(return_value=SimpleNamespace(stdout=line,returncode=0))))
    def test_portal_redirect(self):
        self.assertIn('şüphesi',portal_state(False,Probe(302,10,1,False)))
    def test_portal_511(self):
        self.assertIn('şüphesi',portal_state(False,Probe(511,10,1,False)))
    def test_portal_not_confirmed(self):
        self.assertIn('doğrulanamadı',portal_state(False,None))
        self.assertIn('HTTP erişilebilir',portal_state(False,Probe(204,10,1,True)))
    def test_tls_success(self):
        self.assertIn('HTTPS doğrulandı',portal_state(True,None))
    def test_failure_count(self):
        self.assertEqual(summarize([Probe(204,10,1,True),None,Probe(204,30,3,True),Probe(302,20,1,False)]),(20,2,50,2))
    def test_no_samples(self):
        self.assertEqual(summarize([]),(None,None,None,0))
    def test_security_advisory(self):
        current=Current(b'a',90,True,100,b'123456')
        ap=AccessPoint(b'a',b'abcdef',5180000,-40,90,8,True)
        notes=security_notes(current,[ap],{b'abcdef'})
        self.assertTrue(any('ölçülmemiş' in s for s in notes)); self.assertTrue(any('şifreli' in s for s in notes))
    def test_first_seen_not_flagged_as_changed(self):
        self.assertFalse(any('ölçülmemiş' in s for s in security_notes(Current(b'a',90,True,100,b'123456'),[],set())))
    def test_cancelled_load(self):
        stop=threading.Event(); stop.set()
        sample=Mock(); download=Mock(return_value=15)
        self.assertEqual(load_sample(sample,download,stop,lambda:True),(None,0,None)); sample.assert_not_called(); download.assert_not_called()
    def test_load_overlap(self):
        # Deterministic executor: simulate the download interval independently.
        future=Mock(); future.done.side_effect=[False,False,True]; future.result.return_value=(1,8,20)
        pool=MagicMock(); pool.__enter__.return_value=pool; pool.submit.return_value=future
        clock=Mock(side_effect=[2,3,4,5]); stop=Mock(); stop.is_set.return_value=False; stop.wait.return_value=False
        with patch('network_diagnostics.ThreadPoolExecutor',return_value=pool):
            self.assertEqual(load_sample(lambda:Probe(204,60,2,True),lambda:20,stop,lambda:True,clock),(60,2,20))
    def test_load_requires_overlap(self):
        future=Mock(); future.done.side_effect=[False,False,True]; future.result.return_value=(1,4,20)
        pool=MagicMock(); pool.__enter__.return_value=pool; pool.submit.return_value=future
        clock=Mock(side_effect=[2,3,4,5]); stop=Mock(); stop.is_set.return_value=False; stop.wait.return_value=False
        with patch('network_diagnostics.ThreadPoolExecutor',return_value=pool):
            self.assertEqual(load_sample(lambda:Probe(204,60,2,True),lambda:20,stop,lambda:True,clock),(None,1,20))
    def test_modes_prioritize_different_networks(self):
        fast=Result(90,200,100,0,150,'ok'); stable=Result(90,10,1,0,15,'ok')
        self.assertEqual(choose({b'a':fast,b'b':stable},None,mode='Performans'),b'a')
        self.assertEqual(choose({b'a':fast,b'b':stable},None,mode='Kararlılık'),b'b')
        self.assertEqual(mode_score(fast),fast.score)
    def test_mode_rejects_incomplete(self):
        self.assertIsNone(mode_score(Result(90,10,1,0,None,'ok'),'Performans'))
    def worker(self,current):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.wlan=Mock(); w.wlan.current.return_value=current
        w.approved={b'a'}; w.wlan.ipv4.return_value='10.0.0.2'; w.publish=Mock(); w.budget=Mock(); w.idle=Mock(return_value=True)
        w.cancel.wait=Mock(return_value=False)
        return w
    def test_unapproved_diagnostic_does_not_send_traffic(self):
        w=self.worker(Current(b'b',90,True,100,b'123456'))
        with patch('wifipilot.probe') as p: w.diagnose(True)
        p.assert_not_called(); w.wlan.connect.assert_not_called(); w.budget.reserve.assert_not_called()
    def test_light_diagnostic_no_budget(self):
        w=self.worker(Current(b'a',90,True,100,b'123456'))
        with patch('wifipilot.probe',return_value=Probe(204,20,2,True)) as p: w.diagnose(False)
        self.assertEqual(p.call_count,5); w.budget.reserve.assert_not_called(); w.wlan.connect.assert_not_called()
        self.assertTrue(any(k=='diagnostic' and '5/5' in v for k,v in w.events.queue))
    def test_load_respects_budget(self):
        w=self.worker(Current(b'a',90,True,100,b'123456')); w.budget.reserve.return_value=False
        with patch('wifipilot.probe',return_value=Probe(204,20,2,True)),patch('wifipilot.load_sample') as sample: w.diagnose(True)
        sample.assert_not_called(); w.budget.reserve.assert_called_once_with(w.policy.limit)
    def test_load_respects_traffic(self):
        w=self.worker(Current(b'a',90,True,100,b'123456')); w.idle.return_value=False
        with patch('wifipilot.probe',return_value=Probe(204,20,2,True)),patch('wifipilot.load_sample') as sample: w.diagnose(True)
        sample.assert_not_called(); w.budget.reserve.assert_not_called()
    def test_diagnostic_discards_on_roam(self):
        w=self.worker(Current(b'a',90,True,100,b'123456'))
        def roam(*args):
            w.wlan.current.return_value=Current(b'a',90,True,100,b'654321'); return Probe(204,20,2,True)
        with patch('wifipilot.probe',side_effect=roam): w.diagnose(True)
        self.assertTrue(any(k=='diagnostic' and 'ağ değişti' in v for k,v in w.events.queue)); w.budget.reserve.assert_not_called()

if __name__=='__main__': unittest.main()
