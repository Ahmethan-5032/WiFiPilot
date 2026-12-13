import queue
import subprocess
import threading
import unittest
from unittest.mock import Mock, MagicMock, patch
from bufferbloat import (BLOCK_BYTES, TARGET, Transfer, Phase, parse_transfer, transfer,
                         loaded_phase, assess, format_load_report)
from latency_intelligence import Echo, summarize_echo
from wifipilot import Worker, Current

IP='10.0.0.2'
def stats(ms,n=8): return summarize_echo([Echo(0,ms)]*n)

class BufferbloatTests(unittest.TestCase):
    def test_download(self): self.assertEqual(parse_transfer(f'200|{BLOCK_BYTES}|0|2|{IP}',0,IP,'down').mbps,20)
    def test_upload(self): self.assertEqual(parse_transfer(f'200|0|{BLOCK_BYTES}|4|{IP}',0,IP,'up').mbps,10)
    def test_wrong_ip(self): self.assertIsNone(parse_transfer(f'200|{BLOCK_BYTES}|0|2|10.0.0.3',0,IP,'down'))
    def test_partial(self): self.assertIsNone(parse_transfer(f'200|{BLOCK_BYTES-1}|0|2|{IP}',0,IP,'down'))
    def test_error(self): self.assertIsNone(parse_transfer(f'200|{BLOCK_BYTES}|0|2|{IP}',28,IP,'down'))
    def test_redirect(self): self.assertIsNone(parse_transfer(f'302|0|{BLOCK_BYTES}|2|{IP}',0,IP,'up'))
    def test_nan(self): self.assertIsNone(parse_transfer(f'200|{BLOCK_BYTES}|0|nan|{IP}',0,IP,'down'))
    def test_zero_time(self): self.assertIsNone(parse_transfer(f'200|{BLOCK_BYTES}|0|0|{IP}',0,IP,'down'))
    def test_oversized_upload_response(self): self.assertIsNone(parse_transfer(f'200|65537|{BLOCK_BYTES}|2|{IP}',0,IP,'up'))
    def test_synthetic_upload(self):
        run=Mock(return_value=subprocess.CompletedProcess([],0,f'200|0|{BLOCK_BYTES}|4|{IP}'.encode(),b''))
        with patch('bufferbloat.os.urandom',return_value=b'x'*BLOCK_BYTES): self.assertEqual(transfer(IP,'up',run).mbps,10)
        self.assertEqual(len(run.call_args.kwargs['input']),BLOCK_BYTES)
        args=run.call_args.args[0]; self.assertIn('@-',args); self.assertIn(IP,args); self.assertNotIn('-k',args)
    def test_download_cap(self):
        run=Mock(return_value=subprocess.CompletedProcess([],0,f'200|{BLOCK_BYTES}|0|2|{IP}'.encode(),b''))
        self.assertIsNotNone(transfer(IP,'down',run)); self.assertIsNone(run.call_args.kwargs['input']); self.assertIn(str(BLOCK_BYTES),run.call_args.args[0])
    def test_timeout(self): self.assertIsNone(transfer(IP,'down',Mock(side_effect=subprocess.TimeoutExpired('curl',12))))
    def test_rating_boundaries(self):
        for d,r in [(15,'Düşük'),(16,'Orta'),(40,'Orta'),(41,'Yüksek'),(100,'Yüksek'),(101,'Çok yüksek')]: self.assertEqual(assess(stats(20),stats(20+d)),(d,r))
    def test_no_grade_few_samples(self): self.assertIsNone(assess(stats(20),stats(30,2)))
    def test_no_grade_loss(self): self.assertIsNone(assess(stats(20),summarize_echo([Echo(0,30)]*5+[Echo(11010)])))
    def test_weighted_rate(self): self.assertAlmostEqual(Phase(stats(10),(Transfer(5_000_000,1),Transfer(5_000_000,3))).mbps,20)
    def test_cancelled(self):
        cancel=threading.Event(); cancel.set(); send=Mock(); self.assertIsNone(loaded_phase(Mock(),send,cancel,lambda:True)); send.assert_not_called()
    def test_roaming(self):
        send=Mock(); self.assertIsNone(loaded_phase(Mock(),send,threading.Event(),lambda:False)); send.assert_not_called()
    def test_overlapping_sample(self):
        started=threading.Event(); sampled=threading.Event()
        def send():
            started.set(); sampled.wait(2); return Transfer(BLOCK_BYTES,1)
        def sample():
            started.wait(2); return Echo(0,25)
        class Cancel:
            def is_set(self): return False
            def wait(self,_): sampled.set(); return False
        checks=iter([True,False,False])
        def same():
            if not next(checks,False): started.wait(2)
            return True
        p=loaded_phase(sample,send,Cancel(),same,max_requests=1,max_probes=1)
        self.assertEqual(p.stats.received,1); self.assertEqual(p.mbps,40)
    def test_no_valid_transfer(self):
        p=loaded_phase(lambda:Echo(0,25),lambda:None,threading.Event(),lambda:True,max_requests=1)
        self.assertEqual(p.stats.received,0); self.assertIsNone(p.mbps)
    def test_report(self):
        text=format_load_report(stats(10), [('Yükleme',Phase(stats(70),(Transfer(BLOCK_BYTES,2),)))])
        self.assertIn('+60.0 ms',text); self.assertIn('kesin bufferbloat',text)
    def worker(self,raw=b'a'):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.wlan=Mock(); w.wlan.current.return_value=Current(raw,90,True,100,b'123456'); w.wlan.ipv4.return_value=IP; w.approved={b'a'}; w.publish=Mock(); w.budget=Mock(); w.budget.remaining.return_value=100; w.budget.reserve.return_value=True; w.idle=Mock(return_value=True); return w
    def test_worker_unapproved(self):
        w=self.worker(b'b')
        with patch('wifipilot.WindowsEcho') as api: w.load_diagnostic()
        api.assert_not_called(); w.budget.reserve.assert_not_called()
    def test_worker_busy_traffic(self):
        w=self.worker(); w.idle.return_value=False
        with patch('wifipilot.WindowsEcho') as api: w.load_diagnostic()
        api.assert_not_called(); w.budget.reserve.assert_not_called()
    def test_worker_budget(self):
        w=self.worker(); w.budget.remaining.return_value=47
        with patch('wifipilot.WindowsEcho') as api: w.load_diagnostic()
        api.assert_not_called(); w.budget.reserve.assert_not_called()
    def test_worker_success(self):
        w=self.worker()
        with patch('wifipilot.WindowsEcho',return_value=MagicMock()),patch('wifipilot.survey',return_value={TARGET:stats(15)}),patch('wifipilot.loaded_phase',return_value=Phase(stats(35),(Transfer(BLOCK_BYTES,2),))) as phase: w.load_diagnostic()
        self.assertEqual(phase.call_count,2); self.assertEqual(w.budget.reserve.call_count,2); self.assertFalse(w.testing.is_set()); w.wlan.connect.assert_not_called()
        self.assertTrue(any(k=='diagnostic' and 'Yükleme' in v for k,v in w.events.queue))
    def test_worker_bad_baseline(self):
        w=self.worker()
        with patch('wifipilot.WindowsEcho',return_value=MagicMock()),patch('wifipilot.survey',return_value={TARGET:stats(15,2)}),patch('wifipilot.loaded_phase') as phase: w.load_diagnostic()
        phase.assert_not_called(); w.budget.reserve.assert_not_called()
    def test_worker_ip_change(self):
        w=self.worker(); w.wlan.ipv4.side_effect=[IP,'10.0.0.3']
        with patch('wifipilot.WindowsEcho',return_value=MagicMock()),patch('wifipilot.survey',return_value={TARGET:stats(15)}),patch('wifipilot.loaded_phase') as phase: w.load_diagnostic()
        phase.assert_not_called(); w.budget.reserve.assert_not_called()

if __name__=='__main__': unittest.main()
