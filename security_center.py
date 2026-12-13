"""Advisory Wi-Fi security checks. No credential collection or trust elevation."""
from dataclasses import dataclass
from pathlib import Path
import ipaddress
import json
import subprocess

HTTPS = 'https://www.gstatic.com/generate_204'
HTTP = 'http://www.gstatic.com/generate_204'
LIMIT = 256


def valid_key(raw, mac):
    return (isinstance(raw, bytes) and 1 <= len(raw) <= 32 and isinstance(mac, bytes)
            and len(mac) == 6 and mac not in (b'\0'*6, b'\xff'*6) and not mac[0]&1)


class Familiar:
    """Explicit user annotations, never used as authorization or proof of identity."""
    def __init__(self, path):
        self.path = Path(path); self.keys = set(); self.error = False
        try:
            with self.path.open('rb') as f: data=json.loads(f.read(65537))
            if not isinstance(data,list) or len(data)>LIMIT: raise ValueError()
            for row in data:
                if not isinstance(row,list) or len(row)!=2: raise ValueError()
                raw,mac=map(bytes.fromhex,row)
                if not valid_key(raw,mac): raise ValueError()
                self.keys.add((raw,mac))
        except FileNotFoundError: pass
        except (OSError,ValueError,TypeError): self.keys.clear(); self.error=True

    def update(self, keys):
        keys=set(keys)
        if len(keys)>LIMIT or any(not valid_key(*k) for k in keys): raise ValueError('Geçersiz veya dolu kayıt')
        self.path.parent.mkdir(parents=True,exist_ok=True)
        tmp=self.path.with_suffix('.tmp')
        tmp.write_text(json.dumps(sorted([a.hex(),b.hex()] for a,b in keys)),encoding='utf-8')
        tmp.replace(self.path); self.keys=keys; self.error=False


def mixed_ssids(aps):
    """Observed conflicting privacy flags; not an assertion of malicious activity."""
    opened, protected = set(), set()
    for ap in aps:
        if ap.raw:
            (protected if ap.privacy else opened).add(ap.raw)
    return opened & protected


def refresh_conflicts(previous, aps):
    """Keep prior warnings until that SSID is actually observed again."""
    observed = {ap.raw for ap in aps if ap.raw}
    return (set(previous) - observed) | mixed_ssids(aps)


def assess(current, aps, approved, familiar, scan_error=None):
    if current is None: return ('Bağlı ağ yok; değerlendirme yapılamadı.',)
    key=(current.raw,current.bssid)
    lines=['Açık Wi-Fi: kablosuz katmanda şifreleme yok.' if current.is_open else 'Açık ağ değil; şifreleme türü veya gücü doğrulanmadı.']
    lines.append('SSID onaylı; bu yalnızca kullanım izni kaydıdır.' if current.raw in approved else 'SSID onaylı değil; otomatik test için uygun değil.')
    if key in familiar: lines.append('BSSID kullanıcı tarafından tanıdık olarak işaretlenmiş; kimlik kanıtı değildir.')
    elif any(raw==current.raw for raw,_ in familiar): lines.append('Bu SSID için tanıdık olmayan BSSID; işletmeye doğrulat.')
    else: lines.append('Bu erişim noktası için tanıdık kaydı yok.')
    if scan_error or not aps: lines.append('RF görünümü eksik; çevredeki noktalar doğrulanamadı.')
    else:
        same=[a for a in aps if a.raw==current.raw]
        if current.raw in mixed_ssids(same):
            lines.append('Aynı SSID hem açık hem korumalı yayınlanıyor; farklı ağlar olabilir.')
        if current.bssid and not any(a.bssid==current.bssid for a in same):
            lines.append('Bağlı BSSID son RF listesinde yok; liste eski olabilir.')
    lines.append('SSID/BSSID taklit edilebilir. Sertifika uyarılarını geçme; işletmenin resmî girişini kullan.')
    return tuple(lines)


@dataclass(frozen=True)
class Check:
    status: str
    code: int = 0


def endpoint(ip, url, run):
    if url not in (HTTPS,HTTP): raise ValueError('Sabit test adresi gerekli')
    try:
        addr=ipaddress.IPv4Address(ip)
        if addr.is_unspecified or addr.is_loopback or addr.is_multicast or addr.is_link_local: return Check('source')
    except (ValueError,TypeError): return Check('source')
    args=['curl.exe','-q','-4','--interface',str(addr),'--noproxy','*','--silent','--show-error',
          '--connect-timeout','4','--max-time','6','--max-filesize','65536','--output','NUL',
          '--write-out','%{http_code}|%{local_ip}',url]
    try: r=run(args,9)
    except (OSError,subprocess.TimeoutExpired): return Check('local')
    if r.returncode in (51,60): return Check('certificate')
    if r.returncode==35: return Check('tls')
    if r.returncode==6: return Check('dns')
    if r.returncode==45: return Check('source')
    if r.returncode!=0: return Check('unavailable')
    try:
        code,local=r.stdout.strip().split('|'); code=int(code)
        if local!=str(addr): return Check('source')
        if not 100<=code<=599: return Check('unavailable')
    except (ValueError,AttributeError): return Check('unavailable')
    return Check('ok' if code==204 else 'unexpected',code)


def check_lines(https,http=None):
    descriptions={'ok':'Beklenen HTTPS yanıtı alındı; sertifika doğrulaması kapatılmadı.',
      'certificate':'Sertifika doğrulanamadı; uyarıyı geçme. Neden tek başına belirlenemez.',
      'tls':'TLS el sıkışması başarısız; kesin saldırı göstergesi değil.',
      'dns':'Test alan adı çözümlenemedi; DNS sorunu olası.',
      'source':'Kaynak IPv4 doğrulanamadı; ölçüm geçersiz.',
      'local':'Yerel araç hatası veya zaman aşımı.',
      'unexpected':'HTTPS yanıtı beklenenden farklı; genel erişim doğrulanmadı.',
      'unavailable':'HTTPS erişimi doğrulanamadı.'}
    lines=[descriptions[https.status]]
    if http and http.status=='unexpected' and (300<=http.code<400 or http.code in (200,401,403,407,511)):
        lines.append('HTTP giriş ekranı / müdahale şüphesi; yönlendirme izlenmedi.')
    elif http and http.status=='ok': lines.append('HTTP erişilebilir; bu HTTPS güvenliğini kanıtlamaz.')
    elif http: lines.append('HTTP giriş ekranı testi sonuçsuz.')
    lines.append('Son kontrol anına ait sonuçtur. Yalnız sabit test hedefi kontrol edildi; DNS bütünlüğü veya ağ kimliği kanıtlanmaz.')
    return tuple(lines)


def verify(ip, run, same, cancelled):
    if cancelled() or not same(): return None
    https=endpoint(ip,HTTPS,run)
    if cancelled() or not same(): return None
    # Never follow a portal redirect or downgrade a certificate failure.
    http=endpoint(ip,HTTP,run) if https.status in ('unexpected','unavailable','dns') else None
    if cancelled() or not same(): return None
    return check_lines(https,http)


def report(passive, active):
    return '\n'.join(('WiFiPilot | Güvenlik özeti (kimlik bilgileri hariç)',*passive,'',
        *(active or ('Etkin HTTPS kontrolü yapılmadı.',)),
        'Rapor SSID, BSSID, IP ve ziyaret geçmişi içermez.'))+'\n'
