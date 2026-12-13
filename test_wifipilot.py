import ctypes as C
import unittest
from unittest.mock import patch
import tempfile
from wifipilot import *

class Tests(unittest.TestCase):
    def test_windows_layout(self):
        self.assertEqual(C.sizeof(GUID),16)
        self.assertEqual(C.sizeof(SSID),36)
        self.assertEqual(C.sizeof(IFACE),532)
        self.assertEqual(C.sizeof(AVAILABLE),628)
        self.assertEqual(C.sizeof(ASSOC),68)
        self.assertEqual(C.sizeof(CONNECTION),604)
        self.assertEqual(C.sizeof(CONNECT_PARAMS),40 if C.sizeof(P)==8 else 24)
    def test_ssid(self):
        for b in (b'STARBUCKS FREE WIFI','Türkçe'.encode(),b'\x00\xffabc'):
            self.assertEqual(SSID.from_bytes(b).value(),b)
        with self.assertRaises(ValueError): SSID.from_bytes(b'')
    def test_best(self):
        a=Result(92,90,20,0,20,'ok'); b=Result(80,20,3,0,100,'ok')
        self.assertGreater(b.score,a.score+8)
        self.assertEqual(choose({b'a':a,b'b':b},b'a'),b'b')
    def test_hysteresis(self):
        a=Result(92,40,8,0,50,'ok'); b=Result(92,40,8,0,52,'ok')
        self.assertEqual(choose({b'a':a,b'b':b},b'a'),b'a')
    def test_offline(self):
        a=Result(100,None,None,1,None,'portal'); b=Result(50,50,2,0,10,'ok')
        self.assertIsNone(a.score)
        self.assertEqual(choose({b'a':a,b'b':b},b'a'),b'b')
        self.assertIsNone(choose({b'a':a},b'a'))
    def test_incomplete(self):
        a=Result(85,40,5,0,None,'no speed'); b=Result(75,40,4,0,100,'ok')
        self.assertEqual(choose({b'a':a,b'b':b},b'a'),b'a')
        self.assertEqual(choose({b'a':a},None),b'a')

