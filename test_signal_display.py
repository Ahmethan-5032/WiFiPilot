import queue
import tempfile
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from unittest import TestCase
from unittest.mock import Mock, patch

import wifipilot as wp
from dashboard_layout import DashboardLayout, configure_theme
from live_dashboard import Dashboard, trace_end
from preferences import Preferences
from signal_display import SignalDisplay, ease, strength


class MotionTests(TestCase):
    def test_easing_is_clamped(self):
        self.assertEqual([ease(x) for x in (-1,0,.5,1,2)], [0,0,.875,1,1])

    def test_signal_levels(self):
        self.assertEqual([strength(n) for n in (None,0,24,25,49,50,74,75,100)],
                         [0,1,1,2,2,3,3,4,4])

    def test_draw_only_latest_edge(self):
        coords = [1,2,3,4,11,20]
        self.assertEqual(trace_end(coords,0), [1,2,3,4,3,4])
        self.assertEqual(trace_end(coords,.5), [1,2,3,4,10,18])
        self.assertEqual(trace_end(coords,1), coords)
        self.assertEqual(trace_end([5,6],.4), [5,6])

    def test_motion_setting_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'prefs.json'
            p.write_text('{"version":1,"mode":"Oyun"}')
            self.assertTrue(Preferences.load(p).animations)
            Preferences(animations=False,mode='Oyun').save(p)
            self.assertFalse(Preferences.load(p).animations)
            self.assertEqual(Preferences.load(p).mode,'Oyun')

    def test_scan_indicator_cleared_on_exception(self):
        worker = wp.Worker(queue.Queue(),queue.Queue(),threading.Event())
        with patch.object(worker,'_collect_networks',side_effect=RuntimeError('test')):
            with self.assertRaises(RuntimeError):
                worker.scan()
        self.assertEqual(list(worker.events.queue), [('scanning',True),('scanning',False)])


class DisplayTests(TestCase):
    def setUp(self):
        try:
            root = self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.geometry('980x660')
        configure_theme(root,ttk)
        self.layout = DashboardLayout(root,ttk)
        self.save = Mock()
        self.ui = SignalDisplay(root,self.layout,True,self.save)
        self.addCleanup(self.ui.stop)
        root.update()

    def test_active_indicator_and_controls_fit(self):
        for button in self.ui.buttons:
            self.assertEqual(button.winfo_width(), button.winfo_reqwidth())
        line = self.ui.rail.coords(self.ui.line)
        self.assertGreater(line[0], 100)
        self.assertGreater(line[2], line[0])
        self.ui.buttons[1].invoke()
        self.root.update()
        self.assertEqual(self.layout.notebook.index('current'), 1)
        self.assertFalse(self.ui.metrics.surface.winfo_ismapped())

    def test_inactive_motion_does_not_schedule_timers(self):
        self.ui.motion.set(False)
        self.ui.motion_changed()
        self.root.update()
        self.assertIsNone(self.ui.timer)
        self.save.assert_called_once()
        self.ui.motion.set(True)
        self.ui.motion_changed()
        self.root.update()
        self.assertIsNotNone(self.ui.timer)

    def test_metrics_reset_and_animate(self):
        metrics = self.ui.metrics
        metrics.set_values((85,100,55,20),time.monotonic(),True)
        metrics.animate(.5)
        self.assertEqual(metrics.surface.itemcget(metrics.items[1],'text'),'87.5 Mbps')
        self.ui.set_link(None,[])
        self.assertTrue(all(metrics.surface.itemcget(item,'text')=='—' for item in metrics.items))

    def test_scan_sweep_and_static_state(self):
        self.ui.scanning=True
        self.ui.state(None,'','','Test',True,False,False,False)
        b=self.ui.banner
        b.animate(.6,True)
        self.assertEqual(b.surface.itemcget(b.sweep[0],'state'),'normal')
        self.ui.settle()
        self.assertEqual(b.surface.itemcget(b.sweep[0],'state'),'hidden')

    def test_close_live_window_during_transition(self):
        closed=Mock()
        dashboard=Dashboard(self.root,tk,ttk,None,wp.chart_segments,wp.probe_stats,
                            wp.label,wp.mac_text,Mock(),closed,self.ui.motion.get)
        self.root.update()
        now=time.monotonic()
        key=(b'Cafe',b'abcdef')
        for t in (now-5,now):
            dashboard.add_sample(wp.LiveSample(t,key,10,2,85,200))
        dashboard.refresh()
        self.assertIsNotNone(dashboard.animation)
        dashboard.close()
        self.root.update()
        closed.assert_called_once()
