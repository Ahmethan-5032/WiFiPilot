"""Session-only loopback dashboard; remote access requires an external HTTPS proxy.
HTTP threads never call Tk, WLAN or worker commands directly.
"""
import json
import re
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from connection_profiles import MODES

PORT = 8765
TTL = 7200
MAX_BODY = 512
HOST = re.compile(r'(?:localhost|127\.0\.0\.1)(?::[0-9]{1,5})?|[a-z0-9](?:[a-z0-9.-]{0,250}[a-z0-9])?\.ts\.net(?::[0-9]{1,5})?', re.I)

HTML = '''<!doctype html><html lang="tr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>WiFiPilot Mobil</title><link rel="stylesheet" href="/style.css"><script defer src="/app.js"></script></head><body><main><header>WIFIPILOT <small>3.0 / MOBİL</small></header><h1>Bağlantı merkezi</h1><p>Bilgisayarındaki WiFiPilot oturumu.</p><form id="login"><label for="token">Masaüstündeki oturum anahtarı</label><input id="token" type="password" autocomplete="off" autocapitalize="none" spellcheck="false" required><button>Bağlan</button></form><p id="message" role="status"></p><section id="dashboard" hidden><div class="card"><small>Bağlantı</small><h2 id="network">—</h2><p id="status"></p></div><div class="grid"><div class="card"><small>Sinyal</small><strong id="signal">—</strong></div><div class="card"><small>Fiziksel link</small><strong id="link">—</strong></div><div class="card"><small>Son hız testi</small><strong id="speed">—</strong></div><div class="card"><small>Son HTTPS gecikmesi</small><strong id="delay">—</strong></div></div><div class="card"><p id="budget"></p><p id="traffic"></p><p id="age"></p><p id="health"></p><p id="automatic"></p></div><div class="card"><label for="profile">Bağlantı profili</label><select id="profile"></select><button id="apply" type="button">Profili uygula</button><button id="pause" type="button">30 dk duraklat</button><button id="cancel" type="button">Testi iptal et</button><p>Kontrol yetkisi masaüstünden açılır. Profil seçimi uygulamanın sonraki otomatik ağ kararlarını etkileyebilir.</p></div><button id="logout" type="button">Oturumu kapat</button></section></main></body></html>'''
CSS = '''*{box-sizing:border-box}body{margin:0;background:#101722;color:#e8eef5;font:16px system-ui,sans-serif}main{max-width:640px;margin:auto;padding:22px}header{font-weight:800;letter-spacing:2px;color:#79ded1}small{font-size:12px;color:#a9b9cc}header small{float:right}h1{font-size:28px;margin-bottom:4px}h2{overflow-wrap:anywhere}p{color:#b9c7d6;overflow-wrap:anywhere}.card{background:#192534;border:1px solid #34485b;border-radius:14px;padding:16px;margin:10px 0}.grid{display:grid;grid-template-columns:1fr 1fr;gap:10px}.grid .card{margin:0}strong{display:block;font-size:21px;color:#79ded1;margin-top:8px}label{display:block;margin:10px 0}input,select,button{width:100%;font:inherit;padding:13px;border-radius:8px;border:1px solid #405267;background:#26394c;color:#fff;margin:5px 0}button{background:#17685f;cursor:pointer}button:disabled,select:disabled{opacity:.45}#message{min-height:22px}[hidden]{display:none!important}'''
JS = '''"use strict";const $=id=>document.getElementById(id);let token='',timer=null,working=false;const say=s=>{$('message').textContent=s};function clear(){token='';clearTimeout(timer);$('token').value='';$('dashboard').hidden=true;$('login').hidden=false}async function call(path,body){const opt={headers:{Authorization:'Bearer '+token},cache:'no-store',redirect:'error'};if(body){opt.method='POST';opt.headers['Content-Type']='application/json';opt.body=JSON.stringify(body)}const r=await fetch(path,opt);if(r.status===401){clear();throw Error('Oturum geçersiz veya süresi doldu.')}const data=await r.json();if(!r.ok)throw Error(data.error||'İstek reddedildi.');return data}function render(d){for(const k of ['network','status','signal','link','speed','delay','budget','traffic','age','health','automatic'])$(k).textContent=d[k]??'—';const p=$('profile');if(!p.options.length){for(const v of d.modes){const o=document.createElement('option');o.value=v;o.textContent=v;p.append(o)}p.value=d.profile}if(!p.matches(':focus')&&!working&&p.dataset.dirty!=='1')p.value=d.profile;p.disabled=!d.control||!d.ready;$('apply').disabled=p.disabled;$('pause').disabled=p.disabled;$('cancel').disabled=!d.control||!d.busy;if(d.action_result)say(d.action_result)}async function refresh(){if(!token)return;try{render(await call('/api/status'));$('dashboard').hidden=false;$('login').hidden=true}catch(e){say(e.message)}finally{if(token)timer=setTimeout(refresh,3000)}}$('login').addEventListener('submit',e=>{e.preventDefault();clearTimeout(timer);token=$('token').value.trim();$('token').value='';refresh()});$('logout').onclick=()=>{clear();say('Oturum bu tarayıcıda kapatıldı.')};$('profile').onchange=()=>{$('profile').dataset.dirty='1'};async function action(name,value){if(working||!token)return;working=true;try{await call('/api/action',{action:name,value:value});$('profile').dataset.dirty='0';say('İstek masaüstü kuyruğuna alındı.')}catch(e){say(e.message)}finally{working=false}}$('apply').onclick=()=>{if(confirm('Profil değişsin mi?'))action('profile',$('profile').value)};$('pause').onclick=()=>action('pause',null);$('cancel').onclick=()=>action('cancel',null);'''
ASSETS = {'/': ('text/html; charset=utf-8', HTML), '/style.css': ('text/css; charset=utf-8', CSS), '/app.js': ('text/javascript; charset=utf-8', JS)}


