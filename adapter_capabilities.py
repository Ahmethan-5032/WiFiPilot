"""Local read-only Windows WLAN capability report."""
import os
import re
import subprocess
from pathlib import Path

RADIO = re.compile(r'(?<![\w.])802\.11(be|ax|ac|n|g|a|b)(?![\w.])', re.I)


def reported_standards(text):
    """Only identifies standard tokens anywhere in driver output; not per-device support."""
    matches = {m.lower() for m in RADIO.findall(text)}
    return tuple('802.11' + s for s in ('b','a','g','n','ac','ax','be') if s in matches)


def collect(run=subprocess.run):
    if os.name != 'nt':
        raise RuntimeError('Windows gereklidir.')
    executable = Path(os.environ['SystemRoot']) / 'System32' / 'netsh.exe'
    sections = []
    for command, title in (('drivers','Sürücü bilgileri'), ('wirelesscapabilities','Kablosuz sistem yetenekleri')):
        try:
            r = run([str(executable),'wlan','show',command], capture_output=True,
                    timeout=12, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            # Windows console code pages vary; preserve unknown bytes visibly.
            data = r.stdout[:131072]
            try: output = data.decode('oem', errors='replace')
            except LookupError: output = data.decode('utf-8', errors='replace')
            sections.append((title, r.returncode, output))
        except (OSError, subprocess.TimeoutExpired):
            sections.append((title, -1, 'Komut çalıştırılamadı veya zaman aşımı.'))
    return sections


def format_report(sections):
    lines = ['WiFiPilot | Yerel adaptör yetenek raporu',
        'Sürücü çıktısı bildirilen yetenekleri gösterir; gerçek bağlantı standardı veya 6 GHz/MLO desteği için tek başına yeterli değildir.']
    for title, code, data in sections:
        lines += ['', title, 'Durum: ' + ('Tamamlandı' if code == 0 else 'Başarısız veya desteklenmiyor')]
        if code == 0 and title == 'Sürücü bilgileri':
            found = reported_standards(data)
            lines.append('Çıktıda görülen standartlar: ' + (', '.join(found) or 'Belirlenemedi'))
        lines.append(data.strip() or '(Çıktı yok)')
    return '\n'.join(lines)


def show_capabilities(root, tk, ttk):
    import queue
    import threading
    win = tk.Toplevel(root); win.title('WiFiPilot | Adaptör yetenekleri'); win.geometry('850x610')
    frame = ttk.Frame(win, padding=12); frame.pack(fill='both', expand=True)
    ttk.Label(frame, text='Yerel ve salt okunur kontrol. Ağ veya sürücü ayarları değiştirilmez.', wraplength=780).pack(anchor='w')
    report = tk.Text(frame, wrap='word', state='disabled'); report.pack(fill='both',expand=True,pady=8)
    def display(value):
        report.configure(state='normal'); report.delete('1.0','end'); report.insert('1.0',value); report.configure(state='disabled')
    def start():
        button.configure(state='disabled'); display('Windows yetenekleri okunuyor…')
        results = queue.Queue(maxsize=1)
        def worker():
            try: results.put(format_report(collect()))
            except (RuntimeError, OSError, KeyError): results.put('Yerel yetenek raporu alınamadı.')
        def poll():
            try: value = results.get_nowait()
            except queue.Empty: win.after(150,poll); return
            display(value); button.configure(state='normal')
        threading.Thread(target=worker,daemon=True).start(); win.after(150,poll)
    button=ttk.Button(frame,text='Yetenekleri oku',command=start); button.pack(anchor='w')
    display('Kontrolü başlatmak için düğmeye bas.')
    return win
