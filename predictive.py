"""Conservative local-clock forecasts from the existing AP history.
Predictions are not measurements. No new network traffic or persistence format.
"""
from dataclasses import dataclass
from datetime import datetime
import math

@dataclass(frozen=True)
class Forecast:
    score: float
    mbps: float | None
    success: float
    confidence: float
    samples: int
    days: int


def prepare(rows, now, retention=30*86400):
    """Resolve local calendar once; exclude future/expired records."""
    out=[]
    for t,score,speed,ok in rows:
        if not 0 <= now-t <= retention: continue
        try: local=datetime.fromtimestamp(t)
        except (OSError, OverflowError, ValueError): continue
        out.append((local, 2**(-(now-t)/(7*86400)), score, speed, ok))
    return out


def predict(prepared, target):
    """±2 local clock hours, same weekday/weekend class; cap influence per day."""
    hour=target.hour
    days={}
    for local,decay,score,speed,ok in prepared:
        if (local.weekday()>=5)!=(target.weekday()>=5): continue
        delta=abs(local.hour-hour); delta=min(delta,24-delta)
        if delta>2: continue
        weight=decay*(1,.65,.30)[delta]*(1 if local.weekday()==target.weekday() else .8)
        days.setdefault(local.date(),[]).append((weight,score,speed,ok))
    if len(days)<3: return None
    weighted=[]
    for group in days.values():
        total=sum(r[0] for r in group)
        # Repeated tests on one day cannot dominate multiple independent days.
        factor=max(r[0] for r in group)/total
        weighted.extend((w*factor,s,m,o) for w,s,m,o in group)
    total=sum(r[0] for r in weighted)
    if total<=0: return None
    confidence=min(1.,total/5)*min(1.,len(days)/5)
    if confidence<.15: return None
    speed_rows=[(w,m) for w,_,m,_ in weighted if m is not None]
    speed=sum(w*m for w,m in speed_rows)/sum(w for w,m in speed_rows) if speed_rows else None
    return Forecast(sum(w*s for w,s,_,_ in weighted)/total,speed,
                    sum(w*o for w,_,_,o in weighted)/total,confidence,len(weighted),len(days))


def outlook(rows, now):
    prepared=prepare(rows,now)
    if len({r[0].date() for r in prepared})<3: return []
    slots=[]
    for i in range(24):
        target=datetime.fromtimestamp(now+3600*i)
        result=predict(prepared,target)
        if result is not None: slots.append((target,result))
    return slots
