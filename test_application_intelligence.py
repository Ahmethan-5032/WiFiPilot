import ctypes as C
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from application_intelligence import *
from application_panel import ApplicationPanel

class RuleTests(unittest.TestCase):
    def test_defaults(self): self.assertEqual(len(parse_rules(DEFAULT_TEXT)),18)
    def test_exact_case_and_dedup(self):
        rows=match_rules(['CODE.EXE','code.exe','mycode.exe','Code.exe.bak'],parse_rules(DEFAULT_TEXT))
        self.assertEqual(rows,(Rule('code.exe','Yazılım',60),))
    def test_priority(self): self.assertEqual(recommend(match_rules(['steam.exe','code.exe','cs2.exe'],parse_rules(DEFAULT_TEXT))),'Oyun')
    def test_launcher_not_download(self): self.assertEqual(recommend(match_rules(['steam.exe'],parse_rules(DEFAULT_TEXT))),'Dengeli')
    def test_conflict(self): self.assertIsNone(recommend(parse_rules('a.exe;Oyun;80\nb.exe;Video;80')))
    def test_same_priority_same_mode(self): self.assertEqual(recommend(parse_rules('a.exe;Oyun;80\nb.exe;Oyun;80')),'Oyun')
    def test_empty(self): self.assertIsNone(recommend(()))
    def test_invalid(self):
        for line in ('a.exe;foo;1','a.exe;Oyun;101','a.exe;Oyun;-1','x*.exe;Oyun;1','C:\\a.exe;Oyun;1','a.exe;Oyun;1\nA.EXE;Video;2','a.exe;Oyun;abc'):
            with self.subTest(line=line), self.assertRaises(ValueError): parse_rules(line)
    def test_bounds(self):
        with self.assertRaises(ValueError): parse_rules('\n'.join(f'a{i}.exe;Oyun;1' for i in range(129)))
        with self.assertRaises(ValueError): parse_rules('#'*32769)
    def test_save_load(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'rules.txt'; text='game.exe;Özel;100'; save_rules(p,text); self.assertEqual(load_rules(p),(text,False))
            with self.assertRaises(ValueError): save_rules(p,'invalid')
            self.assertEqual(p.read_text(),text)
    def test_corrupt(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'rules.txt'; self.assertEqual(load_rules(p),(DEFAULT_TEXT,False)); p.write_bytes(b'\xff'); self.assertEqual(load_rules(p),(DEFAULT_TEXT,True))
    def test_native_layout(self):
        self.assertEqual(ProcessEntry.szExeFile.offset,44 if C.sizeof(C.c_void_p)==8 else 36)
        self.assertEqual(C.sizeof(ProcessEntry),568 if C.sizeof(C.c_void_p)==8 else 556)
    def test_native_mock(self):
        api=Mock(); api.CreateToolhelp32Snapshot.return_value=123
        def session(pid,out): out._obj.value=8 if pid!=55 else 9; return 1
        api.ProcessIdToSessionId.side_effect=session
        def fill(out,pid,name):
            out._obj.th32ProcessID=pid; out._obj.szExeFile[:]=[ord(c) for c in name]+[0]*(260-len(name)); return 1
        api.Process32FirstW.side_effect=lambda h,out:fill(out,44,'Code.exe')
        api.Process32NextW.side_effect=[1,0]
        def next_(h,out):
            if api.Process32NextW.call_count==1:return fill(out,55,'other.exe')
            return 0
        api.Process32NextW.side_effect=next_
        with patch.object(C,'WinDLL',return_value=api,create=True),patch.object(C,'get_last_error',return_value=18,create=True),patch('application_intelligence.os.getpid',return_value=33):
            self.assertEqual(process_names(),{'Code.exe'})
        api.CloseHandle.assert_called_once_with(123)

class PanelTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from tkinter import ttk, messagebox
        try: self.root=tk.Tk()
        except tk.TclError as exc: self.skipTest(str(exc))
        self.addCleanup(self.root.destroy)
        d=tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        self.scan=Mock(return_value=['code.exe']); self.apply=Mock(); self.allowed=Mock(return_value=True)
        self.panel=ApplicationPanel(self.root,tk,ttk,messagebox,Path(d.name)/'rules.txt',self.apply,self.allowed,self.scan)
    def test_opt_in(self):
        self.scan.assert_not_called(); self.panel.enabled.set(True); self.panel.toggle(); self.assertEqual(self.panel.suggestion,'Yazılım'); self.apply.assert_not_called()
        self.panel.enabled.set(False); self.panel.toggle(); self.assertIsNone(self.panel.timer); self.assertIsNone(self.panel.suggestion)
    def test_manual_apply_and_busy(self):
        self.panel.enabled.set(True); self.panel.toggle(); self.allowed.return_value=False; self.panel.apply_current(); self.apply.assert_not_called()
        self.allowed.return_value=True; self.panel.apply_current(); self.apply.assert_called_once_with('Yazılım')
    def test_stale(self):
        self.panel.enabled.set(True); self.panel.toggle(); self.scan.return_value=['cs2.exe']; self.panel.apply_current(); self.apply.assert_not_called(); self.assertEqual(self.panel.suggestion,'Oyun')
    def test_error(self):
        self.panel.enabled.set(True); self.scan.side_effect=OSError(); self.panel.toggle(); self.assertIsNone(self.panel.suggestion); self.assertEqual(str(self.panel.button.cget('state')),'disabled')
    def test_close(self):
        self.panel.enabled.set(True); self.panel.toggle(); self.panel.close(); self.assertIsNone(self.panel.timer); self.assertFalse(self.panel.exists())
