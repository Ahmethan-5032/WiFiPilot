"""Bounded background scheduling; no changes to Windows network configuration."""
from dataclasses import dataclass
import ctypes as C
import os
import time

class PowerStatus(C.Structure):
    _fields_=[('ac',C.c_ubyte),('flag',C.c_ubyte),('percent',C.c_ubyte),('saver',C.c_ubyte),('remaining',C.c_uint32),('full',C.c_uint32)]

class MemoryCounters(C.Structure):
    _fields_=[('cb',C.c_uint32),('faults',C.c_uint32)]+[(name,C.c_size_t) for name in ('peak_working','working','peak_paged','paged','peak_nonpaged','nonpaged','pagefile','peak_pagefile')]

def on_battery():
    if os.name!='nt': return None
    try:
        status=PowerStatus(); fn=C.WinDLL('kernel32').GetSystemPowerStatus
        fn.argtypes=[C.POINTER(PowerStatus)]; fn.restype=C.c_int
        if not fn(C.byref(status)): return None
        if status.ac==0: return True
        if status.ac==1: return False
    except (OSError,AttributeError): pass
    return None

def working_set():
    if os.name!='nt': return None
    try:
        proc=C.WinDLL('kernel32').GetCurrentProcess
        proc.argtypes=[]; proc.restype=C.c_void_p
        fn=C.WinDLL('psapi').GetProcessMemoryInfo
        fn.argtypes=[C.c_void_p,C.POINTER(MemoryCounters),C.c_uint32]; fn.restype=C.c_int
        data=MemoryCounters(); data.cb=C.sizeof(data)
        if fn(proc(),C.byref(data),data.cb): return data.working/1048576
    except (OSError,AttributeError): pass
    return None

def strong_key(current):
    if current is None or current.signal<65 or not current.bssid: return None
    return (current.raw,current.bssid)

class ScanPacer:
    def __init__(self):
        self.key=None; self.names=None; self.streak=0; self.force=False
    def observe(self,current,networks):
        key=strong_key(current); names=frozenset(n.raw for n in networks)
        self.streak=min(3,self.streak+1) if key is not None and key==self.key and names==self.names else (1 if key is not None else 0)
        self.key=key; self.names=names; self.force=False
    def notice(self,current):
        if self.key is not None and strong_key(current)!=self.key:
            self.key=None; self.streak=0; self.force=True
    def interval(self,base,adaptive=True,battery=False):
        if not adaptive or not self.key or self.streak<3: return base
        return min(240,base*(3 if battery else 2))
    def due(self,now,last,base,adaptive=True,battery=False):
        return last==0 or self.force or now-last>=self.interval(base,adaptive,battery)

class SnapshotCache:
    """Only one entry per snapshot kind. Invalidate on learning/approval changes."""
    def __init__(self): self.items={}
    def clear(self): self.items.clear()
    def get(self,name,key,now,ttl,build):
        item=self.items.get(name)
        if item is not None and item[0]==key and 0<=now-item[1]<ttl:
            return False,item[2]
        value=build(); self.items[name]=(key,now,value)
        return True,value

@dataclass(frozen=True)
class ResourceSample:
    cpu: float|None
    ram: float|None
    threads: int

def cpu_percent(before,after,cores):
    if before is None or cores<1: return None
    wall=after[0]-before[0]; cpu=after[1]-before[1]
    if wall<=0 or cpu<0: return None
    return min(100.,100*cpu/wall/cores)

class ResourceMeter:
    def __init__(self): self.previous=None
    def sample(self):
        import threading
        current=(time.monotonic(),time.process_time())
        cpu=cpu_percent(self.previous,current,os.cpu_count() or 1); self.previous=current
        return ResourceSample(cpu,working_set(),threading.active_count())


def prune_recent(mapping, now, timestamp, max_age=86400, limit=512):
    """Bound transient caches without touching persistent history."""
    valid=[(key,value) for key,value in mapping.items() if 0<=now-timestamp(value)<=max_age]
    if len(valid)>limit:
        valid=sorted(valid,key=lambda pair:timestamp(pair[1]),reverse=True)[:limit]
    return dict(valid)
