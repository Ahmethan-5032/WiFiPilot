"""WiFiPilot 3.2.2 Preview - Windows public Wi-Fi selector. Python 3.10+, stdlib only."""
from __future__ import annotations
import ctypes as C
import csv
import datetime
import dataclasses
import json
import math
import os
from pathlib import Path
import queue
import shutil
import statistics
import sys
import subprocess
import threading
import time
import uuid
from adaptive import Learning, explore
from repair_center import read_config, report as health_report, flush_dns, usable
from adapter_trial import DISCONNECTED, pick_candidate, comparison as trial_comparison, TrialToken
from multi_adapter import Adapter, AdapterRow, ordered_adapters, eligible_connection, identity, unique_ipv4, GuardedAdapter
from latency_intelligence import WindowsEcho, survey, format_report
from bufferbloat import TARGET, BASELINE_COUNT, RESERVE_MB, transfer, loaded_phase, format_load_report
from speed_intelligence import SERVERS, MAX_BYTES, parse_speed, collect, aggregate, describe, common_speeds
from security_center import verify as security_verify, mixed_ssids, refresh_conflicts
from network_diagnostics import PORTAL_URL, probe, portal_state, security_notes, summarize, load_sample
from switching import SwitchGuard
from access_point_intelligence import BssidList, candidates as ap_candidates, recommendation as ap_recommendation, valid_bssid
from autonomous_profiles import ProfileEngine, INTERVAL as PROFILE_INTERVAL
from application_intelligence import load_rules, parse_rules, process_names
from connection_profiles import Policy, POLICIES, DEFAULT_WEIGHTS, METRICS, CUSTOM, weights_for, score_mode, validate_weights
from connection_performance import Round
from performance import ScanPacer, SnapshotCache, ResourceMeter, on_battery, prune_recent
from preferences import Preferences, InstanceLock, startup_value, set_startup, recovery_delay

# Use fixed-width Windows types even for platform-independent unit tests.
U32 = C.c_uint32
WCHAR = C.c_uint16
P = C.c_void_p

class GUID(C.Structure):
    _fields_ = [('raw', C.c_ubyte * 16)]
    def text(self): return str(uuid.UUID(bytes_le=bytes(self.raw)))

class SSID(C.Structure):
    _fields_ = [('length', U32), ('data', C.c_ubyte * 32)]
    def value(self): return bytes(self.data[:min(self.length, 32)])
    @classmethod
    def from_bytes(cls, raw):
        if not 1 <= len(raw) <= 32: raise ValueError('SSID uzunluğu geçersiz')
        result = cls(); result.length = len(raw); result.data[:len(raw)] = raw
        return result

class IFACE(C.Structure):
    _fields_ = [('guid', GUID), ('description', WCHAR * 256), ('state', U32)]

class AVAILABLE(C.Structure):
    _fields_ = [('profile', WCHAR * 256), ('ssid', SSID), ('bss_type', U32),
                ('bss_count', U32), ('connectable', U32), ('reason', U32),
                ('phy_count', U32), ('phy_types', U32 * 8), ('more_phy', U32),
                ('signal', U32), ('secure', U32), ('auth', U32), ('cipher', U32),
                ('flags', U32), ('reserved', U32)]

class RATE_SET(C.Structure):
    _fields_ = [('length', U32), ('rates', C.c_uint16 * 126)]

class BSS_ENTRY(C.Structure):
    _fields_ = [('ssid', SSID), ('phy_id', U32), ('bssid', C.c_ubyte * 6),
                ('bss_type', U32), ('phy', U32), ('rssi', C.c_int32),
                ('quality', U32), ('in_reg_domain', C.c_ubyte), ('beacon', C.c_uint16),
                ('timestamp', C.c_uint64), ('host_timestamp', C.c_uint64),
                ('capability', C.c_uint16), ('frequency', U32), ('rates', RATE_SET),
                ('ie_offset', U32), ('ie_size', U32)]

class BSS_LIST(C.Structure):
    _fields_ = [('size', U32), ('count', U32), ('entries', BSS_ENTRY * 1)]

class ASSOC(C.Structure):
    _fields_ = [('ssid', SSID), ('bss_type', U32), ('bssid', C.c_ubyte * 6),
                ('phy', U32), ('phy_index', U32), ('signal', U32),
                ('rx_rate', U32), ('tx_rate', U32)]

class SECURITY(C.Structure):
    _fields_ = [('secure', U32), ('one_x', U32), ('auth', U32), ('cipher', U32)]

class CONNECTION(C.Structure):
    _fields_ = [('state', U32), ('mode', U32), ('profile', WCHAR * 256),
                ('assoc', ASSOC), ('security', SECURITY)]

class CONNECT_PARAMS(C.Structure):
    _fields_ = [('mode', U32), ('profile', P), ('ssid', C.POINTER(SSID)),
                ('desired_bssid', P), ('bss_type', U32), ('flags', U32)]

def wtext(values):
    return bytes(values).decode('utf-16-le', errors='replace').split('\0', 1)[0]

def label(raw):
    return ''.join(c if c.isprintable() else '�' for c in raw.decode('utf-8', errors='replace'))

def mac_text(raw): return ':'.join(f'{x:02X}' for x in raw) if raw else '—'

def band_channel(khz):
    if khz % 1000: return '—', None
    f = khz // 1000
    if f == 2484: return '2.4 GHz', 14
    if 2412 <= f <= 2472 and (f-2407)%5 == 0: return '2.4 GHz', (f-2407)//5
    if f == 5935: return '6 GHz', 2
    if 5955 <= f <= 7115 and (f-5950)%5 == 0: return '6 GHz', (f-5950)//5
    if 5000 < f < 5925 and (f-5000)%5 == 0: return '5 GHz', (f-5000)//5
    return '—', None

PHY_NAMES = {1:'FHSS',2:'DSSS',3:'IR',4:'802.11a',5:'802.11b',6:'802.11g',7:'Wi-Fi 4',8:'Wi-Fi 5',9:'WiGig',10:'Wi-Fi 6/6E',11:'Wi-Fi 7'}

@dataclasses.dataclass(frozen=True)
class AccessPoint:
    raw: bytes
    bssid: bytes
    frequency: int
    rssi: int
    quality: int
    phy: int
    privacy: bool
    @property
    def channel(self): return band_channel(self.frequency)


def parse_bss_buffer(data):
    """Parse fixed BSS records only; ignore untrusted information elements."""
    offset=BSS_LIST.entries.offset; stride=C.sizeof(BSS_ENTRY)
    if len(data)<offset: raise ValueError('BSS başlığı eksik')
    size=U32.from_buffer_copy(data,0).value; count=U32.from_buffer_copy(data,4).value
    if size>len(data) or size<offset or count>(size-offset)//stride: raise ValueError('BSS boyutu geçersiz')
    found={}
    for i in range(count):
        a=BSS_ENTRY.from_buffer_copy(data,offset+i*stride)
        mac=bytes(a.bssid)
        if a.bss_type!=1 or a.ssid.length>32 or mac==bytes(6) or mac[0]&1: continue
        ap=AccessPoint(a.ssid.value(),mac,int(a.frequency),int(a.rssi),min(100,int(a.quality)),int(a.phy),bool(a.capability&16))
        key=(ap.raw,ap.bssid,ap.frequency)
        if key not in found or found[key].rssi<ap.rssi: found[key]=ap
    return sorted(found.values(),key=lambda a:a.rssi,reverse=True)


def channel_counts(aps):
    counts={}
    for ap in aps:
        if ap.channel[1] is not None: counts.setdefault(ap.channel,set()).add(ap.bssid)
    return {key:len(value) for key,value in counts.items()}

def rf_pressure(ap, aps):
    """Relative interference proxy, not measured airtime. Assume 20 MHz in 2.4 GHz;
    count co-channel only in 5/6 GHz because actual channel widths are unknown."""
    band, channel = ap.channel
    if channel is None: return None
    seen = {}
    for other in aps:
        if other.bssid == ap.bssid or other.channel[0] != band: continue
        if other.channel[1] is None: continue
        gap = abs(ap.frequency-other.frequency)/1000
        overlap = max(0., 1-gap/20) if band == '2.4 GHz' else float(gap == 0)
        # Nearby strong APs count more than barely visible APs.
        weight = overlap * min(1., 10**((max(-100,min(-30,other.rssi))+50)/20))
        seen[other.bssid] = max(seen.get(other.bssid, 0.), weight)
    return round(sum(seen.values()), 3)


def rf_score(ap, pressure):
    rssi = max(0., min(100., (ap.rssi+85)*2.5))
    quiet = 100/(1+pressure) if pressure is not None else 50
    return round(.70*ap.quality+.15*rssi+.15*quiet, 1)


def candidate_ranks(networks, aps, results, now, max_age=900, learning=None, wall_now=None):
    """Pre-rank only. Never use RF estimates as measured internet throughput."""
    by_name = {}
    for ap in aps:
        if ap.privacy or not ap.raw: continue
        pressure=rf_pressure(ap,aps)
        rank=rf_score(ap,pressure)
        if learning is not None: rank=learning.blend(rank,ap.raw,ap.bssid,wall_now)
        measured=results.get((ap.raw,ap.bssid))
        if measured and 0<=now-measured.timestamp<=max_age:
            if measured.score is not None and measured.failure<.5:
                rank=.75*rank+.25*measured.score
            elif not measured.online or measured.failure>=.5:
                rank-=15
        rank=max(0., min(100., rank))
        if ap.raw not in by_name or rank>by_name[ap.raw][0]:
            by_name[ap.raw]=(rank,ap.bssid)
    return {n.raw:by_name.get(n.raw,(float(n.signal),b'')) for n in networks}


@dataclasses.dataclass(frozen=True)
class Network:
    raw: bytes
    signal: int
    aps: int = 1
    connected: bool = False

@dataclasses.dataclass(frozen=True)
class Current:
    raw: bytes
    signal: int
    is_open: bool
    rx_mbps: float
    bssid: bytes = b''

def valid_number(value, low, high=math.inf):
    try: return type(value) in (int,float) and math.isfinite(value) and low<=value<=high
    except OverflowError: return False

@dataclasses.dataclass(frozen=True)
class Result:
    signal: int
    latency: float | None
    jitter: float | None
    failure: float
    mbps: float | None
    status: str
    timestamp: float = dataclasses.field(default_factory=time.monotonic)
    bssid: bytes = b''
    server_samples: tuple[tuple[str, float], ...] = ()
    # Cached display speeds may be reused later, but never enter a fresh round.
    performance_round: Round | None = None

    @property
    def online(self):
        return (valid_number(self.failure,0,1) and self.failure < 1
                and valid_number(self.latency,0))
    @property
    def score(self):
        if (not self.online or not valid_number(self.mbps,0)
            or not valid_number(self.signal,0,100)
            or (self.jitter is not None and not valid_number(self.jitter,0))): return None
        speed = min(100, 100 * math.log1p(max(0, self.mbps)) / math.log1p(150))
        delay = 100 / (1 + max(0, self.latency or 0) / 100)
        jitter = 0 if self.jitter is None else 100 / (1 + max(0, self.jitter) / 30)
        return round(.45 * speed + .15 * self.signal + .15 * delay +
                     .10 * jitter + .15 * 100 * (1-self.failure), 1)

def mode_score(result, mode='Dengeli'):
    if result.score is None: return None
    if mode == 'Dengeli': return result.score
    w = tuple(v/100 for v in (validate_weights(mode) if isinstance(mode,(tuple,list)) else weights_for(mode)))
    speed = min(100,100*math.log1p(max(0,result.mbps))/math.log1p(150))
    delay=100/(1+max(0,result.latency)/100)
    jitter=0 if result.jitter is None else 100/(1+max(0,result.jitter)/30)
    return round(sum(a*b for a,b in zip(w,(speed,result.signal,delay,jitter,100*(1-result.failure)))),1)


def choose(results, original, margin=8, mode='Dengeli'):
    """Never prefer an incomplete result to a complete one; preserve online original if unmeasured."""
    complete = {key: r for key, r in results.items() if r.score is not None and r.failure < .5}
    base = results.get(original)
    # Missing measurement is not evidence that the current connection failed.
    if original is not None and base is None: return None
    if complete:
        # A healthy original is displaced only on like-for-like server evidence.
        if base and base.online and base.failure < .5 and base.server_samples:
            advantages = {}
            for key, candidate in complete.items():
                if key == original: continue
                shared = common_speeds(base.server_samples, candidate.server_samples)
                if shared is None: continue
                a,b = shared
                advantage = mode_score(dataclasses.replace(candidate,mbps=b),mode)-mode_score(dataclasses.replace(base,mbps=a),mode)
                if advantage >= margin: advantages[key] = advantage
            return max(advantages,key=advantages.get) if advantages else original
        best = max(complete, key=lambda k: mode_score(complete[k],mode))
        if base and base.online and base.failure < .5:
            if base.score is None or mode_score(complete[best],mode) < mode_score(base,mode) + margin:
                return original
        return best
    if base and base.online and base.failure < .5: return original
    online = {k:r for k,r in results.items() if r.online and r.failure < .5}
    if online:
        return max(online, key=lambda k: (1-online[k].failure, -online[k].latency, online[k].signal))
    return None

# Conservative reservation for two downloads, including failed attempts.
TEST_RESERVE_MB = 24

class Budget:
    def __init__(self, path=None):
        self.day=datetime.date.today(); self.used=0; self.path=path
        if path is not None and path.exists():
            try:
                if path.stat().st_size>4096: raise ValueError('Bütçe dosyası çok büyük')
                data=json.loads(path.read_text(encoding='utf-8'))
                used=data['used']; day=datetime.date.fromisoformat(data['day'])
                if type(used) is not int or not 0<=used<=480: raise ValueError('Geçersiz bütçe')
                if day>self.day: raise ValueError('Bütçe tarihi gelecekte')
                if day==self.day: self.used=used
            except (OSError,ValueError,TypeError,KeyError,OverflowError): self.used=480
    def reset_day(self):
        today=datetime.date.today()
        if today>self.day: self.day=today; self.used=0
    def reserve(self, maximum):
        self.reset_day()
        if self.used+TEST_RESERVE_MB>maximum: return False
        new=self.used+TEST_RESERVE_MB
        if self.path is not None:
            try:
                self.path.parent.mkdir(parents=True,exist_ok=True)
                tmp=self.path.with_suffix('.tmp')
                tmp.write_text(json.dumps({'day':self.day.isoformat(),'used':new}),encoding='utf-8'); tmp.replace(self.path)
            except OSError: return False
        self.used=new; return True
    def remaining(self, maximum):
        self.reset_day(); return max(0,maximum-self.used)


def traffic_rate(before, after, seconds):
    if before is None or after is None or seconds <= 0: return None
    if any(y < x for x,y in zip(before,after)): return None
    return tuple((y-x)*8/seconds/1_000_000 for x,y in zip(before,after))

def history_path(): return settings_path().with_name('measurements.csv')

def record(raw, result, mode):
    path=history_path(); path.parent.mkdir(parents=True,exist_ok=True)
    new=not path.exists() or path.stat().st_size==0
    # Excel formula injection protection for arbitrary SSIDs.
    name=label(raw)
    if name.lstrip().startswith(('=','+','-','@')): name="'"+name
    with path.open('a',encoding='utf-8-sig' if new else 'utf-8',newline='') as f:
        writer=csv.writer(f,delimiter=';')
        if new: writer.writerow(['Tarih','SSID','Mod','Sinyal','Mbps','HTTPS_ms','Sapma_ms','Hata_orani','Puan','Durum'])
        writer.writerow([datetime.datetime.now().isoformat(timespec='seconds'),name,mode,result.signal,
                         result.mbps,result.latency,result.jitter,result.failure,result.score,result.status])

