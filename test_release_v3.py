import queue
import threading
import time
import unittest
from unittest.mock import Mock, patch
from security_center import mixed_ssids, refresh_conflicts
from wifipilot import Worker, AccessPoint, Current, Network, Result

A=b'guest-a'; B=b'guest-b'; D=b'guest-c'
M1=b'\x02aaaaa'; M2=b'\x02bbbbb'; M3=b'\x02ccccc'; M4=b'\x02ddddd'
def ap(raw, mac=M1, privacy=False):
    return AccessPoint(raw,mac,5180000,-50,95,8,privacy)
def current(raw=A, mac=M1): return Current(raw,90,True,120,mac)

def worker(start=None):
    w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.wlan=Mock(); w.approved={A,B,D}
    w.networks=[Network(A,95),Network(B,90),Network(D,85)]
    active=[start]; w.wlan.current.side_effect=lambda:active[0]
    def join(raw,token): active[0]=current(raw,{A:M1,B:M2,D:M3}[raw]); return True
    w.wlan.connect.side_effect=join; w.publish=Mock(); w.save_result=Mock(); w.idle=Mock(return_value=True)
    w.wlan.scan.return_value=w.networks[:]; w.wlan.access_points.return_value=[]
    return w,active

class ConflictTests(unittest.TestCase):
    def test_mixed(self): self.assertEqual(mixed_ssids([ap(A),ap(A,M2,True),ap(B,M3,True)]),{A})
    def test_empty(self): self.assertEqual(mixed_ssids([]),set())
    def test_hidden_ignored(self): self.assertEqual(mixed_ssids([ap(b''),ap(b'',M2,True)]),set())
    def test_case_sensitive_bytes(self): self.assertEqual(mixed_ssids([ap(b'Guest'),ap(b'guest',M2,True)]),set())
    def test_duplicates_not_conflict(self): self.assertEqual(mixed_ssids([ap(A),ap(A)]),set())
    def test_retained_until_observed(self): self.assertEqual(refresh_conflicts({A},[ap(B)]),{A})
    def test_clear_after_new_consistent_observation(self): self.assertEqual(refresh_conflicts({A},[ap(A)]),set())
    def test_empty_does_not_clear(self): self.assertEqual(refresh_conflicts({A},[]),{A})
    def test_filter_candidate(self):
        w,_=worker(); w.aps=[ap(B),ap(B,M2,True)]
        self.assertEqual({n.raw for n in w.eligible()},{A,D})
    def test_connect_guard(self):
        w,_=worker(); w.conflicted_ssids={B}; self.assertFalse(w.connect(B)); w.wlan.connect.assert_not_called()
    def test_rollback_guard(self):
        w,_=worker(current(B,M2)); w.conflicted_ssids={A}; self.assertFalse(w.connect(A,restoring=True)); w.wlan.connect.assert_not_called()
    def test_current_connection_not_rejoined(self):
        w,_=worker(current()); w.conflicted_ssids={A}; self.assertTrue(w.connect(A)); w.wlan.connect.assert_not_called()
    def test_preserve_current_with_conflict(self):
        w,_=worker(current()); w.conflicted_ssids={A}
        with patch('wifipilot.measure') as m: w.compare(automatic=True)
        m.assert_not_called(); w.wlan.connect.assert_not_called()
    def test_current_only_allowed(self):
        w,_=worker(current()); w.conflicted_ssids={A}
        with patch('wifipilot.measure',return_value=Result(90,20,1,0,50,'ok',bssid=M1)) as m: w.compare(current_only=True)
        m.assert_called_once(); w.wlan.connect.assert_not_called()
    def test_scan_failure_clears_old_candidates(self):
        w,_=worker(); w.aps=[ap(B)]; w.wlan.scan.side_effect=OSError('scan unavailable'); w.scan()
        self.assertEqual(w.networks,[]); self.assertEqual(w.aps,[]); self.assertEqual(w.eligible(),[]); self.assertIsNotNone(w.ap_error)
    def test_rf_failure_retains_previous_warning(self):
        w,_=worker(); w.wlan.access_points.return_value=[ap(B),ap(B,M2,True)]; w.scan()
        w.wlan.access_points.side_effect=OSError('rf'); w.scan()
        self.assertTrue(w.security_blocked(B)); self.assertNotIn(B,[n.raw for n in w.eligible()])
    def test_new_clean_scan_clears_warning(self):
        w,_=worker(); w.conflicted_ssids={B}; w.wlan.access_points.return_value=[ap(B)]; w.scan()
        self.assertFalse(w.security_blocked(B))
    def test_recovery_does_not_try_conflict(self):
        w,_=worker(); w.auto=True; w.conflicted_ssids={A}
        with patch('wifipilot.measure',return_value=Result(90,20,1,0,None,'ok')): w.recover()
        self.assertNotIn(A,[c.args[0] for c in w.wlan.connect.call_args_list])

class CommitTests(unittest.TestCase):
    def test_pending_command_prevents_auto_compare(self):
        w,_=worker(current()); w.commands.put(('auto',False))
        with patch('wifipilot.measure') as m: w.compare(automatic=True)
        m.assert_not_called(); w.wlan.connect.assert_not_called()
    def test_pending_command_prevents_recovery(self):
        w,_=worker(); w.auto=True; w.commands.put(('pause',1800)); w.recover(); w.wlan.connect.assert_not_called()
    def test_pending_command_after_measure_stops_round(self):
        w,active=worker(current())
        def sample(*args):
            w.commands.put(('auto',False)); return Result(90,20,1,0,50,'ok',bssid=M1)
        with patch('wifipilot.measure',side_effect=sample): w.compare(automatic=True)
        self.assertEqual(active[0].raw,A); self.assertEqual(w.wlan.connect.call_count,1)
    def test_pending_command_during_idle_prevents_alternative(self):
        w,active=worker(current()); calls=[]
        def idle():
            calls.append(1)
            if len(calls)==2: w.commands.put(('auto',False))
            return True
        w.idle.side_effect=idle
        with patch('wifipilot.measure',return_value=Result(90,20,1,0,50,'ok',bssid=M1)): w.compare(automatic=True)
        self.assertEqual(active[0].raw,A); self.assertEqual(w.wlan.connect.call_count,1)
    def test_different_final_bssid_not_confirmed(self):
        w,active=worker(current()); joins=[]
        def join(raw,token):
            joins.append(raw); mac={A:M1,B:M2,D:M3}[raw]
            if raw==B and joins.count(B)>1: mac=M4
            active[0]=current(raw,mac); return True
        w.wlan.connect.side_effect=join
        def sample(wlan,raw,signal,token,full=True):
            return Result(90,20,1,0,(150 if raw==B else 1) if full else None,'ok',bssid=active[0].bssid)
        with patch('wifipilot.measure',side_effect=sample): w.compare()
        self.assertEqual(active[0].raw,A); self.assertFalse(any(k=='switch_confirmed' for k,v in w.events.queue))
        self.assertIn(B,joins); self.assertEqual(joins.count(B),2)
    def test_same_final_bssid_confirmed(self):
        w,active=worker(current())
        def sample(wlan,raw,signal,token,full=True):
            return Result(90,20,1,0,(150 if raw==B else 1) if full else None,'ok',bssid=active[0].bssid)
        with patch('wifipilot.measure',side_effect=sample): w.compare()
        self.assertEqual(active[0].raw,B); self.assertTrue(any(k=='switch_confirmed' for k,v in w.events.queue))

if __name__=='__main__': unittest.main()