class UpgradeTests(unittest.TestCase):
    def test_traffic(self):
        self.assertEqual(traffic_rate((0,0),(125000,250000),1),(1,2))
        self.assertIsNone(traffic_rate((10,0),(0,1),1))
        self.assertIsNone(traffic_rate(None,(0,0),1))
    def test_budget(self):
        b=Budget()
        self.assertTrue(b.reserve(48)); self.assertTrue(b.reserve(48))
        self.assertFalse(b.reserve(48)); self.assertEqual(b.remaining(48),0)
        b.day=datetime.date(2000,1,1); self.assertEqual(b.remaining(48),48)
    def test_unstable(self):
        a=Result(60,40,5,0,20,'ok'); b=Result(100,10,1,2/3,150,'unstable')
        self.assertEqual(choose({b'a':a,b'b':b},b'b'),b'a')
    def test_history(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'history.csv'
            with patch('wifipilot.history_path',return_value=p):
                record(b'=1+1',Result(80,20,1,0,50,'ok'),'Dengeli')
                record(b'Other',Result(70,20,1,0,30,'ok'),'Dengeli')
            with p.open(encoding='utf-8-sig',newline='') as f: rows=list(csv.reader(f,delimiter=';'))
            self.assertEqual(len(rows),3); self.assertEqual(rows[1][1],"'=1+1")
    def worker(self, current):
        from unittest.mock import Mock
        w=Worker(queue.Queue(),queue.Queue(),threading.Event())
        w.wlan=Mock(); w.wlan.current.return_value=current
        w.approved={b'a',b'b'}; w.networks=[Network(b'a',80),Network(b'b',90)]
        w.save_result=Mock(); return w
    def test_protect_private(self):
        w=self.worker(Current(b'private',90,False,100)); w.compare()
        w.wlan.connect.assert_not_called()
    def test_busy_traffic(self):
        w=self.worker(Current(b'a',80,True,100))
        with patch.object(w,'idle',return_value=False): w.compare(automatic=True)
        w.wlan.connect.assert_not_called(); self.assertEqual(w.budget.used,0)
    def test_budget_prevents_switch(self):
        w=self.worker(Current(b'a',80,True,100)); w.budget.used=w.policy.limit
        w.compare(); w.wlan.connect.assert_not_called()
    def test_cancel_restores(self):
        w=self.worker(Current(b'a',80,True,100)); current=[Current(b'a',80,True,100)]
        w.wlan.current.side_effect=lambda:current[0]
        def join(raw,token):
            current[0]=Current(raw,80,True,100); return True
        w.wlan.connect.side_effect=join
        def sample(wlan,raw,signal,token):
            if raw==b'b': token.set()
            return Result(80,20,1,0,50,'ok')
        with patch('wifipilot.measure',side_effect=sample): w.compare()
        self.assertEqual(current[0].raw,b'a')
    def test_current_only(self):
        w=self.worker(Current(b'a',80,True,100))
        with patch('wifipilot.measure',return_value=Result(80,20,1,0,50,'ok')) as sample: w.compare(current_only=True)
        self.assertEqual(sample.call_count,1); self.assertEqual(sample.call_args.args[1],b'a')

class RFTests(unittest.TestCase):
    def test_bss_layout(self):
        self.assertEqual(C.sizeof(BSS_ENTRY),360)
        self.assertEqual(BSS_ENTRY.frequency.offset,92)
        self.assertEqual(BSS_LIST.entries.offset,8)
    def test_channels(self):
        for f,expected in [(2412000,('2.4 GHz',1)),(2484000,('2.4 GHz',14)),(5580000,('5 GHz',116)),(5955000,('6 GHz',1)),(5935000,('6 GHz',2)),(0,('—',None))]:
            self.assertEqual(band_channel(f),expected)
    def test_bss_parse(self):
        a=BSS_ENTRY(); a.ssid=SSID.from_bytes(b'STARBUCKS'); a.bssid[:]=b'\x02\x01\x02\x03\x04\x05'; a.bss_type=1; a.rssi=-57; a.quality=92; a.frequency=5580000; a.phy=8
        blob=lambda records: bytes(U32(8+len(records)*C.sizeof(BSS_ENTRY)))+bytes(U32(len(records)))+b''.join(bytes(x) for x in records)
        b=BSS_ENTRY.from_buffer_copy(bytes(a)); b.bssid[5]=6; b.capability=16; b.rssi=-70
        aps=parse_bss_buffer(blob([a,b,a])); self.assertEqual(len(aps),2)
        self.assertEqual(aps[0].rssi,-57); self.assertTrue(aps[1].privacy)
        self.assertEqual(channel_counts(aps),{('5 GHz',116):2})
        with self.assertRaises(ValueError): parse_bss_buffer(blob([a])[:-1])
    def test_roam_during_measure(self):
        from unittest.mock import Mock
        w=Mock(); w.ipv4.return_value='10.0.0.2'
        a=Current(b'a',80,True,100,b'123456'); b=Current(b'a',80,True,100,b'654321')
        w.current.side_effect=[a,a,b]
        with patch('wifipilot.curl_sample',return_value=20): r=measure(w,b'a',80,threading.Event())
        self.assertFalse(r.online); self.assertIsNone(r.mbps)
    def test_persistent_budget(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'budget.json'
            self.assertTrue(Budget(path).reserve(48)); b=Budget(path)
            self.assertEqual(b.used,24); self.assertTrue(b.reserve(48)); self.assertFalse(Budget(path).reserve(48))
    def test_channel_count_distinct(self):
        a=AccessPoint(b'a',b'123456',2412000,-40,90,7,False)
        b=dataclasses.replace(a,raw=b'b')
        self.assertEqual(channel_counts([a,b]),{('2.4 GHz',1):1})
    def test_save_result_per_ap(self):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event())
        r=Result(90,30,3,0,10,'ok',bssid=b'123456')
        with patch('wifipilot.record'): w.save_result(b'a',r)
        self.assertEqual(w.ap_results[(b'a',b'123456')],r)

class RF4Tests(unittest.TestCase):
    def ap(self, name, mac, f, rssi=-50, quality=90, privacy=False):
        return AccessPoint(name,mac,f,rssi,quality,8,privacy)
    def test_overlap(self):
        a=self.ap(b'a',b'aaaaaa',2412000)
        b=self.ap(b'b',b'bbbbbb',2417000)
        c=self.ap(b'c',b'cccccc',2437000)
        d=self.ap(b'd',b'dddddd',5180000)
        self.assertAlmostEqual(rf_pressure(a,[a,b,c,d]),.75)
        self.assertAlmostEqual(rf_pressure(a,[a,b,b,c,d]),.75)
    def test_strength_and_band(self):
        a=self.ap(b'a',b'aaaaaa',5180000)
        b=self.ap(b'b',b'bbbbbb',5180000,-70)
        c=self.ap(b'c',b'cccccc',5200000)
        self.assertAlmostEqual(rf_pressure(a,[a,b,c]),.1)
        self.assertGreater(rf_score(a,0),rf_score(a,2))
    def test_rank_fallback(self):
        n=Network(b'a',72)
        self.assertEqual(candidate_ranks([n],[],{},100),{b'a':(72.,b'')})
    def test_rank_ignores_private(self):
        n=Network(b'a',80)
        a=self.ap(b'a',b'aaaaaa',5180000,-80,40)
        b=self.ap(b'a',b'bbbbbb',5200000,-35,100,True)
        self.assertEqual(candidate_ranks([n],[a,b],{},100)[b'a'][1],a.bssid)
    def test_recent_failure_and_expiry(self):
        a=self.ap(b'a',b'aaaaaa',5180000)
        n=Network(b'a',90)
        result=Result(90,None,None,1,None,'offline',timestamp=100,bssid=a.bssid)
        hist={(a.raw,a.bssid):result}
        base=candidate_ranks([n],[a],{},150)[b'a'][0]
        self.assertEqual(candidate_ranks([n],[a],hist,150)[b'a'][0],base-15)
        self.assertEqual(candidate_ranks([n],[a],hist,1100)[b'a'][0],base)
    def test_unstable_only(self):
        r=Result(100,10,1,2/3,150,'unstable')
        self.assertIsNone(choose({b'a':r},b'a'))
    def test_candidate_order_and_approval(self):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event())
        w.networks=[Network(b'a',91),Network(b'b',90),Network(b'c',100)]
        w.approved={b'a',b'b'}
        w.aps=[self.ap(b'a',b'aaaaaa',2412000,-60,91),self.ap(b'b',b'bbbbbb',5180000,-45,90),self.ap(b'c',b'cccccc',2412000,-40,100)]
        self.assertEqual([n.raw for n in w.eligible()],[b'b',b'a'])
    def test_reconnect_same_ap_revalidates(self):
        from unittest.mock import Mock
        w=Worker(queue.Queue(),queue.Queue(),threading.Event())
        w.wlan=Mock(); w.approved={b'a',b'b'}; w.networks=[Network(b'a',90),Network(b'b',80)]
        states={b'a':Current(b'a',90,True,100,b'aaaaaa'),b'b':Current(b'b',80,True,100,b'bbbbbb')}
        active=[states[b'a']]; w.wlan.current.side_effect=lambda:active[0]
        def connect(raw,token): active[0]=states[raw]; return True
        w.wlan.connect.side_effect=connect
        w.save_result=Mock()
        def sample(wlan,raw,signal,token,full=True):
            return Result(signal,10,1,0,(140 if raw==b'a' else 5) if full else None,'ok',bssid=states[raw].bssid)
        with patch('wifipilot.measure',side_effect=sample) as m: w.compare()
        self.assertEqual(active[0].raw,b'a')
        self.assertEqual(m.call_count,3)
        self.assertFalse(m.call_args.args[4])
    def test_unknown_channel(self):
        a=self.ap(b'a',b'aaaaaa',0)
        self.assertIsNone(rf_pressure(a,[a]))
        self.assertGreater(rf_score(a,None),0)

