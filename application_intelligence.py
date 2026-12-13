"""Local, opt-in process-name matching. No activity logs or automatic profile changes."""
from dataclasses import dataclass
from pathlib import Path
import ctypes as C
import os
from connection_profiles import MODES

MAX_RULES = 128
MAX_TEXT = 32768
INTERVAL_MS = 15000

@dataclass(frozen=True)
class Rule:
    exe: str
    mode: str
    priority: int


def normalize(name):
    name = name.strip().casefold()
    if not 4 < len(name) <= 255 or not name.endswith('.exe') or any(c in name for c in '\\/:;*?"<>|') or any(ord(c)<32 for c in name):
        raise ValueError('Yalnızca tam EXE dosya adı girilebilir.')
    return name


def parse_rules(text):
    if len(text.encode('utf-8')) > MAX_TEXT: raise ValueError('Kural metni çok büyük.')
    rules = {}
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith('#'): continue
        try:
            name, mode, priority = (p.strip() for p in line.split(';'))
            name = normalize(name); priority = int(priority)
            if mode not in MODES or not 0 <= priority <= 100 or name in rules: raise ValueError()
            rules[name] = Rule(name, mode, priority)
            if len(rules) > MAX_RULES: raise ValueError()
        except ValueError:
            raise ValueError(f'Satır {number}: benzersiz EXE adı;geçerli profil;0–100 öncelik gerekli.') from None
    return tuple(rules.values())

DEFAULT_TEXT = '''# exe;profil;öncelik
steam.exe;Dengeli;20
epicgameslauncher.exe;Dengeli;20
code.exe;Yazılım;60
codex.exe;Yazılım;60
devenv.exe;Yazılım;60
idea64.exe;Yazılım;60
pycharm64.exe;Yazılım;60
chrome.exe;Dengeli;10
msedge.exe;Dengeli;10
firefox.exe;Dengeli;10
discord.exe;Kararlılık;65
teams.exe;Kararlılık;70
ms-teams.exe;Kararlılık;70
zoom.exe;Kararlılık;70
cs2.exe;Oyun;90
valorant-win64-shipping.exe;Oyun;90
rocketleague.exe;Oyun;90
fortniteclient-win64-shipping.exe;Oyun;90
'''


def match_rules(names, rules):
    running = set()
    for name in names:
        try: running.add(normalize(name))
        except (ValueError, AttributeError): pass
    return tuple(sorted((rule for rule in rules if rule.exe in running), key=lambda r: (-r.priority, r.exe)))


def recommend(matches):
    if not matches: return None
    highest = max(r.priority for r in matches)
    modes = {r.mode for r in matches if r.priority == highest}
    return next(iter(modes)) if len(modes) == 1 else None


def load_rules(path):
    try:
        path = Path(path)
        if path.stat().st_size > MAX_TEXT: raise ValueError('Kural dosyası çok büyük.')
        text = path.read_text(encoding='utf-8'); parse_rules(text)
        return text, False
    except FileNotFoundError: return DEFAULT_TEXT, False
    except (OSError, ValueError): return DEFAULT_TEXT, True


def save_rules(path, text):
    parse_rules(text)
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(text, encoding='utf-8'); temp.replace(path)


U32 = C.c_uint32
class ProcessEntry(C.Structure):
    _fields_ = [('dwSize', U32), ('cntUsage', U32), ('th32ProcessID', U32),
                ('th32DefaultHeapID', C.c_size_t), ('th32ModuleID', U32),
                ('cntThreads', U32), ('th32ParentProcessID', U32), ('pcPriClassBase', C.c_int32),
                ('dwFlags', U32), ('szExeFile', C.c_uint16 * 260)]


def process_names():
    """Snapshot executable basenames from the current Windows session only."""
    api = C.WinDLL('kernel32', use_last_error=True)
    for name, args, result in (
        ('CreateToolhelp32Snapshot', [U32,U32], C.c_void_p),
        ('Process32FirstW', [C.c_void_p,C.POINTER(ProcessEntry)], C.c_int),
        ('Process32NextW', [C.c_void_p,C.POINTER(ProcessEntry)], C.c_int),
        ('ProcessIdToSessionId', [U32,C.POINTER(U32)], C.c_int),
        ('CloseHandle', [C.c_void_p], C.c_int)):
        fn = getattr(api,name); fn.argtypes=args; fn.restype=result
    session = U32()
    if not api.ProcessIdToSessionId(os.getpid(), C.byref(session)): raise C.WinError(C.get_last_error())
    handle = api.CreateToolhelp32Snapshot(2,0)
    if handle is None or handle == C.c_void_p(-1).value: raise C.WinError(C.get_last_error())
    try:
        entry=ProcessEntry(); entry.dwSize=C.sizeof(entry)
        names=set(); more=api.Process32FirstW(handle,C.byref(entry)); count=0
        while more:
            count+=1
            if count > 16384: raise RuntimeError('İşlem envanteri sınırı aşıldı.')
            other=U32()
            if api.ProcessIdToSessionId(entry.th32ProcessID,C.byref(other)) and other.value==session.value:
                name=bytes(entry.szExeFile).decode('utf-16-le',errors='replace').split('\x00',1)[0]
                names.add(name)
            more=api.Process32NextW(handle,C.byref(entry))
        if C.get_last_error()!=18: raise C.WinError(C.get_last_error())
        return names
    finally: api.CloseHandle(handle)
