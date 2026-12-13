import http.client
import json
import time
import unittest
from mobile_control import Session, MobileServer, valid_action, TTL
from mobile_panel import dispatch

class SessionTests(unittest.TestCase):
    def setUp(self):
        self.now=100.; self.s=Session(True,lambda:self.now)
    def test_random_key(self):
        self.assertNotEqual(self.s.token,Session().token); self.assertGreaterEqual(len(self.s.token),43)
    def test_auth(self):
        self.assertTrue(self.s.authorized('Bearer '+self.s.token)); self.assertFalse(self.s.authorized('Bearer wrong')); self.assertFalse(self.s.authorized(None)); self.assertFalse(self.s.authorized('Bearer é'))
    def test_expiration(self):
        self.now+=TTL; self.assertFalse(self.s.authorized('Bearer '+self.s.token)); self.assertEqual(self.s.submit({'action':'pause','value':None}),403)
    def test_revoke_pending(self):
        self.s.submit({'action':'pause','value':None}); self.s.revoke(); self.assertIsNone(self.s.take()); self.assertFalse(self.s.active())
    def test_read_only(self):
        self.assertEqual(Session().submit({'action':'pause','value':None}),403)
    def test_command_allowlist(self):
        for data in (None,[],{}, {'action':'shell','value':'cmd'}, {'action':'profile','value':'bad'}, {'action':'cancel','value':True}, {'action':'pause','value':None,'extra':1}): self.assertFalse(valid_action(data))
        self.assertTrue(valid_action({'action':'profile','value':'Oyun'})); self.assertTrue(valid_action({'action':'pause','value':None}))
    def test_queue_and_rate(self):
        self.assertEqual(self.s.submit({'action':'profile','value':'Oyun'}),202)
        self.assertEqual(self.s.submit({'action':'pause','value':None}),429)
        self.assertEqual(self.s.take(),('profile','Oyun')); self.assertIsNone(self.s.take())
        self.assertEqual(self.s.submit({'action':'pause','value':None}),429)
        self.now+=2; self.assertEqual(self.s.submit({'action':'pause','value':None}),202)
    def test_queue_expiry(self):
        self.s.submit({'action':'pause','value':None}); self.now+=11; self.assertIsNone(self.s.take()); self.assertIn('zaman aşımı',self.s.snapshot()['action_result'])
    def test_state_copy(self):
        d={'network':'Test'}; self.s.publish(d); d['network']='Other'; self.assertEqual(self.s.snapshot()['network'],'Test'); self.assertNotIn('token',self.s.snapshot())
    def test_result(self):
        self.s.complete('ok'); self.assertEqual(self.s.snapshot()['action_result'],'ok')