def valid_action(data):
    if not isinstance(data, dict) or set(data) != {'action', 'value'}: return False
    name, value = data['action'], data['value']
    return (name == 'profile' and isinstance(value, str) and value in MODES) or (name in ('pause', 'cancel') and value is None)


class Session:
    def __init__(self, control=False, clock=time.monotonic):
        self.token = secrets.token_urlsafe(32)
        self.clock = clock
        self.deadline = clock() + TTL
        self.control = bool(control)
        self.lock = threading.Lock()
        self.closed = False
        self.state = {'network':'—','status':'Masaüstü verisi bekleniyor','ready':False,'busy':False,'profile':'Dengeli'}
        self.pending = None
        self.result = ''
        self.last_action = -float('inf')

    def active(self):
        return not self.closed and self.clock() < self.deadline

    def authorized(self, header):
        with self.lock:
            return self.active() and isinstance(header, str) and header.isascii() and secrets.compare_digest(header, 'Bearer '+self.token)

    def publish(self, state):
        with self.lock: self.state = dict(state)

    def snapshot(self):
        with self.lock:
            return dict(self.state, modes=list(MODES), control=self.control, action_result=self.result)

    def submit(self, data):
        with self.lock:
            if not self.active() or not self.control: return 403
            if not valid_action(data): return 400
            if self.pending is not None or self.clock()-self.last_action < 2: return 429
            self.pending = (self.clock(), data['action'], data['value'])
            self.last_action = self.clock(); self.result = ''
            return 202

    def take(self):
        with self.lock:
            pending, self.pending = self.pending, None
            if not self.active() or pending is None: return None
            if self.clock()-pending[0] > 10:
                self.result = 'İstek zaman aşımına uğradı.'; return None
            return pending[1:]

    def complete(self, result):
        with self.lock: self.result = result

    def revoke(self):
        with self.lock: self.closed = True; self.pending = None