class WLAN:
    def __init__(self, adapter_guid=None):
        if os.name != 'nt': raise RuntimeError('Bu uygulama Windows içindir.')
        self.dll = C.WinDLL('wlanapi.dll')
        self.handle = P(); self.guid = None
        self._bind('WlanOpenHandle', [U32, P, C.POINTER(U32), C.POINTER(P)])
        self._bind('WlanCloseHandle', [P, P])
        self._bind('WlanEnumInterfaces', [P, P, C.POINTER(P)])
        self._bind('WlanScan', [P, C.POINTER(GUID), P, P, P])
        self._bind('WlanGetNetworkBssList', [P, C.POINTER(GUID), P, U32, U32, P, C.POINTER(P)])
        self._bind('WlanGetAvailableNetworkList', [P, C.POINTER(GUID), U32, P, C.POINTER(P)])
        self._bind('WlanQueryInterface', [P, C.POINTER(GUID), U32, P, C.POINTER(U32), C.POINTER(P), P])
        self._bind('WlanConnect', [P, C.POINTER(GUID), C.POINTER(CONNECT_PARAMS), P])
        self.dll.WlanFreeMemory.argtypes = [P]; self.dll.WlanFreeMemory.restype = None
        version = U32()
        self.check(self.dll.WlanOpenHandle(2, None, C.byref(version), C.byref(self.handle)), 'WlanOpenHandle')
        try:
            devices = self._devices()
            if not devices: raise RuntimeError('Wi-Fi adaptörü bulunamadı; Wi-Fi ve WLAN AutoConfig açık olmalı.')
            if adapter_guid is not None:
                device = next((d for d in devices if d.guid.text()==adapter_guid), None)
                if device is None: raise RuntimeError('İzlenen Wi-Fi adaptörü artık mevcut değil.')
            else:
                device = next((d for d in devices if 'BE202' in wtext(d.description).upper()), None)
                device = device or next((d for d in devices if d.state == 1), None) or devices[0]
            self.guid = device.guid; self.description = wtext(device.description)
        except Exception:
            self.close(); raise

    def _devices(self):
        ptr=P(); self.check(self.dll.WlanEnumInterfaces(self.handle,None,C.byref(ptr)), 'Wi-Fi adaptörleri')
        try:
            if not ptr.value: raise RuntimeError('Adaptör listesi boş işaretçi')
            n=U32.from_address(ptr.value).value
            if n>256: raise RuntimeError('Geçersiz adaptör sayısı')
            return [IFACE.from_buffer_copy(C.string_at(ptr.value+8+i*C.sizeof(IFACE),C.sizeof(IFACE))) for i in range(n)]
        finally: self.dll.WlanFreeMemory(ptr)

    def adapters(self):
        return [Adapter(d.guid.text(),wtext(d.description),int(d.state)) for d in self._devices()]

    def _bind(self, name, args):
        f = getattr(self.dll, name); f.argtypes = args; f.restype = U32

    @staticmethod
    def check(code, operation):
        if code == 5: raise RuntimeError(operation + ': erişim reddedildi. Windows Konum Hizmetleri ve masaüstü uygulama konum iznini kontrol et.')
        if code: raise OSError(code, f'{operation}: Windows hata kodu {code}')

    def close(self):
        if self.handle: self.dll.WlanCloseHandle(self.handle, None); self.handle = P()

    def scan(self, stop):
        self.check(self.dll.WlanScan(self.handle, C.byref(self.guid), None, None, None), 'Wi-Fi taraması')
        if stop.wait(4.2): return []
        ptr = P()
        self.check(self.dll.WlanGetAvailableNetworkList(self.handle, C.byref(self.guid), 0, None, C.byref(ptr)), 'Ağ listesi')
        found = {}
        try:
            if not ptr.value: raise RuntimeError('Ağ listesi boş işaretçi')
            n = U32.from_address(ptr.value).value
            if n>16384: raise RuntimeError('Geçersiz ağ sayısı')
            for i in range(n):
                a = AVAILABLE.from_address(ptr.value+8+i*C.sizeof(AVAILABLE))
                raw = a.ssid.value()
                # Infrastructure, broadcast, connectable, genuinely open/unencrypted only.
                if not raw or a.bss_type != 1 or not a.connectable or a.secure or a.auth != 1 or a.cipher != 0:
                    continue
                old = found.get(raw)
                found[raw] = Network(raw, max(int(a.signal), old.signal if old else 0),
                                     max(int(a.bss_count), old.aps if old else 0),
                                     bool(a.flags & 1) or bool(old and old.connected))
        finally: self.dll.WlanFreeMemory(ptr)
        return sorted(found.values(), key=lambda n: n.signal, reverse=True)

    def access_points(self):
        ptr=P()
        self.check(self.dll.WlanGetNetworkBssList(self.handle,C.byref(self.guid),None,3,0,None,C.byref(ptr)), 'Erişim noktaları')
        try:
            if not ptr.value: raise RuntimeError('BSS listesi boş işaretçi')
            size=U32.from_address(ptr.value).value
            if not 8<=size<=32*1024*1024: raise RuntimeError('BSS listesi boyutu geçersiz')
            return parse_bss_buffer(C.string_at(ptr.value,size))
        finally: self.dll.WlanFreeMemory(ptr)

    def current(self):
        ptr = P(); size = U32()
        code = self.dll.WlanQueryInterface(self.handle, C.byref(self.guid), 7, None, C.byref(size), C.byref(ptr), None)
        if code == 5023: return None  # ERROR_INVALID_STATE: no current connection
        self.check(code, 'Mevcut bağlantı')
        try:
            if not ptr.value or size.value < C.sizeof(CONNECTION): raise RuntimeError('Beklenmeyen WLAN bağlantı yapısı')
            c = CONNECTION.from_address(ptr.value)
            if c.state != 1: return None
            return Current(c.assoc.ssid.value(), int(c.assoc.signal),
                           not c.security.secure and c.security.auth == 1 and c.security.cipher == 0,
                           c.assoc.rx_rate / 1000, bytes(c.assoc.bssid))
        finally: self.dll.WlanFreeMemory(ptr)

    def state(self):
        device = next((d for d in self.adapters() if d.guid == self.guid.text()), None)
        return device.state if device else None

    def connect(self, raw, stop, bssid=None, require_disconnected=False):
        if stop.is_set(): return False
        desired = BssidList.single(bssid) if bssid is not None else None
        c = self.current()
        if require_disconnected and (c is not None or self.state() != DISCONNECTED): return False
        if c and c.raw == raw and c.is_open and (bssid is None or c.bssid==bssid): return True
        if stop.is_set(): return False
        ssid = SSID.from_bytes(raw)
        params = CONNECT_PARAMS(3, None, C.pointer(ssid), C.cast(C.pointer(desired),P) if desired is not None else None, 1, 0) # discovery_unsecure
        self.check(self.dll.WlanConnect(self.handle, C.byref(self.guid), C.byref(params), None), 'Bağlan: '+label(raw))
        end = time.monotonic()+18
        while time.monotonic() < end and not stop.wait(.7):
            c = self.current()
            if c and c.raw == raw and c.is_open and (bssid is None or c.bssid==bssid): return True
            if c and (c.raw!=raw or not c.is_open) and bssid is not None: return False
        return False

    def ipv4(self):
        # Use the selected Wi-Fi GUID, not a guessed adapter name or the default route.
        cmd = ("$a=Get-NetAdapter -IncludeHidden | Where-Object { "
               "[guid]$_.InterfaceGuid -eq [guid]'" + self.guid.text() + "' }; "
               "if ($a) { Get-NetIPAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv4 "
               "-ErrorAction SilentlyContinue | Where-Object { $_.AddressState -eq 'Preferred' -and "
               "$_.IPAddress -notlike '169.254.*' -and $_.IPAddress -ne '0.0.0.0' } | "
               "Select-Object -ExpandProperty IPAddress -First 1 }")
        r = run_cmd(['powershell.exe','-NoProfile','-NonInteractive','-Command',cmd], 10)
        import ipaddress
        for line in r.stdout.splitlines():
            try:
                ip = ipaddress.IPv4Address(line.strip())
                if not ip.is_link_local and not ip.is_unspecified: return str(ip)
            except ValueError: pass
        return None

    def counters(self):
        cmd = ("$a=Get-NetAdapter -IncludeHidden | Where-Object { [guid]$_.InterfaceGuid -eq [guid]'"
               + self.guid.text() + "' }; if ($a) { $s=$a | Get-NetAdapterStatistics -ErrorAction Stop; "
               "Write-Output ($s.ReceivedBytes.ToString() + '|' + $s.SentBytes.ToString()) }")
        try:
            r=run_cmd(['powershell.exe','-NoProfile','-NonInteractive','-Command',cmd],8)
            if r.returncode: return None
            values=tuple(int(x) for x in r.stdout.strip().split('|'))
            return values if len(values)==2 and min(values)>=0 else None
        except (OSError,ValueError,subprocess.TimeoutExpired): return None



def source_addresses():
    # Read-only inventory across all interfaces; no route/metric changes.
    cmd=("$ErrorActionPreference='Stop'; Get-NetIPAddress -AddressFamily IPv4 | ForEach-Object { "
         "$ip=$_; $a=Get-NetAdapter -IncludeHidden -InterfaceIndex $ip.InterfaceIndex -ErrorAction SilentlyContinue; "
         "if($a){Write-Output ($a.InterfaceGuid.ToString().Trim('{}')+'|'+$ip.IPAddress)} "
         "else{Write-Output ('unknown|'+$ip.IPAddress)} }")
    r=run_cmd(['powershell.exe','-NoProfile','-NonInteractive','-Command',cmd],12)
    if r.returncode: raise RuntimeError('IPv4 envanteri okunamadı')
    rows=[]
    for line in r.stdout.splitlines():
        if not line.strip(): continue
        parts=line.strip().split('|')
        if len(parts)!=2: raise RuntimeError('IPv4 envanteri doğrulanamadı')
        rows.append(tuple(parts))
    return rows


def run_cmd(args, timeout):
    return subprocess.run(args, capture_output=True, text=True, encoding='utf-8', errors='replace',
                          timeout=timeout, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))

HEALTH_URL = 'https://www.gstatic.com/generate_204'
SPEED_URL = SERVERS[0].url

def curl_sample(ip, url, speed=False):
    # No redirect, no certificate bypass, no proxy; only the selected WLAN IPv4 source.
    args = ['curl.exe','-q','-4','--interface',ip,'--noproxy','*','--silent','--show-error',
            '--connect-timeout','5','--max-time','18' if speed else '6',
            '--output','NUL','--write-out','%{http_code}|%{size_download}|%{time_starttransfer}|%{time_total}|%{local_ip}' + ('|%{content_type}' if speed else ''),
            '--header','Cache-Control: no-cache']
    if speed: args += ['--max-filesize',str(MAX_BYTES),'--header','Accept-Encoding: identity']
    else: args += ['--max-filesize','65536']
    try:
        r = run_cmd(args+[url], 21 if speed else 9)
        if speed: return parse_speed(r.stdout,r.returncode,ip)
        code, size, ttfb, total, local = r.stdout.strip().split('|')
        if local != ip: return None
        code, size, ttfb, total = int(code), int(size), float(ttfb), float(total)
        if r.returncode == 0 and code == 204 and size == 0 and valid_number(ttfb,0) and valid_number(total,ttfb): return ttfb*1000
    except (ValueError, OSError, subprocess.TimeoutExpired): pass
    return None


def measure(wlan, raw, signal, stop, full=True):
    ip = None
    for _ in range(4):
        if stop.is_set(): break
        c = wlan.current()
        if not c or c.raw != raw or not c.is_open: break
        try: ip = wlan.ipv4()
        except (OSError, subprocess.TimeoutExpired): ip = None
        if ip: break
        stop.wait(1)
    if not ip: return Result(signal,None,None,1,None,'IPv4 alınamadı')
    start = wlan.current()
    if not start or start.raw != raw or not start.is_open: return Result(signal,None,None,1,None,'Bağlantı değişti')
    def same_ap():
        c=wlan.current()
        return bool(c and c.raw==raw and c.is_open and c.bssid==start.bssid)
    probes = []
    attempts = 3
    for _ in range(attempts):
        if stop.is_set(): break
        x = curl_sample(ip, HEALTH_URL)
        if not same_ap(): return Result(signal,None,None,1,None,'Test sırasında erişim noktası değişti')
        probes.append(x)
        stop.wait(.2)
    current = wlan.current()
    if not current or current.raw != raw or not current.is_open or current.bssid != start.bssid:
        return Result(signal,None,None,1,None,'Bağlantı değişti')
    times = [x for x in probes if x is not None]
    if not times:
        if stop.is_set(): return Result(current.signal,None,None,1,None,'İptal edildi')
        http=probe(ip,PORTAL_URL,run_cmd)
        if not same_ap(): return Result(signal,None,None,1,None,'Test sırasında erişim noktası değişti')
        sample = None
        if not stop.is_set() and len(probes) == attempts:
            try:
                if wlan.ipv4() == ip and same_ap():
                    sample = Round(time.monotonic(), tuple(probes))
            except (OSError, subprocess.TimeoutExpired):
                pass
        return Result(current.signal,None,None,1,None,portal_state(False,http),
                      bssid=start.bssid, performance_round=sample)
    speeds = ()
    if full:
        speeds, interrupted = collect(lambda url:curl_sample(ip,url,True),stop,same_ap)
        if interrupted:
            return Result(signal,None,None,1,None,'İptal edildi' if stop.is_set() else 'Test sırasında erişim noktası değişti')
    current = wlan.current()
    if not current or current.raw != raw or not current.is_open or current.bssid != start.bssid:
        return Result(signal,None,None,1,None,'Bağlantı değişti')
    if stop.is_set(): return Result(current.signal,None,None,1,None,'İptal edildi')
    try: same_ip = wlan.ipv4()==ip
    except (OSError,subprocess.TimeoutExpired): same_ip=False
    if not same_ip or not same_ap(): return Result(signal,None,None,1,None,'Test sırasında IP veya erişim noktası değişti')
    if stop.is_set(): return Result(current.signal,None,None,1,None,'İptal edildi')
    return Result(current.signal,statistics.median(times),
                  statistics.mean(abs(b-a) for a,b in zip(times,times[1:])) if len(times)>1 else None,
                  1-len(times)/attempts,aggregate(speeds),
                  describe(speeds) if full else 'Çevrimiçi', bssid=start.bssid,server_samples=speeds,
                  performance_round=Round(time.monotonic(), tuple(probes), speeds))



# Live telemetry is separate from benchmark results and never changes network choice.
LIVE_INTERVAL = 5
PROBE_INTERVAL = 15
LIVE_WINDOW = 300


def connection_key(c):
    return (c.raw, c.bssid, c.is_open) if c else None


@dataclasses.dataclass(frozen=True)
class LiveSample:
    timestamp: float
    key: tuple | None
    rx: float | None = None
    tx: float | None = None
    signal: int | None = None
    link: float | None = None
    testing: bool = False
    status: str = ''


@dataclasses.dataclass(frozen=True)
class LiveProbe:
    timestamp: float
    key: tuple
    latency: float | None
    generation: int = 0


def live_sample(previous, counters, now, current, testing=False):
    """Return sample and baseline; discard counter resets, long gaps and AP changes."""
    key=connection_key(current)
    rate=None
    if key and counters is not None and previous is not None:
        old_time,old_key,old_counts,old_testing=previous
        if key==old_key and testing==old_testing and 0<now-old_time<=LIVE_INTERVAL*3:
            rate=traffic_rate(old_counts,counters,now-old_time)
    baseline=(now,key,counters,testing) if key and counters is not None else None
    status='Bağlı değil' if not key else ('Sayaç okunamadı' if counters is None else ('Ölçülüyor' if rate is not None else 'Yeni sayaç örneği bekleniyor'))
    return LiveSample(now,key,rate[0] if rate is not None else None,rate[1] if rate is not None else None,
                      current.signal if current else None,current.rx_mbps if current else None,testing,status),baseline


def probe_stats(probes, key, now, generation=None):
    values=[p for p in probes if p.key==key and 0<=now-p.timestamp<=LIVE_WINDOW and (generation is None or p.generation==generation)][-10:]
    if not values: return None,None,None,0
    ok=[p.latency for p in values if p.latency is not None]
    jitter=[abs(b.latency-a.latency) for a,b in zip(values,values[1:]) if a.latency is not None and b.latency is not None and b.timestamp-a.timestamp<=PROBE_INTERVAL*2]
    return (statistics.median(ok) if ok else None,statistics.mean(jitter) if jitter else None,
            100*len(ok)/len(values),len(values))


def chart_segments(samples, field, key, now, max_gap, generation=None):
    """Never connect missing, stale, foreign-AP or incompatible measurement points."""
    result=[]; segment=[]; last=None
    for sample in samples:
        value=getattr(sample,field)
        valid=(sample.key==key and key is not None and 0<=now-sample.timestamp<=LIVE_WINDOW
               and value is not None and (generation is None or getattr(sample,'generation',None)==generation))
        if not valid or (last is not None and (sample.timestamp-last.timestamp>max_gap or getattr(sample,'testing',False)!=getattr(last,'testing',False))):
            if segment: result.append(segment)
            segment=[]
        if valid: segment.append((sample.timestamp,value)); last=sample
        else: last=None
    if segment: result.append(segment)
    return result


class LiveSampler(threading.Thread):
    """Read-only second WLAN handle; no scanning, association or internet requests."""
    def __init__(self, adapter_guid, events, stop, enabled, testing):
        super().__init__(daemon=True)
        self.guid=adapter_guid; self.events=events; self.stop=stop; self.enabled=enabled; self.testing=testing
    def run(self):
        wlan=None; previous=None
        try:
            while not self.stop.is_set():
                if not self.enabled.wait(1):
                    previous=None; continue
                if self.stop.is_set(): break
                started=time.monotonic()
                try:
                    if wlan is None: wlan=WLAN(self.guid)
                    before=wlan.current(); test_before=self.testing.is_set()
                    counts=wlan.counters() if before else None
                    after=wlan.current(); test_after=self.testing.is_set()
                    if connection_key(before)!=connection_key(after) or test_before!=test_after:
                        previous=None; counts=None
                    sample,previous=live_sample(previous,counts,time.monotonic(),after,test_after)
                except (OSError,RuntimeError,ValueError,subprocess.TimeoutExpired) as e:
                    previous=None
                    sample=LiveSample(time.monotonic(),None,status='Canlı ölçüm: '+str(e))
                if self.enabled.is_set() and not self.stop.is_set(): self.events.put(('live_sample',sample))
                self.stop.wait(max(.2,LIVE_INTERVAL-(time.monotonic()-started)))
        finally:
            if wlan: wlan.close()


MIN_SIGNAL = 30

