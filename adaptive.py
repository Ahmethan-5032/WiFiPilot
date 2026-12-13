"""Bounded local AP history. Wall-clock time is used only for persistence/decay."""
from dataclasses import dataclass
import json
import math
import time
from pathlib import Path
from datetime import datetime
from predictive import prepare, predict, outlook

DAY = 86400
RETENTION = 30 * DAY
HALF_LIFE = 7 * DAY
MAX_APS = 256
MAX_SAMPLES = 40

@dataclass(frozen=True)
class Estimate:
    score: float
    confidence: float
    count: int
    last: float
    mbps: float | None
    success: float

class Learning:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else None
        self.data = {}
        self.error = None
        if self.path is not None and self.path.exists():
            try:
                if self.path.stat().st_size > 4_000_000:
                    raise ValueError('Dosya boyutu sınırı aşıldı')
                obj = json.loads(self.path.read_text(encoding='utf-8'))
                if obj['version'] != 1 or not isinstance(obj['aps'], dict):
                    raise ValueError('Geçmiş biçimi geçersiz')
                for key, rows in obj['aps'].items():
                    try:
                        a,b = key.split(':'); raw,mac = bytes.fromhex(a),bytes.fromhex(b)
                        if not (1 <= len(raw) <= 32 and len(mac)==6 and any(mac)): continue
                        if not isinstance(rows,list): continue
                        valid = []
                        for row in rows:
                            if not isinstance(row,list) or len(row)!=4: continue
                            t,s,m,ok = row
                            if not all(type(x) in (int,float) and math.isfinite(x) for x in (t,s,ok)): continue
                            if not (0 <= s <= 100 and 0 <= ok <= 1): continue
                            if m is not None and (type(m) not in (int,float) or not math.isfinite(m) or m<0): continue
                            valid.append([t,s,m,ok])
                        if valid: self.data[(raw,mac)] = valid
                    except (ValueError,TypeError,OverflowError): continue
                self.prune(time.time())
            except (OSError,ValueError,KeyError,TypeError,OverflowError) as e:
                self.error = str(e); self.data = {}
    def prune(self, now):
        for key,rows in list(self.data.items()):
            rows = sorted((r for r in rows if 0 <= now-r[0] <= RETENTION),key=lambda r:r[0])[-MAX_SAMPLES:]
            if rows: self.data[key]=rows
            else: del self.data[key]
        if len(self.data)>MAX_APS:
            keep=sorted(self.data,key=lambda k:self.data[k][-1][0],reverse=True)[:MAX_APS]
            self.data={k:self.data[k] for k in keep}
    def save(self):
        if self.path is None: return
        self.path.parent.mkdir(parents=True,exist_ok=True)
        tmp=self.path.with_suffix('.tmp')
        obj={'version':1,'aps':{a.hex()+':'+b.hex():v for (a,b),v in self.data.items()}}
        tmp.write_text(json.dumps(obj,separators=(',',':'),allow_nan=False),encoding='utf-8')
        tmp.replace(self.path)
    def observe(self, raw, result, now=None):
        """Only fresh full benchmark attempts, with verified BSSID. No health-cache reuse."""
        now=time.time() if now is None else now
        mac=result.bssid
        if not (1<=len(raw)<=32 and len(mac)==6 and any(mac)): return False
        ok=1-result.failure
        if not math.isfinite(ok) or not 0<=ok<=1: return False
        if result.failure>=.5 or not result.online:
            score=0.; speed=None
        elif result.score is None:
            # Healthy but unavailable speed endpoint: not a full performance sample.
            return False
        else:
            score=result.score; speed=result.mbps
        if not math.isfinite(score) or not 0<=score<=100: return False
        if speed is not None and (not math.isfinite(speed) or speed<0): return False
        self.data.setdefault((raw,mac),[]).append([now,score,speed,ok])
        self.prune(now); self.save(); return True
    def estimate(self, raw, mac, now=None):
        now=time.time() if now is None else now
        rows=[r for r in self.data.get((raw,mac),[]) if 0<=now-r[0]<=RETENTION]
        if not rows: return None
        weights=[2**(-(now-r[0])/HALF_LIFE) for r in rows]; total=sum(weights)
        avg=lambda index: sum(w*r[index] for w,r in zip(weights,rows))/total
        speeds=[(w,r[2]) for w,r in zip(weights,rows) if r[2] is not None]
        mbps=sum(w*m for w,m in speeds)/sum(w for w,m in speeds) if speeds else None
        return Estimate(avg(1),min(1.,total/5),len(rows),max(r[0] for r in rows),mbps,avg(3))
    def blend(self, rank, raw, mac, now=None):
        e=self.estimate(raw,mac,now)
        if e is None: return rank
        weight=.40*e.confidence
        f=self.forecast(raw,mac,now)
        # Temporal context may replace at most half of the historical contribution.
        contextual=.5*f.confidence if f is not None else 0.
        historical=(1-contextual)*e.score+contextual*f.score if f is not None else e.score
        return (1-weight)*rank+weight*historical
    def forecast(self, raw, mac, now=None):
        now=time.time() if now is None else now
        return predict(prepare(self.data.get((raw,mac),[]),now),datetime.fromtimestamp(now))
    def predictive_snapshot(self, approved, now=None):
        now=time.time() if now is None else now
        return [(a,b,outlook(rows,now)) for (a,b),rows in self.data.items() if a in approved]
    def snapshot(self, approved, now=None):
        now=time.time() if now is None else now
        return [(a,b,e) for a,b in self.data if a in approved and (e:=self.estimate(a,b,now)) is not None]
    def clear(self):
        self.data.clear(); self.save()


def explore(keys, eligible, original, ranks, learning, now=None, attempts=None):
    """Reserve at most one existing candidate slot for untested/stale visible APs.
    Only automatic rounds with another slot beyond the current and best candidate.
    """
    now=time.time() if now is None else now
    if len(keys)<3 or len(eligible)<=len(keys): return keys
    alternatives=[k for k in eligible if k not in keys]
    def age(k):
        e=learning.estimate(k,ranks[k][1],now)
        last=max(e.last if e else -math.inf,(attempts or {}).get(k,-math.inf))
        return now-last
    if not alternatives: return keys
    candidate=max(alternatives,key=lambda k:(age(k),ranks[k][0]))
    if age(candidate)<DAY: return keys
    # Never replace current connection or the highest ranked candidate.
    replace=next((i for i in range(len(keys)-1,1,-1) if keys[i]!=original),None)
    if replace is None: return keys
    result=list(keys); result[replace]=candidate; return result
