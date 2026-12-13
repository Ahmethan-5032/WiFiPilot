"""Read-only Tk presentation for the current access point."""
from statistics import median
from tkinter import Toplevel, ttk
from connection_performance import History, insight, summarize
from speed_intelligence import aggregate


def number(value, suffix=''):
    return '—' if value is None else f'{value:.1f}{suffix}'


class PerformancePanel:
    def __init__(self, root):
        self.root = root
        self.history = History()
        self.window = None
        self.last = None

    def open(self):
        if self.window is not None and self.window.winfo_exists():
            self.window.lift()
            return self.window
        self.window = Toplevel(self.root)
        self.window.title('WiFiPilot | Bağlantı performansı')
        self.last = None
        frame = ttk.Frame(self.window, padding=18)
        frame.pack(fill='both', expand=True)
        self.title = ttk.Label(frame, style='Section.TLabel', wraplength=750)
        self.title.pack(anchor='w')
        self.detail = ttk.Label(frame, style='Muted.TLabel')
        self.detail.pack(anchor='w', pady=(4, 14))
        cards = ttk.Frame(frame)
        cards.pack(fill='x')
        self.metrics = []
        for i, caption in enumerate(('MEDYAN HTTPS', 'P95 HTTPS', 'ARDIŞIK FARK', 'HATA ORANI')):
            cards.columnconfigure(i, weight=1, uniform='metric')
            card = ttk.Frame(cards, style='Card.TFrame', padding=10)
            card.grid(row=0, column=i, sticky='ew', padx=3)
            ttk.Label(card, text=caption, style='CardTitle.TLabel').pack(anchor='w')
            value = ttk.Label(card, style='CardValue.TLabel')
            value.pack(anchor='w')
            self.metrics.append(value)
        self.trend = ttk.Label(frame, wraplength=750)
        self.trend.pack(anchor='w', pady=(14, 4))
        self.speed = ttk.Label(frame, wraplength=750)
        self.speed.pack(anchor='w', pady=(0, 14))
        self.table = ttk.Treeview(frame, columns=('age','reply','delay','speed'), show='headings',
                                  selectmode='none', height=6)
        for col, caption in zip(self.table['columns'], ('Son 6 tur', 'HTTPS yanıtı', 'Medyan (ms)', 'İndirme (Mbps)')):
            self.table.column(col, width=186, anchor='center')
            self.table.heading(col, text=caption)
        self.table.pack(fill='x')
        self.note = ttk.Label(frame, style='Status.TLabel', wraplength=745)
        self.note.pack(anchor='w', pady=12)
        ttk.Label(frame, style='Muted.TLabel', wraplength=745, text=(
            'P95 için en az 20 başarılı yanıt gerekir. Ardışık fark aynı turdaki komşu yanıtların '
            'süre farklarının medyanıdır. Panel yeni test başlatmaz ve ağ seçimini etkilemez.'
        )).pack(anchor='w')
        ttk.Button(frame, text='Kapat', command=self.window.destroy).pack(anchor='e', pady=(10,0))
        return self.window

    def update(self, current, approved, now, name):
        rows = self.history.recent(current, approved, now)
        if self.window is None or not self.window.winfo_exists():
            return
        eligible = current and current.is_open and current.raw in approved and current.bssid
        key = (current, rows, bool(eligible), int(now // 5) if rows else None)
        if key == self.last:
            return
        self.last = key
        self.title.configure(text='Bağlantı performansı' + ('  /  ' + name if eligible else ''))
        self.detail.configure(text='Son 30 dakika  •  En fazla 60 tur')
        self.table.delete(*self.table.get_children())
        if not rows:
            for metric in self.metrics:
                metric.configure(text='—')
            self.trend.configure(text='Gecikme eğilimi    —')
            self.speed.configure(text='Son hız testi    —')
            self.note.configure(text=('Ağlar sekmesinde “Mevcut ağı ölç” ile ilk ölçümü başlatın.'
                                      if eligible else 'Güncel ve onaylı bir açık Wi-Fi bağlantısı bekleniyor.'))
            return
        s = summarize(rows)
        self.detail.configure(text=f'Son 30 dakika  •  {len(rows)} tur  •  {s.attempts} HTTPS isteği  •  {s.failures} hata')
        for metric, value in zip(self.metrics, (number(s.typical,' ms'), number(s.p95,' ms'),
                                               number(s.variation,' ms'), f'%{100*s.failures/s.attempts:.1f}')):
            metric.configure(text=value)
        delta = '—' if s.latency_delta is None else f'{s.latency_delta:+.1f} ms'
        self.trend.configure(text='Gecikme değişimi    ' + delta + '    •    Son 3 tur ve önceki 3 tur')
        speed = number(s.speed, ' Mbps')
        if s.speed_at is not None:
            speed += f' ({int((now-s.speed_at)/60)} dk önce)'
        change = '—' if s.speed_change is None else f'{s.speed_change:+.1f}%'
        self.speed.configure(text=f'Son hız ölçümü    {speed}    •    Son iki ölçümde ortak sunuculardaki değişim    {change}')
        for r in reversed(rows[-6:]):
            age = int(now-r.at)
            self.table.insert('', 'end', values=(
                f'{age//60} dk {age%60} sn önce', f'{len(r.replies)} / {len(r.https)}',
                number(median(r.replies) if r.replies else None), number(aggregate(r.speeds))))
        self.note.configure(text=insight(rows, s))
