import queue
import threading
import time
import unittest
from unittest.mock import Mock, patch
from switching import SwitchGuard
from wifipilot import Current, Network, Result, Worker, choose

class GuardTests(unittest.TestCase):
    def test_fresh_allowed(self): self.assertTrue(SwitchGuard().allowed(b'a',0))
    def test_first_delay(self):
        g=SwitchGuard(); g.failure(b'a',100)
        self.assertFalse(g.allowed(b'a',129)); self.assertTrue(g.allowed(b'a',130))
    def test_exponential_cap(self):
        g=SwitchGuard(); now=0; delays=[]
        for _ in range(9):
            g.failure(b'a',now); delays.append(g.retries[b'a'].due-now); now=g.retries[b'a'].due
        self.assertEqual(delays,[30,60,120,240,480,900,900,900,900])
    def test_success_resets(self):
        g=SwitchGuard(); g.failure(b'a',0); g.success(b'a'); self.assertTrue(g.allowed(b'a',1)); g.failure(b'a',2); self.assertEqual(g.retries[b'a'].failures,1)
    def test_old_failures_decay(self):
        g=SwitchGuard(); g.failure(b'a',0); g.failure(b'a',2000); self.assertEqual(g.retries[b'a'].failures,1)
    def test_independent_networks(self):
        g=SwitchGuard(); g.failure(b'a',0); self.assertTrue(g.allowed(b'b',1))
    def test_bounded(self):
        g=SwitchGuard()
        for i in range(600): g.failure(str(i).encode(),i)
        self.assertEqual(len(g.retries),512); self.assertNotIn(b'0',g.retries)
    def test_hold_boundary(self):
        g=SwitchGuard(); g.committed(0); self.assertTrue(g.holding(299,0)); self.assertFalse(g.holding(300,0))
    def test_degraded_bypasses_hold(self):
        g=SwitchGuard(); g.committed(0); self.assertFalse(g.holding(1,2))
    def test_margin_by_state(self):
        g=SwitchGuard(); self.assertEqual(g.margin(8,0,0),10); g.committed(0)
        self.assertEqual(g.margin(8,300,0),12); self.assertEqual(g.margin(8,900,0),10); self.assertEqual(g.margin(8,1,2),5)
    def test_minimum_margin(self): self.assertEqual(SwitchGuard().margin(6,0,2),4)
    def test_dynamic_margin_changes_choice(self):
        a=Result(90,20,1,0,40,'ok'); b=Result(90,20,1,0,100,'ok')
        self.assertEqual(choose({b'a':a,b'b':b},b'a',8),b'b')
        self.assertEqual(choose({b'a':a,b'b':b},b'a',10),b'a')

