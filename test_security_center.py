import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock
import subprocess
import queue
import threading
from security_center import *
from wifipilot import Current,AccessPoint,Worker,connection_key

MAC=b'\x02\x01\x02\x03\x04\x05'; OTHER=b'\x04\x01\x02\x03\x04\x05'; IP='192.168.1.4'; RAW=b'Guest'
C=Current(RAW,80,True,100,MAC)
def ap(mac,privacy): return AccessPoint(RAW,mac,5180000,-50,90,8,privacy)
def response(rc=0,out='204|'+IP): return SimpleNamespace(returncode=rc,stdout=out)

class FamiliarTests(unittest.TestCase):
    def test_roundtrip(self):
        with TemporaryDirectory() as d:
            p=Path(d)/'familiar.json'; f=Familiar(p); f.update({(RAW,MAC)}); self.assertEqual(Familiar(p).keys,{(RAW,MAC)})
    def test_invalid(self):
        for mac in (b'',b'\x01'*6,b'\xff'*6,b'\0'*6): self.assertFalse(valid_key(RAW,mac))
    def test_bad_file(self):
        with TemporaryDirectory() as d:
            p=Path(d)/'familiar.json'; p.write_text('["bad"]'); f=Familiar(p); self.assertTrue(f.error); self.assertFalse(f.keys)
    def test_limit(self):
        with TemporaryDirectory() as d:
            f=Familiar(Path(d)/'f.json'); keys={(str(i).encode(),MAC) for i in range(257)}
            with self.assertRaises(ValueError): f.update(keys)
            self.assertFalse(f.path.exists())
    def test_clear(self):
        with TemporaryDirectory() as d:
            p=Path(d)/'f.json'; f=Familiar(p); f.update({(RAW,MAC)}); f.update(set()); self.assertFalse(Familiar(p).keys)
    def test_corrupt_not_partially_loaded(self):
        with TemporaryDirectory() as d:
            p=Path(d)/'f.json'; p.write_text(json.dumps([[RAW.hex(),MAC.hex()],['','bad']])); self.assertFalse(Familiar(p).keys)

class AssessmentTests(unittest.TestCase):
    def test_offline(self): self.assertIn('Bağlı ağ yok',assess(None,[],set(),set())[0])
    def test_open(self): self.assertIn('şifreleme yok',assess(C,[],set(),set())[0])
    def test_non_open(self): self.assertIn('doğrulanmadı',assess(Current(RAW,80,False,100,MAC),[],set(),set())[0])
    def test_new_bssid(self): self.assertIn('tanıdık olmayan',' '.join(assess(C,[ap(MAC,False)],{RAW},{(RAW,OTHER)})))
    def test_mixed(self): self.assertIn('hem açık hem korumalı',' '.join(assess(C,[ap(MAC,False),ap(OTHER,True)],{RAW},set())))
    def test_no_scan(self): self.assertIn('RF görünümü eksik',' '.join(assess(C,[],{RAW},set(),'error')))
    def test_familiar_not_authorized(self):
        s=' '.join(assess(C,[],set(),{(RAW,MAC)})); self.assertIn('onaylı değil',s); self.assertIn('kimlik kanıtı değildir',s)
    def test_report_redacts(self):
        s=report(assess(C,[ap(MAC,False)],{RAW},set()),None); self.assertNotIn(RAW.decode(),s); self.assertNotIn(MAC.hex(),s); self.assertNotIn(IP,s)

