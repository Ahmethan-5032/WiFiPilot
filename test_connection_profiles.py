import json
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from connection_profiles import MODES, POLICIES, WEIGHTS, DEFAULT_WEIGHTS, validate_weights, weights_for, score_mode
from preferences import Preferences
from wifipilot import Worker, Result, choose, mode_score, Budget

class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.fast=Result(90,160,90,.1,150,'ok',server_samples=(('a',150),))
        self.stable=Result(90,10,1,0,25,'ok',server_samples=(('a',25),))
    def test_all_modes(self): self.assertEqual(len(MODES),8)
    def test_weights_sum(self):
        for m in MODES: self.assertEqual(sum(weights_for(m)),100)
    def test_original_policy(self): self.assertEqual(POLICIES['Performans'].limit,480)
    def test_game_prefers_stable(self): self.assertGreater(mode_score(self.stable,'Oyun'),mode_score(self.fast,'Oyun'))
    def test_dev_prefers_stable(self): self.assertGreater(mode_score(self.stable,'Yazılım'),mode_score(self.fast,'Yazılım'))
    def test_speed_prefers_fast(self): self.assertGreater(mode_score(self.fast,'Performans'),mode_score(self.stable,'Performans'))
    def test_custom_speed(self): self.assertGreater(mode_score(self.fast,score_mode('Özel',(100,0,0,0,0))),mode_score(self.stable,(100,0,0,0,0)))
    def test_custom_delay(self): self.assertGreater(mode_score(self.stable,(0,0,100,0,0)),mode_score(self.fast,(0,0,100,0,0)))
    def test_incomplete(self):
        for mode in MODES: self.assertIsNone(mode_score(Result(99,10,1,0,None,'ok'),mode))
    def test_invalid_weights(self):
        for val in (None, [], [20]*4, [21]*5, [True,99,0,0,0], [-1,101,0,0,0], [20.0]*5, '20'):
            with self.subTest(val=val),self.assertRaises(ValueError): validate_weights(val)
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'prefs.json'; pref=Preferences(mode='Özel',custom_weights=(0,0,30,35,35)); pref.save(p); self.assertEqual(Preferences.load(p),pref)
    def test_old_preferences(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'prefs.json'; p.write_text(json.dumps({'version':1,'mode':'Kararlılık'})); self.assertEqual(Preferences.load(p).custom_weights,DEFAULT_WEIGHTS); self.assertEqual(Preferences.load(p).mode,'Kararlılık')
    def test_bad_weights_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'prefs.json'; p.write_text(json.dumps({'version':1,'mode':'Özel','custom_weights':[999]})); self.assertEqual(Preferences.load(p).custom_weights,DEFAULT_WEIGHTS)
    def test_budget(self):
        b=Budget(); self.assertTrue(b.reserve(48)); self.assertTrue(b.reserve(48)); self.assertFalse(b.reserve(48)); self.assertEqual(b.remaining(48),0)
    def test_budget_mode_change(self):
        b=Budget(); [b.reserve(480) for _ in range(3)]; self.assertFalse(b.reserve(POLICIES['Düşük veri'].limit)); self.assertEqual(b.used,72)
    def test_worker_profile(self):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.set_profile(('Özel',(100,0,0,0,0))); self.assertEqual(w.mode,'Özel'); self.assertEqual(w.custom_weights,(100,0,0,0,0)); self.assertEqual(w.policy,POLICIES['Özel'])
    def test_worker_invalid_profile(self):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); self.assertRaises(ValueError,w.set_profile,('bad',DEFAULT_WEIGHTS)); self.assertEqual(w.mode,'Dengeli')
    def test_worker_invalid_weights(self):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); self.assertRaises(ValueError,w.set_profile,('Özel',(0,0,0,0,0))); self.assertEqual(w.mode,'Dengeli')
    def test_switch_game(self): self.assertEqual(choose({b'a':self.fast,b'b':self.stable},b'a',15,'Oyun'),b'b')
    def test_no_common_server(self):
        alt=Result(99,1,0,0,150,'ok',server_samples=(('b',150),)); self.assertEqual(choose({b'a':self.fast,b'b':alt},b'a',0,'Oyun'),b'a')
    def test_custom_cannot_override_failure_gate(self):
        bad=Result(100,1,0,.6,150,'bad'); self.assertEqual(choose({b'a':self.stable,b'b':bad},b'a',0,(100,0,0,0,0)),b'a')
    def test_unknown_mode_fallback(self): self.assertEqual(mode_score(self.fast,'bad'),self.fast.score)

if __name__=='__main__': unittest.main()
