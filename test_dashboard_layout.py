import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from types import SimpleNamespace
import tkinter as tk
from tkinter import ttk
from dashboard_layout import DashboardLayout, configure_theme, status_style
import wifipilot
from test_network_view import fixture


class StatusTests(unittest.TestCase):
    def test_priority(self):
        self.assertEqual(status_style(True,True,True,True),'Error.TLabel')
        for flags in ((False,True,False,False),(False,False,True,False),(False,False,False,True)):
            self.assertEqual(status_style(*flags),'Warning.TLabel')
        self.assertEqual(status_style(False,False,False,False),'Status.TLabel')


class LayoutTests(unittest.TestCase):
    def setUp(self):
        try: self.root=tk.Tk()
        except tk.TclError as exc: self.skipTest(str(exc))
        self.addCleanup(self.root.destroy)
        self.root.geometry('980x720')
        configure_theme(self.root,ttk)
    def test_tabs(self):
        layout=DashboardLayout(self.root,ttk)
        self.assertEqual([layout.notebook.tab(p,'text') for p in layout.notebook.tabs()],['Ağlar','Tanılama ve araçlar','Olay günlüğü'])
    def test_global_controls_visible(self):
        layout=DashboardLayout(self.root,ttk)
        btn=ttk.Button(layout.actions,text='Testi iptal et'); btn.pack()
        footer=ttk.Label(layout.footer,text='Durum'); footer.pack()
        for page in layout.notebook.tabs():
            layout.notebook.select(page); self.root.update()
            self.assertTrue(btn.winfo_ismapped()); self.assertTrue(footer.winfo_ismapped())
    def test_theme(self):
        style=ttk.Style(self.root)
        self.assertEqual(style.lookup('CardValue.TLabel','foreground'),'#79ded1')
        self.assertNotEqual(style.lookup('TButton','background',('active',)),style.lookup('TButton','background'))
    def test_full_gui_mocked(self):
        # Test the real GUI construction and event dispatch without Windows APIs or internet.
        root=self.root; errors=[]; states=[]; worker=Mock(); tray=Mock()
        def make_worker(commands,events,*args):
            worker.commands=commands; worker.events=events
            events.put(('snapshot',fixture())); events.put(('busy',True)); events.put(('log','Test olayı'))
            return worker
        def descendants(widget):
            yield widget
            for child in widget.winfo_children(): yield from descendants(child)
        def inspect():
            try:
                root.geometry('980x720'); root.update_idletasks()
                widgets=list(descendants(root)); notebook=next(w for w in widgets if isinstance(w,ttk.Notebook))
                cancel=next(w for w in widgets if isinstance(w,ttk.Button) and w.cget('text')=='Testi iptal et')
                scan=next(w for w in widgets if isinstance(w,ttk.Button) and w.cget('text')=='Şimdi tara')
                tree=next(w for w in widgets if isinstance(w,ttk.Treeview))
                states.append((len(tree.get_children()),str(scan.cget('state')),str(cancel.cget('state'))))
                for title in ('Şimdi tara','Ağları karşılaştır','Seçili ağı onayla','Onayı kaldır','Mevcut ağı ölç'):
                    button=next(w for w in widgets if isinstance(w,ttk.Button) and w.cget('text')==title)
                    self.assertTrue(button.winfo_ismapped(),title)
                    self.assertGreaterEqual(button.winfo_width(),button.winfo_reqwidth()-3,title)
                for page in notebook.tabs():
                    notebook.select(page); root.update_idletasks(); states.append(bool(cancel.winfo_ismapped()))
                notebook.select(notebook.tabs()[1])
                # TabChanged is a queued Tk event. Flush it before measuring the new page.
                root.update()
                for title in ('Bağlantı performansı', 'CSV geçmişi', 'Sürüm merkezi', 'Adaptör yetenekleri'):
                    button = next(w for w in widgets if isinstance(w, ttk.Button) and w.cget('text') == title)
                    self.assertTrue(button.winfo_ismapped(), title)
                    self.assertGreaterEqual(button.winfo_width(), button.winfo_reqwidth()-3, title)
                    if title == 'Bağlantı performansı':
                        button.invoke()
                        root.update_idletasks()
                        self.assertTrue(any(isinstance(w, tk.Toplevel) and title in w.title()
                                            for w in root.winfo_children()))
                log=next(w for w in widgets if isinstance(w,tk.Text)); states.append('Test olayı' in log.get('1.0','end'))
                worker.events.put(('busy',False)); notebook.select(notebook.tabs()[0]); root.after(350,inspect_after)
            except Exception as exc: errors.append(exc); root.quit()
        def inspect_after():
            try:
                widgets=list(descendants(root)); scan=next(w for w in widgets if isinstance(w,ttk.Button) and w.cget('text')=='Şimdi tara')
                states.append(str(scan.cget('state'))); scan.invoke(); states.append(worker.commands.get_nowait())
            except Exception as exc: errors.append(exc)
            finally: root.quit()
        def crash(exc,tb): errors.append(exc); root.quit()
        with tempfile.TemporaryDirectory() as d, patch.object(wifipilot,'os',SimpleNamespace(name='nt')), patch.object(wifipilot,'settings_path',return_value=Path(d)/'approved.json'), patch.object(wifipilot,'load_approved',return_value={b'Starbucks'}), patch.object(wifipilot,'Worker',side_effect=make_worker), patch('tray.Tray',return_value=tray), patch('auto_update.check',return_value=None), patch('tkinter.Tk',return_value=root), patch('runtime_support.report_crash',side_effect=crash):
            def schedule_inspection():
                # Count from widget creation, not module loading on a cold start.
                if any(isinstance(w,ttk.Notebook) for w in descendants(root)):
                    root.after(350,inspect)
                else:
                    root.after(20,schedule_inspection)
            root.after_idle(schedule_inspection)
            timeout=root.after(6000,root.quit)
            wifipilot.gui(); root.after_cancel(timeout)
            # quit() leaves Tk callbacks pending until this test destroys the root.
            for callback in root.tk.splitlist(root.tk.call('after', 'info')):
                root.after_cancel(callback)
        self.assertFalse(errors,errors)
        self.assertEqual(states,[(3,'disabled','normal'),True,True,True,True,'normal',('scan',None)])

if __name__=='__main__': unittest.main()
