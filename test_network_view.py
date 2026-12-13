import unittest
from unittest.mock import patch
from network_view import rows_from_snapshot, filter_sort, metric_values, budget_percent, FILTERS, NetworkView
from wifipilot import Network, Current, Result, label, mode_score


def fixture():
    networks=[Network(b'Starbucks',85),Network(b'Guest',96),Network(b'Other',70)]
    results={b'Starbucks':Result(85,28,3,0,100,'Ölçüldü',timestamp=900,bssid=b'a'),
             b'Guest':Result(96,50,5,0,20,'Ölçüldü',timestamp=100,bssid=b'b')}
    return networks,results,Current(b'Starbucks',85,True,144.4,b'a'),{b'Starbucks',b'Guest'},{b'Starbucks':(70,),b'Guest':(90,)}

class ViewModelTests(unittest.TestCase):
    def setUp(self):
        self.snapshot=fixture(); self.rows=rows_from_snapshot(self.snapshot,'Dengeli',1000,300,label,mode_score)
    def test_filter_search(self):
        self.assertEqual([r.raw for r in filter_sort(self.rows,'star')],[b'Starbucks'])
    def test_filter_approved(self):
        self.assertEqual(len(filter_sort(self.rows,filter_name=FILTERS[1])),2)
    def test_filter_unapproved(self):
        self.assertEqual([r.raw for r in filter_sort(self.rows,filter_name=FILTERS[2])],[b'Other'])
    def test_filter_measured(self):
        self.assertEqual(len(filter_sort(self.rows,filter_name=FILTERS[3])),2)
    def test_missing_last_ascending(self):
        self.assertEqual([r.raw for r in filter_sort(self.rows,sort='speed',descending=False)],[b'Guest',b'Starbucks',b'Other'])
    def test_missing_last_descending(self):
        self.assertEqual([r.raw for r in filter_sort(self.rows,sort='speed')],[b'Starbucks',b'Guest',b'Other'])
    def test_stale_score_hidden(self):
        self.assertIsNone(self.rows[1].score); self.assertIn('eski',self.rows[1].status)
    def test_fresh_score(self):
        self.assertIsNotNone(self.rows[0].score)
    def test_roamed_no_old_measurement(self):
        n,r,c,a,k=self.snapshot
        rows=rows_from_snapshot((n,r,Current(c.raw,85,True,144.4,b'z'),a,k),'Dengeli',1000,300,label,mode_score)
        self.assertIsNone(rows[0].speed); self.assertEqual(metric_values(rows,Current(c.raw,85,True,144.4,b'z'))[2],'—')
    def test_cards(self):
        self.assertEqual(metric_values(self.rows,self.snapshot[2]),('%85','144.4 Mbps','100.0 Mbps','28.0 ms'))
    def test_cards_expiry(self):
        rows=rows_from_snapshot(self.snapshot,'Dengeli',1300,300,label,mode_score)
        self.assertEqual(metric_values(rows,self.snapshot[2])[2:],('—','—'))
    def test_disconnected(self):
        self.assertEqual(metric_values(self.rows,None),('—',)*4)
    def test_budget(self):
        self.assertEqual(budget_percent(24,240),10); self.assertEqual(budget_percent(500,240),100)
        self.assertEqual(budget_percent(0,0),0); self.assertEqual(budget_percent(-1,240),0)

class WidgetTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from tkinter import ttk
        try: self.root=tk.Tk()
        except tk.TclError as exc: self.skipTest(str(exc))
        self.root.geometry('1000x400'); self.view=NetworkView(self.root,tk,ttk)
        self.rows=rows_from_snapshot(fixture(),'Dengeli',1000,300,label,mode_score)
        self.view.update(self.rows); self.root.update_idletasks()
    def tearDown(self):
        if hasattr(self,'root'): self.root.destroy()
    def test_filter_widget(self):
        self.view.search.set('Guest'); self.assertEqual(self.view.tree.get_children(),(b'Guest'.hex(),))
    def test_selection_preserved(self):
        iid=b'Starbucks'.hex(); self.view.tree.selection_set(iid); self.view.sort_by('speed'); self.view.update(self.rows)
        self.assertEqual(self.view.tree.selection(),(iid,))
    def test_empty_view(self):
        self.view.update([]); self.assertFalse(self.view.tree.get_children()); self.assertIn('0 / 0',self.view.count.get())
    def test_selection_summary(self):
        self.view.tree.selection_set(b'Starbucks'.hex()); self.view.update_selection()
        self.assertIn('Güncel ölçüm',self.view.selection_info.get())
        self.assertIn('Bağlı',self.view.selection_info.get())
        self.view.search.set('Guest'); self.assertIn('Bir ağ seç',self.view.selection_info.get())
    def test_stale_selection_summary(self):
        self.view.tree.selection_set(b'Guest'.hex()); self.view.update_selection()
        self.assertIn('Eski ölçüm',self.view.selection_info.get())
    def test_sort_header(self):
        self.view.sort_by('delay'); self.assertIn('▲',self.view.tree.heading('delay')['text'])
        self.assertEqual(self.view.tree.get_children()[0],b'Starbucks'.hex())

if __name__=='__main__': unittest.main()