class Worker(threading.Thread):
    def __init__(self, commands, events, stop, cancel=None, testing=None):
        super().__init__(daemon=True); self.commands=commands; self.events=events; self.stop=stop
        self.cancel=cancel if cancel is not None else threading.Event()
        self.approved=set(); self.auto=False; self.networks=[]; self.results={}; self.last_compare=0
        self.last_scan=0; self.last_health=0; self.bad=0; self.last_attempt={}; self.last_traffic=0
        self.mode='Dengeli'; self.custom_weights=DEFAULT_WEIGHTS; self.policy=POLICIES[self.mode]; self.budget=Budget(); self.wlan=None
        self.traffic=None; self.last_defer=0; self.paused_until=0
        self.aps=[]; self.ap_results={}; self.ap_error=None; self.ranks={}; self.conflicted_ssids=set()
        self.testing=testing if testing is not None else threading.Event()
        self.live_enabled=False; self.last_live_probe=-math.inf; self.live_generation=0
        self.learning=Learning(); self.learning_attempts={}
        self.recovery_enabled=True; self.recovery_due=0; self.recovery_failures=0; self.last_good=None
        self.pacer=ScanPacer(); self.snapshot_cache=SnapshotCache()
        self.adaptive_scan=True; self.battery_saver=True; self.on_battery=False
        self.last_power=-math.inf; self.last_monitor=-math.inf; self.scan_count=0
        self.profile_engine=ProfileEngine(); self.profile_epoch=0; self.profile_due=0
        self.switch_guard=SwitchGuard(); self.ap_guard=SwitchGuard(); self.trial_guard=SwitchGuard()
    def set_profile(self, value):
        mode, weights = value if isinstance(value,tuple) else (value,self.custom_weights)
        if mode not in POLICIES: raise ValueError('Geçersiz profil')
        weights=validate_weights(weights)
        self.mode,self.custom_weights,self.policy=mode,weights,POLICIES[mode]

    def configure_profile_auto(self, enabled, baseline, weights, epoch):
        self.profile_epoch=epoch
        self.profile_engine.configure(enabled,baseline)
        self.profile_due=0
        self.set_profile((baseline,weights))
        self.emit('effective_profile',(epoch,self.mode))
        self.publish(); self.publish_resources()

    def tick_auto_profile(self, now):
        engine=self.profile_engine
        if not engine.enabled: return
        if self.stop.is_set() or self.testing.is_set() or now<self.paused_until or not self.commands.empty():
            engine.reset(); return
        if now<self.profile_due: return
        self.profile_due=now+PROFILE_INTERVAL
        try:
            text,bad=load_rules(settings_path().with_name('application-rules.txt'))
            if bad: engine.reset(); return
            rules=parse_rules(text)
            target=engine.observe(process_names(),rules,self.mode,now)
            if target is None: return
            before=connection_key(self.wlan.current())
            # A fresh traffic sample must meet both profiles' idle thresholds.
            if before is not None:
                if not self.idle() or self.traffic is None or sum(self.traffic)>POLICIES[target].idle_mbps:
                    return
            if self.stop.is_set() or not self.commands.empty() or connection_key(self.wlan.current())!=before:
                engine.reset(); return
            latest,bad=load_rules(settings_path().with_name('application-rules.txt'))
            if bad or latest!=text or not engine.confirmed(process_names(),rules,target):
                engine.reset(); return
            if self.stop.is_set() or not self.commands.empty(): engine.reset(); return
            self.set_profile(target); engine.committed(time.monotonic())
            self.emit('effective_profile',(self.profile_epoch,self.mode))
            self.publish(); self.publish_resources(); self.log('Otomatik profil: '+self.mode)
        except (OSError,RuntimeError,ValueError,AttributeError,subprocess.TimeoutExpired):
            engine.reset()

    def emit(self, kind, value):
        if kind=='busy':
            if value: self.testing.set()
            else: self.testing.clear()
        self.events.put((kind,value))
    def log(self, s):
        import logging
        logging.getLogger('wifipilot').info('%s',s)
        self.emit('log',s)
    def publish(self):
        self.ranks=candidate_ranks(self.networks,self.aps,self.ap_results,time.monotonic(),self.policy.compare*2,self.learning)
        current=self.wlan.current()
        self.emit('snapshot',(list(self.networks),dict(self.results),current,set(self.approved),dict(self.ranks)))
        self.budget.remaining(self.policy.limit)
        self.emit('budget',(self.budget.used,self.policy.limit))
        now=time.monotonic(); key=frozenset(self.approved)
        for kind,ttl,build in (('learning',60,self.learning.snapshot),('prediction',300,self.learning.predictive_snapshot)):
            changed,value=self.snapshot_cache.get(kind,key,now,ttl,lambda:build(self.approved))
            if changed: self.emit(kind,value)
        self.emit('ap_snapshot',(list(self.aps),dict(self.ap_results),current,self.ap_error,{n.raw for n in self.networks}))
    def scan(self):
        self.emit('scanning',True)
        try:
            self._collect_networks()
        finally:
            self.emit('scanning',False)

    def _collect_networks(self):
        # Never reuse a previous candidate inventory after a failed scan.
        self.networks=[]; self.aps=[]; self.ranks={}
        try:
            self.networks=self.wlan.scan(self.stop)
        except (OSError,RuntimeError,ValueError) as e:
            self.last_scan=time.monotonic(); self.ap_error='Tarama başarısız: '+str(e)
            self.log(self.ap_error); self.publish(); self.publish_resources()
            return
        self.last_scan=time.monotonic(); self.scan_count+=1
        self.pacer.observe(self.wlan.current() if not self.auto or self.bad<2 else None,self.networks)
        self.results=prune_recent(self.results,self.last_scan,lambda r:r.timestamp)
        self.ap_results=prune_recent(self.ap_results,self.last_scan,lambda r:r.timestamp)
        self.last_attempt=prune_recent(self.last_attempt,self.last_scan,lambda t:t)
        self.learning_attempts=prune_recent(self.learning_attempts,time.time(),lambda t:t,max_age=86400*30)
        if not self.stop.is_set():
            try:
                self.aps=self.wlan.access_points(); self.ap_error=None
                self.conflicted_ssids=refresh_conflicts(self.conflicted_ssids & self.approved,self.aps)
                if self.conflicted_ssids & {n.raw for n in self.networks}:
                    self.defer('Aynı SSID farklı güvenlik türleriyle görülmüş; ilgili ağlara yeni bağlantı engellendi.')
            except (OSError,RuntimeError,ValueError) as e:
                self.aps=[]; self.ap_error=str(e); self.log('BSS analizi: '+str(e))
        self.publish(); self.publish_resources()
    def publish_resources(self):
        self.emit('resources',(self.pacer.interval(self.policy.scan,self.adaptive_scan,self.battery_saver and self.on_battery),self.scan_count,self.on_battery))
    def refresh_power(self,now):
        if now-self.last_power>=30:
            self.last_power=now; self.on_battery=on_battery()
            self.publish_resources()
    def security_blocked(self, raw):
        return raw in self.conflicted_ssids or raw in mixed_ssids(self.aps)
    def eligible(self):
        ranks=candidate_ranks(self.networks,self.aps,self.ap_results,time.monotonic(),self.policy.compare*2,self.learning)
        self.ranks=ranks
        blocked=self.conflicted_ssids | mixed_ssids(self.aps)
        return sorted((n for n in self.networks if n.raw in self.approved and n.signal>=MIN_SIGNAL and n.raw not in blocked),
                      key=lambda n:(ranks[n.raw][0],n.signal),reverse=True)
    def connect(self, raw, restoring=False):
        token=threading.Event() if restoring else self.cancel
        if token.is_set() or (self.stop.is_set() and not restoring) or raw not in self.approved: return False
        c=self.wlan.current()
        if c and (not c.is_open or c.raw not in self.approved):
            self.log('Mevcut onaysız/şifreli bağlantı korunuyor.'); return False
        if self.security_blocked(raw):
            if c and c.raw==raw and c.is_open: return True
            self.log('Güvenlik türü çakışması; yeni bağlantı engellendi: '+label(raw)); return False
        try:
            self.log('Bağlanılıyor: '+label(raw))
            return self.wlan.connect(raw,token)
        except (OSError,RuntimeError) as e:
            self.log(str(e)); return False
    def save_result(self, raw, r):
        self.results[raw]=r
        if r.performance_round is not None and raw in self.approved and r.bssid:
            self.emit('performance_round', (raw, r.bssid, r.performance_round))
        if r.bssid: self.ap_results[(raw,r.bssid)]=r
        try: record(raw,r,self.mode)
        except OSError as e: self.log('Geçmiş yazılamadı: '+str(e))
    def idle(self):
        # Take two fresh samples; do not allow failed statistics to authorize switching.
        before=self.wlan.counters(); t=time.monotonic()
        if self.stop.wait(2): return False
        after=self.wlan.counters(); rate=traffic_rate(before,after,time.monotonic()-t)
        self.traffic=rate; self.emit('traffic',rate)
        return rate is not None and sum(rate)<=self.policy.idle_mbps
    def defer(self, text):
        if time.monotonic()-self.last_defer>=30:
            self.log(text); self.last_defer=time.monotonic()
    def compare(self, automatic=False, current_only=False):
        if automatic and not self.commands.empty(): return
        c=self.wlan.current(); original=c.raw if c else None
        if c and (not c.is_open or c.raw not in self.approved):
            self.log('Mevcut onaysız/şifreli ağ korunuyor.'); return
        started=time.monotonic()
        if c and not current_only and self.security_blocked(c.raw):
            # We cannot safely promise rollback to an ambiguous SSID.
            if automatic: self.last_compare=started
            self.defer('Mevcut ağda güvenlik türü çakışması var; ağ değiştirilmedi. Windows menüsünden doğrula.')
            return
        if automatic and c and not current_only and self.switch_guard.holding(started,self.bad):
            # Monitor health normally; only postpone disruptive full comparisons.
            self.last_compare=started-self.policy.compare+60
            self.defer('Son ağ değişimi yakın; kararlı bağlantı korunuyor.'); return
        candidates=self.eligible()
        if automatic and not current_only:
            candidates=[n for n in candidates if n.raw==original or self.switch_guard.allowed(n.raw,started)]
        if current_only:
            if not original: self.log('Ölçmek için onaylı açık ağa bağlan.'); return
            keys=[original]
        else:
            keys=[n.raw for n in candidates[:self.policy.candidates]]
            if original in self.approved: keys=[original]+[k for k in keys if k!=original][:self.policy.candidates-1]
            if automatic:
                before=keys
                keys=explore(keys,[n.raw for n in candidates],original,self.ranks,self.learning,attempts=self.learning_attempts)
                if keys!=before: self.log('Keşif adayı: '+label(next(k for k in keys if k not in before)))
        if not keys:
            if automatic: self.last_compare=started
            self.defer('Onaylı, yeterli sinyalli ve yeniden denenebilir açık ağ yok.'); return
        if self.budget.remaining(self.policy.limit)<TEST_RESERVE_MB:
            self.last_compare=time.monotonic(); self.defer('Günlük hız testi bütçesi doldu; bağlantı korunuyor.'); return
        # Avoid repeated disruption when there is nothing to compare and current is healthy.
        if automatic and c and len(keys)==1 and self.bad<2 and self.results.get(original) and self.results[original].online and self.results[original].bssid==c.bssid and self.results[original].mbps is not None and time.monotonic()-self.results[original].timestamp<self.policy.compare*2:
            self.last_compare=time.monotonic(); return
        if automatic and c and not self.idle():
            self.last_compare=time.monotonic()-self.policy.compare+60
            self.defer('Trafik var veya ölçülemedi; otomatik hız testi/geçiş ertelendi.'); return
        if self.stop.is_set(): return
        self.cancel.clear(); self.last_compare=time.monotonic(); round_results={}; attempted=set(); target=None
        self.emit('busy',True)
        expected_key=connection_key(c); external_change=False
        try:
            for raw in keys:
                if self.stop.is_set() or self.cancel.is_set() or (automatic and not self.commands.empty()): break
                # Do not override a connection changed outside this round.
                if connection_key(self.wlan.current())!=expected_key:
                    external_change=True; self.log('Bağlantı dışarıdan değişti; karşılaştırma durduruldu.'); break
                if automatic and raw!=original and self.wlan.current() is not None and not self.idle():
                    self.log('Yeni trafik algılandı; karşılaştırma durduruldu.'); break
                if connection_key(self.wlan.current())!=expected_key:
                    external_change=True; break
                if automatic and not self.commands.empty(): break
                if not self.budget.reserve(self.policy.limit):
                    self.log('Bütçe dolu veya kaydedilemedi; test durduruldu.'); break
                attempted.add(raw); self.last_attempt[raw]=time.monotonic()
                signal=next((n.signal for n in candidates if n.raw==raw),c.signal if c and c.raw==raw else 0)
                joined=self.connect(raw)
                observed_current=self.wlan.current(); observed=connection_key(observed_current)
                if observed is not None and observed!=expected_key and (observed[0]!=raw or not observed_current.is_open):
                    external_change=True; self.log('Bağlanma sırasında başka ağ seçildi; işlem durduruldu.'); break
                expected_key=observed
                if not joined: r=Result(signal,None,None,1,None,'Bağlanılamadı')
                else:
                    self.log('Ölçülüyor: '+label(raw)); r=measure(self.wlan,raw,signal,self.cancel)
                if self.cancel.is_set() or self.stop.is_set(): break
                if connection_key(self.wlan.current())!=expected_key:
                    external_change=True; self.log('Ölçüm sırasında bağlantı değişti; seçim iptal edildi.'); break
                self.learning_attempts[raw]=time.time()
                round_results[raw]=r; self.save_result(raw,r)
                if r.online and r.failure<.5: self.switch_guard.success(raw)
                elif raw!=original: self.switch_guard.failure(raw,time.monotonic())
                try: self.learning.observe(raw,r)
                except OSError as e: self.log('Öğrenme kaydı yazılamadı: '+str(e))
                finally: self.snapshot_cache.clear()
                self.publish()
                self.log(f'{label(raw)}: {r.status}; mod puanı: {mode_score(r,score_mode(self.mode,self.custom_weights)) if r.score is not None else "—"}')
            if connection_key(self.wlan.current())!=expected_key:
                external_change=True
            if not external_change and not self.cancel.is_set() and not self.stop.is_set() and (not automatic or self.commands.empty()):
                margin=self.switch_guard.margin(self.policy.margin,time.monotonic(),self.bad) if automatic else self.policy.margin
                target=choose(round_results,original,margin,score_mode(self.mode,self.custom_weights))
                # Never deliberately choose an unverified candidate just because association succeeded.
                before=self.wlan.current()
                if connection_key(before)!=expected_key:
                    external_change=True; target=None
                if automatic and not self.commands.empty(): target=None
                joined=bool(target and self.connect(target))
                actual=self.wlan.current()
                if connection_key(actual)!=connection_key(before) and actual is not None and (actual.raw!=target or not actual.is_open):
                    external_change=True; joined=False
                    self.log('Son bağlantı sırasında dışarıdan ağ seçildi; geri dönüş uygulanmayacak.')
                expected_key=connection_key(actual)
                if joined:
                    expected=round_results[target]
                    if not actual or actual.raw!=target or not actual.is_open:
                        target=None
                    else:
                        rejoined=not before or before.raw!=target or before.bssid!=actual.bssid
                        changed=bool(expected.bssid and actual.bssid!=expected.bssid)
                        if rejoined or changed:
                            self.log('Seçilen ağa dönüş: internet yeniden doğrulanıyor.')
                            checked=measure(self.wlan,target,actual.signal,self.cancel,False)
                            if connection_key(self.wlan.current())!=connection_key(actual):
                                external_change=True; target=None
                            elif not checked.online or checked.failure>=.5:
                                self.save_result(target,checked)
                                if target!=original and not self.cancel.is_set() and not self.stop.is_set():
                                    self.switch_guard.failure(target,time.monotonic())
                                target=None
                            elif changed and target!=original:
                                # A healthy but different AP is not the speed-tested candidate.
                                self.save_result(target,checked)
                                self.log('Seçilen ağ farklı BSSID ile bağlandı; hız üstünlüğü doğrulanamadı.')
                                target=None
                            elif not changed and expected.mbps is not None and checked.bssid==expected.bssid:
                                self.save_result(target,dataclasses.replace(checked,mbps=expected.mbps,timestamp=expected.timestamp,status='Yeniden doğrulandı; '+(describe(expected.server_samples) if expected.server_samples else 'hız son testten'),server_samples=expected.server_samples))
                            else:
                                self.save_result(target,checked)
                    if target and (self.cancel.is_set() or self.stop.is_set() or (automatic and not self.commands.empty())): target=None
                    if target: self.log('Seçilen ağ: '+label(target)); self.bad=0; self.last_good=target; self.recovery_failures=0; self.recovery_due=0
                    else: self.log('Yeni erişim noktası doğrulanamadı.')
                else:
                    if target and target!=original and not external_change and not self.cancel.is_set() and not self.stop.is_set():
                        self.switch_guard.failure(target,time.monotonic())
                    target=None; self.log('Doğrulanmış internet bağlantısı seçilemedi.')
        finally:
            if original and not external_change and (not target or self.cancel.is_set() or self.stop.is_set()):
                try:
                    now=self.wlan.current()
                    if connection_key(now)!=expected_key:
                        self.log('Geri dönüş öncesi bağlantı değişti; mevcut seçim korunuyor.')
                    elif not now or (now.is_open and now.raw in attempted and now.raw!=original):
                        if self.connect(original,restoring=True): self.log('Önceki ağa yeniden bağlanıldı; internet ayrıca kontrol edilmeli.')
                        else: self.log('Önceki ağ geri yüklenemedi; Windows Wi-Fi menüsünü kontrol et.')
                except Exception as e: self.log('Geri yükleme hatası: '+str(e))
            self.last_health=time.monotonic(); self.emit('busy',False)
            self.publish()
        if target and target!=original and not self.cancel.is_set() and not self.stop.is_set():
            actual=self.wlan.current()
            if actual and actual.raw==target and actual.is_open:
                self.switch_guard.committed(time.monotonic()); self.switch_guard.success(target)
                self.emit('switch_confirmed',label(target))
    def roam_ap(self, selection):
        """Manual, same-SSID experiment, only with auto switching disabled."""
        if self.auto or self.stop.is_set(): self.log('AP geçişi için otomatik geçişi kapat.'); return
        raw, target, original_key=selection
        original=self.wlan.current()
        if connection_key(original)!=original_key or not original or original.raw!=raw:
            self.log('Mevcut bağlantı değişti; AP geçişi iptal.'); return
        key=(raw,target)
        if not self.ap_guard.allowed(key,time.monotonic()): self.log('AP yeniden deneme süresi dolmadı.'); return
        self.cancel.clear(); self.emit('busy',True)
        attempted=False; committed=False; external=False
        expected=original_key
        try:
            # Refresh visible inventory and reject stale selections.
            self.scan()
            if self.cancel.is_set() or self.stop.is_set() or connection_key(self.wlan.current())!=original_key: return
            options=ap_candidates(original,self.aps,self.approved,{n.raw for n in self.networks})
            if self.security_blocked(raw) or not any(a.bssid==target for a in options): self.log('AP artık uygun değil.'); return
            if not self.idle(): self.log('Aktif trafik veya ölçüm hatası; AP geçişi ertelendi.'); return
            if self.cancel.is_set() or self.stop.is_set() or not self.commands.empty() or connection_key(self.wlan.current())!=original_key: return
            attempted=True
            joined=self.wlan.connect(raw,self.cancel,bssid=target)
            actual=self.wlan.current(); expected=connection_key(actual)
            if actual and expected not in (original_key,(raw,target,True)):
                external=True; self.log('Beklenmeyen AP/ağ seçildi; mevcut bağlantı korunuyor.'); return
            if not joined or expected!=(raw,target,True): self.log('İstenen BSSID doğrulanamadı.'); return
            if self.cancel.is_set() or self.stop.is_set(): return
            checked=measure(self.wlan,raw,actual.signal,self.cancel,False)
            if connection_key(self.wlan.current())!=expected: external=True; return
            if self.cancel.is_set() or self.stop.is_set(): return
            if not checked.online or checked.failure>=.5 or checked.bssid!=target:
                self.log('Yeni AP internet doğrulaması başarısız.'); return
            self.save_result(raw,checked)
            self.ap_guard.success(key); self.switch_guard.committed(time.monotonic())
            self.last_good=raw; self.bad=0; self.recovery_failures=0; self.recovery_due=0
            committed=True; self.log('BSSID doğrulandı: '+mac_text(target))
        except (OSError,RuntimeError,ValueError) as exc: self.log('AP geçiş hatası: '+str(exc))
        finally:
            try:
                if attempted and not committed and not external:
                    if not self.cancel.is_set() and not self.stop.is_set(): self.ap_guard.failure(key,time.monotonic())
                    actual=self.wlan.current(); actual_key=connection_key(actual)
                    if actual_key==expected and actual_key!=original_key and actual_key in (None,(raw,target,True)):
                        if raw in self.approved:
                            restored=self.wlan.connect(raw,threading.Event(),bssid=original.bssid)
                            self.log('Önceki BSSID geri yüklendi; internet ayrıca kontrol edilmeli.' if restored else 'Önceki BSSID geri yüklenemedi; Windows Wi-Fi menüsünü kontrol et.')
                    elif actual_key!=original_key: self.log('Bağlantı değişti; otomatik geri dönüş yapılmadı.')
            finally:
                self.last_health=time.monotonic(); self.emit('busy',False); self.publish()

    def adapter_inventory(self, test=False):
        # All work is serialized in the existing worker; automatic transitions are disabled
        # for manual comparisons, and results are not fed into single-adapter learning.
        if test and self.auto:
            self.log('Çoklu adaptör testi için otomatik geçişi kapat.'); return
        if test and self.stop.is_set(): return
        devices=ordered_adapters(self.wlan.adapters(),self.wlan.guid.text())
        primary=self.wlan.current(); rows=[]
        if test: self.cancel.clear(); self.emit('busy',True)
        try:
            for d in devices:
                if self.stop.is_set() or (test and self.cancel.is_set()): break
                is_primary=d.guid==self.wlan.guid.text(); other=None; c=None; r=None; status=''
                try:
                    other=self.wlan if is_primary else WLAN(d.guid)
                    c=other.current()
                    status='Bağlı' if c else 'Bağlı değil'
                    if test:
                        if not eligible_connection(c,self.approved): status='Onaylı açık bağlantı gerekli'
                        elif identity(self.wlan.current())!=identity(primary): status='Ana bağlantı değişti; test durdu'
                        elif not self.idle(): status='Ana adaptörde trafik var veya ölçülemedi'
                        else:
                            before=other.counters(); t=time.monotonic()
                            if self.stop.wait(2) or self.cancel.is_set(): break
                            rate=traffic_rate(before,other.counters(),time.monotonic()-t)
                            if rate is None or sum(rate)>self.policy.idle_mbps: status='Adaptör meşgul veya trafik ölçülemedi'
                            else:
                                ip=other.ipv4()
                                def guard(): return not self.stop.is_set() and not self.cancel.is_set()
                                if not ip or not unique_ipv4(ip,d.guid,source_addresses()): status='Kaynak IPv4 doğrulanamadı'
                                elif not guard(): status='İptal edildi'
                                elif not self.budget.reserve(self.policy.limit): status='Günlük test bütçesi yetersiz'
                                else:
                                    safe=GuardedAdapter(other,self.wlan,primary,c,ip,guard)
                                    self.log('Adaptör ölçümü: '+d.description)
                                    measured=measure(safe,c.raw,c.signal,self.cancel)
                                    if safe.current() is None or other.ipv4()!=ip or not unique_ipv4(ip,d.guid,source_addresses()): status='Bağlantı/kaynak değişti; sonuç reddedildi'
                                    else: r=measured; status=r.status
                except (OSError,RuntimeError,ValueError,subprocess.TimeoutExpired) as e: status=str(e)
                finally:
                    if other is not None and not is_primary: other.close()
                rows.append(AdapterRow(d,is_primary,c,r,status)); self.emit('adapter_rows',list(rows))
                if test and identity(self.wlan.current())!=identity(primary): break
        finally:
            if test:
                self.emit('busy',False); self.publish()
            self.emit('adapter_rows',list(rows))

    def adapter_trial(self, guid):
        # Explicitly requested one-shot trial. Never modify routes or disconnect either WLAN.
        if self.auto or self.stop.is_set():
            self.log('Alternatif test: önce otomatik geçişi kapat.'); return
        self.cancel.clear(); self.emit('busy',True)
        other=None; rows=[]; requested=False
        def say(msg): self.emit('adapter_trial_status',msg); self.log('Alternatif test: '+msg)
        try:
            primary=self.wlan.current(); main_guid=self.wlan.guid.text()
            devices=self.wlan.adapters()
            device=next((d for d in devices if d.guid==guid and d.guid!=main_guid),None)
            main_device=next((d for d in devices if d.guid==main_guid),None)
            if not device or device.state!=DISCONNECTED or not main_device:
                say('Bağlı olmayan ikinci adaptör seçilmeli.'); return
            if not eligible_connection(primary,self.approved):
                say('Ana adaptör onaylı açık ağa bağlı olmalı.'); return
            token=TrialToken(self.stop,self.cancel,self.wlan,primary,lambda:not self.commands.empty())
            other=WLAN(guid)
            if other.current() is not None or other.state()!=DISCONNECTED or token.is_set():
                say('Adaptör veya bağlantı durumu değişti.'); return
            if not self.idle() or token.is_set():
                say('Ana adaptör meşgul veya işlem iptal edildi.'); return
            networks=other.scan(token)
            # A second adapter may see a different RF environment; independently check it.
            conflicts=mixed_ssids(other.access_points()) | self.conflicted_ssids | mixed_ssids(self.aps)
            networks=[n for n in networks if n.raw not in conflicts]
            n=pick_candidate(networks,self.approved,primary,
                lambda raw:self.trial_guard.allowed((guid,raw),time.monotonic()))
            if token.is_set() or other.current() is not None or other.state()!=DISCONNECTED:
                say('Tarama sırasında durum değişti.'); return
            if n is None:
                say('Uygun, onaylı alternatif açık ağ bulunamadı.'); return
            if self.budget.remaining(self.policy.limit)<2*TEST_RESERVE_MB:
                say('İki ölçüm için günlük bütçe yetersiz.'); return
            if not self.idle() or token.is_set():
                say('Ana adaptör meşgul veya işlem iptal edildi.'); return
            ip=self.wlan.ipv4()
            if not ip or not unique_ipv4(ip,main_guid,source_addresses()) or token.is_set():
                say('Ana kaynak IPv4 doğrulanamadı.'); return
            if not self.budget.reserve(self.policy.limit):
                say('Ana ölçüm bütçesi ayrılamadı.'); return
            base_guard=GuardedAdapter(self.wlan,self.wlan,primary,primary,ip,lambda:not token.is_set())
            base=measure(base_guard,primary.raw,primary.signal,token)
            if (token.is_set() or self.wlan.ipv4()!=ip or not unique_ipv4(ip,main_guid,source_addresses())
                    or base.score is None or base.failure>=.5):
                say('Ana ölçüm geçersiz; alternatif ağa bağlanılmadı.'); return
            rows.append(AdapterRow(main_device,True,primary,base,base.status)); self.emit('adapter_rows',list(rows))
            # Recheck idle traffic and adapter state before issuing an asynchronous WLAN request.
            if (not self.idle() or token.is_set() or other.current() is not None
                    or other.state()!=DISCONNECTED or n.raw not in self.approved):
                say('Bağlantı durumu veya trafik değişti; test ertelendi.'); return
            if not self.budget.reserve(self.policy.limit):
                say('Alternatif ölçüm bütçesi ayrılamadı.'); return
            if token.is_set(): say('İptal edildi.'); return
            requested=True
            say('İkinci adaptör bağlanıyor: '+label(n.raw))
            connected=other.connect(n.raw,token,require_disconnected=True)
            c=other.current()
            if token.is_set(): say('İptal/durum değişikliği; ikinci adaptörü Windows üzerinden kontrol et.'); return
            if not connected or not eligible_connection(c,self.approved) or c.raw!=n.raw:
                self.trial_guard.failure((guid,n.raw),time.monotonic())
                say('Alternatif bağlantı doğrulanamadı.'); return
            if not self.idle() or token.is_set(): say('Ana adaptör meşgul; alternatif ölçüm yapılmadı.'); return
            before=other.counters(); t=time.monotonic()
            if token.wait(2): say('İptal edildi.'); return
            rate=traffic_rate(before,other.counters(),time.monotonic()-t)
            if rate is None or sum(rate)>self.policy.idle_mbps:
                say('İkinci adaptör meşgul veya trafik ölçülemedi.'); return
            # Wait briefly for DHCP; no system configuration changes.
            other_ip=None
            for _ in range(4):
                if token.is_set() or identity(other.current())!=identity(c): break
                other_ip=other.ipv4()
                if other_ip: break
                if token.wait(1): break
            if (token.is_set() or not other_ip or other_ip==ip or identity(other.current())!=identity(c)
                    or not unique_ipv4(other_ip,guid,source_addresses()) or self.wlan.ipv4()!=ip):
                say('Alternatif kaynak IPv4/bağlantı doğrulanamadı.'); return
            guard=GuardedAdapter(other,self.wlan,primary,c,other_ip,lambda:not token.is_set())
            result=measure(guard,c.raw,c.signal,token)
            ips=source_addresses()
            if (guard.current() is None or other.ipv4()!=other_ip or self.wlan.ipv4()!=ip
                    or not unique_ipv4(ip,main_guid,ips) or not unique_ipv4(other_ip,guid,ips) or token.is_set()):
                say('Test sırasında bağlantı/kaynak değişti; sonuç reddedildi.'); return
            rows.append(AdapterRow(device,False,c,result,result.status)); self.emit('adapter_rows',list(rows))
            if result.online and result.failure<.5: self.trial_guard.success((guid,n.raw))
            else: self.trial_guard.failure((guid,n.raw),time.monotonic())
            verdict=trial_comparison(base,result,lambda r:mode_score(r,score_mode(self.mode,self.custom_weights)),self.policy.margin)
            if verdict is None: say('Ortak ve geçerli sunucu ölçümü yok; tercih önerilmedi.')
            else:
                diff,better=verdict
                say(f'Alternatif farkı: {diff:+.1f} puan. '+('Alternatif önerilir.' if better else 'Ana bağlantıyı tercih et.'))
        except (OSError,RuntimeError,ValueError,subprocess.TimeoutExpired) as e:
            say('Ölçüm hatası: '+str(e))
        finally:
            if other is not None: other.close()
            if requested: self.log('İkinci adaptör bağlı kalabilir; Windows Wi-Fi menüsünden yönet. Ana adaptöre bağlantı komutu verilmedi.')
            self.emit('busy',False); self.publish()

    def repair_health(self, active=False):
        self.cancel.clear(); self.emit('busy',True)
        try:
            c=self.wlan.current(); guid=self.wlan.guid.text(); original=identity(c)
            def same(): return not self.stop.is_set() and not self.cancel.is_set() and identity(self.wlan.current())==original
            config=read_config(guid,run_cmd)
            if not same(): raise RuntimeError('Bağlantı değişti veya test iptal edildi.')
            gateway=https=http=None; status=None
            if active:
                if not eligible_connection(c,self.approved): status='Atlandı: onaylı açık bağlantı gerekli.'
                else:
                    ip=self.wlan.ipv4()
                    if not ip or ip not in config.addresses or not unique_ipv4(ip,guid,source_addresses()): status='Atlandı: kaynak IPv4 doğrulanamadı.'
                    else:
                        def guard(): return same() and self.wlan.ipv4()==ip
                        if not guard(): raise RuntimeError('Bağlantı değişti veya test iptal edildi.')
                        targets=[x for x in config.gateways if usable(x) and x!=ip]
                        if len(targets)==1:
                            try:
                                with WindowsEcho() as echo: gateway=(targets[0],echo.sample(ip,targets[0]))
                            except OSError: pass
                        if not guard(): raise RuntimeError('Bağlantı değişti veya test iptal edildi.')
                        https=probe(ip,HEALTH_URL,run_cmd)
                        if not guard(): raise RuntimeError('Bağlantı değişti veya test iptal edildi.')
                        if not https or not https.success: http=probe(ip,PORTAL_URL,run_cmd)
                        if not guard() or not unique_ipv4(ip,guid,source_addresses()): raise RuntimeError('Bağlantı değişti veya test iptal edildi.')
                        status='Tamamlandı'
            if not same() or read_config(guid,run_cmd)!=config or not same(): raise RuntimeError('Yapılandırma değişti veya test iptal edildi.')
            self.emit('health_report',health_report(config,bool(c),status,gateway,https,http))
        except (OSError,RuntimeError,ValueError,KeyError,TypeError,subprocess.TimeoutExpired) as e:
            self.emit('health_report','Sağlık raporu tamamlanamadı: '+str(e))
        finally: self.emit('busy',False)

    def repair_flush(self, authorized=False):
        self.emit('busy',True)
        try:
            if self.stop.is_set(): return
            ok=flush_dns(run_cmd,authorized)
            self.emit('health_report','DNS önbelleği temizlendi. Yeni tanılama başlatabilirsin.' if ok else 'DNS temizleme başarısız. Windows izinlerini kontrol et; otomatik yetki yükseltilmedi.')
        except (OSError,PermissionError,subprocess.TimeoutExpired) as e:
            self.emit('health_report','DNS temizleme tamamlanamadı: '+str(e))
        finally: self.emit('busy',False)

    def security_check(self, expected):
        c=self.wlan.current(); key=connection_key(c)
        if key!=expected or not c or not c.is_open or c.raw not in self.approved:
            self.emit('security_result',(expected,('Bağlantı değişti veya onaylı açık ağ gerekli.',))); return
        self.cancel.clear(); self.emit('busy',True)
        try:
            ip=self.wlan.ipv4()
            def same(): return connection_key(self.wlan.current())==key and self.wlan.ipv4()==ip
            lines=security_verify(ip,run_cmd,same,lambda:self.stop.is_set() or self.cancel.is_set()) if ip else ('IPv4 bulunamadı.',)
            self.emit('security_result',(key,lines or ('Kontrol iptal edildi / ağ veya IP değişti.',)))
        except (OSError,RuntimeError,ValueError,subprocess.TimeoutExpired):
            self.emit('security_result',(key,('Kontrol tamamlanamadı.',)))
        finally: self.emit('busy',False); self.publish()

    def diagnose(self, with_load=False):
        c=self.wlan.current()
        if not c or not c.is_open or c.raw not in self.approved:
            self.emit('diagnostic','Önce kullanma iznin olan açık bir ağı onayla ve bağlan.'); return
        self.cancel.clear(); self.emit('busy',True)
        try:
            key=connection_key(c)
            def same(): return not self.stop.is_set() and connection_key(self.wlan.current())==key
            ip=self.wlan.ipv4()
            if not ip or not same():
                self.emit('diagnostic','IPv4 yok veya bağlantı değişti.'); return
            def sample(): return probe(ip,HEALTH_URL,run_cmd)
            samples=[]
            for _ in range(5):
                if self.cancel.is_set() or not same(): break
                samples.append(sample())
                if self.cancel.wait(.15): break
            if self.cancel.is_set() or not same():
                self.emit('diagnostic','Tanılama iptal edildi / ağ değişti.'); return
            delay,dns,failed,good=summarize(samples)
            http=None if good else probe(ip,PORTAL_URL,run_cmd)
            if not same() or self.cancel.is_set():
                self.emit('diagnostic','Tanılama iptal edildi / ağ değişti.'); return
            def ms(v): return 'ölçülemedi' if v is None else f'{v:.1f} ms'
            known={mac for raw,mac in self.learning.data if raw==c.raw}
            lines=[label(c.raw)+' | '+mac_text(c.bssid),portal_state(good>0,http),
                   f'HTTPS: {ms(delay)} | Başarılı: {good}/{len(samples)} | İstek hatası: %{failed:.0f}',
                   'Sistem DNS çözümleme süresi: '+ms(dns)+' (önbellek dahil; arayüz bağımsız olabilir)',
                   *security_notes(c,self.aps,known)]
            if with_load:
                if good<3: lines.append('Yük testi atlandı: yeterli başarılı başlangıç ölçümü yok.')
                elif not self.idle(): lines.append('Yük testi atlandı: aktif trafik veya ölçülemeyen sayaç.')
                elif not same() or self.cancel.is_set(): lines.append('Yük testi iptal edildi / ağ değişti.')
                elif not self.budget.reserve(self.policy.limit): lines.append('Yük testi atlandı: günlük bütçe yetersiz.')
                else:
                    loaded,count,speed=load_sample(sample,lambda:curl_sample(ip,SPEED_URL,True),self.cancel,same)
                    if loaded is None: lines.append(f'Yük altında yeterli eşzamanlı HTTPS örneği yok ({count}); sonuç yok.')
                    else: lines.append(f'İndirme yükü: {speed:.1f} Mbps | HTTPS: {ms(loaded)} | Fark: {loaded-delay:+.1f} ms ({count} örnek)')
                    lines.append('Kısa indirme testi; ICMP paket kaybı veya kesin bufferbloat derecesi değildir.')
            if self.cancel.is_set() or not same(): lines=['Tanılama iptal edildi / ağ değişti.']
            self.emit('diagnostic','\n'.join(lines))
        except (OSError,RuntimeError,subprocess.TimeoutExpired) as e:
            self.emit('diagnostic','Tanılama tamamlanamadı: '+str(e))
        finally:
            self.emit('busy',False); self.publish()

    def ping_diagnostic(self):
        c=self.wlan.current()
        if not c or not c.is_open or c.raw not in self.approved:
            self.emit('diagnostic','Önce kullanma iznin olan açık bir ağı onayla ve bağlan.'); return
        self.cancel.clear(); self.emit('busy',True)
        try:
            key=connection_key(c)
            def same(): return not self.stop.is_set() and connection_key(self.wlan.current())==key
            ip=self.wlan.ipv4()
            if not ip or not same():
                self.emit('diagnostic','IPv4 yok veya bağlantı değişti.'); return
            with WindowsEcho() as echo:
                results=survey(ip,echo.sample,self.cancel,same)
            if results is None or self.cancel.is_set() or not same() or self.wlan.ipv4()!=ip or not same():
                self.emit('diagnostic','ICMP tanılama iptal edildi / ağ değişti.'); return
            if self.cancel.is_set() or not same():
                self.emit('diagnostic','ICMP tanılama iptal edildi / ağ değişti.'); return
            self.emit('diagnostic',label(c.raw)+' | '+mac_text(c.bssid)+'\n'+format_report(results))
        except (AttributeError,OSError,RuntimeError,ValueError,subprocess.TimeoutExpired) as e:
            self.emit('diagnostic','ICMP tanılama tamamlanamadı: '+str(e))
        finally:
            self.emit('busy',False); self.publish()

    def load_diagnostic(self):
        c=self.wlan.current()
        if not c or not c.is_open or c.raw not in self.approved:
            self.emit('diagnostic','Önce kullanma iznin olan açık bir ağı onayla ve bağlan.'); return
        self.cancel.clear(); self.emit('busy',True)
        try:
            key=connection_key(c)
            def same(): return not self.stop.is_set() and not self.cancel.is_set() and connection_key(self.wlan.current())==key
            ip=self.wlan.ipv4()
            if not ip or not same():
                self.emit('diagnostic','IPv4 yok veya bağlantı değişti.'); return
            if not self.idle():
                self.emit('diagnostic','Yük testi atlandı: aktif trafik veya ölçülemeyen sayaç.'); return
            if self.budget.remaining(self.policy.limit)<RESERVE_MB:
                self.emit('diagnostic','Yük testi atlandı: günlük bütçe yetersiz (48 MB).'); return
            with WindowsEcho() as echo:
                baseline=survey(ip,echo.sample,self.cancel,same,count=BASELINE_COUNT,targets=(TARGET,))
                if baseline is None or not same() or self.wlan.ipv4()!=ip:
                    self.emit('diagnostic','Yük testi iptal edildi / ağ değişti.'); return
                base=baseline[TARGET]
                if base.received<5 or base.loss is None:
                    self.emit('diagnostic','Yük testi atlandı: boşta yeterli geçerli ICMP ölçümü yok.'); return
                phases=[]
                for direction,name in (('down','İndirme'),('up','Yükleme')):
                    if not same() or self.wlan.ipv4()!=ip:
                        self.emit('diagnostic','Yük testi iptal edildi / ağ değişti.'); return
                    if not self.idle():
                        if not same():
                            self.emit('diagnostic','Yük testi iptal edildi / ağ değişti.'); return
                        self.emit('diagnostic',format_load_report(base,phases)+'\n'+name+' atlandı: aktif trafik.'); return
                    if not same() or self.wlan.ipv4()!=ip:
                        self.emit('diagnostic','Yük testi iptal edildi / ağ değişti.'); return
                    if not self.budget.reserve(self.policy.limit):
                        self.emit('diagnostic',format_load_report(base,phases)+'\n'+name+' atlandı: bütçe kaydedilemedi.'); return
                    self.log(name+' yük testi başladı.')
                    result=loaded_phase(lambda:echo.sample(ip,TARGET),lambda:transfer(ip,direction),self.cancel,same)
                    if result is None or not same() or self.wlan.ipv4()!=ip or not same():
                        self.emit('diagnostic','Yük testi iptal edildi / ağ değişti.'); return
                    phases.append((name,result))
            self.emit('diagnostic',label(c.raw)+' | '+mac_text(c.bssid)+'\n'+format_load_report(base,phases))
        except (AttributeError,OSError,RuntimeError,ValueError,subprocess.TimeoutExpired) as e:
            self.emit('diagnostic','Yük testi tamamlanamadı: '+str(e))
        finally:
            self.emit('busy',False); self.publish()

    def expire_pause(self, now=None):
        now=time.monotonic() if now is None else now
        if self.paused_until and now>=self.paused_until:
            self.paused_until=0; self.emit('resumed',None); self.log('Duraklatma süresi doldu.')
    def recover(self, now=None):
        """Offline-only recovery; no download test, bounded retries and backoff."""
        now=time.monotonic() if now is None else now
        if not self.auto or not self.recovery_enabled or self.stop.is_set() or not self.commands.empty() or now<max(self.recovery_due,self.paused_until): return
        if self.wlan.current() is not None: return
        keys=[n.raw for n in self.eligible() if self.switch_guard.allowed(n.raw,now)]
        if self.last_good in keys: keys.remove(self.last_good); keys.insert(0,self.last_good)
        if not keys: return
        self.cancel.clear(); self.emit('busy',True); success=False
        attempted=set()
        try:
            for raw in keys[:3]:
                if self.cancel.is_set() or self.stop.is_set() or not self.commands.empty(): break
                c=self.wlan.current()
                if c and (not c.is_open or c.raw not in attempted): break
                attempted.add(raw)
                before=connection_key(c)
                joined=self.connect(raw)
                c=self.wlan.current()
                if c and (not c.is_open or (connection_key(c)!=before and c.raw!=raw)): break
                if not joined or not c or c.raw!=raw:
                    if not self.cancel.is_set() and not self.stop.is_set():
                        self.switch_guard.failure(raw,time.monotonic())
                    continue
                r=measure(self.wlan,raw,c.signal,self.cancel,False)
                if self.cancel.is_set() or self.stop.is_set() or not self.commands.empty(): break
                if connection_key(self.wlan.current())!=connection_key(c): break
                self.save_result(raw,r)
                if r.online and r.failure<.5:
                    self.switch_guard.success(raw); self.switch_guard.committed(time.monotonic())
                    success=True; self.last_good=raw; self.bad=0
                    self.log('Bağlantı kurtarıldı: '+label(raw)); self.emit('switch_confirmed',label(raw)); break
                self.switch_guard.failure(raw,time.monotonic())
            if not success: self.log('Kurtarma: doğrulanmış internet bulunamadı; giriş ekranı gerekebilir.')
        finally:
            finished=time.monotonic(); self.last_health=finished; self.last_compare=finished
            self.recovery_failures=0 if success else self.recovery_failures+1
            self.recovery_due=finished+(30 if success else recovery_delay(self.recovery_failures))
            self.emit('busy',False); self.publish()

    def monitor(self):
        c=self.wlan.current(); now=time.monotonic()
        if self.adaptive_scan: self.pacer.notice(c)
        self.expire_pause(now)
        if now<self.paused_until or (c and (not c.is_open or c.raw not in self.approved)): return
        if not c:
            if self.recovery_enabled: self.recover(now)
            elif self.eligible() and now-self.last_compare>60: self.compare(automatic=True)
            return
        if (now-self.last_compare>=self.policy.compare or self.last_compare==0) and not self.switch_guard.holding(now,self.bad) and self.eligible():
            self.compare(automatic=True); return
        if now-self.last_health>=self.policy.health:
            self.last_health=now; self.cancel.clear(); self.emit('busy',True)
            try:
                r=measure(self.wlan,c.raw,c.signal,self.cancel,False)
                if self.cancel.is_set() or self.stop.is_set(): return
                old=self.results.get(c.raw)
                if old and old.mbps is not None and r.online and old.bssid==r.bssid and now-old.timestamp<self.policy.compare*2:
                    r=dataclasses.replace(r,mbps=old.mbps,status='Çevrimiçi; '+(describe(old.server_samples) if old.server_samples else 'hız son tam testten'),timestamp=old.timestamp,server_samples=old.server_samples)
                self.save_result(c.raw,r); self.publish()
                self.bad=self.bad+1 if (not r.online or r.failure>=.5 or c.signal<45 or (r.latency or 0)>350) else 0
                if self.bad==2 and self.adaptive_scan:
                    self.pacer.streak=0; self.pacer.force=True
                if r.online and r.failure<.5: self.last_good=c.raw; self.recovery_failures=0; self.recovery_due=0
            finally: self.emit('busy',False)
            if self.bad>=2 and now-self.last_compare>=180 and any(n.raw!=c.raw for n in self.eligible()):
                self.log('Bağlantı kalitesi düştü.'); self.compare(automatic=True)
    def live_probe(self):
        now=time.monotonic()
        if not self.live_enabled or now<self.paused_until or now-self.last_live_probe<PROBE_INTERVAL: return
        self.last_live_probe=now
        c=self.wlan.current()
        if not c or not c.is_open or c.raw not in self.approved: return
        try: ip=self.wlan.ipv4()
        except (OSError,subprocess.TimeoutExpired): ip=None
        if self.stop.is_set() or connection_key(self.wlan.current())!=connection_key(c): return
        latency=curl_sample(ip,HEALTH_URL) if ip else None
        if self.stop.is_set() or connection_key(self.wlan.current())!=connection_key(c): return
        self.emit('live_probe',LiveProbe(time.monotonic(),connection_key(c),latency,self.live_generation))
    def run(self):
        try:
            if not shutil.which('curl.exe'): raise RuntimeError('Windows curl.exe bulunamadı.')
            self.budget=Budget(settings_path().with_name('budget.json'))
            self.learning=Learning(settings_path().with_name('learning.json'))
            if self.learning.error: self.log('Öğrenme geçmişi okunamadı: '+self.learning.error)
            self.wlan=WLAN(); self.emit('adapter',self.wlan.description); self.emit('adapter_guid',self.wlan.guid.text()); self.log('Tarama başlatıldı.')
            while not self.stop.is_set():
                try:
                    command,value=self.commands.get(timeout=1)
                    if command=='approved': self.approved=set(value); self.publish()
                    elif command=='recovery': self.recovery_enabled=bool(value)
                    elif command=='resource_policy':
                        self.adaptive_scan,self.battery_saver=value; self.publish_resources()
                    elif command=='profile_auto':
                        self.configure_profile_auto(*value)
                    elif command=='mode':
                        self.set_profile(value); self.publish(); self.publish_resources(); self.log('Mod: '+self.mode)
                    elif command=='pause':
                        self.paused_until=time.monotonic()+value if value else 0
                        self.log('Otomatik izleme 30 dk duraklatıldı.' if value else 'Otomatik izleme devam ediyor.')
                    elif command=='auto':
                        self.auto=bool(value); self.log('Otomatik geçiş '+('açık' if self.auto else 'kapalı'))
                        if self.auto: self.last_compare=0; self.last_monitor=-math.inf
                    elif command=='live_probe':
                        self.live_enabled,self.live_generation=value; self.last_live_probe=-math.inf
                    elif command=='clear_learning':
                        self.snapshot_cache.clear(); self.learning.clear(); self.learning_attempts.clear(); self.publish(); self.log('Öğrenme geçmişi sıfırlandı.')
                    elif command=='scan': self.scan()
                    elif command=='compare': self.scan(); self.compare()
                    elif command=='current': self.compare(current_only=True)
                    elif command=='security_check': self.security_check(value)
                    elif command=='diagnostic': self.diagnose(bool(value))
                    elif command=='ping': self.ping_diagnostic()
                    elif command=='load_test': self.load_diagnostic()
                    elif command=='roam_ap': self.roam_ap(value)
                    elif command=='adapter_inventory': self.adapter_inventory()
                    elif command=='adapter_test': self.adapter_inventory(True)
                    elif command=='adapter_trial': self.adapter_trial(value)
                    elif command=='health_report': self.repair_health(bool(value))
                    elif command=='flush_dns': self.repair_flush(value)
                except queue.Empty: pass
                except Exception as e: self.log('İşlem hatası: '+str(e)); self.emit('busy',False)
                if self.stop.is_set(): break
                try:
                    now=time.monotonic(); self.refresh_power(now)
                    if self.pacer.due(now,self.last_scan,self.policy.scan,self.adaptive_scan,self.battery_saver and self.on_battery):
                        self.last_scan=now; self.pacer.force=False; self.scan()
                    self.expire_pause()
                    self.tick_auto_profile(time.monotonic())
                    now=time.monotonic()
                    if self.auto and not self.stop.is_set() and now-self.last_monitor>=3:
                        self.last_monitor=now; self.monitor()
                    if not self.stop.is_set(): self.live_probe()
                except Exception as e:
                    self.log('İzleme hatası: '+str(e)); self.last_health=time.monotonic(); self.pacer.streak=0; self.stop.wait(10)
        except Exception as e: self.emit('fatal',str(e))
        finally:
            if self.wlan: self.wlan.close()
            self.emit('stopped',None)


