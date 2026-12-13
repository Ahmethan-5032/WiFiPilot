import ctypes as C
import queue
import threading
import unittest
from unittest.mock import Mock, patch
from access_point_intelligence import BssidList, valid_bssid, candidates, recommendation
from wifipilot import AccessPoint, Current, Network, Worker, Result, connection_key, WLAN, CONNECT_PARAMS, P

RAW=b'Guest'; A=b'\x02aaaaa'; B=b'\x02bbbbb'; D=b'\x02ddddd'
def ap(mac=B, raw=RAW, quality=95, rssi=-45, privacy=False):
    return AccessPoint(raw,mac,5180000,rssi,quality,8,privacy)
def cur(mac=A,raw=RAW,opened=True): return Current(raw,60,opened,100,mac)

class SelectionTests(unittest.TestCase):
    def test_header(self):
        x=BssidList.single(B)
        self.assertEqual((C.sizeof(x),x.size,x.type,x.revision,x.count,x.total,BssidList.mac.offset,bytes(x.mac)),(20,20,128,1,1,1,12,B))
    def test_invalid_mac(self):
        for mac in (b'',b'\0'*6,b'\xff'*6,b'123456',bytearray(B)):
            self.assertFalse(valid_bssid(mac))
            with self.assertRaises(ValueError): BssidList.single(mac)
    def test_candidate(self): self.assertEqual(candidates(cur(),[ap(A),ap(B)],{RAW},{RAW}),[ap(B)])
    def test_unapproved(self): self.assertEqual(candidates(cur(),[ap()],set(),{RAW}),[])
    def test_secure_current(self): self.assertEqual(candidates(cur(opened=False),[ap()],{RAW},{RAW}),[])
    def test_no_open_inventory(self): self.assertEqual(candidates(cur(),[ap()],{RAW},set()),[])
    def test_other_ssid(self): self.assertEqual(candidates(cur(),[ap(raw=b'Other')],{RAW},{RAW}),[])
    def test_weak_signal(self): self.assertEqual(candidates(cur(),[ap(quality=44)],{RAW},{RAW}),[])
    def test_privacy_conflict(self): self.assertEqual(candidates(cur(),[ap(),ap(privacy=True)],{RAW},{RAW}),[])
    def test_deduplicate(self): self.assertEqual(candidates(cur(),[ap(rssi=-50),ap()],{RAW},{RAW}),[ap()])
    def test_recommend(self): self.assertEqual(recommendation(cur(),[ap(A,quality=60,rssi=-65),ap()],{RAW},{RAW},lambda a:a.quality),ap())
    def test_no_baseline(self): self.assertIsNone(recommendation(cur(),[ap()],{RAW},{RAW},lambda a:a.quality))
    def test_no_meaningful_gain(self): self.assertIsNone(recommendation(cur(),[ap(A,quality=90,rssi=-49),ap()],{RAW},{RAW},lambda a:a.quality))

class WorkerTests(unittest.TestCase):
    def worker(self):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.approved={RAW}; w.networks=[Network(RAW,90)]; w.aps=[ap(A),ap()]
        active=[cur()]; w.wlan=Mock(); w.wlan.current.side_effect=lambda:active[0]; w.scan=Mock(); w.publish=Mock(); w.idle=Mock(return_value=True); w.save_result=Mock()
        def join(raw,token,bssid=None): active[0]=cur(bssid); return True
        w.wlan.connect.side_effect=join
        return w,active
    def select(self,w): w.roam_ap((RAW,B,connection_key(cur())))
    def sample(self,*args): return Result(90,20,1,0,None,'ok',bssid=B)
    def test_success(self):
        w,a=self.worker()
        with patch('wifipilot.measure',side_effect=self.sample): self.select(w)
        self.assertEqual(a[0].bssid,B); w.save_result.assert_called_once(); self.assertIsNotNone(w.switch_guard.last_switch)
    def test_auto_protect(self):
        w,a=self.worker(); w.auto=True; self.select(w); w.wlan.connect.assert_not_called()
    def test_stale_current(self):
        w,a=self.worker(); a[0]=cur(D); self.select(w); w.wlan.connect.assert_not_called()
    def test_busy_traffic(self):
        w,a=self.worker(); w.idle.return_value=False; self.select(w); w.wlan.connect.assert_not_called()
    def test_disappeared_ap(self):
        w,a=self.worker(); w.aps=[ap(A)]; self.select(w); w.wlan.connect.assert_not_called()
    def test_failed_health_rolls_back(self):
        w,a=self.worker()
        with patch('wifipilot.measure',return_value=Result(90,None,None,1,None,'bad',bssid=B)): self.select(w)
        self.assertEqual(a[0].bssid,A); self.assertFalse(w.ap_guard.allowed((RAW,B),0)); w.save_result.assert_not_called()
    def test_wrong_bssid_not_claimed(self):
        w,a=self.worker()
        def join(*args,**kwargs): a[0]=cur(D); return True
        w.wlan.connect.side_effect=join
        with patch('wifipilot.measure') as m: self.select(w)
        m.assert_not_called(); self.assertEqual(a[0].bssid,D); w.wlan.connect.assert_called_once()
    def test_external_change_during_measure(self):
        w,a=self.worker()
        def measure(*args): a[0]=cur(D); return self.sample()
        with patch('wifipilot.measure',side_effect=measure): self.select(w)
        self.assertEqual(a[0].bssid,D); w.save_result.assert_not_called(); w.wlan.connect.assert_called_once()
    def test_cancel_rolls_back(self):
        w,a=self.worker()
        def measure(*args): w.cancel.set(); return self.sample()
        with patch('wifipilot.measure',side_effect=measure): self.select(w)
        self.assertEqual(a[0].bssid,A); self.assertTrue(w.ap_guard.allowed((RAW,B),0))
    def test_backoff(self):
        w,a=self.worker(); import time; w.ap_guard.failure((RAW,B),time.monotonic()); self.select(w); w.wlan.connect.assert_not_called()
    def test_queued_change_protect(self):
        w,a=self.worker(); w.commands.put(('auto',True)); self.select(w); w.wlan.connect.assert_not_called()

class NativeRequestTests(unittest.TestCase):
    def test_native_request_contains_mac(self):
        w=WLAN.__new__(WLAN); w.current=Mock(side_effect=[cur(),cur(B)]); w.dll=Mock(); w.handle=P(); from wifipilot import GUID; w.guid=GUID(); w.check=Mock()
        def native(handle,guid,params,reserved):
            p=C.cast(params,C.POINTER(CONNECT_PARAMS)).contents
            x=C.cast(p.desired_bssid,C.POINTER(BssidList)).contents
            self.assertEqual(bytes(x.mac),B); self.assertEqual(p.ssid.contents.value(),RAW)
            return 0
        w.dll.WlanConnect.side_effect=native
        stop=Mock(); stop.is_set.return_value=False; stop.wait.return_value=False
        self.assertTrue(w.connect(RAW,stop,bssid=B)); w.dll.WlanConnect.assert_called_once()
