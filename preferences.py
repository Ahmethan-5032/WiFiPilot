"""Explicit opt-in user preferences, Windows startup and per-user lock."""
from dataclasses import dataclass, asdict
from pathlib import Path
import json
import subprocess
import sys
import os

RUN_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'
RUN_NAME = 'WiFiPilot'
from connection_profiles import MODES, DEFAULT_WEIGHTS, validate_weights

@dataclass(frozen=True)
class Preferences:
    mode: str = 'Dengeli'
    notify: bool = False
    remember_auto: bool = False
    auto: bool = False
    start_hidden: bool = True
    recovery: bool = True
    custom_weights: tuple[int, ...] = DEFAULT_WEIGHTS
    adaptive_scan: bool = True
    battery_saver: bool = True
    animations: bool = True

    @classmethod
    def load(cls, path):
        try:
            path = Path(path)
            if path.stat().st_size > 16384: return cls()
            data = json.loads(path.read_text(encoding='utf-8'))
            if data.get('version') != 1: return cls()
            defaults = cls()
            values = {k: data[k] if type(data.get(k)) is bool else v
                      for k,v in asdict(defaults).items() if type(v) is bool}
            mode = data.get('mode')
            try: weights=validate_weights(data.get('custom_weights',DEFAULT_WEIGHTS))
            except ValueError: weights=DEFAULT_WEIGHTS
            return cls(mode=mode if mode in MODES else defaults.mode, custom_weights=weights, **values)
        except (OSError, ValueError, TypeError, AttributeError): return cls()

    def save(self, path):
        path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix('.tmp')
        validate_weights(self.custom_weights)
        data = asdict(self); data['auto'] = bool(self.remember_auto and self.auto)
        temp.write_text(json.dumps({'version':1, **data}, ensure_ascii=False), encoding='utf-8')
        temp.replace(path)

    def initial_auto(self, approved):
        return bool(self.remember_auto and self.auto and approved)


def startup_command(executable, script=None, *, frozen=None):
    exe = Path(executable).resolve()
    frozen = getattr(sys, 'frozen', False) if frozen is None else frozen
    if not frozen:
        if exe.name.lower() == 'python.exe' and exe.with_name('pythonw.exe').is_file():
            exe = exe.with_name('pythonw.exe')
        if script is None: raise ValueError('Başlatma betiği bulunamadı.')
        script = Path(script).resolve()
        if not script.is_file(): raise ValueError('Başlatma dosyası bulunamadı.')
    if not exe.is_file(): raise ValueError('Başlatma dosyası bulunamadı.')
    args = [str(exe)] if frozen else [str(exe), str(script)]
    command = subprocess.list2cmdline(args + ['--startup'])
    if len(command)>260: raise ValueError('Başlatma yolu çok uzun. Uygulamayı daha kısa, kalıcı bir klasöre taşı.')
    return command


def startup_value():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,RUN_KEY) as key:
            return winreg.QueryValueEx(key,RUN_NAME)[0]
    except FileNotFoundError: return None


def set_startup(enabled, script=None):
    import winreg
    if enabled:
        command=startup_command(sys.executable, script)
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER,RUN_KEY,0,winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key,RUN_NAME,0,winreg.REG_SZ,command)
    else:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,RUN_KEY,0,winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key,RUN_NAME)
        except FileNotFoundError: pass


class InstanceLock:
    def __init__(self,path): self.path=Path(path); self.file=None
    def acquire(self):
        import msvcrt
        self.path.parent.mkdir(parents=True,exist_ok=True)
        f=self.path.open('a+b')
        try:
            f.seek(0)
            try: msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            except OSError as exc:
                if getattr(exc,'errno',None) in (13,36): return False
                raise
            self.file=f
            return True
        finally:
            if self.file is None: f.close()
    def close(self):
        if self.file is not None:
            # Closing the handle releases the OS lock, also on abnormal termination.
            self.file.close(); self.file=None


def recovery_delay(failures):
    return min(600,30*2**min(5,max(0,failures-1)))
