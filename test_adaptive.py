import unittest
from unittest.mock import Mock,patch
import tempfile
from pathlib import Path
from adaptive import *
from wifipilot import Result, AccessPoint, Network, candidate_ranks, Worker, Current, queue, threading

class AdaptiveTests(unittest.TestCase):
    def setUp(self):
        self.h=Learning(); self.now=time.time(); self.mac=b'aaaaaa'; self.raw=b'a'
    def result(self, speed=100, failure=0, mac=b'aaaaaa'):
        return Result(90,20,3,failure,speed,'test',bssid=mac)
    def put(self, speed=100, age=0, failure=0):
        return self.h.observe(self.raw,self.result(speed,failure),self.now-age)
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'learning.json'; h=Learning(p); h.observe(self.raw,self.result(),self.now)
            self.assertEqual(Learning(p).estimate(self.raw,self.mac,self.now),h.estimate(self.raw,self.mac,self.now))
    def test_decay(self):
        self.put(100,7*DAY); self.put(5)
        e=self.h.estimate(self.raw,self.mac,self.now)
        self.assertAlmostEqual(e.mbps,(50+5)/1.5); self.assertAlmostEqual(e.confidence,.3)
    def test_expiry(self):
        self.put(100); self.assertIsNone(self.h.estimate(self.raw,self.mac,self.now+31*DAY))
    def test_no_cross_ap(self):
        self.put(); self.assertIsNone(self.h.estimate(self.raw,b'bbbbbb',self.now))
    def test_unknown_identity(self):
        self.assertFalse(self.h.observe(self.raw,self.result(mac=b''),self.now)); self.assertFalse(self.h.data)
    def test_no_speed(self):
        self.assertFalse(self.put(None)); self.assertFalse(self.h.data)
    def test_verified_failure(self):
        self.put(100); self.put(None,failure=1); e=self.h.estimate(self.raw,self.mac,self.now)
        self.assertAlmostEqual(e.score,self.result().score/2); self.assertEqual(e.success,.5); self.assertEqual(e.mbps,100)
    def test_bounded(self):
        for i in range(50): self.put(age=0)
        self.assertEqual(self.h.estimate(self.raw,self.mac,self.now).count,40)
    def test_corrupt(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'learning.json'; p.write_text('bad'); h=Learning(p)
            self.assertIsNotNone(h.error); self.assertFalse(h.data)
    def test_clear(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'learning.json'; h=Learning(p); h.observe(self.raw,self.result(),self.now); h.clear()
            self.assertFalse(Learning(p).data)
    def test_rank_confidence(self):
        for _ in range(5): self.put(None,failure=1)
        ap=AccessPoint(self.raw,self.mac,5180000,-50,90,8,False); ns=[Network(self.raw,90)]
        base=candidate_ranks(ns,[ap],{},0)[self.raw][0]
        learned=candidate_ranks(ns,[ap],{},0,learning=self.h,wall_now=self.now)[self.raw][0]
        self.assertAlmostEqual(learned,.6*base)
    def test_explore(self):
        keys=[b'a',b'b',b'c']; allkeys=keys+[b'd',b'e']; ranks={k:(100-i,k*6) for i,k in enumerate(allkeys)}
        self.assertEqual(explore(keys,allkeys,b'a',ranks,self.h,self.now),[b'a',b'b',b'd'])
        self.assertEqual(explore(keys,allkeys,b'a',ranks,self.h,self.now,{b'd':self.now}),[b'a',b'b',b'e'])
        self.assertEqual(explore(keys,allkeys,b'a',ranks,self.h,self.now,{b'd':self.now,b'e':self.now}),keys)
    def test_snapshot_only_approved(self):
        self.put(); self.assertEqual(self.h.snapshot(set(),self.now),[]); self.assertEqual(len(self.h.snapshot({self.raw},self.now)),1)
    def test_health_cache_not_learned(self):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.learning=self.h
        with patch('wifipilot.record'): w.save_result(self.raw,self.result())
        self.assertFalse(self.h.data)
    def test_worker_full_measurement_learns(self):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.learning=self.h
        w.wlan=Mock(); w.approved={self.raw}; w.networks=[Network(self.raw,90)]; w.wlan.current.return_value=Current(self.raw,90,True,100,self.mac); w.wlan.connect.return_value=True
        with patch('wifipilot.measure',return_value=self.result()),patch('wifipilot.record'): w.compare(current_only=True)
        self.assertEqual(self.h.estimate(self.raw,self.mac).count,1)
