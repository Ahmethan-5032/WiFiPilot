import unittest
from unittest.mock import Mock, patch
import queue
import threading
from autonomous_profiles import ProfileEngine
from application_intelligence import parse_rules, DEFAULT_TEXT
from wifipilot import Worker, Current

RULES = parse_rules(DEFAULT_TEXT)

class EngineTests(unittest.TestCase):
    def setUp(self):
        self.engine=ProfileEngine(); self.engine.configure(True,'Dengeli')
    def observe(self,names,now,current='Dengeli',rules=RULES):
        return self.engine.observe(names,rules,current,now)
    def prime(self):
        for t in (0,15,30): result=self.observe(['cs2.exe'],t)
        self.assertEqual(result,'Oyun')
    def test_default_off(self):
        e=ProfileEngine()
        for t in (0,15,30): self.assertIsNone(e.observe(['cs2.exe'],RULES,'Dengeli',t))
    def test_three_samples(self):
        self.assertIsNone(self.observe(['cs2.exe'],0)); self.assertIsNone(self.observe(['cs2.exe'],15)); self.assertEqual(self.observe(['cs2.exe'],30),'Oyun')
    def test_rapid_samples_not_counted(self):
        for t in (0,1,2,3,14,15,16,29): self.assertIsNone(self.observe(['cs2.exe'],t))
        self.assertEqual(self.observe(['cs2.exe'],30),'Oyun')
    def test_gap_resets(self):
        self.observe(['cs2.exe'],0); self.observe(['cs2.exe'],15); self.assertIsNone(self.observe(['cs2.exe'],61)); self.assertIsNone(self.observe(['cs2.exe'],76)); self.assertEqual(self.observe(['cs2.exe'],91),'Oyun')
    def test_changed_candidate(self):
        self.observe(['cs2.exe'],0); self.observe(['cs2.exe'],15); self.assertIsNone(self.observe(['code.exe'],30)); self.assertIsNone(self.observe(['code.exe'],45)); self.assertEqual(self.observe(['code.exe'],60),'Yazılım')
    def test_failed_snapshot_resets(self):
        self.observe(['cs2.exe'],0); self.observe(['cs2.exe'],15); self.observe(None,30); self.assertIsNone(self.observe(['cs2.exe'],45))
    def test_conflict(self):
        rules=parse_rules('a.exe;Oyun;90\nb.exe;Video;90')
        for t in (0,15,30): self.assertIsNone(self.observe(['a.exe','b.exe'],t,rules=rules))
    def test_priority(self):
        for t in (0,15,30): result=self.observe(['code.exe','cs2.exe','steam.exe'],t)
        self.assertEqual(result,'Oyun')
    def test_restore_baseline_after_cooldown(self):
        self.prime(); self.engine.committed(30)
        for t in range(45,150,15): self.assertIsNone(self.observe([],t,'Oyun'))
        self.assertEqual(self.observe([],150,'Oyun'),'Dengeli')
    def test_custom_baseline(self):
        self.engine.configure(True,'Özel')
        for t in (0,15,30): result=self.observe([],t,'Oyun')
        self.assertEqual(result,'Özel')
    def test_manual_lock(self):
        self.prime(); self.engine.configure(False,'Video')
        for t in (45,60,75): self.assertIsNone(self.observe(['cs2.exe'],t,'Video'))
    def test_confirmation(self):
        self.assertTrue(self.engine.confirmed(['cs2.exe'],RULES,'Oyun'))
        self.assertFalse(self.engine.confirmed(['code.exe'],RULES,'Oyun'))
        self.assertFalse(self.engine.confirmed(None,RULES,'Oyun'))
    def test_no_churn_current(self):
        for t in (0,15,30): self.assertIsNone(self.observe(['cs2.exe'],t,'Oyun'))

class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.w=Worker(queue.Queue(),queue.Queue(),threading.Event()); self.w.wlan=Mock()
        self.w.wlan.current.return_value=Current(b'a',90,True,100,b'aaaaaa')
        self.w.publish=Mock(); self.w.publish_resources=Mock(); self.w.log=Mock()
        self.w.traffic=(0.01,0.01); self.w.idle=Mock(return_value=True)
        self.w.configure_profile_auto(True,'Dengeli',self.w.custom_weights,7)
        self.scanner=Mock(return_value=['cs2.exe'])
        for name,value in [('process_names',self.scanner),('load_rules',Mock(return_value=(DEFAULT_TEXT,False)))]:
            p=patch('wifipilot.'+name,value); p.start(); self.addCleanup(p.stop)
    def run_samples(self):
        for t in (0,15,30): self.w.tick_auto_profile(t)
    def test_apply_no_network_switch(self):
        self.run_samples(); self.assertEqual(self.w.mode,'Oyun'); self.w.wlan.connect.assert_not_called(); self.assertFalse(self.w.auto)
        self.assertIn(('effective_profile',(7,'Oyun')),list(self.w.events.queue))
    def test_traffic_guard(self):
        self.w.idle.return_value=False; self.run_samples(); self.assertEqual(self.w.mode,'Dengeli')
    def test_target_stricter_threshold(self):
        self.w.traffic=(.2,0); self.run_samples(); self.assertEqual(self.w.mode,'Dengeli')
    def test_unknown_traffic(self):
        self.w.traffic=None; self.run_samples(); self.assertEqual(self.w.mode,'Dengeli')
    def test_paused(self):
        self.w.paused_until=100; self.run_samples(); self.scanner.assert_not_called()
    def test_busy(self):
        self.w.testing.set(); self.run_samples(); self.scanner.assert_not_called()
    def test_queued_manual_command(self):
        self.w.commands.put(('profile_auto',False)); self.run_samples(); self.scanner.assert_not_called()
    def test_snapshot_error(self):
        self.scanner.side_effect=OSError(); self.run_samples(); self.assertEqual(self.w.mode,'Dengeli')
    def test_rules_corrupt(self):
        with patch('wifipilot.load_rules',return_value=(DEFAULT_TEXT,True)): self.run_samples()
        self.scanner.assert_not_called()
    def test_stale_confirmation(self):
        self.scanner.side_effect=[['cs2.exe']]*3+[['code.exe']]; self.run_samples(); self.assertEqual(self.w.mode,'Dengeli')
    def test_connection_changed(self):
        self.w.wlan.current.side_effect=[Current(b'a',90,True,100,b'aaaaaa'),Current(b'b',90,True,100,b'bbbbbb')]
        self.run_samples(); self.assertEqual(self.w.mode,'Dengeli')
    def test_disable_restores_manual(self):
        self.run_samples(); self.w.configure_profile_auto(False,'Dengeli',self.w.custom_weights,8)
        self.assertEqual(self.w.mode,'Dengeli'); self.assertFalse(self.w.profile_engine.enabled)
    def test_disabled_no_scan(self):
        self.w.configure_profile_auto(False,'Dengeli',self.w.custom_weights,8); self.run_samples(); self.scanner.assert_not_called()
