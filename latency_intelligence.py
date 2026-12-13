"""Bounded IPv4 ICMP diagnostics, independent of HTTP and selection scoring."""
from dataclasses import dataclass
import ctypes as C
import ipaddress
import math
import statistics
from collections import Counter

TARGETS = ('1.1.1.1', '8.8.8.8')
COUNT = 10
TIMEOUT_MS = 1000
# Network response statuses, not local API/resource failures.
NETWORK_FAILURES = frozenset((11002, 11003, 11004, 11005, 11009, 11010, 11013, 11014, 11015))


def ipaddr(value):
    return int.from_bytes(ipaddress.IPv4Address(value).packed, 'little')


@dataclass(frozen=True)
class Echo:
    status: int
    rtt: float | None = None

    @property
    def success(self):
        return self.status == 0 and self.rtt is not None and math.isfinite(self.rtt) and self.rtt >= 0


class ReplyPrefix(C.Structure):
    # First 12 bytes identical in ICMP_ECHO_REPLY and ICMP_ECHO_REPLY32.
    _fields_ = [('address', C.c_uint32), ('status', C.c_uint32), ('rtt', C.c_uint32)]


def decode_reply(buffer, count, error, dest):
    if not count: return Echo(int(error) or -1)
    reply = ReplyPrefix.from_buffer_copy(buffer)
    if reply.status: return Echo(reply.status)
    if reply.address != ipaddr(dest): return Echo(-2)
    return Echo(0, float(reply.rtt))


class WindowsEcho:
    def __enter__(self):
        self.dll = C.WinDLL('iphlpapi.dll', use_last_error=True)
        p, u, w = C.c_void_p, C.c_uint32, C.c_uint16
        self.dll.IcmpCreateFile.argtypes = []
        self.dll.IcmpCreateFile.restype = p
        self.dll.IcmpCloseHandle.argtypes = [p]
        self.dll.IcmpCloseHandle.restype = C.c_int32
        self.dll.IcmpSendEcho2Ex.argtypes = [p,p,p,p,u,u,p,w,p,p,u,u]
        self.dll.IcmpSendEcho2Ex.restype = u
        self.handle = self.dll.IcmpCreateFile()
        if self.handle in (None, C.c_void_p(-1).value):
            raise C.WinError(C.get_last_error())
        return self

    def __exit__(self, *args):
        self.dll.IcmpCloseHandle(self.handle)

    def sample(self, source, dest):
        # Synchronous request, fixed payload, fixed target and timeout.
        request = C.create_string_buffer(b'WiFiPilot ICMP echo diagnostic')
        reply = C.create_string_buffer(4096)
        C.set_last_error(0)
        count = self.dll.IcmpSendEcho2Ex(self.handle,None,None,None,ipaddr(source),ipaddr(dest),
            request,C.sizeof(request)-1,None,reply,C.sizeof(reply),TIMEOUT_MS)
        error = C.get_last_error() if not count else 0
        return decode_reply(reply, count, error, dest)


@dataclass(frozen=True)
class LatencyStats:
    attempts: int
    received: int
    missing: int
    unknown: int
    minimum: float | None
    average: float | None
    median: float | None
    p95: float | None
    maximum: float | None
    jitter: float | None
    statuses: tuple

    @property
    def loss(self):
        # Do not report a loss percentage if any sample had a local/unknown error.
        return 100*self.missing/self.attempts if self.attempts and not self.unknown else None


def summarize_echo(samples):
    values = sorted(s.rtt for s in samples if s.success)
    missing = sum(not s.success and s.status in NETWORK_FAILURES for s in samples)
    # Consecutive successful samples only; never bridge a missing echo.
    differences = [abs(a.rtt-b.rtt) for a,b in zip(samples,samples[1:]) if a.success and b.success]
    return LatencyStats(len(samples),len(values),missing,len(samples)-len(values)-missing,
        values[0] if values else None,statistics.mean(values) if values else None,
        statistics.median(values) if values else None,
        values[math.ceil(.95*len(values))-1] if values else None,values[-1] if values else None,
        statistics.mean(differences) if differences else None,
        tuple(sorted(Counter(s.status for s in samples if not s.success).items())))


def survey(source, sample, cancel, same, count=COUNT, targets=TARGETS):
    """Return complete per-target results, or None on cancellation/roaming."""
    rows = {target: [] for target in targets}
    # Alternate targets to limit bias from time-dependent changes.
    for _ in range(count):
        for target in targets:
            if cancel.is_set() or not same(): return None
            result = sample(source,target)
            if cancel.is_set() or not same(): return None
            rows[target].append(result)
            if cancel.wait(.2): return None
    if cancel.is_set() or not same(): return None
    return {target:summarize_echo(samples) for target,samples in rows.items()}


def format_report(results):
    def ms(v): return '—' if v is None else f'{v:.1f} ms'
    lines=[]
    for target,s in results.items():
        loss='belirsiz (yerel/API hatası)' if s.loss is None else f'%{s.loss:.1f}'
        lines.extend([f'{target} | Yanıt: {s.received}/{s.attempts} | ICMP yanıt kaybı: {loss}',
            f'  Min / Ort / Medyan: {ms(s.minimum)} / {ms(s.average)} / {ms(s.median)}',
            f'  P95 / Maks / Jitter: {ms(s.p95)} / {ms(s.maximum)} / {ms(s.jitter)}'])
        if s.statuses: lines.append('  Durum kodları: '+', '.join(f'{code}: {n}' for code,n in s.statuses))
    lines.append('ICMP engellenebilir veya düşük öncelikli olabilir. Yanıt kaybı genel trafik/oyun paket kaybını kanıtlamaz. P95 küçük örneklem tahminidir.')
    return '\n'.join(lines)