def settings_path():
    return Path(os.environ.get('LOCALAPPDATA',str(Path.home()))) / 'WiFiPilot' / 'approved.json'

def load_approved():
    try:
        path=settings_path()
        if path.stat().st_size>262144: return set()
        values=json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(values,list) or len(values)>4096: return set()
        if any(not isinstance(s,str) or not 2<=len(s)<=64 or any(c not in '0123456789abcdefABCDEF' for c in s) for s in values): return set()
        decoded={bytes.fromhex(s) for s in values}
        return decoded if all(1<=len(b)<=32 for b in decoded) else set()
    except (OSError,ValueError,TypeError): return set()

def save_approved(approved):
    path=settings_path(); path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix('.tmp'); tmp.write_text(json.dumps(sorted(k.hex() for k in approved)),encoding='utf-8'); tmp.replace(path)


def main():
    if os.name!='nt': raise SystemExit('Windows 10/11 gereklidir.')
    from runtime_support import configure_logging, smoke_test, report_crash
    configure_logging(settings_path().parent)
    if '--apply-update' in sys.argv:
        if not getattr(sys, 'frozen', False) or sys.argv[1] != '--apply-update':
            return 1
        from update_install import apply_update
        return apply_update(Path(sys.executable), settings_path().parent, sys.argv[2:])
    if (getattr(sys, 'frozen', False) and len(sys.argv) == 3
            and sys.argv[1] == '--cleanup-update'):
        from update_install import cleanup
        threading.Thread(target=cleanup, args=(Path(sys.executable), sys.argv[2]), daemon=True).start()
    if '--self-test' in sys.argv:
        return smoke_test()
    if '--check-system' in sys.argv:
        from release_check import check_system
        return check_system(settings_path().parent,adapter_factory=WLAN)
    lock=InstanceLock(settings_path().with_name('instance.lock'))
    if not lock.acquire():
        if '--startup' not in sys.argv:
            C.windll.user32.MessageBoxW(None,'WiFiPilot zaten çalışıyor. Sistem tepsisini kontrol et.','WiFiPilot',0x40)
        return
    try: gui()
    except Exception as exc:
        report_crash(exc)
        return 1
    finally: lock.close()

