"""Session-only analysis of completed HTTPS checks, isolated by SSID and BSSID."""
from collections import OrderedDict, deque
from dataclasses import dataclass
from math import ceil, isfinite
from statistics import median

from speed_intelligence import aggregate, common_speeds

HORIZON = 30 * 60
MAX_ROUNDS = 60
MAX_APS = 32


@dataclass(frozen=True)
class Round:
    at: float
    https: tuple[float | None, ...]
    speeds: tuple[tuple[str, float], ...] = ()

    @property
    def replies(self):
        return [ms for ms in self.https if ms is not None]


class History:
    """Owned by the UI thread. Never read CSV or write a second history file."""
    def __init__(self):
        self._aps = OrderedDict()

    def prune(self, approved, now):
        for key, rows in list(self._aps.items()):
            while rows and now - rows[0].at > HORIZON:
                rows.popleft()
            if not rows or key[0] not in approved:
                del self._aps[key]

    def add(self, raw, bssid, sample, approved, now):
        self.prune(approved, now)
        if (raw not in approved or len(bssid) != 6 or not any(bssid)
                or not 0 <= now - sample.at <= HORIZON or len(sample.https) != 3):
            return
        if any(not isfinite(ms) or ms < 0 for ms in sample.replies):
            return
        if any(not isfinite(speed) or speed <= 0 for _, speed in sample.speeds):
            return
        key = (raw, bssid)
        rows = self._aps.setdefault(key, deque(maxlen=MAX_ROUNDS))
        if rows and sample.at <= rows[-1].at:
            return
        rows.append(sample)
        self._aps.move_to_end(key)
        if len(self._aps) > MAX_APS:
            self._aps.popitem(last=False)

    def recent(self, current, approved, now):
        self.prune(approved, now)
        if not current or not current.is_open:
            return ()
        return tuple(self._aps.get((current.raw, current.bssid), ()))


@dataclass(frozen=True)
class Summary:
    attempts: int
    failures: int
    typical: float | None
    p95: float | None
    variation: float | None
    latency_delta: float | None
    speed: float | None
    speed_at: float | None
    speed_change: float | None


def summarize(rows):
    values = sorted(ms for r in rows for ms in r.replies)
    attempts = sum(len(r.https) for r in rows)
    # Never bridge a failed request or the gap between two measurement rounds.
    gaps = [abs(a-b) for r in rows for a, b in zip(r.https, r.https[1:])
            if a is not None and b is not None]
    delta = None
    if len(rows) >= 6 and all(len(r.replies) >= 2 for r in rows[-6:]):
        medians = [median(r.replies) for r in rows[-6:]]
        delta = median(medians[3:]) - median(medians[:3])
    tests = [r for r in rows if r.speeds]
    change = None
    if len(tests) >= 2:
        pair = common_speeds(tests[-2].speeds, tests[-1].speeds)
        if pair:
            change = 100 * (pair[1] / pair[0] - 1)
    return Summary(
        attempts, attempts - len(values), median(values) if values else None,
        values[ceil(.95*len(values))-1] if len(values) >= 20 else None,
        median(gaps) if gaps else None, delta,
        aggregate(tests[-1].speeds) if tests else None,
        tests[-1].at if tests else None, change)


def insight(rows, stats):
    if not rows[-1].replies:
        return 'Son turda HTTPS yanıtı alınamadı. Ağ tanılama ile bağlantıyı ve giriş sayfasını kontrol edin.'
    if stats.failures:
        return 'Bazı HTTPS istekleri başarısız oldu. Bu oran paket kaybını göstermez. Ağ tanılama ile ayrıntıları inceleyin.'
    if stats.latency_delta is None:
        return 'Gecikme eğilimi için her birinde en az iki yanıt olan altı tur gerekir.'
    if stats.latency_delta >= 30:
        return 'Gecikme arttı. Bağlantı boşken ölçümü tekrarlayın ve yük altındaki sonuçla karşılaştırın.'
    if stats.speed_change is not None and stats.speed_change <= -25:
        return 'Ortak sunucularda hız düştü. İndirmeler bittikten sonra yeniden ölçün.'
    return 'Son üç turun ortanca gecikmesi, önceki üç turun ortanca gecikmesiyle karşılaştırıldı.'
