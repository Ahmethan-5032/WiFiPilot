import ctypes as C
import json
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from performance import ScanPacer, SnapshotCache, PowerStatus, MemoryCounters, cpu_percent, ResourceMeter, prune_recent
from preferences import Preferences
from wifipilot import Current, Network, Worker, Result

class PerformanceTests(unittest.TestCase):
    def setUp(self):
        self.p=ScanPacer(); self.c=Current(b'a',90,True,100,b'aaaaaa'); self.n=[Network(b'a',90)]
    def stable(self):
        for _ in range(3): self.p.observe(self.c,self.n)
    def test_base_initial(self): self.assertEqual(self.p.interval(60),60)
    def test_stable_two_not_enough(self):
        for _ in range(2): self.p.observe(self.c,self.n)
        self.assertEqual(self.p.interval(60),60)
    def test_stable_ac(self): self.stable(); self.assertEqual(self.p.interval(60),120)
    def test_stable_battery(self): self.stable(); self.assertEqual(self.p.interval(60,battery=True),180)
    def test_battery_cap(self): self.stable(); self.assertEqual(self.p.interval(120,battery=True),240)
    def test_disabled(self): self.stable(); self.assertEqual(self.p.interval(60,False,True),60)
    def test_disconnected(self):
        self.stable(); self.p.notice(None); self.assertTrue(self.p.due(11,10,60)); self.assertEqual(self.p.interval(60),60)
        self.p.observe(None,[]); self.assertFalse(self.p.due(11,10,60))
    def test_weak_signal(self):
        self.stable(); self.p.notice(Current(b'a',40,True,100,b'aaaaaa')); self.assertTrue(self.p.force)
    def test_ap_changed(self):
        self.stable(); self.p.notice(Current(b'a',90,True,100,b'bbbbbb')); self.assertTrue(self.p.force)
    def test_new_network(self):
        self.stable(); self.p.observe(self.c,self.n+[Network(b'b',80)]); self.assertEqual(self.p.streak,1)
    def test_order_independent(self):
        self.n.append(Network(b'b',80)); self.stable(); self.p.observe(self.c,list(reversed(self.n))); self.assertEqual(self.p.streak,3)
    def test_due_boundary(self):
        self.stable(); self.assertFalse(self.p.due(129,10,60)); self.assertTrue(self.p.due(130,10,60))
    def test_cache_ttl(self):
        c=SnapshotCache(); build=Mock(return_value=[1]); self.assertEqual(c.get('prediction',1,1,300,build),(True,[1])); self.assertEqual(c.get('prediction',1,300,300,build),(False,[1])); self.assertEqual(c.get('prediction',1,301,300,build),(True,[1])); self.assertEqual(build.call_count,2)
    def test_cache_invalidate(self):
        c=SnapshotCache(); build=Mock(return_value=[]); c.get('a',1,0,60,build); c.clear(); self.assertTrue(c.get('a',1,1,60,build)[0])
    def test_cache_key_change(self):
        c=SnapshotCache(); build=Mock(return_value=[]); c.get('a',frozenset({b'a'}),0,60,build); self.assertTrue(c.get('a',frozenset(),1,60,build)[0])
    def test_cache_clock_reversal(self):
        c=SnapshotCache(); c.get('a',1,10,60,lambda:0); self.assertTrue(c.get('a',1,9,60,lambda:1)[0])
    def test_cpu_percent(self): self.assertEqual(cpu_percent((0,0),(2,1),4),12.5)
    def test_cpu_invalid(self): self.assertIsNone(cpu_percent((1,2),(1,2),4)); self.assertIsNone(cpu_percent(None,(1,2),4))
    def test_cpu_cap(self): self.assertEqual(cpu_percent((0,0),(1,8),4),100)
    def test_native_layout(self): self.assertEqual(C.sizeof(PowerStatus),12); self.assertEqual(C.sizeof(MemoryCounters),72 if C.sizeof(C.c_void_p)==8 else 40)
    def test_resource_meter(self):
        with patch('performance.working_set',return_value=64):
            m=ResourceMeter(); self.assertIsNone(m.sample().cpu); self.assertEqual(m.sample().ram,64)
    def test_old_prefs(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'p.json'; p.write_text(json.dumps({'version':1,'mode':'Oyun'})); pref=Preferences.load(p); self.assertTrue(pref.adaptive_scan); self.assertTrue(pref.battery_saver)
    def test_prefs_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'p.json'; pref=Preferences(adaptive_scan=False,battery_saver=False); pref.save(p); self.assertEqual(Preferences.load(p),pref)
    def test_prune_age(self): self.assertEqual(prune_recent({'old':0,'valid':100,'future':201},200,lambda v:v,max_age=100),{'valid':100})
    def test_prune_cap(self): self.assertEqual(prune_recent({i:i for i in range(10)},10,lambda v:v,limit=2),{8:8,9:9})
    def test_worker_cached_publish(self):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.wlan=Mock(); w.wlan.current.return_value=self.c
        w.learning.predictive_snapshot=Mock(return_value=[]); w.publish(); w.publish(); self.assertEqual(w.learning.predictive_snapshot.call_count,1); self.assertEqual(w.wlan.current.call_count,2)
        w.approved.add(b'a'); w.publish(); self.assertEqual(w.learning.predictive_snapshot.call_count,2)
    def test_worker_monitor_does_not_rank_when_not_due(self):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.wlan=Mock(); w.wlan.current.return_value=self.c; w.approved={b'a'}; w.last_compare=100; w.last_health=100; w.eligible=Mock()
        with patch('wifipilot.time.monotonic',return_value=101): w.monitor()
        w.eligible.assert_not_called()
    def test_worker_scan_resources(self):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.wlan=Mock(); w.wlan.current.return_value=self.c; w.wlan.scan.return_value=self.n; w.wlan.access_points.return_value=[]
        for _ in range(3): w.scan()
        self.assertEqual(w.scan_count,3); self.assertEqual(w.pacer.interval(60),120); self.assertIn(('resources',(120,3,False)),list(w.events.queue))
    def test_worker_power_refresh(self):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event())
        with patch('wifipilot.on_battery',return_value=True) as f:
            w.refresh_power(0); w.refresh_power(29); w.refresh_power(30); self.assertEqual(f.call_count,2); self.assertTrue(w.on_battery)

if __name__=='__main__': unittest.main()
