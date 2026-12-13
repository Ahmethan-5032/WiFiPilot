import unittest
from datetime import datetime, timedelta
from predictive import prepare, predict, outlook
from adaptive import Learning
from wifipilot import AccessPoint, Network, candidate_ranks, Worker, queue, threading, Current
from unittest.mock import Mock

class PredictiveTests(unittest.TestCase):
    def setUp(self):
        self.target=datetime(2026,12,11,12) # Friday
        self.now=self.target.timestamp()
        self.raw=b'a'; self.mac=b'aaaaaa'
    def row(self, days, hour=12, score=80, speed=100, ok=1):
        d=(self.target-timedelta(days=days)).replace(hour=hour)
        return [d.timestamp(),score,speed,ok]
    def forecast(self, rows): return predict(prepare(rows,self.now),self.target)
    def sample(self): return [self.row(i) for i in (1,2,3,4,7)]
    def test_empty(self): self.assertIsNone(self.forecast([]))
    def test_one_day_repeated(self): self.assertIsNone(self.forecast([self.row(1)]*40))
    def test_two_days(self): self.assertIsNone(self.forecast([self.row(1),self.row(2)]))
    def test_valid(self):
        f=self.forecast(self.sample()); self.assertEqual(f.days,5); self.assertAlmostEqual(f.mbps,100); self.assertAlmostEqual(f.score,80); self.assertGreater(f.confidence,.15)
    def test_weekend_isolated(self): self.assertIsNone(self.forecast([self.row(i) for i in (5,6,12,13)]))
    def test_wrong_hour(self): self.assertIsNone(self.forecast([self.row(i,hour=19) for i in (1,2,3,4,7)]))
    def test_future_expiry(self): self.assertEqual(prepare([self.row(-1),self.row(31)],self.now),[])
    def test_daily_cap(self):
        rows=self.sample(); a=self.forecast(rows); b=self.forecast(rows+[rows[0]]*100)
        self.assertAlmostEqual(a.confidence,b.confidence); self.assertAlmostEqual(a.score,b.score)
    def test_mixed_failures(self):
        rows=self.sample()+[self.row(8,score=0,speed=None,ok=0)]; f=self.forecast(rows)
        self.assertLess(f.score,80); self.assertLess(f.success,1); self.assertAlmostEqual(f.mbps,100)
    def test_no_speed(self): self.assertIsNone(self.forecast([self.row(i,speed=None) for i in (1,2,3,4,7)]).mbps)
    def test_outlook(self):
        slots=outlook(self.sample(),self.now); self.assertTrue(slots); self.assertLessEqual(len(slots),24)
        self.assertTrue(all(self.now<=t.timestamp()<self.now+86400 for t,f in slots))
    def test_midnight_wrap(self):
        target=self.target.replace(hour=0); rows=[self.row(i,hour=23) for i in (1,2,3,4,7,8,9,10,11)]
        self.assertIsNotNone(predict(prepare(rows,target.timestamp()),target))
    def test_ap_isolation(self):
        h=Learning(); h.data[(self.raw,self.mac)]=self.sample(); self.assertIsNone(h.forecast(self.raw,b'bbbbbb',self.now))
    def test_approval(self):
        h=Learning(); h.data[(self.raw,self.mac)]=self.sample(); self.assertEqual(h.predictive_snapshot(set(),self.now),[]); self.assertEqual(len(h.predictive_snapshot({self.raw},self.now)),1)
    def test_no_context_global_fallback(self):
        h=Learning(); h.data[(self.raw,self.mac)]=[self.row(1)]*5; e=h.estimate(self.raw,self.mac,self.now)
        self.assertAlmostEqual(h.blend(50,self.raw,self.mac,self.now),50*(1-.4*e.confidence)+.4*e.confidence*e.score)
    def test_context_influences_rank(self):
        h=Learning(); h.data[(self.raw,self.mac)]=self.sample()+[self.row(i,hour=20,score=10) for i in (1,2,3,4,7)]
        e=h.estimate(self.raw,self.mac,self.now); f=h.forecast(self.raw,self.mac,self.now); base=50*(1-.4*e.confidence)+.4*e.confidence*e.score
        self.assertGreater(h.blend(50,self.raw,self.mac,self.now),base); self.assertLessEqual(h.blend(50,self.raw,self.mac,self.now)-base,.2*abs(f.score-e.score)+1e-9)
    def test_worker_publish(self):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.wlan=Mock(); w.wlan.current.return_value=None
        w.publish(); events=[]
        while not w.events.empty(): events.append(w.events.get_nowait())
        self.assertIn(('prediction',[]),events)
