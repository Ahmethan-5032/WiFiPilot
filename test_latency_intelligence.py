import ctypes as C
import queue
import threading
import unittest
from unittest.mock import Mock, patch, MagicMock
from latency_intelligence import Echo, ReplyPrefix, decode_reply, ipaddr, summarize_echo, survey, format_report
from wifipilot import Current, Worker

class LatencyTests(unittest.TestCase):
    def test_address_byte_order(self): self.assertEqual(ipaddr('1.2.3.4'),0x04030201)
    def test_reply_prefix(self): self.assertEqual(C.sizeof(ReplyPrefix),12)
    def test_success(self):
        self.assertEqual(decode_reply(bytes(ReplyPrefix(ipaddr('1.1.1.1'),0,12)),1,0,'1.1.1.1'),Echo(0,12))
    def test_wrong_responder(self):
        self.assertEqual(decode_reply(bytes(ReplyPrefix(ipaddr('1.1.1.2'),0,12)),1,0,'1.1.1.1'),Echo(-2))
    def test_unreachable_reply(self):
        self.assertEqual(decode_reply(bytes(ReplyPrefix(0,11003,0)),1,0,'1.1.1.1'),Echo(11003))
    def test_timeout(self): self.assertEqual(decode_reply(b'',0,11010,'1.1.1.1'),Echo(11010))
    def test_unknown_error(self): self.assertEqual(decode_reply(b'',0,0,'1.1.1.1'),Echo(-1))
    def test_metrics(self):
        s=summarize_echo([Echo(0,10),Echo(0,20),Echo(0,30),Echo(11010)])
        self.assertEqual((s.attempts,s.received,s.loss,s.minimum,s.average,s.median,s.p95,s.maximum,s.jitter),(4,3,25,10,20,20,30,30,10))
    def test_no_bridge(self): self.assertIsNone(summarize_echo([Echo(0,1),Echo(11010),Echo(0,20)]).jitter)
    def test_all_missing(self):
        s=summarize_echo([Echo(11010)]*3); self.assertEqual(s.loss,100); self.assertIsNone(s.average)
    def test_local_errors(self):
        s=summarize_echo([Echo(0,5),Echo(5),Echo(11010)]); self.assertIsNone(s.loss); self.assertEqual(s.unknown,1)
    def test_empty(self): self.assertIsNone(summarize_echo([]).loss)
    def test_zero_rtt(self): self.assertEqual(summarize_echo([Echo(0,0)]).minimum,0)
    def test_p95_nearest_rank(self): self.assertEqual(summarize_echo([Echo(0,i) for i in range(1,21)]).p95,19)
    def test_invalid_rtt(self): self.assertIsNone(summarize_echo([Echo(0,float('nan'))]).loss)
    def test_alternating(self):
        cancel=Mock(); cancel.is_set.return_value=False; cancel.wait.return_value=False
        sample=Mock(return_value=Echo(0,10)); rows=survey('10.0.0.2',sample,cancel,lambda:True,count=2)
        self.assertEqual([x.args[1] for x in sample.call_args_list],['1.1.1.1','8.8.8.8']*2)
        self.assertEqual(rows['1.1.1.1'].received,2)
    def test_cancelled(self):
        e=threading.Event(); e.set(); sample=Mock(); self.assertIsNone(survey('10.0.0.2',sample,e,lambda:True)); sample.assert_not_called()
    def test_roam(self):
        sample=Mock(return_value=Echo(0,1)); self.assertIsNone(survey('10.0.0.2',sample,threading.Event(),Mock(side_effect=[True,False]))); sample.assert_called_once()
    def test_report(self):
        text=format_report({'1.1.1.1':summarize_echo([Echo(11010),Echo(0,10)])}); self.assertIn('%50.0',text); self.assertIn('P95',text)
    def worker(self,raw=b'a'):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.wlan=Mock(); w.wlan.current.return_value=Current(raw,90,True,100,b'123456'); w.wlan.ipv4.return_value='10.0.0.2'; w.approved={b'a'}; w.publish=Mock(); w.budget=Mock(); return w
    def test_unapproved(self):
        w=self.worker(b'b')
        with patch('wifipilot.WindowsEcho') as api: w.ping_diagnostic()
        api.assert_not_called(); w.wlan.connect.assert_not_called()
    def test_worker_success(self):
        w=self.worker()
        with patch('wifipilot.WindowsEcho',return_value=MagicMock()),patch('wifipilot.survey',return_value={'1.1.1.1':summarize_echo([Echo(0,2)])}): w.ping_diagnostic()
        self.assertTrue(any(k=='diagnostic' and '1.1.1.1' in v for k,v in w.events.queue)); w.budget.reserve.assert_not_called(); w.wlan.connect.assert_not_called(); self.assertFalse(w.testing.is_set())
    def test_worker_ip_change(self):
        w=self.worker(); w.wlan.ipv4.side_effect=['10.0.0.2','10.0.0.3']
        with patch('wifipilot.WindowsEcho',return_value=MagicMock()),patch('wifipilot.survey',return_value={}): w.ping_diagnostic()
        self.assertTrue(any(k=='diagnostic' and 'ağ değişti' in v for k,v in w.events.queue))
    def test_worker_api_failure(self):
        w=self.worker()
        with patch('wifipilot.WindowsEcho',side_effect=OSError('API')): w.ping_diagnostic()
        self.assertTrue(any(k=='diagnostic' and 'tamamlanamadı' in v for k,v in w.events.queue)); self.assertFalse(w.testing.is_set())

if __name__=='__main__': unittest.main()
