import itertools
import time
import queue
import threading
import unittest
from unittest.mock import Mock, patch
from adapter_trial import pick_candidate, comparison, TrialToken
from multi_adapter import Adapter
from wifipilot import Worker, Current, Network, Result, mode_score, Budget, WLAN, GUID, P

A=Adapter('primary','Intel BE202',1)
B=Adapter('usb','USB Wi-Fi',4)
C=Current(b'guest',90,True,100,b'123456')
D=Current(b'other',95,True,200,b'abcdef')
IPS=[('primary','10.0.0.3'),('usb','10.0.0.2')]
BASE=Result(90,70,10,0,10,'ok',bssid=C.bssid,server_samples=(('EURONET',10),))
ALT=Result(95,10,2,0,150,'ok',bssid=D.bssid,server_samples=(('EURONET',150),))

class TrialLogicTests(unittest.TestCase):
    def pick(self, nets, allowed=lambda raw:True):
        return pick_candidate(nets,{b'guest',b'other',b'last'},C,allowed)
    def test_pick(self): self.assertEqual(self.pick([Network(b'last',55),Network(b'other',95)]).raw,b'other')
    def test_excludes_main(self): self.assertIsNone(self.pick([Network(b'guest',100)]))
    def test_excludes_unapproved(self): self.assertIsNone(self.pick([Network(b'unknown',100)]))
    def test_excludes_weak(self): self.assertIsNone(self.pick([Network(b'other',44)]))
    def test_excludes_connected(self): self.assertIsNone(self.pick([Network(b'other',99,connected=True)]))
    def test_excludes_backoff(self): self.assertIsNone(self.pick([Network(b'other',99)],lambda raw:False))
    def test_comparison(self): self.assertTrue(comparison(BASE,ALT,mode_score,8)[1])
    def test_comparison_threshold(self): self.assertFalse(comparison(BASE,ALT,mode_score,100)[1])
    def test_no_common(self):
        from dataclasses import replace
        self.assertIsNone(comparison(BASE,replace(ALT,server_samples=(('Serverius',150),)),mode_score,8))
    def test_bad_result(self):
        from dataclasses import replace
        self.assertIsNone(comparison(BASE,replace(ALT,failure=.6),mode_score,8))
    def test_token(self):
        a=Mock(); a.current.return_value=C; stop=threading.Event(); cancel=threading.Event(); pending=Mock(return_value=False)
        t=TrialToken(stop,cancel,a,C,pending); self.assertFalse(t.is_set()); a.current.return_value=D; self.assertTrue(t.is_set())
        a.current.return_value=C; pending.return_value=True; self.assertTrue(t.is_set()); pending.return_value=False; cancel.set(); self.assertTrue(t.wait(0))

