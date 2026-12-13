"""Opt-in local WLAN byte accounting; no network requests or routing changes."""
from dataclasses import dataclass
from datetime import datetime, timedelta, date
from pathlib import Path
from contextlib import closing
import calendar
import csv
import math
import sqlite3
import threading
import time

INTERVAL = 30
MAX_GAP = 90
RETENTION = 400
MAX_ROWS = 200_000
MAX_RATE = 10_000_000_000  # sanity ceiling bytes/second per direction

@dataclass(frozen=True)
class Sample:
    mono: float
    wall: float
    key: tuple
    counts: tuple


def delta(previous, current):
    if previous is None or current is None or previous.key != current.key:
        return None
    elapsed = current.mono - previous.mono
    if not math.isfinite(elapsed) or not 0 < elapsed <= MAX_GAP:
        return None
    if not all(math.isfinite(v) for v in (previous.wall,current.wall)) or abs((current.wall-previous.wall)-elapsed)>3:
        return None
    if datetime.fromtimestamp(previous.wall).astimezone().utcoffset() != datetime.fromtimestamp(current.wall).astimezone().utcoffset():
        return None
    if any(len(s.counts)!=2 or any(type(n) is not int or n<0 for n in s.counts) for s in (previous,current)):
        return None
    result=tuple(b-a for a,b in zip(previous.counts,current.counts))
    return result if all(0<=n<=MAX_RATE*elapsed for n in result) else None


def period_bounds(period, today):
    if period=='Bugün': start=today
    elif period=='Bu hafta': start=today-timedelta(days=today.weekday())
    elif period=='Bu ay': start=today.replace(day=1)
    elif period=='Bu yıl': start=today.replace(month=1,day=1)
    else: raise ValueError('Bilinmeyen dönem')
    return start.isoformat(),today.isoformat()


def projection(total, days, today):
    if days<3: return None
    return total/today.day*calendar.monthrange(today.year,today.month)[1]


def safe_cell(text):
    text=''.join(c if c.isprintable() else '�' for c in str(text))
    return "'"+text if text.lstrip().startswith(('=','+','-','@')) else text


def ssid_label(raw_hex):
    return ''.join(c if c.isprintable() else '�' for c in bytes.fromhex(raw_hex).decode('utf-8','replace'))