class LocalServer(HTTPServer):
    allow_reuse_address = False
    request_queue_size = 8
    def get_request(self):
        sock, address = super().get_request(); sock.settimeout(2); return sock,address


class Handler(BaseHTTPRequestHandler):
    server_version = 'WiFiPilot'
    sys_version = ''
    def log_message(self,*args): pass
    def reply(self, code, kind, data):
        if isinstance(data,str): data=data.encode('utf-8')
        self.send_response(code)
        for k,v in {'Content-Type':kind,'Content-Length':str(len(data)), 'Cache-Control':'no-store', 'Pragma':'no-cache', 'X-Content-Type-Options':'nosniff', 'Referrer-Policy':'no-referrer','X-Frame-Options':'DENY','Content-Security-Policy':"default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",'Connection':'close'}.items(): self.send_header(k,v)
        self.end_headers(); self.wfile.write(data); self.close_connection=True
        if self.command == 'POST' and code >= 400:
            # On Windows a close with an unread request body can reset the
            # connection before the client receives the rejection. Finish
            # writing first, then discard at most one small pending chunk.
            try:
                self.connection.shutdown(socket.SHUT_WR)
                self.connection.settimeout(0.1)
                self.connection.recv(MAX_BODY + 1)
            except OSError:
                pass
    def json(self, code, data): self.reply(code,'application/json; charset=utf-8',json.dumps(data,ensure_ascii=False,allow_nan=False))
    def allowed_host(self):
        host=self.headers.get('Host','')
        return len(self.headers.get_all('Host',[]))==1 and bool(HOST.fullmatch(host)) and self.headers.get('Sec-Fetch-Site','') not in ('cross-site','same-site')
    def authenticate(self):
        if not self.allowed_host(): self.json(403,{'error':'İstek kaynağı reddedildi.'}); return False
        if len(self.headers.get_all('Authorization',[]))!=1 or not self.server.session.authorized(self.headers.get('Authorization')):
            self.json(401,{'error':'Oturum anahtarı gerekli.'}); return False
        return True
    def do_GET(self):
        if not self.allowed_host(): return self.json(403,{'error':'İstek kaynağı reddedildi.'})
        if self.path in ASSETS: return self.reply(200,*ASSETS[self.path])
        if self.path!='/api/status': return self.json(404,{'error':'Bulunamadı.'})
        if self.authenticate(): self.json(200,self.server.session.snapshot())
    def do_POST(self):
        if self.path!='/api/action': return self.json(404,{'error':'Bulunamadı.'})
        if not self.authenticate(): return
        if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length',[]))!=1 or self.headers.get('Content-Type')!='application/json': return self.json(400,{'error':'Geçersiz istek.'})
        length=self.headers.get('Content-Length','')
        if not length.isascii() or not length.isdigit() or len(length)>3 or not 1<=int(length)<=MAX_BODY: return self.json(400,{'error':'Geçersiz istek boyutu.'})
        try: data=json.loads(self.rfile.read(int(length)))
        except (ValueError,UnicodeError,OSError): return self.json(400,{'error':'Geçersiz JSON.'})
        code=self.server.session.submit(data)
        self.json(code,{'accepted':True} if code==202 else {'error':{400:'Geçersiz komut.',403:'Kontrol izni kapalı.',429:'Bekleyen komut var veya çok sık istek.'}[code]})


class MobileServer:
    def __init__(self, control=False, port=PORT):
        self.session=Session(control)
        self.http=LocalServer(('127.0.0.1',port),Handler)
        self.http.session=self.session
        self.http.timeout=.25
        self.stopped=threading.Event()
        self.thread=threading.Thread(target=self.run,name='WiFiPilotMobile',daemon=True)
        self.thread.start()
    @property
    def port(self): return self.http.server_address[1]
    def run(self):
        try:
            while not self.stopped.is_set() and self.session.active(): self.http.handle_request()
        finally:
            self.session.revoke(); self.http.server_close()
    def close(self):
        self.session.revoke(); self.stopped.set(); self.thread.join(timeout=.35)
