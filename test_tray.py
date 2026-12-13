import ctypes as C
import queue
import threading
import unittest
from unittest.mock import Mock,patch
from tray import NID,MSG,utf16_into,menu_items,tooltip,Tray
from wifipilot import Worker,Current,Network,Result

class TrayTests(unittest.TestCase):
    def test_native_layout(self):
        self.assertEqual(C.sizeof(NID),976 if C.sizeof(C.c_void_p)==8 else 956)
        self.assertEqual(C.sizeof(MSG),48 if C.sizeof(C.c_void_p)==8 else 32)
    def test_utf16_turkish(self):
        a=(C.c_uint16*20)(); utf16_into(a,'Ağ değişti')
        self.assertEqual(bytes(a).decode('utf-16-le').split('\x00')[0],'Ağ değişti')
    def test_utf16_truncation(self):
        a=(C.c_uint16*3)(); utf16_into(a,'a😀'); self.assertEqual(list(a),[97,0,0])
        utf16_into(a,'😀'); self.assertEqual(bytes(a).decode('utf-16-le'),'😀\x00')
    def test_utf16_clears_old(self):
        a=(C.c_uint16*5)(); utf16_into(a,'abc'); utf16_into(a,'x\x00'); self.assertEqual(list(a),[120,32,0,0,0])
    def test_busy_menu(self):
        self.assertEqual([i for i,_,on in menu_items(busy=True) if on],[1,4,5])
    def test_paused_menu(self):
        items=menu_items(auto=True,paused=True); self.assertIn('kapat',items[1][1]); self.assertEqual(items[2][1],'Devam et')
    def test_failure_closing_menu(self):
        self.assertEqual([i for i,_,on in menu_items(failed=True) if on],[1,5])
        self.assertFalse(any(on for _,_,on in menu_items(closing=True)))
    def test_tooltip_priority(self):
        self.assertIn('Duraklatıldı',tooltip('A',auto=True,paused=True))
        self.assertIn('Ölçüm',tooltip('A',busy=True,paused=True))
        self.assertIn('Kapatılıyor',tooltip('A',closing=True,busy=True))
    def test_queue_handoff(self):
        events=queue.Queue(); tray=Tray(events); tray.update('A',auto=True); tray.notify('B','C'); tray.emit('tray_action',1)
        self.assertEqual(tray.commands.get_nowait(),('state',('A',{'auto':True})))
        self.assertEqual(tray.commands.get_nowait(),('notify',('B','C')))
        self.assertEqual(events.get_nowait(),('tray_action',1)); tray.close(); self.assertTrue(tray.stop.is_set())
    def test_pause_expiry_without_auto(self):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.paused_until=50
        w.expire_pause(49); self.assertEqual(w.paused_until,50); self.assertTrue(w.events.empty())
        w.expire_pause(50); self.assertEqual(w.paused_until,0); self.assertEqual(w.events.get_nowait(),('resumed',None)); self.assertFalse(w.auto)
    def simulate_compare(self, faster, cancel=False):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.wlan=Mock(); w.approved={b'a',b'b'}
        w.networks=[Network(b'a',90),Network(b'b',90)]
        states={b'a':Current(b'a',90,True,100,b'aaaaaa'),b'b':Current(b'b',90,True,100,b'bbbbbb')}
        active=[states[b'a']]; w.wlan.current.side_effect=lambda:active[0]
        def connect(raw,token): active[0]=states[raw]; return True
        w.wlan.connect.side_effect=connect; w.save_result=Mock()
        def sample(wlan,raw,signal,token,full=True):
            if cancel and raw==b'b': token.set()
            return Result(signal,10,1,0,(140 if raw==faster else 5) if full else None,'ok',bssid=states[raw].bssid)
        with patch('wifipilot.measure',side_effect=sample): w.compare()
        return active[0].raw,[v for k,v in list(w.events.queue) if k=='switch_confirmed']
    def test_switch_notification(self): self.assertEqual(self.simulate_compare(b'b'),(b'b',['b']))
    def test_no_intermediate_notification(self): self.assertEqual(self.simulate_compare(b'a'),(b'a',[]))
    def test_cancel_no_notification(self): self.assertEqual(self.simulate_compare(b'b',True),(b'a',[]))

if __name__=='__main__': unittest.main()