class UsageStore:
    def __init__(self,path): self.path=Path(path)
    def connect(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        con=sqlite3.connect(self.path,timeout=2)
        try:
            con.execute('''CREATE TABLE IF NOT EXISTS usage (
                day TEXT NOT NULL, hour INTEGER NOT NULL, guid TEXT NOT NULL,
                adapter TEXT NOT NULL, ssid TEXT NOT NULL, rx INTEGER NOT NULL,
                tx INTEGER NOT NULL, samples INTEGER NOT NULL,
                PRIMARY KEY(day,hour,guid,ssid))''')
            con.commit()
            return con
        except Exception:
            con.close(); raise
    def add(self, wall, guid, adapter, raw, rx, tx):
        local=datetime.fromtimestamp(wall)
        with closing(self.connect()) as con, con:
            con.execute('''INSERT INTO usage VALUES(?,?,?,?,?,?,?,1)
                ON CONFLICT(day,hour,guid,ssid) DO UPDATE SET
                adapter=excluded.adapter,rx=rx+excluded.rx,tx=tx+excluded.tx,samples=samples+1''',
                (local.date().isoformat(),local.hour,guid,adapter,raw.hex(),rx,tx))
    def prune(self, today):
        with closing(self.connect()) as con, con:
            con.execute('DELETE FROM usage WHERE day<?',((today-timedelta(days=RETENTION-1)).isoformat(),))
            excess=con.execute('SELECT count(*) FROM usage').fetchone()[0]-MAX_ROWS
            if excess>0:
                con.execute('DELETE FROM usage WHERE rowid IN (SELECT rowid FROM usage ORDER BY day,hour,rowid LIMIT ?)',(excess,))
    def report(self, period, today=None):
        today=today or date.today(); bounds=period_bounds(period,today)
        month=period_bounds('Bu ay',today)
        week=((today-timedelta(days=6)).isoformat(),today.isoformat())
        where=' WHERE day BETWEEN ? AND ?'
        with closing(self.connect()) as con, con:
            con.execute('BEGIN')
            totals=con.execute('SELECT coalesce(sum(rx),0),coalesce(sum(tx),0),count(DISTINCT day) FROM usage'+where,bounds).fetchone()
            rows=con.execute('SELECT guid,max(adapter),ssid,sum(rx),sum(tx),sum(samples) FROM usage'+where+' GROUP BY guid,ssid ORDER BY sum(rx)+sum(tx) DESC',bounds).fetchall()
            hourly=con.execute('SELECT hour,sum(rx)+sum(tx) FROM usage'+where+' GROUP BY hour ORDER BY hour',bounds).fetchall()
            daily=con.execute('SELECT day,sum(rx),sum(tx) FROM usage'+where+' GROUP BY day ORDER BY day',week).fetchall()
            monthly=con.execute('SELECT coalesce(sum(rx),0)+coalesce(sum(tx),0),count(DISTINCT day) FROM usage'+where,month).fetchone()
        return totals,rows,hourly,daily,monthly
    def export(self, path, period, today=None):
        bounds=period_bounds(period,today or date.today())
        if Path(path).resolve()==self.path.resolve(): raise ValueError('Veritabanının üzerine yazılamaz.')
        with closing(self.connect()) as con, open(path,'w',encoding='utf-8-sig',newline='') as f:
            writer=csv.writer(f,delimiter=';')
            writer.writerow(['Tarih','Saat','Adaptör GUID','Adaptör','SSID','SSID hex','Alınan bayt','Gönderilen bayt','Örnek'])
            for day,hour,guid,adapter,raw,rx,tx,n in con.execute('SELECT * FROM usage WHERE day BETWEEN ? AND ? ORDER BY day,hour,guid,ssid',bounds):
                writer.writerow([day,hour,safe_cell(guid),safe_cell(adapter),safe_cell(ssid_label(raw)),raw,rx,tx,n])
    def clear(self):
        with closing(self.connect()) as con, con:
            con.execute('DELETE FROM usage')

class UsageSampler(threading.Thread):
    """Independent read-only sampler; changes/uncertain intervals are not assigned."""
    def __init__(self, factory, store, app_stop):
        super().__init__(daemon=True)
        self.factory=factory; self.store=store; self.app_stop=app_stop
        self.halt=threading.Event(); self.lock=threading.Lock()
        self.previous={}; self.rx=0; self.tx=0; self.status='İlk örnek bekleniyor'; self.pruned=None
    def stopped(self): return self.halt.is_set() or self.app_stop.is_set()
    def snapshot(self):
        with self.lock: return self.rx,self.tx,self.status
    def set_status(self,status):
        with self.lock: self.status=status
    def collect(self):
        inventory=self.factory()
        try: devices=inventory.adapters()
        finally: inventory.close()
        active={d.guid:d for d in devices if d.state==1}
        self.previous={k:v for k,v in self.previous.items() if k in active}
        errors=0
        for guid,device in active.items():
            if self.stopped(): return
            wlan=None
            try:
                wlan=self.factory(guid)
                before=wlan.current(); counts=wlan.counters() if before else None
                after=wlan.current(); mono=time.monotonic(); wall=time.time()
                key=lambda c:(c.raw,c.bssid,c.is_open) if c else None
                if not before or key(before)!=key(after) or counts is None:
                    self.previous.pop(guid,None); continue
                sample=Sample(mono,wall,key(after),counts)
                change=delta(self.previous.get(guid),sample)
                self.previous[guid]=sample
                if change is not None and not self.stopped():
                    self.store.add(wall,guid,device.description,after.raw,*change)
                    with self.lock: self.rx+=change[0]; self.tx+=change[1]
            except (OSError,RuntimeError,ValueError,sqlite3.Error) as exc:
                self.previous.pop(guid,None); errors+=1
            finally:
                if wlan: wlan.close()
        self.set_status(f'Bağlı adaptör: {len(active)} | Okuma/yazma hatası: {errors}')
    def run(self):
        while not self.stopped():
            start=time.monotonic()
            try:
                today=date.today()
                if self.pruned!=today:
                    self.store.prune(today); self.pruned=today
                self.collect()
            except Exception as exc:
                self.previous.clear(); self.set_status('Ölçüm hatası: '+type(exc).__name__)
            self.halt.wait(max(1,INTERVAL-(time.monotonic()-start)))
        self.previous.clear(); self.set_status('Durduruldu')