class TrialWorkerTests(unittest.TestCase):
    def setUp(self):
        # The mocked two-second wait must advance time even on coarse Windows clocks.
        clock = patch('wifipilot.time', wraps=time)
        self.addCleanup(clock.stop)
        clock.start().monotonic.side_effect = itertools.count(time.monotonic(), 2.0)
        self.w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w=self.w
        w.wlan=Mock(); w.wlan.guid.text.return_value='primary'; w.wlan.adapters.return_value=[A,B]; w.wlan.current.return_value=C; w.wlan.ipv4.return_value='10.0.0.3'
        w.idle=Mock(return_value=True); w.publish=Mock(); w.approved={b'guest',b'other'}; w.budget=Budget(); w.cancel.wait=Mock(return_value=False)
        self.other=Mock(); o=self.other; o.current.return_value=None; o.state.return_value=4; o.scan.return_value=[Network(b'other',95)]; o.access_points.return_value=[]; o.ipv4.return_value='10.0.0.2'; o.counters.return_value=(10,20)
        def connect(*args,**kwargs): o.current.return_value=D; o.state.return_value=1; return True
        o.connect.side_effect=connect
    def run_trial(self, guid='usb', results=(BASE,ALT), ips=IPS):
        with patch('wifipilot.WLAN',return_value=self.other),patch('wifipilot.source_addresses',return_value=ips),patch('wifipilot.measure',side_effect=results) as m:
            self.w.adapter_trial(guid)
        self.w.wlan.connect.assert_not_called(); self.assertFalse(self.w.testing.is_set()); return m
    def messages(self): return [v for k,v in self.w.events.queue if k=='adapter_trial_status']
    def test_success(self):
        m=self.run_trial(); self.assertEqual(m.call_count,2); self.other.connect.assert_called_once(); self.assertTrue(self.other.connect.call_args.kwargs['require_disconnected']); self.assertEqual(self.w.budget.used,48); self.assertIn('Alternatif önerilir',self.messages()[-1]); self.other.close.assert_called_once(); self.assertEqual(self.w.results,{})
    def test_primary_refused(self): self.run_trial('primary'); self.other.connect.assert_not_called()
    def test_auto_refused(self): self.w.auto=True; self.run_trial(); self.other.connect.assert_not_called()
    def test_connected_secondary_refused(self): self.other.current.return_value=D; self.run_trial(); self.other.connect.assert_not_called()
    def test_unapproved_primary(self): self.w.approved={b'other'}; self.run_trial(); self.other.connect.assert_not_called()
    def test_traffic_refused(self): self.w.idle.return_value=False; self.run_trial(); self.other.connect.assert_not_called()
    def test_budget_refused(self): self.w.budget.used=216; m=self.run_trial(); m.assert_not_called(); self.other.connect.assert_not_called()
    def test_conflicting_alternative_blocked(self):
        from wifipilot import AccessPoint
        self.other.access_points.return_value=[AccessPoint(D.raw,D.bssid,5180000,-40,95,8,False),AccessPoint(D.raw,b'\x02abcde',5180000,-50,90,8,True)]
        m=self.run_trial(); m.assert_not_called(); self.other.connect.assert_not_called()
    def test_no_candidate(self): self.other.scan.return_value=[]; m=self.run_trial(); m.assert_not_called(); self.other.connect.assert_not_called()
    def test_bad_baseline(self):
        self.run_trial(results=(Result(90,None,None,1,None,'error'),)); self.other.connect.assert_not_called()
    def test_connection_failed(self):
        self.other.connect.side_effect=None; self.other.connect.return_value=False; m=self.run_trial(); self.assertEqual(m.call_count,1); self.assertFalse(self.w.trial_guard.allowed(('usb',b'other'),__import__('time').monotonic()))
    def test_duplicate_ip(self):
        self.other.ipv4.return_value='10.0.0.3'; m=self.run_trial(); self.assertEqual(m.call_count,1); self.assertIn('IPv4',self.messages()[-1])
    def test_primary_changed(self):
        def changed(*args): self.w.wlan.current.return_value=D; return BASE
        self.run_trial(results=changed); self.other.connect.assert_not_called()
    def test_cancel_after_connect(self):
        def cancelled(*args,**kwargs): self.w.cancel.set(); self.other.current.return_value=D; return True
        self.other.connect.side_effect=cancelled; m=self.run_trial(); self.assertEqual(m.call_count,1); self.assertIn('İptal',self.messages()[-1])
    def test_external_secondary_change(self):
        def changed(*args): self.other.current.return_value=D; return BASE
        self.run_trial(results=changed); self.other.connect.assert_not_called()
    def test_no_route_changes(self):
        self.run_trial(); self.other.disconnect.assert_not_called(); self.w.wlan.disconnect.assert_not_called()

class NativeGuardTests(unittest.TestCase):
    def setup_wlan(self, current, state):
        w=WLAN.__new__(WLAN); w.current=Mock(return_value=current); w.state=Mock(return_value=state); w.dll=Mock(); w.handle=P(); w.guid=GUID(); w.check=Mock()
        token=Mock(); token.is_set.return_value=False; token.wait.return_value=False
        return w,token
    def test_native_already_connected(self):
        w,token=self.setup_wlan(D,1)
        self.assertFalse(w.connect(D.raw,token,require_disconnected=True)); w.dll.WlanConnect.assert_not_called()
    def test_native_associating(self):
        w,token=self.setup_wlan(None,5)
        self.assertFalse(w.connect(D.raw,token,require_disconnected=True)); w.dll.WlanConnect.assert_not_called()
    def test_native_disconnected(self):
        w,token=self.setup_wlan(None,4); w.current.side_effect=[None,D]
        self.assertTrue(w.connect(D.raw,token,require_disconnected=True)); w.dll.WlanConnect.assert_called_once()

if __name__=='__main__': unittest.main()