class LiveTests(unittest.TestCase):
    def setUp(self):
        self.a=Current(b'a',92,True,144.4,b'aaaaaa')
        self.b=dataclasses.replace(self.a,bssid=b'bbbbbb')
    def test_live_rate_and_link(self):
        a,base=live_sample(None,(100,100),100,self.a)
        self.assertIsNone(a.rx)
        b,_=live_sample(base,(625100,1250100),105,self.a)
        self.assertEqual((b.rx,b.tx,b.signal,b.link),(1.,2.,92,144.4))
    def test_roam_breaks_rate(self):
        _,base=live_sample(None,(0,0),100,self.a)
        b,_=live_sample(base,(100,200),105,self.b)
        self.assertIsNone(b.rx)
    def test_reset_and_missing(self):
        _,base=live_sample(None,(100,100),100,self.a)
        for counters,when in [((0,200),105),(None,105),((200,200),125),((200,200),100)]:
            b,_=live_sample(base,counters,when,self.a); self.assertIsNone(b.rx)
        b,next_base=live_sample(base,None,105,None)
        self.assertIsNone(b.key); self.assertIsNone(next_base)
    def test_testing_transition(self):
        _,base=live_sample(None,(0,0),100,self.a,False)
        b,_=live_sample(base,(100,200),105,self.a,True)
        self.assertTrue(b.testing); self.assertIsNone(b.rx)
    def test_segments_break_on_missing_roam_and_test(self):
        key=connection_key(self.a); other=connection_key(self.b)
        seq=[LiveSample(100,key,rx=1),LiveSample(105,key,rx=2),LiveSample(110,key),LiveSample(115,key,rx=3),LiveSample(120,other,rx=4),LiveSample(125,key,rx=5),LiveSample(130,key,rx=6,testing=True)]
        self.assertEqual(chart_segments(seq,'rx',key,130,15),[[(100,1),(105,2)],[(115,3)],[(125,5)],[(130,6)]])
    def test_segments_stale_and_time_gap(self):
        key=connection_key(self.a)
        seq=[LiveSample(10,key,rx=1),LiveSample(350,key,rx=2),LiveSample(380,key,rx=3)]
        self.assertEqual(chart_segments(seq,'rx',key,390,15),[[(350,2)],[(380,3)]])
        self.assertEqual(chart_segments(seq,'rx',None,390,15),[])
    def test_probe_stats(self):
        key=connection_key(self.a)
        seq=[LiveProbe(100,key,20,2),LiveProbe(115,key,30,2),LiveProbe(130,key,None,2),LiveProbe(145,key,70,2),LiveProbe(150,connection_key(self.b),1000,2),LiveProbe(155,key,1000,1)]
        self.assertEqual(probe_stats(seq,key,160,2),(30,10,75,4))
        self.assertEqual(probe_stats(seq,key,500,2),(None,None,None,0))
    def test_probe_protects_unapproved_and_disabled(self):
        from unittest.mock import Mock
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.wlan=Mock(); w.wlan.current.return_value=self.a
        with patch('wifipilot.curl_sample') as curl:
            w.live_probe(); w.live_enabled=True; w.live_probe(); curl.assert_not_called()
    def test_probe_bound_to_approved_ap(self):
        from unittest.mock import Mock
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.wlan=Mock(); w.wlan.current.return_value=self.a; w.wlan.ipv4.return_value='10.0.0.2'; w.approved={b'a'}; w.live_enabled=True; w.live_generation=7
        with patch('wifipilot.curl_sample',return_value=42) as curl:
            w.live_probe(); w.live_probe(); curl.assert_called_once_with('10.0.0.2',HEALTH_URL)
        kind,v=w.events.get_nowait(); self.assertEqual((kind,v.latency,v.generation),('live_probe',42,7))
    def test_probe_discard_roam(self):
        from unittest.mock import Mock
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.wlan=Mock(); w.wlan.current.side_effect=[self.a,self.a,self.b]; w.wlan.ipv4.return_value='10.0.0.2'; w.approved={b'a'}; w.live_enabled=True
        with patch('wifipilot.curl_sample',return_value=42): w.live_probe()
        self.assertTrue(w.events.empty())
    def test_busy_flag(self):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.emit('busy',True); self.assertTrue(w.testing.is_set()); w.emit('busy',False); self.assertFalse(w.testing.is_set())

if __name__=='__main__': unittest.main()
