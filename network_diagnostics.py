"""Bounded, opt-in diagnostics. No redirects, credentials, or certificate bypass."""
from dataclasses import dataclass
import math
import statistics
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

PORTAL_URL = 'http://www.gstatic.com/generate_204'

@dataclass(frozen=True)
class Probe:
    code: int
    latency: float
    dns_ms: float
    success: bool


def probe(ip, url, run):
    """Source-bind transfer, use system DNS; discard all content and redirects."""
    args = ['curl.exe','-q','-4','--interface',ip,'--noproxy','*','--silent','--show-error',
            '--connect-timeout','4','--max-time','6','--max-filesize','65536',
            '--output','NUL','--write-out','%{http_code}|%{time_starttransfer}|%{time_namelookup}|%{local_ip}',
            '--header','Cache-Control: no-cache',url]
    try:
        result = run(args, 9)
        code, latency, dns, local = result.stdout.strip().split('|')
        code, latency, dns = int(code), float(latency)*1000, float(dns)*1000
        if local != ip or not 100 <= code <= 599 or not all(math.isfinite(x) and x>=0 for x in (latency,dns)):
            return None
        return Probe(code,latency,dns,result.returncode==0 and code==204)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def portal_state(https_ok, http):
    if https_ok: return 'HTTPS doğrulandı (genel erişim garantisi değil)'
    if http and (300 <= http.code < 400 or http.code in (200, 401, 403, 407, 511)):
        return 'Giriş ekranı / HTTP müdahalesi şüphesi; işletmenin resmî girişini kontrol et'
    if http and http.success: return 'HTTP erişilebilir; HTTPS doğrulanamadı'
    return 'İnternet doğrulanamadı; portal, DNS veya bağlantı sorunu olabilir'


def security_notes(current, aps, known):
    """Advisory only. SSID and BSSID can both be spoofed."""
    notes=['Açık ağ: Wi-Fi katmanında şifreleme yok.']
    if current.bssid and known and current.bssid not in known:
        notes.append('Bu SSID için geçmişte ölçülmemiş BSSID; işletmeye doğrulat.')
    if any(a.raw == current.raw and a.privacy for a in aps):
        notes.append('Aynı isimde şifreli erişim noktası da görüldü; farklı ağlar olabilir.')
    notes.append('BSSID geçmişi kimlik doğrulaması değildir; HTTPS sertifika uyarılarını geçme.')
    return notes


def summarize(samples):
    good=[p for p in samples if p is not None and p.success]
    return (statistics.median(p.latency for p in good) if good else None,
            statistics.median(p.dns_ms for p in good) if good else None,
            100*(1-len(good)/len(samples)) if samples else None, len(good))


def load_sample(sample, download, stop, same, clock=time.monotonic):
    """Report only probes completed entirely during the download call.
    This is a short downlink-load estimate, not a calibrated bufferbloat test.
    """
    if stop.is_set() or not same(): return None, 0, None
    rows=[]
    with ThreadPoolExecutor(max_workers=1) as pool:
        def run_download():
            start=clock(); speed=download(); return start,clock(),speed
        future=pool.submit(run_download)
        for _ in range(5):
            if future.done() or stop.is_set() or not same(): break
            start=clock(); p=sample(); end=clock()
            rows.append((start,end,p))
            if stop.wait(.15): break
        begin, finish, speed=future.result()
    if stop.is_set() or not same() or speed is None or not math.isfinite(speed) or speed<=0: return None, 0, None
    overlapping=[p.latency for start,end,p in rows if begin<=start<end<=finish and p and p.success]
    return (statistics.median(overlapping) if len(overlapping)>=2 else None, len(overlapping), speed)
