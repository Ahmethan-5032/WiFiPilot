"""Two independent, fixed HTTPS test-file endpoints; no redirects or retry loops."""
from dataclasses import dataclass
import math
import statistics

@dataclass(frozen=True)
class Server:
    name: str
    url: str

SERVERS = (
    Server('EURONET', 'https://speedtest.euronet.net.tr/10mb.test'),
    Server('Serverius', 'https://speedtest2.serverius.net/files/10mb.bin'),
)
MAX_BYTES = 12_000_000


def parse_speed(stdout, returncode, ip):
    """Reject redirects, wrong interface, unexpected content and implausible samples."""
    try:
        code, size, first, total, local, mime = stdout.strip().split('|')
        code, size, first, total = int(code), int(size), float(first), float(total)
        if local != ip or code != 200 or returncode not in (0, 28): return None
        if not all(math.isfinite(x) for x in (first,total)) or first < 0 or total <= first: return None
        mime = mime.split(';',1)[0].strip().lower()
        if mime not in ('application/octet-stream','application/zip','application/x-zip-compressed','application/x-download','application/force-download'): return None
        # Completed payloads should be near 10 MB; slow timed-out samples may be used
        # only when a substantial transfer was actually measured.
        if not 0 < size <= MAX_BYTES: return None
        if returncode == 0 and size < 9_000_000: return None
        if returncode == 28 and (size < 262144 or total-first < 1): return None
        if total-first < .01: return None
        speed = size*8/(total-first)/1_000_000
        return speed if math.isfinite(speed) and speed > 0 else None
    except (ValueError, AttributeError, OverflowError):
        return None


def collect(sample, stop, same):
    """Return (samples, interrupted). Never attribute data to a changed AP."""
    rows=[]
    for server in SERVERS:
        if stop.is_set() or not same(): return (), True
        value=sample(server.url)
        if stop.is_set() or not same(): return (), True
        if value is not None and math.isfinite(value) and value>0:
            rows.append((server.name,value))
    return tuple(rows), False


def aggregate(rows):
    return statistics.median(value for _,value in rows) if rows else None


def describe(rows):
    values=dict(rows)
    detail=' | '.join(f'{s.name}: {values[s.name]:.1f} Mbps' if s.name in values else f'{s.name}: —' for s in SERVERS)
    return f'{len(rows)}/{len(SERVERS)} sunucu; {detail}'


def common_speeds(a,b):
    """Only compare throughput over identical providers when both results have metadata."""
    x,y=dict(a),dict(b)
    shared=sorted(x.keys() & y.keys())
    if not shared: return None
    return (statistics.median(x[k] for k in shared), statistics.median(y[k] for k in shared))
