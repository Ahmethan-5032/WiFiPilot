import tempfile
import unittest
from pathlib import Path
import queue
import threading
from unittest.mock import Mock,patch
from preferences import Preferences,startup_command,recovery_delay,InstanceLock
from wifipilot import Worker,Current,Network,Result

class PreferenceTests(unittest.TestCase):
    def test_default(self):
        self.assertFalse(Preferences().initial_auto({b'a'}))
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'prefs.json'; expected=Preferences('Performans',True,True,True,False,False)
            expected.save(p); self.assertEqual(Preferences.load(p),expected)
    def test_auto_requires_approval(self):
        p=Preferences(remember_auto=True,auto=True)
        self.assertFalse(p.initial_auto(set())); self.assertTrue(p.initial_auto({b'a'}))
    def test_auto_not_remembered(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'prefs.json'; Preferences(auto=True).save(p)
            self.assertFalse(Preferences.load(p).auto)
    def test_corrupt_and_invalid(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'prefs.json'
            for v in ('garbage','[]','{"version":2,"auto":true}','{"version":1,"mode":7,"auto":"true","remember_auto":true}'):
                p.write_text(v); self.assertFalse(Preferences.load(p).initial_auto({b'a'})); self.assertEqual(Preferences.load(p).mode,'Dengeli')
    def test_startup_quoted(self):
        with tempfile.TemporaryDirectory(prefix='Wifi Pilot ') as d:
            p=Path(d).resolve(); exe=p/'python.exe'; exe.touch(); (p/'pythonw.exe').touch(); script=p/'wifi pilot.py'; script.touch()
            cmd=startup_command(exe,script); self.assertEqual(cmd,f'"{p / "pythonw.exe"}" "{script}" --startup')
    def test_startup_missing(self):
        with self.assertRaises(ValueError): startup_command('nonexistent.exe','nonexistent.py')
    def test_startup_length(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/('a'*180); p.mkdir(); exe=p/'python.exe'; exe.touch(); script=p/'script.py'; script.touch()
            with self.assertRaises(ValueError): startup_command(exe,script)
    def test_backoff(self):
        self.assertEqual([recovery_delay(i) for i in range(1,8)],[30,60,120,240,480,600,600])
    def test_lock_contention_mock(self):
        import sys, errno
        with tempfile.TemporaryDirectory() as d:
            lock=InstanceLock(Path(d)/'lock'); api=Mock(); api.locking.side_effect=OSError(errno.EACCES,'locked')
            with patch.dict(sys.modules,{'msvcrt':api}): self.assertFalse(lock.acquire())
            self.assertIsNone(lock.file)
    def test_lock_release_mock(self):
        import sys
        with tempfile.TemporaryDirectory() as d:
            lock=InstanceLock(Path(d)/'lock'); api=Mock()
            with patch.dict(sys.modules,{'msvcrt':api}): self.assertTrue(lock.acquire())
            f=lock.file; lock.close(); self.assertTrue(f.closed)

class RecoveryTests(unittest.TestCase):
    def setup_worker(self):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.wlan=Mock(); w.approved={b'a',b'b'}; w.auto=True
        w.networks=[Network(b'a',90),Network(b'b',80),Network(b'c',100)]
        active=[None]; w.wlan.current.side_effect=lambda:active[0]
        def connect(raw,token): active[0]=Current(raw,80,True,100,b'abcdef'); return True
        w.wlan.connect.side_effect=connect; w.save_result=Mock(); w.publish=Mock(); w.budget=Mock()
        return w,active
    def test_last_good_first_without_budget(self):
        w,active=self.setup_worker(); w.last_good=b'b'
        with patch('wifipilot.measure',return_value=Result(80,20,1,0,None,'ok')) as measure:
            w.recover()
        self.assertEqual(active[0].raw,b'b'); self.assertFalse(measure.call_args.args[-1]); w.budget.reserve.assert_not_called()
        self.assertEqual(w.recovery_failures,0)
        self.assertIn(('switch_confirmed','b'),list(w.events.queue))
    def test_fallback(self):
        w,active=self.setup_worker()
        with patch('wifipilot.measure',side_effect=[Result(80,None,None,1,None,'bad'),Result(80,20,1,0,None,'ok')]): w.recover()
        self.assertEqual(active[0].raw,b'b'); self.assertEqual(w.last_good,b'b')
    def test_failure_and_cooldown(self):
        w,active=self.setup_worker(); w.wlan.connect.side_effect=None; w.wlan.connect.return_value=False
        with patch('wifipilot.time.monotonic',return_value=100): w.recover(); w.recover()
        self.assertEqual(w.wlan.connect.call_count,2); self.assertEqual(w.recovery_due,130)
        self.assertEqual(w.recovery_failures,1)
    def test_paused_and_disabled(self):
        w,active=self.setup_worker(); w.paused_until=200; w.recover(100); w.paused_until=0; w.auto=False; w.recover(300)
        w.auto=True; w.recovery_enabled=False; w.recover(300); w.wlan.connect.assert_not_called()
    def test_protected_existing(self):
        w,active=self.setup_worker(); active[0]=Current(b'private',100,False,100); w.recover(); w.wlan.connect.assert_not_called()
    def test_unapproved_not_tested(self):
        w,active=self.setup_worker(); w.approved.clear(); w.recover(); w.wlan.connect.assert_not_called()
    def test_cancel(self):
        w,active=self.setup_worker()
        def cancel(*args): w.cancel.set(); return Result(80,20,1,0,None,'ok')
        with patch('wifipilot.measure',side_effect=cancel): w.recover()
        self.assertFalse(any(k=='switch_confirmed' for k,v in w.events.queue)); w.save_result.assert_not_called()

if __name__=='__main__': unittest.main()
