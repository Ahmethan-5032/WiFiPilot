"""Local, offline preflight for troubleshooting before live Windows validation."""
from pathlib import Path
import datetime
import platform
import sys
import shutil
from runtime_support import smoke_test


def check_system(directory, smoke=smoke_test, adapter_factory=None):
    if adapter_factory is None:
        from wifipilot import WLAN
        adapter_factory=WLAN
    rows=['WiFiPilot 3.2.2 Preview | Yerel sistem kontrolü',
          datetime.datetime.now().isoformat(timespec='seconds'),
          'Sistem: '+platform.system()+' '+platform.release(),
          'Python çalışma zamanı: '+platform.python_version(),
          'Paket: '+('EXE' if getattr(sys,'frozen',False) else 'Kaynak kodu'),
          'curl.exe: '+('Var' if shutil.which('curl.exe') else 'Bulunamadı')]
    ok=False; adapter=None
    try:
        ok=smoke()==0
        rows.append('DLL / Tkinter / paket kontrolü: '+('Başarılı' if ok else 'Başarısız'))
    except Exception as exc:
        rows.append('Paket kontrolü hatası: '+type(exc).__name__)
    try:
        adapter=adapter_factory()
        devices=adapter.adapters()
        rows.append('Wi-Fi adaptör sayısı: '+str(len(devices)))
        ok=ok and bool(devices)
    except Exception as exc:
        ok=False
        rows.append('Adaptör envanteri hatası: '+type(exc).__name__)
    finally:
        if adapter is not None:
            try: adapter.close()
            except Exception:
                ok=False; rows.append('Adaptör tanıtıcısı kapatılamadı')
    rows.append('Canlı Wi-Fi taraması, bağlantı, hız testi ve konum izni: TEST EDİLMEDİ')
    rows.append('Sonuç: '+('Ön kontrol başarılı' if ok else 'Ön kontrol başarısız'))
    directory=Path(directory)
    try:
        directory.mkdir(parents=True,exist_ok=True)
        target=directory/'system-check.txt'; temp=target.with_suffix('.tmp')
        temp.write_text('\n'.join(rows)+'\n',encoding='utf-8'); temp.replace(target)
    except OSError:
        return 1
    return 0 if ok else 1
