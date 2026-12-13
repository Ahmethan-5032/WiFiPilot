import csv
from datetime import date, datetime, timedelta
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

from usage_intelligence import Sample, delta, period_bounds, projection, safe_cell, UsageStore, UsageSampler
from usage_panel import UsagePanel

KEY=(b'Guest',b'123456',True)
BASE=datetime(2026,12,13,12).timestamp()

def sample(mono=30,wall=BASE+30,key=KEY,counts=(200,100)):
    return Sample(mono,wall,key,counts)

class DeltaTests(unittest.TestCase):
    def setUp(self): self.before=sample(0,BASE,counts=(100,50))
    def test_first(self): self.assertIsNone(delta(None,sample()))
    def test_delta(self): self.assertEqual(delta(self.before,sample()),(100,50))
    def test_zero(self): self.assertEqual(delta(self.before,sample(counts=(100,50))),(0,0))
    def test_reset(self): self.assertIsNone(delta(self.before,sample(counts=(0,100))))
    def test_other_ssid(self): self.assertIsNone(delta(self.before,sample(key=(b'Other',KEY[1],True))))
    def test_other_bssid(self): self.assertIsNone(delta(self.before,sample(key=(KEY[0],b'654321',True))))
    def test_gap(self): self.assertIsNone(delta(self.before,sample(91,BASE+91)))
    def test_clock_jump(self): self.assertIsNone(delta(self.before,sample(wall=BASE+3600)))
    def test_nan(self): self.assertIsNone(delta(self.before,sample(wall=float('nan'))))
    def test_bad_counter(self): self.assertIsNone(delta(self.before,sample(counts=(True,100))))
    def test_excess(self): self.assertIsNone(delta(self.before,sample(counts=(10**15,100))))
    def test_reverse(self): self.assertIsNone(delta(self.before,sample(-1,BASE-1)))
    def test_bounds(self):
        today=date(2026,12,13)
        self.assertEqual(period_bounds('Bugün',today),('2026-12-13','2026-12-13'))
        self.assertEqual(period_bounds('Bu hafta',today),('2026-12-07','2026-12-13'))
        self.assertEqual(period_bounds('Bu ay',today),('2026-12-01','2026-12-13'))
        self.assertEqual(period_bounds('Bu yıl',today),('2026-01-01','2026-12-13'))
    def test_projection(self):
        self.assertIsNone(projection(1300,2,date(2026,12,13)))
        self.assertEqual(projection(1300,3,date(2026,12,13)),3100)
    def test_csv_injection(self):
        for text in ('=1+1',' +foo','-2','@SUM(1)'):
            self.assertTrue(safe_cell(text).startswith("'"))

class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.store=UsageStore(Path(self.temp.name)/'usage.sqlite3'); self.today=date(2026,12,13)
    def test_empty(self): self.assertEqual(self.store.report('Bugün',self.today)[0],(0,0,0))
    def test_accumulates_across_instances(self):
        self.store.add(BASE,'a','Intel',b'Guest',100,50)
        UsageStore(self.store.path).add(BASE,'a','Intel',b'Guest',200,25)
        totals,rows,hourly,daily,monthly=self.store.report('Bugün',self.today)
        self.assertEqual(totals,(300,75,1)); self.assertEqual(rows,[('a','Intel','4775657374',300,75,2)])
        self.assertEqual(hourly,[(12,375)]); self.assertEqual(monthly,(375,1))
    def test_groups(self):
        for guid,raw in [('a',b'Guest'),('b',b'Guest'),('a',b'Other')]: self.store.add(BASE,guid,guid,raw,100,50)
        self.assertEqual(len(self.store.report('Bugün',self.today)[1]),3)
    def test_period_and_missing_days(self):
        self.store.add(BASE-2*86400,'a','Intel',b'Guest',100,50)
        self.assertEqual(self.store.report('Bugün',self.today)[0],(0,0,0))
        self.assertEqual(self.store.report('Bu hafta',self.today)[0],(100,50,1))
        self.assertEqual(len(self.store.report('Bu hafta',self.today)[3]),1)
    def test_prune_age(self):
        self.store.add(BASE-401*86400,'a','Intel',b'Guest',10,20)
        self.store.add(BASE,'a','Intel',b'Guest',100,50); self.store.prune(self.today)
        from contextlib import closing
        with closing(self.store.connect()) as con: self.assertEqual(con.execute('select count(*) from usage').fetchone()[0],1)
    def test_prune_cap(self):
        self.store.add(BASE-86400,'a','Intel',b'Guest',10,20); self.store.add(BASE,'b','Intel',b'Guest',100,50)
        with patch('usage_intelligence.MAX_ROWS',1): self.store.prune(self.today)
        self.assertEqual(self.store.report('Bu hafta',self.today)[0],(100,50,1))
    def test_export(self):
        self.store.add(BASE,'a','=Intel',b'=Guest',100,50); p=self.store.path.with_suffix('.csv'); self.store.export(p,'Bugün',self.today)
        with p.open(encoding='utf-8-sig',newline='') as f: rows=list(csv.reader(f,delimiter=';'))
        self.assertEqual(rows[1][3:5],["'=Intel","'=Guest"]); self.assertEqual(rows[1][6:8],['100','50'])
    def test_export_over_db(self):
        with self.assertRaises(ValueError): self.store.export(self.store.path,'Bugün',self.today)
    def test_clear(self):
        self.store.add(BASE,'a','Intel',b'Guest',100,50); self.store.clear()
        self.assertEqual(self.store.report('Bugün',self.today)[0],(0,0,0))

