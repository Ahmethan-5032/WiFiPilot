"""Opt-in bounded downlink/uplink load diagnostic, not a calibrated capacity test."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import math
import os
import subprocess
import threading
import time
from latency_intelligence import summarize_echo

TARGET = '1.1.1.1'
BASELINE_COUNT = 8
BLOCK_BYTES = 5_000_000
MAX_REQUESTS = 4
MAX_PROBES = 24
RESERVE_MB = 48  # two existing 24 MB reservations, 40 MB payload ceiling
DOWNLOAD = 'https://speed.cloudflare.com/__down?bytes='
UPLOAD = 'https://speed.cloudflare.com/__up'

@dataclass(frozen=True)
class Transfer:
    size: int
    seconds: float
    @property
    def mbps(self): return self.size * 8 / self.seconds / 1_000_000


def parse_transfer(output, returncode, ip, direction, expected=BLOCK_BYTES):
    try:
        code, down, up, elapsed, local = output.strip().split('|')
        code, down, up, elapsed = int(code), int(down), int(up), float(elapsed)
        if returncode or local != ip or not 200 <= code < 300: return None
        if not math.isfinite(elapsed) or elapsed < .01: return None
        if direction == 'down' and code == 200 and down == expected and up == 0: return Transfer(down,elapsed)
        if direction == 'up' and up == expected and 0 <= down <= 65536: return Transfer(up,elapsed)
    except (ValueError, AttributeError, OverflowError): pass
    return None


def transfer(ip, direction, run=subprocess.run):
    if direction not in ('down','up'): raise ValueError('Invalid direction')
    # No redirects, proxy, credentials, config file or certificate bypass.
    args=['curl.exe','-q','-4','--interface',ip,'--noproxy','*','--silent','--show-error',
          '--connect-timeout','4','--max-time','10','--output','NUL',
          '--write-out','%{http_code}|%{size_download}|%{size_upload}|%{time_total}|%{local_ip}',
          '--header','Cache-Control: no-cache','--header','Accept-Encoding: identity']
    body=None
    if direction == 'down':
        args += ['--max-filesize',str(BLOCK_BYTES),DOWNLOAD+str(BLOCK_BYTES)]
    else:
        body=os.urandom(BLOCK_BYTES)
        args += ['--max-filesize','65536','--header','Content-Type: application/octet-stream',
                 '--header','Expect:','--data-binary','@-',UPLOAD]
    try:
        r=run(args,input=body,capture_output=True,timeout=12,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        return parse_transfer(r.stdout.decode('ascii',errors='replace'),r.returncode,ip,direction)
    except (OSError,subprocess.TimeoutExpired): return None

@dataclass(frozen=True)
class Phase:
    stats: object
    transfers: tuple
    @property
    def mbps(self):
        return sum(t.size for t in self.transfers)*8/sum(t.seconds for t in self.transfers)/1e6 if self.transfers else None


def loaded_phase(sample, send, cancel, same, clock=time.monotonic, max_requests=MAX_REQUESTS, max_probes=MAX_PROBES):
    """Count echoes fully overlapping successful transfer calls, never gaps.

    Call windows include setup/response overhead; they do not establish saturation.
    The load thread never calls WLAN APIs. Each curl call is bounded.
    """
    if cancel.is_set() or not same(): return None
    halt=threading.Event()
    def load():
        windows=[]
        for _ in range(max_requests):
            if halt.is_set() or cancel.is_set(): break
            start=clock(); result=send(); end=clock()
            if result is None: break
            windows.append((start,end,result))
        return windows
    echoes=[]
    with ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(load)
        try:
            for _ in range(max_probes):
                if future.done() or cancel.is_set() or not same(): break
                start=clock(); reply=sample(); end=clock()
                echoes.append((start,end,reply))
                if cancel.wait(.2): break
        finally:
            halt.set()
        windows=future.result()
    if cancel.is_set() or not same(): return None
    matched=[r for start,end,r in echoes if any(a<=start<=end<=b for a,b,_ in windows)]
    return Phase(summarize_echo(matched),tuple(t for _,_,t in windows))


def assess(base, loaded):
    """Local indicative rating; decline when loss/errors or sample count undermine it."""
    if base.received < 5 or loaded.received < 3 or base.loss != 0 or loaded.loss != 0: return None
    delta=loaded.median-base.median
    # Custom thresholds, not a standard grade or a measured saturation claim.
    rating='Düşük' if delta<=15 else 'Orta' if delta<=40 else 'Yüksek' if delta<=100 else 'Çok yüksek'
    return delta,rating


def format_load_report(base, phases):
    def ms(x): return '—' if x is None else f'{x:.1f} ms'
    def loss(s): return 'belirsiz' if s.loss is None else f'%{s.loss:.1f}'
    lines=[f'Boşta ICMP | Medyan {ms(base.median)} | P95 {ms(base.p95)} | Yanıt {base.received}/{base.attempts} | Kayıp {loss(base)}']
    for name,phase in phases:
        s=phase.stats; speed='—' if phase.mbps is None else f'{phase.mbps:.1f} Mbps'
        lines.append(f'{name} | {speed} | Başarılı aktarım: {len(phase.transfers)}/{MAX_REQUESTS}')
        lines.append(f'  Medyan {ms(s.median)} | P95 {ms(s.p95)} | Yanıt {s.received}/{s.attempts} | Kayıp {loss(s)}')
        score=assess(base,s)
        lines.append(f'  Medyan farkı: {score[0]:+.1f} ms | Tahmini gecikme artışı: {score[1]}' if score else '  Derece yok: yetersiz örnek veya ICMP yanıt hatası.')
    lines.append('Kısa aktarım pencereleri bağlantıyı doyurmayabilir; kesin bufferbloat derecesi değildir. Hız, istek süresi dahil ortalamadır. ICMP kaybı genel paket kaybı değildir.')
    return '\n'.join(lines)
