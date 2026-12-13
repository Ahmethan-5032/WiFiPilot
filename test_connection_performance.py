import queue
import threading
import tkinter as tk
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

from connection_performance import History, Round, summarize, insight, HORIZON, MAX_APS, MAX_ROUNDS
from performance_panel import PerformancePanel
from wifipilot import Current, Worker, measure

AP = Current(b'guest', 90, True, 100, b'abcdef')
ALLOWED = {AP.raw}


class SummaryTests(unittest.TestCase):
    def test_partial_errors_and_jitter(self):
        rows = [Round(1, (10, None, 80)), Round(2, (12, 14, 20))]
        s = summarize(rows)
        self.assertEqual((s.failures, s.attempts, s.typical, s.variation), (1, 6, 14, 4))
        self.assertIsNone(s.p95)
        self.assertIn('paket kaybı', insight(rows, s))

    def test_no_response_not_zero_latency(self):
        rows = [Round(2, (None,)*3)]
        s = summarize(rows)
        self.assertEqual(s.failures, 3)
        self.assertIsNone(s.typical)
        self.assertIsNone(s.variation)
        self.assertIn('yanıtı alınamadı', insight(rows, s))

    def test_p95_nearest_rank(self):
        rows = [Round(i, (i, i+1, i+2)) for i in range(1, 19, 3)]
        self.assertIsNone(summarize(rows).p95)
        self.assertEqual(summarize(rows + [Round(20, (19, 1000, None))]).p95, 19)

    def test_six_round_trend(self):
        rows = [Round(i, (n, n, 999)) for i, n in enumerate((10, 12, 11, 60, 62, 61))]
        self.assertEqual(summarize(rows).latency_delta, 50)
        self.assertIn('arttı', insight(rows, summarize(rows)))
        self.assertIsNone(summarize(rows[1:]).latency_delta)
        self.assertIsNone(summarize(rows[1:] + [Round(10, (1,None,None))]).latency_delta)

    def test_speed_only_compares_shared_servers(self):
        rows = [Round(1, (1,)*3, (('A', 200), ('B', 80))),
                Round(2, (1,)*3, (('B', 40),)), Round(3, (1,)*3)]
        s = summarize(rows)
        self.assertEqual((s.speed, s.speed_at, s.speed_change), (40, 2, -50))
        self.assertIsNone(summarize(rows+[Round(4, (1,)*3, (('A', 20),))]).speed_change)


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.h = History()
        self.r = Round(1, (10, 20, 30))
        self.h.add(AP.raw, AP.bssid, self.r, ALLOWED, 1)

    def test_only_approved_open_current_ap(self):
        self.assertEqual(self.h.recent(AP, ALLOWED, 2), (self.r,))
        for other in (None, replace(AP, bssid=b'123456'), replace(AP, is_open=False),
                      replace(AP, raw=b'different')):
            self.assertFalse(self.h.recent(other, ALLOWED | {b'different'}, 2))

    def test_revoke_reapprove(self):
        self.h.prune(set(), 2)
        self.h.add(AP.raw, AP.bssid, self.r, set(), 3)
        self.assertFalse(self.h.recent(AP, ALLOWED, 4))

    def test_expiry_and_invalid_rounds(self):
        for r in (self.r, replace(self.r, at=20), Round(2, (1,)), Round(2, (1,2,float('nan'))),
                  Round(3, (1,)*3, (('A',0),)), Round(3, (-1,2,3))):
            self.h.add(AP.raw, AP.bssid, r, ALLOWED, 4)
        self.assertEqual(self.h.recent(AP, ALLOWED, 5), (self.r,))
        self.assertFalse(self.h.recent(AP, ALLOWED, HORIZON+2))

    def test_bounds(self):
        for i in range(2, MAX_ROUNDS+10):
            self.h.add(AP.raw, AP.bssid, replace(self.r, at=i), ALLOWED, i)
        self.assertEqual(len(self.h.recent(AP, ALLOWED, 100)), MAX_ROUNDS)
        for i in range(MAX_APS):
            self.h.add(AP.raw, (i+1).to_bytes(6, 'big'), replace(self.r, at=101), ALLOWED, 101)
        self.assertFalse(self.h.recent(AP, ALLOWED, 101))


class MeasurementTests(unittest.TestCase):
    def setUp(self):
        self.wlan = Mock()
        self.wlan.current.return_value = AP
        self.wlan.ipv4.return_value = '10.0.0.2'
        self.stop = Mock()
        self.stop.is_set.return_value = False

    def run_checks(self, full=False):
        return measure(self.wlan, AP.raw, 90, self.stop, full)

    def test_full_uses_existing_requests(self):
        with patch('wifipilot.curl_sample', side_effect=[11, None, 15, 80, 100]) as curl:
            result = self.run_checks(True)
        self.assertEqual(curl.call_count, 5)
        self.assertEqual(result.performance_round.https, (11,None,15))
        self.assertEqual(result.performance_round.speeds, result.server_samples)
        self.assertEqual((result.latency, result.mbps), (13, 90))

    def test_reused_speed_not_counted(self):
        with patch('wifipilot.curl_sample', return_value=10) as curl:
            result = self.run_checks()
        self.assertEqual(curl.call_count, 3)
        worker = Worker(queue.Queue(), queue.Queue(), threading.Event())
        worker.approved = ALLOWED
        with patch('wifipilot.record'):
            worker.save_result(AP.raw, replace(result, timestamp=1, mbps=45, server_samples=(('A',45),)))
        kind, (raw, bssid, sample) = worker.events.get_nowait()
        self.assertEqual((kind, raw, bssid, sample.speeds), ('performance_round', AP.raw, AP.bssid, ()))
        self.assertEqual(sample, result.performance_round)

    def test_failed_probes_require_stable_ip(self):
        with patch('wifipilot.curl_sample', return_value=None), patch('wifipilot.probe', return_value=None):
            self.assertEqual(self.run_checks().performance_round.https, (None,)*3)
            self.wlan.ipv4.side_effect = ['10.0.0.2','10.0.0.3']
            self.assertIsNone(self.run_checks().performance_round)

    def test_cancel_and_roam_discarded(self):
        with patch('wifipilot.curl_sample', return_value=10):
            self.wlan.current.side_effect = [AP, AP, replace(AP, bssid=b'123456')]
            self.assertIsNone(self.run_checks().performance_round)
            self.stop.is_set.return_value = True
            self.assertIsNone(self.run_checks().performance_round)


class PanelTests(unittest.TestCase):
    def test_render_clear_and_reopen(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.withdraw()
        panel = PerformancePanel(root)
        window = panel.open()
        self.assertIs(window, panel.open())
        panel.history.add(AP.raw, AP.bssid, Round(10, (10,None,20)), ALLOWED, 10)
        panel.update(AP, ALLOWED, 11, 'Guest')
        root.update_idletasks()
        self.assertEqual(panel.metrics[0].cget('text'), '15.0 ms')
        self.assertEqual(len(panel.table.get_children()), 1)
        panel.update(None, ALLOWED, 12, '')
        self.assertFalse(panel.table.get_children())
        self.assertNotIn('Guest', panel.title.cget('text'))
        window.destroy()
        panel.open()
        panel.update(AP, ALLOWED, 13, 'Guest')
        self.assertEqual(len(panel.table.get_children()), 1)