def gui():
    import tkinter as tk
    from tkinter import ttk, messagebox, filedialog
    if os.name!='nt': raise SystemExit('Windows 10/11 gereklidir.')
    from tray import Tray
    from network_view import NetworkView, rows_from_snapshot, metric_values, budget_percent
    from dashboard_layout import DashboardLayout, configure_theme, status_style
    from usage_intelligence import UsageStore
    from usage_panel import UsagePanel
    from security_panel import SecurityPanel
    from mobile_panel import MobilePanel, dispatch as mobile_dispatch
    from security_center import Familiar
    pref_path=settings_path().with_name('preferences.json'); prefs=Preferences.load(pref_path)
    startup_launch='--startup' in sys.argv
    root=tk.Tk()
    root.title('WiFiPilot | 3.2.2 Preview')
    root.geometry(f'{min(1320,root.winfo_screenwidth()-36)}x{min(850,root.winfo_screenheight()-84)}')
    root.minsize(980,660)
    from runtime_support import report_crash
    root.report_callback_exception = lambda kind, exc, tb: report_crash(exc, tb)
    style=configure_theme(root,ttk)
    from signal_display import SignalDisplay
    layout=DashboardLayout(root,ttk)
    display=SignalDisplay(root, layout, prefs.animations, lambda: persist())
    art=root.pilot_art
    titlebar=display.actions
    adapter=tk.StringVar(value='Adaptör hazırlanıyor…')
    current=tk.StringVar(value='Bağlantı: —')
    toolbar=ttk.Frame(layout.networks)
    toolbar.pack(fill='x', pady=(3,9))
    ttk.Label(toolbar,text='Yakındaki ağlar',style='Section.TLabel').pack(side='left')
    def network_help():
        messagebox.showinfo('Ağ ölçümleri',
            'Yalnızca parolasız ağlar listelenir. Kullanma izniniz olan ağları onaylayın. '
            'Giriş ekranları atlanmaz.\n\nAday puanı test sırasını belirler. Son seçim gerçek internet '
            'ölçümüne ve çalışma moduna dayanır.\n\nHata oranı HTTPS isteklerini gösterir. '
            'Paket kaybını ölçmez. Bağlantı hızı, adaptörün fiziksel alım hızıdır.',parent=root)
    ttk.Button(toolbar,image=art.icon('info'),style='Flat.TButton',command=network_help,
               cursor='hand2',padding=4,takefocus=True).pack(side='left',padx=(3,9))
    view=NetworkView(layout.networks,tk,ttk)
    tree=view.tree
    commands=queue.Queue(); events=queue.Queue(); stop=threading.Event(); cancel=threading.Event(); testing=threading.Event(); live_enabled=threading.Event(); approved=load_approved(); auto=tk.BooleanVar(value=prefs.initial_auto(approved)); busy=False; failed=False; closing=False
    tray=Tray(events); hidden=False; tray_available=False; last_tray_state=None; modal=False
    def enqueue(k,v=None): commands.put((k,v))
    def change_auto():
        nonlocal modal
        if auto.get():
            if not approved: auto.set(False); messagebox.showinfo('Onay gerekli','Önce kullanma iznin olan açık ağları onayla.'); return
            modal=True
            try: confirmed=messagebox.askyesno('Otomatik geçiş','Onaylı ağları ölçmek için bağlantı geçici olarak kesilebilir. Seçili moda göre ve bağlantı bozulduğunda yeniden karşılaştırılır. Aktif trafik varsa ertelenir. Devam edilsin mi?',parent=root)
            finally: modal=False
            if not confirmed:
                auto.set(False); return
        enqueue('auto',auto.get()); persist()
    scan_btn=ttk.Button(toolbar,cursor='hand2',image=art.icon('scan',2),compound='left',text='Şimdi tara',style='Primary.TButton',command=lambda:enqueue('scan')); scan_btn.pack(side='right',padx=(0,5))
    def ask_compare():
        if not approved: messagebox.showinfo('Onay gerekli','Önce kullanma iznin olan açık ağları onayla.'); return
        if messagebox.askyesno('Karşılaştır','Onaylı ağlar sırayla denenir; bağlantı kesilebilir ve iki sunucu denenir; ağ başına yaklaşık 20–21 MB tüketilir (24 MB bütçe ayrılır). Başlatılsın mı?'): enqueue('compare')
    compare_btn=ttk.Button(toolbar,cursor='hand2',image=art.icon('compare',6),compound='left',text='Ağları karşılaştır',command=ask_compare); compare_btn.pack(side='right',padx=5)
    def modify_approval(add):
        selection=tree.selection()
        if not selection: return
        raw=bytes.fromhex(selection[0])
        if add and not messagebox.askyesno('Ağ onayı',f'{label(raw)}\n\nBu ağın işletme tarafından misafirlere sunulduğunu ve kullanma iznin olduğunu doğruluyor musun? SSID tek başına ağın gerçekliğini kanıtlamaz.'): return
        if add: approved.add(raw)
        else:
            approved.discard(raw)
            performance_panel.history.prune(approved, time.monotonic())
        try: save_approved(approved)
        except OSError as e: messagebox.showwarning('Kaydedilemedi',str(e))
        enqueue('approved',set(approved))
        if not approved and auto.get(): auto.set(False); enqueue('auto',False); persist()
    approve_btn=ttk.Button(view.bar,cursor='hand2',image=art.icon('check',3),compound='left',text='Seçili ağı onayla',command=lambda:modify_approval(True)); approve_btn.pack(side='right',padx=5)
    revoke_btn=ttk.Button(view.bar,cursor='hand2',image=art.icon('remove',0),compound='left',text='Onayı kaldır',command=lambda:modify_approval(False)); revoke_btn.pack(side='right',padx=5)
    auto_btn=ttk.Checkbutton(layout.actions,style='Switch.TCheckbutton',cursor='hand2',text='Otomatik geçiş',variable=auto,command=change_auto); auto_btn.pack(side='right')
    options=layout.actions
    ttk.Label(options,text='Çalışma modu',style='Muted.TLabel').pack(side='left')
    mode=tk.StringVar(value=prefs.mode)
    custom_weights=prefs.custom_weights
    manual_mode=prefs.mode; profile_epoch=0; profile_auto=tk.BooleanVar(value=False)
    profile_status=tk.StringVar(value='Profil: manuel')
    def choose_manual(value):
        nonlocal manual_mode,profile_epoch
        if value not in POLICIES: return
        manual_mode=value; profile_auto.set(False); profile_epoch+=1
        mode.set(value); profile_status.set('Profil: manuel')
        enqueue('profile_auto',(False,manual_mode,custom_weights,profile_epoch)); persist()
    def toggle_profile_auto():
        nonlocal profile_epoch
        if profile_auto.get() and not messagebox.askyesno('Otomatik profil','Bu oturumda çalışan uygulama adları yerel olarak taranacak. Profil değişikliği test bütçesini ve otomatik ağ seçimi açıksa sonraki bağlantı kararlarını etkileyebilir. Devam?',parent=root):
            profile_auto.set(False); return
        profile_epoch+=1; mode.set(manual_mode)
        profile_status.set('Profil: otomatik / eşleşme bekleniyor' if profile_auto.get() else 'Profil: manuel')
        enqueue('profile_auto',(profile_auto.get(),manual_mode,custom_weights,profile_epoch))
    combo=ttk.Combobox(options,textvariable=mode,values=list(POLICIES),state='readonly',width=14); combo.pack(side='left',padx=6)
    combo.bind('<<ComboboxSelected>>',lambda e:choose_manual(mode.get()))
    current_btn=ttk.Button(toolbar,cursor='hand2',image=art.icon('speed',1),compound='left',text='Mevcut ağı ölç',command=lambda:enqueue('current')); current_btn.pack(side='right',padx=3)
    ttk.Label(layout.tools,text='Bağlantı ölçümleri',style='Section.TLabel').pack(anchor='w',pady=(0,6))
    toolsbar_placeholder=ttk.Frame(layout.tools); toolsbar_placeholder.pack(fill='x',pady=(0,6))
    def ask_diagnostic():
        choice=messagebox.askyesnocancel('Ağ tanılama','Mevcut onaylı ağda HTTPS, DNS süresi ve giriş ekranı kontrolü yapılacak. İndirme yükü altında gecikme testi de yapılsın mı? (24 MB bütçe ayrılır.)\nEvet: yük dahil / Hayır: hafif test / İptal: başlatma',parent=root)
        if choice is not None: enqueue('diagnostic',choice)
    diagnostic_btn=ttk.Button(toolsbar_placeholder,text='Ağ tanılama',command=ask_diagnostic); diagnostic_btn.pack(side='left',padx=3)
    paused=tk.BooleanVar(value=False)
    pause_btn=ttk.Checkbutton(options,style='Switch.TCheckbutton',cursor='hand2',text='30 dk duraklat',variable=paused,command=lambda:enqueue('pause',1800 if paused.get() else 0)); pause_btn.pack(side='left',padx=6)
    def open_history():
        try:
            if not history_path().exists(): messagebox.showinfo('Geçmiş','Henüz ölçüm kaydı yok.'); return
            os.startfile(str(history_path()))
        except OSError as e: messagebox.showerror('Geçmiş',str(e))
    toolsbar=toolsbar_placeholder
    ttk.Frame(layout.tools,height=7).pack(fill='x')
    ttk.Label(layout.tools,text='Analiz ve yönetim',style='Section.TLabel').pack(anchor='w',pady=(0,6))
    analysisbar=ttk.Frame(layout.tools); analysisbar.pack(fill='x',pady=(0,6))
    ttk.Label(layout.tools,text='Uygulama tercihleri',style='Section.TLabel').pack(anchor='w',pady=(0,6))
    settingsbar=ttk.Frame(layout.tools); settingsbar.pack(fill='x',pady=(0,6))
    def ask_ping():
        if messagebox.askyesno('ICMP ping','Mevcut onaylı ağdan 1.1.1.1 ve 8.8.8.8 adreslerine onar ICMP isteği gönderilecek. Ağ değiştirilmeyecek. Başlatılsın mı?',parent=root): enqueue('ping')
    ping_btn=ttk.Button(toolsbar,text='ICMP Ping',command=ask_ping); ping_btn.pack(side='left',padx=3)
    def ask_load():
        if messagebox.askyesno('Yük altında ping','Mevcut onaylı ağda ICMP, Cloudflare indirme ve sentetik yükleme testi yapılacak. 48 MB bütçe ayrılır; test sırasında bağlantı yavaşlayabilir. Ağ değiştirilmez. Başlatılsın mı?',parent=root): enqueue('load_test')
    load_btn=ttk.Button(toolsbar,text='Yük altında ping',command=ask_load); load_btn.pack(side='left',padx=3)
    from performance_panel import PerformancePanel
    performance_panel = PerformancePanel(root)
    def render_performance(now):
        c = last_snapshot[2] if last_snapshot and 0 <= now - snapshot_time <= 300 else None
        name = f'{label(c.raw)}  ·  {mac_text(c.bssid)}' if c else ''
        performance_panel.update(c, approved, now, name)
    def show_performance():
        extra_windows['performance'] = performance_panel.open()
        render_performance(time.monotonic())
    ttk.Button(toolsbar, text='Bağlantı performansı', command=show_performance).pack(side='left', padx=3)
    history_btn=ttk.Button(toolsbar,text='CSV geçmişi',command=open_history); history_btn.pack(side='left',padx=3)
    learning_rows=[]; learning_window=None; learning_tree=None
    predictions={}; prediction_window=None; prediction_tree=None; prediction_info=None
    def render_predictions():
        if prediction_window is None or not prediction_window.winfo_exists(): return
        prediction_tree.delete(*prediction_tree.get_children())
        for (raw,mac),slots in predictions.items():
            for target,f in slots:
                prediction_tree.insert('','end',values=(label(raw),mac_text(mac),target.strftime('%d.%m %H:%M'),fmt(f.mbps),f'{f.score:.1f}',f'%{f.success*100:.0f}',f'%{f.confidence*100:.0f}',f.days,f.samples))
        prediction_info.set('Yeterli geçmiş yok: benzer saatlerde en az 3 farklı gün gerekir.' if not any(predictions.values()) else 'Sonraki 24 saat • yalnızca yeterli verisi olan saatler • güven puanı olasılık değildir.')
    def show_predictions():
        nonlocal prediction_window,prediction_tree,prediction_info
        if prediction_window is not None and prediction_window.winfo_exists(): prediction_window.lift(); return
        prediction_window=tk.Toplevel(root); prediction_window.title('WiFiPilot | Saatlik tahmin'); prediction_window.geometry('1050x500'); prediction_window.configure(bg='#101820')
        frame=ttk.Frame(prediction_window,padding=12); frame.pack(fill='both',expand=True)
        prediction_info=tk.StringVar(value=''); ttk.Label(frame,textvariable=prediction_info).pack(anchor='w',pady=(0,8))
        ttk.Label(frame,text='Tahmini değerler ölçüm değildir. Ağ seçimi güncel testlerle doğrulanır.').pack(anchor='w')
        columns=('ssid','mac','hour','speed','score','success','conf','days','samples')
        prediction_tree=ttk.Treeview(frame,columns=columns,show='headings')
        for c,t,w in zip(columns,('SSID','BSSID','Yerel saat','Tahmini Mbps','Puan','Başarı','Güven','Gün','Test'),(155,140,115,110,65,70,70,55,55)):
            prediction_tree.heading(c,text=t); prediction_tree.column(c,width=w,anchor='center')
        scroll=ttk.Scrollbar(frame,orient='vertical',command=prediction_tree.yview); prediction_tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y'); prediction_tree.pack(fill='both',expand=True,pady=8)
        render_predictions()
    def render_learning():
        if learning_window is None or not learning_window.winfo_exists(): return
        learning_tree.delete(*learning_tree.get_children())
        for raw,mac,e in sorted(learning_rows,key=lambda row:row[2].score,reverse=True):
            learning_tree.insert('', 'end',values=(label(raw),mac_text(mac),e.count,f'{e.score:.1f}',f'%{e.confidence*100:.0f}',fmt(e.mbps),f'%{e.success*100:.0f}',datetime.datetime.fromtimestamp(e.last).strftime('%d.%m %H:%M')))
    def show_learning():
        nonlocal learning_window,learning_tree
        if learning_window is not None and learning_window.winfo_exists(): learning_window.lift(); return
        learning_window=tk.Toplevel(root); learning_window.title('WiFiPilot | Öğrenme geçmişi'); learning_window.geometry('960x450'); learning_window.configure(bg='#101820')
        frame=ttk.Frame(learning_window,padding=12); frame.pack(fill='both',expand=True)
        ttk.Label(frame,text='Son 30 gün • 7 günlük yarı ömür • yalnızca onaylı ağlar').pack(anchor='w',pady=(0,8))
        ttk.Label(frame,text='Tarihsel puan aday sırasını etkiler; kazanan güncel testle seçilir.').pack(anchor='w')
        columns=('ssid','mac','n','score','conf','speed','ok','last')
        learning_tree=ttk.Treeview(frame,columns=columns,show='headings')
        for c,t,w in zip(columns,('SSID','BSSID','Test','Puan','Güven','Mbps','HTTPS başarı','Son test'),(160,145,55,70,65,75,100,100)):
            learning_tree.heading(c,text=t); learning_tree.column(c,width=w,anchor='center')
        learning_tree.pack(fill='both',expand=True,pady=8)
        def clear():
            if busy: messagebox.showinfo('Meşgul','Ölçümün bitmesini bekle.'); return
            if messagebox.askyesno('Sıfırla','Tüm öğrenme geçmişi silinsin mi? CSV ve ağ onayları korunur.'): enqueue('clear_learning')
        ttk.Button(frame,text='Saatlik tahmin',command=show_predictions).pack(side='left')
        ttk.Button(frame,text='Öğrenmeyi sıfırla',command=clear).pack(side='right')
        render_learning()
    ttk.Button(analysisbar,text='Öğrenme',command=show_learning).pack(side='left',padx=3)
    ap_window=None; ap_tree=None; ap_info=None; ap_filter=None; ap_data=([],{},None,None,set()); ap_selection={}
    def render_aps():
        if ap_window is None or not ap_window.winfo_exists(): return
        aps,results,c,error,open_names=ap_data
        counts=channel_counts(aps)
        ap_info.set(error or f'{len(aps)} erişim noktası | {len(counts)} kanal | RF baskısı tahminidir, gerçek kanal meşguliyeti değildir.')
        selected=ap_tree.selection()
        ap_tree.delete(*ap_tree.get_children()); ap_selection.clear()
        recommended=ap_recommendation(c,aps,approved,open_names,lambda a:rf_score(a,rf_pressure(a,aps)))
        if recommended: ap_info.set(ap_info.get()+' | RF önerisi: '+mac_text(recommended.bssid))
        for a in aps:
            is_open=not a.privacy and a.raw in open_names
            if ap_filter.get() and not is_open: continue
            band,ch=a.channel; pressure=rf_pressure(a,aps); r=results.get((a.raw,a.bssid)); active=bool(c and c.raw==a.raw and c.bssid==a.bssid)
            iid=a.raw.hex()+':'+a.bssid.hex()+':'+str(a.frequency)
            ap_selection[iid]=(a.raw,a.bssid,connection_key(c))
            ap_tree.insert('','end',iid=iid,values=(label(a.raw) or '(gizli)',mac_text(a.bssid),band,ch or '—',a.rssi,f'%{a.quality}',PHY_NAMES.get(a.phy,'—'),counts.get(a.channel,'—'),fmt(pressure),fmt(rf_score(a,pressure)),fmt(r.mbps if r else None),('Bağlı / ' if active else '')+('RF önerisi' if recommended==a else 'Açık aday' if is_open else 'Diğer')),tags=('active',) if active else ())
        if selected and selected[0] in ap_selection: ap_tree.selection_set(selected[0])
    def show_aps():
        nonlocal ap_window,ap_tree,ap_info,ap_filter
        if ap_window is not None and ap_window.winfo_exists(): ap_window.lift(); return
        ap_window=tk.Toplevel(root); ap_window.title('WiFiPilot | RF analizörü'); ap_window.geometry('1320x550')
        frame=ttk.Frame(ap_window,padding=14); frame.pack(fill='both',expand=True)
        ap_info=tk.StringVar(); ap_filter=tk.BooleanVar(value=True)
        ttk.Label(frame,text='Erişim noktaları ve kanal görünümü',font=('Segoe UI',18,'bold')).pack(anchor='w')
        ttk.Label(frame,textvariable=ap_info).pack(anchor='w',pady=6)
        ttk.Checkbutton(frame,text='Sadece açık adayları göster',variable=ap_filter,command=render_aps).pack(anchor='w')
        columns=('ssid','mac','band','ch','rssi','signal','phy','count','pressure','rf','mbps','status')
        ap_tree=ttk.Treeview(frame,columns=columns,show='headings')
        for col,title,w in zip(columns,('SSID','BSSID','Bant','Kanal','dBm','Sinyal','Standart','Aynı kanal AP','RF baskısı','RF puanı','Test Mbps','Durum'),(180,145,75,55,60,65,95,100,85,75,80,110)):
            ap_tree.heading(col,text=title); ap_tree.column(col,width=w,anchor='center')
        ap_tree.tag_configure('active',background='#285e80')
        ap_scroll=ttk.Scrollbar(frame,orient='horizontal',command=ap_tree.xview)
        ap_tree.configure(xscrollcommand=ap_scroll.set); ap_scroll.pack(side='bottom',fill='x')
        ap_tree.pack(fill='both',expand=True,pady=8)
        def request_ap():
            if busy or failed or closing or auto.get(): messagebox.showinfo('AP geçişi','Otomatik geçiş kapalı ve uygulama boşta olmalı.',parent=ap_window); return
            selected=ap_tree.selection()
            if not selected: return
            value=ap_selection.get(selected[0]); aps,results,c,error,names=ap_data
            if not value or not any((a.raw,a.bssid)==value[:2] for a in ap_candidates(c,aps,approved,names)):
                messagebox.showinfo('AP geçişi','Yalnızca mevcut onaylı açık ağın başka bir erişim noktası seçilebilir.',parent=ap_window); return
            if messagebox.askyesno('BSSID geçişi',mac_text(value[1])+' noktasına bağlanma denensin mi? Bağlantı kesilebilir. RF puanı hız garantisi değildir.',parent=ap_window): enqueue('roam_ap',value)
        ttk.Button(frame,text='Seçili BSSID’ye geç (deneysel)',command=request_ap).pack(anchor='w')
        ttk.Label(frame,text='BSSID isteğini Windows sürücüsü uygulamayabilir. Hız yalnızca gerçekten ölçülen BSSID için gösterilir.').pack(anchor='w')
        render_aps()
    ttk.Button(analysisbar,text='RF analizörü',command=show_aps).pack(side='left',padx=3)
    live_window=None; live_sampler=None; live_generation=0
    def show_live():
        nonlocal live_window,live_generation
        if live_window is not None and live_window.exists(): live_window.window.lift(); return
        from live_dashboard import Dashboard
        live_generation+=1
        def toggle_probes(value):
            nonlocal live_generation
            live_generation+=1
            enqueue('live_probe',(value,live_generation))
            if live_window is not None: live_window.generation=live_generation; live_window.probes.clear()
        def close_live():
            live_enabled.clear(); toggle_probes(False)
        live_window=Dashboard(root,tk,ttk,messagebox,chart_segments,probe_stats,label,mac_text,toggle_probes,close_live,display.motion.get)
        live_window.generation=live_generation
        live_enabled.set()
    ttk.Button(analysisbar,text='Canlı grafikler',command=show_live).pack(side='left',padx=3)
    notify_switch=tk.BooleanVar(value=prefs.notify)
    remember_auto=tk.BooleanVar(value=prefs.remember_auto)
    start_hidden=tk.BooleanVar(value=prefs.start_hidden)
    recovery=tk.BooleanVar(value=prefs.recovery)
    adaptive_scan=tk.BooleanVar(value=prefs.adaptive_scan); battery_saver=tk.BooleanVar(value=prefs.battery_saver)
    def persist():
        try: Preferences(manual_mode,notify_switch.get(),remember_auto.get(),auto.get(),start_hidden.get(),recovery.get(),custom_weights,adaptive_scan.get(),battery_saver.get(),animations=display.motion.get()).save(pref_path)
        except OSError as e: messagebox.showwarning('Tercihler kaydedilemedi',str(e),parent=root)
    ttk.Checkbutton(settingsbar,style='Switch.TCheckbutton',text='Geçiş bildirimi',variable=notify_switch,command=persist).pack(side='left',padx=3)
    def show_settings():
        nonlocal custom_weights
        win=tk.Toplevel(root); win.title('WiFiPilot | Tercihler'); win.transient(root); win.grab_set()
        frame=ttk.Frame(win,padding=16); frame.pack(fill='both',expand=True)
        try: registered=startup_value()
        except OSError as e: registered=None; messagebox.showwarning('Başlangıç kaydı okunamadı',str(e),parent=win)
        ttk.Label(frame,text='Windows oturumu açıldığında başlat (isteğe bağlı)').pack(anchor='w')
        status=tk.StringVar(value='Kayıt var' if registered else 'Kayıt yok')
        ttk.Label(frame,textvariable=status).pack(anchor='w',pady=4)
        def startup_change(enabled):
            if enabled and not messagebox.askyesno('Başlangıç','Bu klasör kalıcı olmalı. Windows kullanıcı oturumunda WiFiPilot başlatılsın mı?',parent=win): return
            try:
                set_startup(enabled,Path(__file__)); status.set('Kayıt var' if enabled else 'Kayıt yok')
            except (OSError,ValueError) as e: messagebox.showerror('Başlangıç',str(e),parent=win)
        row=ttk.Frame(frame); row.pack(fill='x',pady=5)
        ttk.Button(row,text='Etkinleştir / yolu güncelle',command=lambda:startup_change(True)).pack(side='left')
        ttk.Button(row,text='Devre dışı bırak',command=lambda:startup_change(False)).pack(side='left',padx=5)
        def remember_changed():
            if remember_auto.get() and not messagebox.askyesno('Kalıcı otomatik geçiş','Otomatik geçişi açarsan sonraki oturumlarda da onaylı ağlar arasında bağlantı kesintisi yaşanabilir. Tercih hatırlansın mı?',parent=win): remember_auto.set(False)
            persist()
        ttk.Checkbutton(frame,text='Otomatik geçiş tercihini hatırla',variable=remember_auto,command=remember_changed).pack(anchor='w',pady=5)
        ttk.Checkbutton(frame,text='Windows başlangıcında tepsiye gizle',variable=start_hidden,command=persist).pack(anchor='w',pady=5)
        ttk.Checkbutton(frame,text='Bağlantı kopunca hafif kurtarma',variable=recovery,command=lambda:(enqueue('recovery',recovery.get()),persist())).pack(anchor='w',pady=5)
        ttk.Label(frame,text='Kurtarma yalnızca otomatik geçiş açıkken çalışır.').pack(anchor='w')
        def resource_changed():
            enqueue('resource_policy',(adaptive_scan.get(),battery_saver.get())); persist()
        ttk.Checkbutton(frame,text='Kararlı bağlantıda adaptif tarama',variable=adaptive_scan,command=resource_changed).pack(anchor='w',pady=3)
        ttk.Checkbutton(frame,text='Pilde kararlı bağlantıda daha seyrek tara',variable=battery_saver,command=resource_changed).pack(anchor='w',pady=3)
        ttk.Label(frame,text='Sağlık ve hız testi aralıkları değişmez.').pack(anchor='w')
        ttk.Separator(frame).pack(fill='x',pady=8)
        ttk.Label(frame,text='Özel profil ağırlıkları (%) — toplam 100').pack(anchor='w')
        entries=[]
        for label_text,weight in zip(METRICS,custom_weights):
            line=ttk.Frame(frame); line.pack(fill='x',pady=2)
            ttk.Label(line,text=label_text).pack(side='left')
            var=tk.StringVar(value=str(weight)); entries.append(var)
            ttk.Entry(line,textvariable=var,width=6).pack(side='right')
        def apply_weights():
            nonlocal custom_weights
            if busy or closing or failed: return
            try: new=validate_weights(tuple(int(v.get()) for v in entries))
            except ValueError:
                messagebox.showerror('Özel profil','Beş tam sayı 0–100 arasında olmalı ve toplam 100 olmalı.',parent=win); return
            custom_weights=new; choose_manual(CUSTOM)
            win.destroy()
        ttk.Button(frame,text='Özel profili kaydet ve seç',command=apply_weights).pack(anchor='w',pady=5)
        ttk.Button(frame,text='Kapat',command=win.destroy).pack(anchor='e',pady=8)
    settings_btn=ttk.Button(settingsbar,text='Tercihler',command=show_settings); settings_btn.pack(side='left',padx=3)
    app_panel=None
    def show_apps():
        nonlocal app_panel
        if app_panel is not None and app_panel.exists(): app_panel.window.lift(); return
        from application_panel import ApplicationPanel
        def apply_profile(value):
            choose_manual(value)
        app_panel=ApplicationPanel(root,tk,ttk,messagebox,settings_path().with_name('application-rules.txt'),apply_profile,lambda:not (busy or closing or failed or testing.is_set()))
    ttk.Button(settingsbar,text='Uygulama zekâsı',command=show_apps).pack(side='left',padx=3)
    profile_row=ttk.Frame(layout.tools); profile_row.pack(fill='x',pady=(0,8))
    profile_btn=ttk.Checkbutton(profile_row,style='Switch.TCheckbutton',text='Bu oturumda otomatik profil',variable=profile_auto,command=toggle_profile_auto); profile_btn.pack(side='left')
    ttk.Label(profile_row,textvariable=profile_status).pack(side='left',padx=8)
    adapter_window=None; adapter_tree=None; adapter_rows=[]; adapter_buttons=[]; adapter_trial_status=tk.StringVar(value='Alternatif test henüz yapılmadı.')
    def render_adapters():
        if adapter_window is None or not adapter_window.winfo_exists(): return
        adapter_tree.delete(*adapter_tree.get_children())
        for row in adapter_rows:
            c,r=row.current,row.result
            adapter_tree.insert('','end',iid=row.adapter.guid,values=(row.adapter.description,'Ana' if row.primary else 'Ek',label(c.raw) if c else '—',mac_text(c.bssid) if c else '—',f'%{c.signal}' if c else '—',fmt(r.mbps) if r else '—',fmt(r.latency) if r else '—',fmt(mode_score(r,score_mode(mode.get(),custom_weights))) if r else '—',row.status))
    def show_adapters():
        nonlocal adapter_window,adapter_tree,adapter_buttons
        if adapter_window is not None and adapter_window.winfo_exists(): adapter_window.lift(); return
        adapter_window=tk.Toplevel(root); adapter_window.title('WiFiPilot | Çoklu adaptör'); adapter_window.geometry('1280x480')
        f=ttk.Frame(adapter_window,padding=12); f.pack(fill='both',expand=True)
        ttk.Label(f,text='Windows Wi-Fi menüsünden adaptörleri onaylı açık ağlara bağla. Otomatik geçiş kapalı olmalı.').pack(anchor='w')
        ttk.Label(f,text='Ölçüm adaptörün IPv4 adresine bağlıdır. Yönlendirme değişmez; ortak kanal/hat testi etkileyebilir.').pack(anchor='w',pady=4)
        bar=ttk.Frame(f); bar.pack(fill='x',pady=5)
        def ask():
            if busy or closing or failed: return
            if auto.get(): messagebox.showinfo('Çoklu adaptör','Önce otomatik geçişi kapat.',parent=adapter_window); return
            if messagebox.askyesno('Çoklu adaptör','Bağlı ve onaylı her açık adaptör için 24 MB bütçe ayrılır. Ağ değiştirilmez. Başlatılsın mı?',parent=adapter_window): enqueue('adapter_test')
        refresh=ttk.Button(bar,text='Adaptörleri yenile',command=lambda:enqueue('adapter_inventory')); refresh.pack(side='left')
        test=ttk.Button(bar,text='Bağlı adaptörleri ölç',command=ask); test.pack(side='left',padx=6)
        def ask_trial():
            if busy or closing or failed: return
            if auto.get(): messagebox.showinfo('Alternatif test','Önce otomatik geçişi kapat.',parent=adapter_window); return
            selected=adapter_tree.selection()
            row=next((r for r in adapter_rows if selected and r.adapter.guid==selected[0]),None)
            if row is None or row.primary or row.current is not None or row.adapter.state!=DISCONNECTED:
                messagebox.showinfo('Alternatif test','Bağlı olmayan ikinci adaptörü seç.',parent=adapter_window); return
            if messagebox.askyesno('Alternatif test','Seçilen ikinci adaptör, onaylı açık alternatif ağa otomatik bağlanıp iki hız testi yapacak (48 MB bütçe). İkinci adaptör bağlı kalabilir. Windows trafiği başka yöne aktarabilir; kesintisizlik garanti edilmez. Devam?',parent=adapter_window):
                adapter_trial_status.set('Alternatif test bekliyor…'); enqueue('adapter_trial',row.adapter.guid)
        trial=ttk.Button(bar,text='Alternatif ağ bul ve ölç',command=ask_trial); trial.pack(side='left',padx=6)
        adapter_buttons=[refresh,test,trial]
        ttk.Label(f,textvariable=adapter_trial_status,wraplength=1100).pack(anchor='w',pady=4)
        columns=('device','role','ssid','bssid','signal','speed','latency','score','status')
        adapter_tree=ttk.Treeview(f,columns=columns,show='headings',height=9)
        for key,title,width in zip(columns,('Adaptör','Rol','SSID','BSSID','Sinyal','Mbps','HTTPS ms','Puan','Durum'),(210,50,150,140,65,70,80,65,300)):
            adapter_tree.heading(key,text=title); adapter_tree.column(key,width=width,minwidth=45)
        adapter_tree.pack(fill='both',expand=True)
        render_adapters(); enqueue('adapter_inventory')
    adapter_btn=ttk.Button(analysisbar,text='Adaptörler',command=show_adapters); adapter_btn.pack(side='left',padx=3)
    repair_window=None; repair_text=None; repair_buttons=[]; latest_health='Henüz rapor oluşturulmadı.'
    def render_health():
        if repair_window is None or not repair_window.winfo_exists(): return
        repair_text.configure(state='normal'); repair_text.delete('1.0','end'); repair_text.insert('1.0',latest_health); repair_text.configure(state='disabled')
    def show_repair():
        nonlocal repair_window,repair_text,repair_buttons
        if repair_window is not None and repair_window.winfo_exists(): repair_window.lift(); return
        repair_window=tk.Toplevel(root); repair_window.title('WiFiPilot | Ağ sağlık ve onarım merkezi'); repair_window.geometry('820x520')
        panel=ttk.Frame(repair_window,padding=12); panel.pack(fill='both',expand=True)
        ttk.Label(panel,text='IPv4 yapılandırması | Aktif testler isteğe bağlı | Ağ ayarları otomatik değiştirilmez',wraplength=760).pack(anchor='w',pady=(0,8))
        bar=ttk.Frame(panel); bar.pack(fill='x',pady=(0,8))
        def start(active):
            if busy or closing: return
            if active and not messagebox.askyesno('Aktif tanılama','Onaylı açık ağda ağ geçidine ICMP ve Google 204 uç noktasına HTTPS, gerekirse HTTP isteği gönderilir. Devam?',parent=repair_window): return
            enqueue('health_report',active)
        def flush():
            if busy or closing: return
            if messagebox.askyesno('DNS önbelleği','Windows genel DNS önbelleği temizlenecek. Diğer uygulamaları da etkiler; DNS sunucuları ve IP ayarları değiştirilmez. Devam?',parent=repair_window): enqueue('flush_dns',True)
        def save():
            path=filedialog.asksaveasfilename(parent=repair_window,defaultextension='.txt',filetypes=[('Metin','*.txt')],initialfile='WiFiPilot-Saglik.txt')
            if path:
                try: Path(path).write_text(latest_health,encoding='utf-8')
                except OSError as e: messagebox.showerror('Rapor',str(e),parent=repair_window)
        repair_buttons=[]
        for title,fn in [('Yerel kontrol',lambda:start(False)),('Aktif tanılama',lambda:start(True)),('DNS temizle',flush)]:
            b=ttk.Button(bar,text=title,command=fn,state='disabled' if busy or closing or failed else 'normal'); b.pack(side='left',padx=3); repair_buttons.append(b)
        ttk.Button(bar,text='Raporu kaydet',command=save).pack(side='right')
        repair_text=tk.Text(panel,wrap='word',bg='#17232f',fg='#cbd5e1',font=('Segoe UI',11),state='disabled'); repair_text.pack(fill='both',expand=True)
        render_health()
    repair_btn=ttk.Button(analysisbar,text='Sağlık merkezi',command=show_repair); repair_btn.pack(side='left',padx=3)
    usage_panel=UsagePanel(root,tk,ttk,messagebox,filedialog,UsageStore(settings_path().with_name('usage.sqlite3')),WLAN,stop)
    ttk.Button(settingsbar,text='Veri tüketimi',command=usage_panel.open).pack(side='left',padx=3)
    security_panel=SecurityPanel(root,tk,ttk,messagebox,filedialog,Familiar(settings_path().with_name('familiar.json')),enqueue,lambda:not (busy or failed or closing))
    extrasbar=ttk.Frame(layout.tools)
    extrasbar.pack(fill='x',pady=3)
    ttk.Button(extrasbar,text='Güvenlik ve gizlilik',command=security_panel.open).pack(side='left',padx=3)
    mobile_panel=MobilePanel(root,tk,ttk,messagebox)
    ttk.Button(extrasbar,text='Mobil kontrol',command=mobile_panel.open).pack(side='left',padx=3)
    from release_center import ReleaseCenter
    from adapter_capabilities import show_capabilities
    extra_windows={}
    def open_extra(key, factory):
        window=extra_windows.get(key)
        if window is not None and window.winfo_exists(): window.lift(); return
        extra_windows[key]=factory()
    def show_updates():
        extra_windows['release'] = updater.open()
    def notify_update(tag):
        append('Yeni WiFiPilot sürümü hazır: ' + tag)
        if hidden and tray_available:
            tray.notify('WiFiPilot | Yeni sürüm', tag + ' hazır. Sürüm merkezinden yükleyebilirsiniz.')
        elif not closing:
            show_updates()
    updater = ReleaseCenter(root, tk, ttk, messagebox, settings_path().parent,
                            lambda: not (busy or testing.is_set() or closing or modal or hidden
                                         or root.grab_current() is not None),
                            lambda: close(), notify_update)
    ttk.Button(extrasbar,text='Sürüm merkezi',command=show_updates).pack(side='left',padx=3)
    ttk.Button(extrasbar,text='Adaptör yetenekleri',command=lambda:open_extra('capabilities',lambda:show_capabilities(root,tk,ttk))).pack(side='left',padx=3)
    layout.arrange_tools()
    hide_btn=ttk.Button(titlebar,style='Flat.TButton',image=art.icon('tray'),compound='left',cursor='hand2',padding=(6,6),text='Tepsiye gizle',command=lambda:hide_to_tray(),state='disabled'); hide_btn.pack(side='right',padx=3)
    ttk.Button(titlebar,style='Flat.TButton',image=art.icon('exit'),compound='left',cursor='hand2',padding=(6,6),text='Çıkış',command=lambda:close()).pack(side='right',padx=3)
    cancel_btn=ttk.Button(options,text='Testi iptal et',command=cancel.set,state='disabled'); cancel_btn.pack(side='right',padx=(0,12))
    metrics=tk.StringVar(value='Test bütçesi: — | Son trafik kontrolü: —')
    budget_text='—'; traffic_text='—'
    tk.Frame(layout.footer,height=1,bg='#20304a').pack(fill='x',pady=(0,8))
    budget_bar=ttk.Frame(layout.footer)
    budget_bar.pack(fill='x',pady=(0,4))
    status_var=tk.StringVar(value='Adaptör hazırlanıyor…')
    status_label=ttk.Label(budget_bar,textvariable=status_var,style='Status.TLabel')
    status_label.pack(side='left')
    budget_gauge=ttk.Progressbar(budget_bar,maximum=100,length=112)
    budget_gauge.pack(side='right',padx=(12,0))
    ttk.Label(budget_bar,textvariable=metrics,style='Fine.TLabel').pack(side='right')
    resource_var=tk.StringVar(value='Kaynak ölçümü bekleniyor…')
    resource_state=(POLICIES[mode.get()].scan,0,None)
    resource_meter=ResourceMeter()
    ttk.Label(layout.footer,text='WiFiPilot   /   3.2.2 Preview',style='Fine.TLabel').pack(side='right')
    ttk.Label(layout.footer,textvariable=resource_var,style='Fine.TLabel').pack(side='left')
    last_snapshot=None; snapshot_time=None
    ttk.Label(layout.activity,text='Olay günlüğü',style='Section.TLabel').pack(anchor='w',pady=(0,4))
    ttk.Label(layout.activity,text='En son 600 yerel olay',style='Muted.TLabel').pack(anchor='w',pady=(0,12))
    log_frame=ttk.Frame(layout.activity); log_frame.pack(fill='both',expand=True)
    log=tk.Text(log_frame,height=5,bg='#111e33',fg='#cbd5e1',font=('Consolas',-14),
                padx=15,pady=10,spacing3=5,relief='flat',state='disabled',wrap='word')
    log.pack(side='left',fill='both',expand=True)
    log.tag_configure('stamp',foreground='#67d5fc')
    log_scroll=ttk.Scrollbar(log_frame,orient='vertical',command=log.yview); log_scroll.pack(side='right',fill='y'); log.configure(yscrollcommand=log_scroll.set)
    def append(s):
        log.configure(state='normal'); log.insert('end',time.strftime('%H:%M:%S')+'   ','stamp'); log.insert('end',s+'\n'); log.see('end')
        if int(log.index('end-1c').split('.')[0])>600: log.delete('1.0','101.0')
        log.configure(state='disabled')
    worker=Worker(commands,events,stop,cancel,testing)
    worker.approved=set(approved); worker.set_profile((mode.get(),custom_weights))
    worker.auto=auto.get(); worker.recovery_enabled=recovery.get()
    worker.adaptive_scan=adaptive_scan.get(); worker.battery_saver=battery_saver.get(); worker.start()
    def controls(disabled):
        for widget in (scan_btn,compare_btn,approve_btn,revoke_btn,auto_btn,current_btn,diagnostic_btn,ping_btn,load_btn,pause_btn,settings_btn,adapter_btn,repair_btn,profile_btn): widget.configure(state='disabled' if disabled else 'normal')
        if display.scanning: scan_btn.configure(state='disabled')
        for widget in adapter_buttons+repair_buttons:
            if widget.winfo_exists(): widget.configure(state='disabled' if disabled else 'normal')
        combo.configure(state='disabled' if disabled else 'readonly')
        security_panel.render()
        cancel_btn.configure(state='normal' if busy and not closing else 'disabled')
    def fmt(v): return '—' if v is None else f'{v:.1f}'
    def restore():
        nonlocal hidden
        hidden=False; root.deiconify(); root.lift(); poll.next_render=0; poll.next_resource=0
    def hide_to_tray():
        nonlocal hidden
        if closing: return
        if not tray_available or not tray.ready.is_set():
            root.iconify(); return
        if security_panel.window and security_panel.window.winfo_exists(): security_panel.window.destroy()
        if mobile_panel.window and mobile_panel.window.winfo_exists(): mobile_panel.window.destroy()
        # Auxiliary windows are closed so they cannot remain orphaned on the desktop.
        for window in extra_windows.values():
            if window.winfo_exists(): window.destroy()
        if live_window is not None and live_window.exists(): live_window.close()
        if app_panel is not None and app_panel.exists(): app_panel.close()
        for window in (ap_window,learning_window,prediction_window,adapter_window,repair_window):
            if window is not None and window.winfo_exists(): window.destroy()
        hidden=True; root.withdraw()
    def handle_tray(action):
        if closing or modal or root.grab_current() is not None: return
        if action==1: restore()
        elif action==5: restore(); close()
        elif action==4 and busy: cancel.set()
        elif not (busy or failed):
            if action==2:
                if not auto.get(): restore()
                auto.set(not auto.get()); change_auto()
            elif action==3:
                paused.set(not paused.get()); enqueue('pause',1800 if paused.get() else 0)
    def sync_tray():
        nonlocal last_tray_state
        state=(current.get(),auto.get(),paused.get(),busy,failed,closing)
        if tray_available and state!=last_tray_state:
            tray.update(state[0],auto=state[1],paused=state[2],busy=state[3],failed=state[4],closing=state[5]); last_tray_state=state
    def finish():
        tray.close(); tray.join(timeout=1); display.stop(); root.destroy()
    def poll():
        nonlocal busy,failed,budget_text,traffic_text,ap_data,live_sampler,learning_rows,tray_available,last_tray_state,last_snapshot,predictions,adapter_rows,latest_health,resource_state,snapshot_time
        try:
            while True:
                kind,value=events.get_nowait()
                if kind=='stopped' and closing: finish(); return
                elif kind=='tray_ready':
                    tray_available=True; last_tray_state=None; hide_btn.configure(state='normal')
                    if startup_launch and start_hidden.get() and not failed and not closing: hide_to_tray()
                elif kind=='tray_error':
                    tray_available=False; hide_btn.configure(state='disabled'); append('Tepsi: '+value)
                    if hidden: restore()
                elif kind=='tray_action': handle_tray(value)
                elif kind=='switch_confirmed':
                    if hidden and tray_available and notify_switch.get(): tray.notify('WiFiPilot | Ağ değişti',value+' • İnternet doğrulandı.')
                elif kind=='effective_profile':
                    epoch,effective=value
                    if epoch==profile_epoch:
                        mode.set(effective); profile_status.set('Profil: otomatik / '+effective if profile_auto.get() else 'Profil: manuel')
                elif kind=='resumed': paused.set(False)
                elif kind=='budget':
                    budget_gauge.configure(value=budget_percent(*value)); budget_text=f'{value[0]} / {value[1]} MB (ayrılan)'; metrics.set('Test bütçesi: '+budget_text+' | Son trafik kontrolü: '+traffic_text)
                elif kind=='traffic':
                    traffic_text='ölçülemedi' if value is None else f'↓ {value[0]:.2f} / ↑ {value[1]:.2f} Mbps'; metrics.set('Test bütçesi: '+budget_text+' | Son trafik kontrolü: '+traffic_text)
                elif kind=='resources': resource_state=value
                elif kind=='adapter': adapter.set(value)
                elif kind=='scanning':
                    display.scanning=value
                    scan_btn.configure(state='disabled' if value or busy or closing or failed else 'normal')
                    view.scan_state(value)

                elif kind=='adapter_rows': adapter_rows=value; render_adapters()
                elif kind=='adapter_trial_status': adapter_trial_status.set(value)
                elif kind=='adapter_guid':
                    live_sampler=LiveSampler(value,events,stop,live_enabled,testing); live_sampler.start()
                elif kind=='live_sample':
                    if live_window is not None and live_window.exists(): live_window.add_sample(value)
                elif kind=='live_probe':
                    if live_window is not None and live_window.exists() and value.generation==live_window.generation: live_window.add_probe(value)
                elif kind=='health_report':
                    latest_health=value; render_health()
                elif kind=='diagnostic':
                    append(value)
                    if not closing: messagebox.showinfo('Ağ tanılama',value,parent=root)
                elif kind=='log': append(value)
                elif kind=='fatal': failed=True; controls(True); append(value); restore(); messagebox.showerror('Başlatılamadı',value,parent=root)
                elif kind=='busy': busy=value; controls(busy or failed or closing)
                elif kind=='learning':
                    learning_rows=value; render_learning()
                elif kind=='prediction':
                    predictions={(a,b):slots for a,b,slots in value}; render_predictions()
                elif kind=='security_result':
                    security_panel.result(*value)
                elif kind=='ap_snapshot':
                    ap_data=value; render_aps(); security_panel.update(value[2],value[0],approved,value[3])
                elif kind=='performance_round':
                    performance_panel.history.add(*value, approved, time.monotonic())
                elif kind=='snapshot':
                    networks,results,c,confirmed,ranks=value
                    current.set('Bağlantı: '+(f'{label(c.raw)} | sinyal %{c.signal} | link {c.rx_mbps:.1f} Mbps | AP {mac_text(c.bssid)}' if c else 'Bağlı değil'))
                    last_snapshot=value; snapshot_time=time.monotonic()
                    security_panel.update(c,security_panel.aps,confirmed,security_panel.error)
        except queue.Empty: pass
        if closing and not worker.is_alive(): finish(); return
        if not closing:
            updater.tick()
        if tray_available and not tray.is_alive():
            tray_available=False; hide_btn.configure(state='disabled')
            if hidden: restore()
        # Refresh expiry labels even without a fresh scan, at a modest UI cadence.
        visible=not hidden and root.state()!='iconic'
        now=time.monotonic()
        if now >= poll.next_performance:
            poll.next_performance = now + 1
            render_performance(now)
        if visible and now>=poll.next_resource:
            poll.next_resource=now+5; sample=resource_meter.sample()
            interval,count,battery=resource_state
            cpu='—' if sample.cpu is None else f'{sample.cpu:.2f}%'
            ram='—' if sample.ram is None else f'{sample.ram:.1f} MiB'
            power='Pil' if battery is True else 'AC' if battery is False else 'Bilinmiyor'
            resource_var.set(f'WiFiPilot CPU: {cpu} | RAM: {ram} | Python iş parçacığı: {sample.threads} | Güç: {power} | Tarama: ~{interval} sn ({count} tarama)')
        if last_snapshot is not None and visible:
            if now>=poll.next_render:
                poll.next_render=now+1
                rows=rows_from_snapshot(last_snapshot,score_mode(mode.get(),custom_weights),now,POLICIES[mode.get()].compare*2,label,mode_score)
                view.update(rows)
                display.set_link(last_snapshot[2],rows)
        link = last_snapshot[2] if last_snapshot else None
        display.state(link, label(link.raw) if link else '', mac_text(link.bssid) if link else '',
                      adapter.get(), last_snapshot is not None, busy, failed, resource_state[2])
        status_var.set('Başlatılamadı' if failed else 'Kapatılıyor…' if closing else 'Ölçüm sürüyor' if busy else 'Otomatik geçiş duraklatıldı' if paused.get() else 'Otomatik seçim açık' if auto.get() else 'İzleme / manuel seçim')
        status_label.configure(style=status_style(failed,closing,busy,paused.get()))
        if mobile_panel.server is not None:
            snapshot_age=now-snapshot_time if snapshot_time is not None else None
            c=last_snapshot[2] if last_snapshot is not None else None
            # Status is cached scan data, not a new network probe. Discard expired readings.
            vals=('—',)*4
            if last_snapshot is not None and snapshot_age is not None and snapshot_age<=300:
                mn,mr,mc,ma,mrank=last_snapshot
                mrows=rows_from_snapshot(([n for n in mn if c and n.raw==c.raw],mr,mc,ma,mrank),score_mode(mode.get(),custom_weights),now,POLICIES[mode.get()].compare*2,label,mode_score)
                vals=metric_values(mrows,c)
            blocked=closing or failed or modal or root.grab_current() is not None
            ready=not blocked and not busy and not testing.is_set() and commands.empty()
            state=dict(network=label(c.raw) if c and snapshot_age is not None and snapshot_age<=300 else 'Bağlı değil / veri eski',status=status_var.get(),
                       signal=vals[0],link=vals[1],speed=vals[2],delay=vals[3],profile=mode.get(),ready=ready,busy=busy and not blocked,
                       budget='Test bütçesi: '+budget_text,traffic='Son trafik kontrolü: '+traffic_text,
                       age='Son ağ görüntüsü: '+(str(int(snapshot_age))+' sn önce' if snapshot_age is not None else 'yok'),
                       health='Sağlık raporu: '+('masaüstünde mevcut' if latest_health!='Henüz rapor oluşturulmadı.' else 'henüz oluşturulmadı'),
                       automatic='Otomatik geçiş: '+('açık' if auto.get() else 'kapalı'))
            def remote_pause():
                paused.set(True); enqueue('pause',1800)
            def remote_action(action):
                # Manual profile selection disables profile automation, preserving the existing policy.
                if action[0]!='cancel' and not ready: return 'Masaüstü meşgul; istek reddedildi.'
                return mobile_dispatch(action,blocked=blocked,busy=busy,choose=choose_manual,pause=remote_pause,cancel=cancel.set)
            mobile_panel.tick(state,remote_action)
        sync_tray(); root.after(800 if not visible and not closing else 200,poll)
    poll.next_render=0; poll.next_resource=0
    def close():
        nonlocal closing,modal
        if closing or modal: return
        if busy:
            modal=True
            try: confirmed=messagebox.askyesno('Çıkış','Ölçüm iptal edilecek, önceki ağ geri yüklenmeye çalışılacak. Çıkılsın mı?',parent=root)
            finally: modal=False
            if not confirmed: return
        if app_panel is not None and app_panel.exists(): app_panel.close()
        mobile_panel.close(); closing=True; controls(True); hide_btn.configure(state='disabled'); live_enabled.clear(); cancel.set(); stop.set(); append('Kapatılıyor; devam eden işlem sonlandırılıyor…')
        sync_tray()
        return True
    def window_close():
        if tray_available and tray.ready.is_set(): hide_to_tray()
        else: close()
    poll.next_performance = 0
    root.after(2200, lambda: None if closing else updater.start())
    root.protocol('WM_DELETE_WINDOW',window_close); tray.start(); root.after(0,poll)
    try: root.mainloop()
    finally: display.stop(); stop.set(); cancel.set(); mobile_panel.close(); usage_panel.shutdown(); tray.close()
    updater.launch()

if __name__=='__main__': raise SystemExit(main())