class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.server=MobileServer(True,0); self.addCleanup(self.cleanup)
    def cleanup(self):
        self.server.close(); self.server.thread.join(3)
    def call(self,path='/',method='GET',auth=True,body=None,headers=None):
        h={} if not auth else {'Authorization':'Bearer '+self.server.session.token}
        if body is not None: h['Content-Type']='application/json'
        h.update(headers or {})
        c=http.client.HTTPConnection('127.0.0.1',self.server.port,timeout=3)
        try:
            c.request(method,path,body=body,headers=h); r=c.getresponse(); return r.status,dict(r.getheaders()),r.read()
        finally: c.close()
    def test_loopback(self): self.assertEqual(self.server.http.server_address[0],'127.0.0.1')
    def test_static(self):
        for p in ('/','/style.css','/app.js'):
            code,h,body=self.call(p,auth=False); self.assertEqual(code,200); self.assertEqual(h['Cache-Control'],'no-store'); self.assertIn("frame-ancestors 'none'",h['Content-Security-Policy']); self.assertNotIn(self.server.session.token.encode(),body)
    def test_status_unauth(self): self.assertEqual(self.call('/api/status',auth=False)[0],401)
    def test_status_authenticated(self):
        self.server.session.publish({'network':'<script>bad</script>'}); code,h,data=self.call('/api/status'); self.assertEqual(code,200); self.assertEqual(json.loads(data)['network'],'<script>bad</script>'); self.assertNotIn('Access-Control-Allow-Origin',h)
    def test_bad_host(self): self.assertEqual(self.call('/api/status',headers={'Host':'evil.example'})[0],403)
    def test_tailnet_host(self): self.assertEqual(self.call('/api/status',headers={'Host':'pc.example.ts.net'})[0],200)
    def test_cross_site(self): self.assertEqual(self.call('/api/status',headers={'Sec-Fetch-Site':'cross-site'})[0],403)
    def test_no_url_token(self): self.assertEqual(self.call('/api/status?token='+self.server.session.token,auth=False)[0],404)
    def test_action_requires_auth(self): self.assertEqual(self.call('/api/action','POST',False,'{"action":"pause","value":null}')[0],401)
    def test_action(self):
        self.assertEqual(self.call('/api/action','POST',True,'{"action":"profile","value":"Oyun"}')[0],202); self.assertEqual(self.server.session.take(),('profile','Oyun'))
    def test_unknown_action(self): self.assertEqual(self.call('/api/action','POST',True,'{"action":"exec","value":"cmd"}')[0],400)
    def test_large_body(self): self.assertEqual(self.call('/api/action','POST',True,'x'*513)[0],400)
    def test_content_type(self): self.assertEqual(self.call('/api/action','POST',True,'{}',{'Content-Type':'text/plain'})[0],400)
    def test_repeated_rejections_leave_queue_empty(self):
        for _ in range(10):
            code, _, body = self.call('/api/action', 'POST', True,
                                      '{"action":"pause","value":null}', {'Content-Type':'text/plain'})
            self.assertEqual(code, 400)
            self.assertIn('error', json.loads(body))
        self.assertIsNone(self.server.session.take())
    def test_invalid_json(self): self.assertEqual(self.call('/api/action','POST',True,'{')[0],400)
    def test_read_only_api(self):
        self.server.session.control=False; self.assertEqual(self.call('/api/action','POST',True,'{"action":"pause","value":null}')[0],403)
    def test_stop(self):
        self.server.close(); self.server.thread.join(3); self.assertFalse(self.server.thread.is_alive()); self.assertFalse(self.server.session.active())

class DispatchTests(unittest.TestCase):
    def run_action(self,action,blocked=False,busy=False):
        calls=[]; result=dispatch(action,blocked=blocked,busy=busy,choose=lambda v:calls.append(v),pause=lambda:calls.append('pause'),cancel=lambda:calls.append('cancel')); return calls,result
    def test_profile(self): self.assertEqual(self.run_action(('profile','Yazılım'))[0],['Yazılım'])
    def test_pause(self): self.assertEqual(self.run_action(('pause',None))[0],['pause'])
    def test_busy_blocks_profile(self): self.assertEqual(self.run_action(('profile','Oyun'),busy=True)[0],[])
    def test_blocked_cancel(self): self.assertEqual(self.run_action(('cancel',None),blocked=True,busy=True)[0],[])
    def test_busy_cancel(self): self.assertEqual(self.run_action(('cancel',None),busy=True)[0],['cancel'])
    def test_idle_cancel(self): self.assertEqual(self.run_action(('cancel',None))[0],[])

class PanelTests(unittest.TestCase):
    def test_tk_panel_lifecycle(self):
        import tkinter as tk
        from tkinter import ttk
        from unittest.mock import patch
        from mobile_panel import MobilePanel
        try: root=tk.Tk()
        except tk.TclError: self.skipTest('No display')
        root.withdraw()
        panel=MobilePanel(root,tk,ttk,None)
        try:
            panel.open(); root.update_idletasks(); self.assertTrue(panel.window.winfo_exists())
            panel.server=MobileServer(False,0); panel.render(); self.assertEqual(panel.key.get(),panel.server.session.token)
            panel.window.destroy(); panel.close(); self.assertIsNone(panel.server)
        finally: panel.close(); root.destroy()

    def test_tk_panel_dispatch(self):
        import tkinter as tk
        from tkinter import ttk
        from mobile_panel import MobilePanel
        try: root=tk.Tk()
        except tk.TclError: self.skipTest('No display')
        root.withdraw(); panel=MobilePanel(root,tk,ttk,None)
        try:
            panel.server=MobileServer(True,0)
            session=panel.server.session; self.assertEqual(session.submit({'action':'pause','value':None}),202)
            calls=[]; panel.tick({'network':'Test'},lambda action:(calls.append(action) or 'ok'))
            self.assertEqual(calls,[('pause',None)]); self.assertEqual(session.snapshot()['action_result'],'ok')
        finally: panel.close(); root.destroy()

if __name__=='__main__': unittest.main()