class EndpointTests(unittest.TestCase):
    def test_success(self):
        run=Mock(return_value=response()); self.assertEqual(endpoint(IP,HTTPS,run),Check('ok',204)); args=run.call_args.args[0]
        for flag in ('-k','--insecure','-L','--location'): self.assertNotIn(flag,args)
        self.assertEqual(args[1],'-q'); self.assertIn('--interface',args)
    def test_redirect(self): self.assertEqual(endpoint(IP,HTTP,Mock(return_value=response(0,'302|'+IP))),Check('unexpected',302))
    def test_wrong_ip(self): self.assertEqual(endpoint(IP,HTTPS,Mock(return_value=response(0,'204|10.0.0.2'))).status,'source')
    def test_bad_code(self): self.assertEqual(endpoint(IP,HTTPS,Mock(return_value=response(0,'999|'+IP))).status,'unavailable')
    def test_errors(self):
        for code,status in ((60,'certificate'),(35,'tls'),(6,'dns'),(45,'source'),(7,'unavailable')):
            with self.subTest(code=code): self.assertEqual(endpoint(IP,HTTPS,Mock(return_value=response(code))).status,status)
    def test_timeout(self): self.assertEqual(endpoint(IP,HTTPS,Mock(side_effect=subprocess.TimeoutExpired('curl',9))).status,'local')
    def test_invalid_ip(self):
        run=Mock(); self.assertEqual(endpoint('127.0.0.1',HTTPS,run).status,'source'); run.assert_not_called()
    def test_fixed_url(self):
        with self.assertRaises(ValueError): endpoint(IP,'https://example.org',Mock())
    def test_no_downgrade_cert(self):
        run=Mock(return_value=response(60)); lines=verify(IP,run,lambda:True,lambda:False); self.assertIn('Sertifika doğrulanamadı',lines[0]); self.assertEqual(run.call_count,1)
    def test_portal(self):
        run=Mock(side_effect=[response(7),response(0,'302|'+IP)]); self.assertIn('giriş ekranı',' '.join(verify(IP,run,lambda:True,lambda:False))); self.assertEqual(run.call_count,2)
    def test_cancel(self):
        run=Mock(); self.assertIsNone(verify(IP,run,lambda:True,lambda:True)); run.assert_not_called()
    def test_changed_connection(self):
        run=Mock(return_value=response()); same=Mock(side_effect=[True,False]); self.assertIsNone(verify(IP,run,same,lambda:False))
    def test_success_no_http(self):
        run=Mock(return_value=response()); verify(IP,run,lambda:True,lambda:False); self.assertEqual(run.call_count,1)

class WorkerSecurityTests(unittest.TestCase):
    def test_unapproved(self):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.wlan=Mock(); w.wlan.current.return_value=C
        w.security_check(connection_key(C)); w.wlan.ipv4.assert_not_called(); self.assertEqual(w.events.get()[0],'security_result')
    def test_changed_key(self):
        w=Worker(queue.Queue(),queue.Queue(),threading.Event()); w.wlan=Mock(); w.wlan.current.return_value=C; w.approved={RAW}
        w.security_check((RAW,OTHER,True)); w.wlan.ipv4.assert_not_called()


class PanelTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from tkinter import ttk
        from security_panel import SecurityPanel
        try: self.root=tk.Tk()
        except tk.TclError as e: self.skipTest(str(e))
        self.addCleanup(self.root.destroy)
        temp=TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.mb=Mock(); self.mb.askyesno.return_value=True; self.enqueue=Mock()
        self.panel=SecurityPanel(self.root,tk,ttk,self.mb,Mock(),Familiar(Path(temp.name)/'f.json'),self.enqueue,lambda:True)
        self.panel.update(C,[ap(MAC,False)],{RAW},None); self.panel.open()
    def test_explicit_check_and_pending(self):
        self.panel.check(); self.panel.check(); self.enqueue.assert_called_once_with('security_check',connection_key(C))
        self.panel.result(connection_key(C),('Test sonucu',)); self.assertFalse(self.panel.pending)
        self.assertIn('Test sonucu',self.panel.text.get('1.0','end'))
    def test_mark_does_not_authorize(self):
        self.panel.update(C,[],set(),None); self.panel.mark(); self.assertIn((RAW,MAC),self.panel.store.keys)
        self.assertFalse(self.panel.approved); self.panel.check(); self.enqueue.assert_not_called()
    def test_changed_network_discards_result(self):
        self.panel.update(Current(RAW,80,True,100,OTHER),[],{RAW},None)
        self.panel.result(connection_key(C),('Eski sonuç',)); self.assertIsNone(self.panel.active)

if __name__=='__main__': unittest.main()
