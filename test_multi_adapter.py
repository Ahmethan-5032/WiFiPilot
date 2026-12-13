import itertools
import time
import queue
import threading
import unittest
from unittest.mock import Mock, patch
from multi_adapter import Adapter, ordered_adapters, eligible_connection, identity, unique_ipv4, GuardedAdapter
from wifipilot import Worker, Current, Result

A=Adapter('primary','Intel BE202',1)
B=Adapter('usb','USB Wi-Fi',1)
C=Current(b'guest',90,True,100,b'123456')
D=Current(b'other',80,True,200,b'abcdef')

class MultiAdapterTests(unittest.TestCase):
    def test_order(self): self.assertEqual(ordered_adapters([B,A],'primary'),[A,B])
    def test_approved(self): self.assertTrue(eligible_connection(C,{b'guest'}))
    def test_unapproved(self): self.assertFalse(eligible_connection(C,{b'other'}))
    def test_protected(self): self.assertFalse(eligible_connection(Current(b'guest',90,False,100,b'123456'),{b'guest'}))
    def test_disconnected(self): self.assertFalse(eligible_connection(None,{b'guest'}))
    def test_unknown_ap(self): self.assertFalse(eligible_connection(Current(b'guest',90,True,100),{b'guest'}))
    def test_unique(self): self.assertTrue(unique_ipv4('10.0.0.2','USB',[('usb','10.0.0.2'),('primary','10.0.0.3')]))
    def test_duplicate(self): self.assertFalse(unique_ipv4('10.0.0.2','usb',[('usb','10.0.0.2'),('ethernet','10.0.0.2')]))
    def test_wrong_interface(self): self.assertFalse(unique_ipv4('10.0.0.2','usb',[('primary','10.0.0.2')]))
    def test_bad_address(self):
        for ip in ('169.254.2.1','127.0.0.1','0.0.0.0','::1',None): self.assertFalse(unique_ipv4(ip,'usb',[('usb',ip)]))
    def make_guard(self):
        a,b=Mock(),Mock(); a.current.return_value=C; b.current.return_value=D; ok=Mock(return_value=True)
        return a,b,ok,GuardedAdapter(b,a,C,D,'10.0.0.2',ok)
    def test_guard_success(self):
        a,b,ok,g=self.make_guard(); self.assertEqual(g.current(),D); self.assertEqual(g.ipv4(),'10.0.0.2'); self.assertFalse(hasattr(g,'connect'))
    def test_guard_primary_change(self):
        a,b,ok,g=self.make_guard(); a.current.return_value=D; self.assertIsNone(g.current()); self.assertIsNone(g.ipv4())
    def test_guard_secondary_change(self):
        a,b,ok,g=self.make_guard(); b.current.return_value=C; self.assertIsNone(g.current())
    def test_guard_cancel(self):
        a,b,ok,g=self.make_guard(); ok.return_value=False; self.assertIsNone(g.current())
    def worker(self):
        # The mocked two-second wait must advance time even on coarse Windows clocks.
        clock = patch('wifipilot.time', wraps=time)
        self.addCleanup(clock.stop)
        clock.start().monotonic.side_effect = itertools.count(time.monotonic(), 2.0)
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.wlan=Mock(); w.wlan.guid.text.return_value='primary'; w.wlan.adapters.return_value=[B,A]; w.wlan.current.return_value=C; w.wlan.ipv4.return_value='10.0.0.3'; w.wlan.counters.return_value=(10,20); w.approved={b'guest',b'other'}; w.publish=Mock(); w.idle=Mock(return_value=True); w.stop.wait=Mock(return_value=False); w.budget=Mock(); w.budget.reserve.return_value=True
        other=Mock(); other.current.return_value=D; other.ipv4.return_value='10.0.0.2'; other.counters.return_value=(10,20)
        return w,other
    def rows(self,w):
        return [v for k,v in list(w.events.queue) if k=='adapter_rows'][-1]
    def test_inventory_only(self):
        w,o=self.worker()
        with patch('wifipilot.WLAN',return_value=o),patch('wifipilot.measure') as m: w.adapter_inventory(); m.assert_not_called()
        self.assertEqual([r.current for r in self.rows(w)],[C,D]); o.close.assert_called_once(); w.budget.reserve.assert_not_called(); w.wlan.connect.assert_not_called(); o.connect.assert_not_called()
    def test_auto_refused(self):
        w,o=self.worker(); w.auto=True; w.adapter_inventory(True); w.wlan.adapters.assert_not_called()
    def test_measure_both(self):
        w,o=self.worker(); r=Result(90,20,1,0,50,'ok')
        with patch('wifipilot.WLAN',return_value=o),patch('wifipilot.source_addresses',return_value=[('usb','10.0.0.2'),('primary','10.0.0.3')]),patch('wifipilot.measure',return_value=r) as m:
            w.adapter_inventory(True)
        self.assertEqual(m.call_count,2); self.assertEqual(w.budget.reserve.call_count,2); self.assertEqual([x.result for x in self.rows(w)],[r,r]); self.assertFalse(w.testing.is_set()); self.assertEqual(w.results,{}); w.wlan.connect.assert_not_called(); o.connect.assert_not_called()
    def test_bad_source_skipped(self):
        w,o=self.worker()
        with patch('wifipilot.WLAN',return_value=o),patch('wifipilot.source_addresses',return_value=[]),patch('wifipilot.measure') as m: w.adapter_inventory(True); m.assert_not_called()
        w.budget.reserve.assert_not_called(); self.assertTrue(all(x.result is None for x in self.rows(w)))
    def test_budget_skipped(self):
        w,o=self.worker(); w.budget.reserve.return_value=False
        with patch('wifipilot.WLAN',return_value=o),patch('wifipilot.source_addresses',return_value=[('usb','10.0.0.2'),('primary','10.0.0.3')]),patch('wifipilot.measure') as m: w.adapter_inventory(True); m.assert_not_called()
    def test_traffic_skipped(self):
        w,o=self.worker(); w.idle.return_value=False
        with patch('wifipilot.WLAN',return_value=o),patch('wifipilot.measure') as m: w.adapter_inventory(True); m.assert_not_called()
        w.budget.reserve.assert_not_called()
    def test_change_discards_and_stops(self):
        w,o=self.worker(); r=Result(90,20,1,0,50,'ok')
        def changed(*args): w.wlan.current.return_value=D; return r
        with patch('wifipilot.WLAN',return_value=o),patch('wifipilot.source_addresses',return_value=[('usb','10.0.0.2'),('primary','10.0.0.3')]),patch('wifipilot.measure',side_effect=changed) as m: w.adapter_inventory(True)
        self.assertEqual(m.call_count,1); self.assertIsNone(self.rows(w)[0].result); o.close.assert_not_called()