class SamplerTests(unittest.TestCase):
    def setUp(self):
        self.inventory=Mock(); self.inventory.adapters.return_value=[SimpleNamespace(guid='a',description='Intel',state=1)]
        self.wlan=Mock(); self.wlan.current.return_value=SimpleNamespace(raw=KEY[0],bssid=KEY[1],is_open=True)
        self.wlan.counters.return_value=(100,50)
        self.factory=Mock(side_effect=lambda guid=None:self.inventory if guid is None else self.wlan)
        self.store=Mock(); self.stop=threading.Event(); self.sampler=UsageSampler(self.factory,self.store,self.stop)
    def test_collect(self):
        with patch('usage_intelligence.time.monotonic',side_effect=[0,30]),patch('usage_intelligence.time.time',side_effect=[BASE,BASE+30]):
            self.sampler.collect(); self.wlan.counters.return_value=(200,100); self.sampler.collect()
        self.store.add.assert_called_once_with(BASE+30,'a','Intel',b'Guest',100,50)
        self.assertEqual(self.sampler.snapshot()[:2],(100,50)); self.assertEqual(self.wlan.close.call_count,2)
        self.wlan.connect.assert_not_called()
    def test_changed_mid_read(self):
        self.wlan.current.side_effect=[self.wlan.current.return_value,SimpleNamespace(raw=b'Other',bssid=KEY[1],is_open=True)]
        self.sampler.collect(); self.assertFalse(self.sampler.previous); self.store.add.assert_not_called()
    def test_disconnected(self):
        self.sampler.collect(); self.inventory.adapters.return_value=[]; self.sampler.collect()
        self.assertFalse(self.sampler.previous); self.store.add.assert_not_called()
    def test_stop(self):
        self.stop.set(); self.sampler.collect(); self.wlan.counters.assert_not_called()
    def test_storage_failure_drops_interval(self):
        import sqlite3
        self.store.add.side_effect=sqlite3.OperationalError('disk')
        with patch('usage_intelligence.time.monotonic',side_effect=[0,30]),patch('usage_intelligence.time.time',side_effect=[BASE,BASE+30]):
            self.sampler.collect(); self.wlan.counters.return_value=(200,100); self.sampler.collect()
        self.assertEqual(self.sampler.snapshot()[:2],(0,0)); self.assertFalse(self.sampler.previous)

class PanelTests(unittest.TestCase):
    def test_open_without_recording(self):
        try: root=tk.Tk()
        except tk.TclError as exc: self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        with tempfile.TemporaryDirectory() as d:
            factory=Mock(); p=UsagePanel(root,tk,ttk,messagebox,filedialog,UsageStore(Path(d)/'usage.sqlite3'),factory,threading.Event())
            p.open(); root.update_idletasks(); self.assertIsNone(p.sampler); factory.assert_not_called()
            self.assertIn('Toplam',p.summary.get()); p.hide(); self.assertIsNone(p.window); p.shutdown()

if __name__=='__main__': unittest.main()