class IntegrationTests(unittest.TestCase):
    def worker(self, connected=True):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.wlan=Mock(); w.approved={b'a',b'b',b'c'}
        w.networks=[Network(b'a',95),Network(b'b',90),Network(b'c',80)]
        active=[Current(b'a',95,True,100,b'aaaaaa') if connected else None]
        w.wlan.current.side_effect=lambda:active[0]
        def join(raw,token): active[0]=Current(raw,90,True,100,raw*6); return True
        w.wlan.connect.side_effect=join; w.save_result=Mock(); w.publish=Mock(); w.idle=Mock(return_value=True)
        return w,active
    def sample(self,wlan,raw,signal,token,full=True):
        return Result(90,20,1,0,(100 if raw==b'a' else 10) if full else None,'ok',bssid=raw*6)
    def test_hold_blocks_automatic_round(self):
        w,a=self.worker(); w.switch_guard.committed(time.monotonic())
        with patch('wifipilot.measure') as m: w.compare(automatic=True)
        m.assert_not_called(); w.wlan.connect.assert_not_called(); self.assertEqual(w.budget.used,0)
    def test_manual_bypasses_hold(self):
        w,a=self.worker(); w.switch_guard.committed(time.monotonic())
        with patch('wifipilot.measure',side_effect=self.sample) as m: w.compare()
        self.assertGreater(m.call_count,1)
    def test_automatic_excludes_blocked_candidate(self):
        w,a=self.worker(); w.switch_guard.failure(b'b',time.monotonic())
        with patch('wifipilot.measure',side_effect=self.sample): w.compare(automatic=True)
        self.assertNotIn(b'b',[x.args[0] for x in w.wlan.connect.call_args_list]); self.assertIn(b'c',[x.args[0] for x in w.wlan.connect.call_args_list])
    def test_manual_can_retry_blocked(self):
        w,a=self.worker(); w.switch_guard.failure(b'b',time.monotonic())
        with patch('wifipilot.measure',side_effect=self.sample): w.compare()
        self.assertIn(b'b',[x.args[0] for x in w.wlan.connect.call_args_list]); self.assertTrue(w.switch_guard.allowed(b'b',time.monotonic()))
    def test_failed_alternative_records_backoff(self):
        w,a=self.worker()
        def sample(*args): return Result(90,None,None,1,None,'bad') if args[1]==b'b' else self.sample(*args)
        with patch('wifipilot.measure',side_effect=sample): w.compare()
        self.assertFalse(w.switch_guard.allowed(b'b',time.monotonic())); self.assertTrue(w.switch_guard.allowed(b'c',time.monotonic()))
    def test_cancel_does_not_penalize(self):
        w,a=self.worker()
        def sample(*args):
            if args[1]==b'b': args[3].set(); return Result(90,None,None,1,None,'cancelled')
            return self.sample(*args)
        with patch('wifipilot.measure',side_effect=sample): w.compare()
        self.assertTrue(w.switch_guard.allowed(b'b',time.monotonic())); self.assertEqual(a[0].raw,b'a')
    def test_external_final_join_not_overwritten(self):
        w,a=self.worker(); join=w.wlan.connect.side_effect
        def external(raw,token):
            if w.wlan.connect.call_count==4:
                a[0]=Current(b'b',90,True,100,b'bbbbbb'); return False
            return join(raw,token)
        w.wlan.connect.side_effect=external
        with patch('wifipilot.measure',side_effect=self.sample): w.compare()
        self.assertEqual(a[0].raw,b'b'); self.assertEqual(w.wlan.connect.call_count,4)
        self.assertIsNone(w.switch_guard.last_switch)
    def test_recovery_skips_backoff(self):
        w,a=self.worker(False); w.auto=True; w.switch_guard.failure(b'a',time.monotonic())
        with patch('wifipilot.measure',side_effect=self.sample): w.recover()
        self.assertEqual(a[0].raw,b'b'); self.assertIsNotNone(w.switch_guard.last_switch)
    def test_recovery_rejects_external_change_during_measure(self):
        w,a=self.worker(False); w.auto=True
        def sample(*args): a[0]=Current(b'b',90,True,100,b'bbbbbb'); return self.sample(*args)
        with patch('wifipilot.measure',side_effect=sample): w.recover()
        w.save_result.assert_not_called(); self.assertIsNone(w.switch_guard.last_switch)
    def test_confirmed_switch_starts_hold(self):
        w,a=self.worker()
        def sample(wlan,raw,signal,token,full=True):
            return Result(90,20,1,0,(150 if raw==b'b' else 1) if full else None,'ok',bssid=raw*6)
        with patch('wifipilot.measure',side_effect=sample): w.compare()
        self.assertEqual(a[0].raw,b'b'); self.assertTrue(w.switch_guard.holding(time.monotonic(),0))
    def test_monitor_checks_health_during_hold(self):
        w,a=self.worker(); w.auto=True; w.switch_guard.committed(time.monotonic()); w.compare=Mock(); w.last_health=0; w.last_compare=0
        with patch('wifipilot.measure',side_effect=self.sample) as m: w.monitor()
        m.assert_called_once(); w.compare.assert_not_called()

if __name__=='__main__': unittest.main()
