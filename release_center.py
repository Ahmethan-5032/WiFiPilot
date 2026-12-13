"""WiFiPilot release center. Network operations never run on Tk's event loop."""
import queue
import re
import sys
import threading
import webbrowser
from pathlib import Path

import auto_update as updates
import update_install
from auto_update import VERSION, REPOSITORY as DEFAULT_REPOSITORY

_OWNER = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?\Z', re.ASCII)
_REPO = re.compile(r'[A-Za-z0-9_.-]{1,100}\Z', re.ASCII)


def release_url(value):
    if not isinstance(value, str) or len(value) > 145:
        raise ValueError('GitHub depo adı geçersiz.')
    parts = value.strip().split('/')
    if len(parts) != 2 or not _OWNER.fullmatch(parts[0]) or not _REPO.fullmatch(parts[1]) or parts[1] in ('.', '..'):
        raise ValueError('Depoyu kullanıcı/depo biçiminde gir.')
    return 'https://github.com/' + '/'.join(parts) + '/releases'


def open_releases(value, opener=None):
    url = release_url(value)
    return (opener or webbrowser.open_new_tab)(url)


class ReleaseCenter:
    def __init__(self, root, tk, ttk, dialogs, directory, idle, close, notify):
        self.root, self.tk, self.ttk, self.dialogs = root, tk, ttk, dialogs
        self.idle, self.close, self.notify = idle, close, notify
        self.store = updates.UpdateStore(directory)
        self.enabled = tk.BooleanVar(root, self.store.enabled)
        self.status = tk.StringVar(root, 'Açılışta yeni sürümler kontrol edilecek.'
                                   if self.store.enabled else 'Otomatik kontrol kapalı.')
        self.progress = tk.DoubleVar(root, 0)
        self.window = self.release = self.package = self.handoff = None
        self.job = None
        self.started = False
        self.events = queue.Queue()
        self.frozen = getattr(sys, 'frozen', False)

    def exists(self):
        return self.window is not None and self.window.winfo_exists()

    def open(self):
        if self.exists():
            self.window.deiconify()
            self.window.lift()
            return self.window
        tk, ttk = self.tk, self.ttk
        self.window = win = tk.Toplevel(self.root)
        win.title('WiFiPilot | Sürüm merkezi')
        win.geometry('670x520')
        win.minsize(610, 490)
        frame = ttk.Frame(win, padding=22)
        frame.pack(fill='both', expand=True)
        head = ttk.Frame(frame)
        head.pack(fill='x')
        ttk.Label(head, text='Sürüm merkezi', style='Title.TLabel').pack(side='left')
        ttk.Label(head, text='Kurulu   v' + VERSION, style='Tag.TLabel').pack(side='right')
        ttk.Label(frame, text='GitHub   /   ' + DEFAULT_REPOSITORY, style='Muted.TLabel').pack(anchor='w')
        ttk.Checkbutton(frame, text='Açılışta güncellemeleri kontrol et', variable=self.enabled,
                        style='Switch.TCheckbutton', command=self.toggle).pack(anchor='w', pady=(16, 4))
        ttk.Label(frame, text='İndirme ve kurulum her zaman onayınızı bekler.',
                  style='Fine.TLabel').pack(anchor='w')
        ttk.Label(frame, textvariable=self.status, wraplength=550,
                  style='Status.TLabel').pack(anchor='w', pady=(14, 6))
        ttk.Progressbar(frame, variable=self.progress, maximum=100).pack(fill='x')
        actions = ttk.Frame(frame)
        actions.pack(fill='x', pady=14)
        self.install = ttk.Button(actions, text='İndir ve kur', style='Primary.TButton',
                                  command=self.approve)
        self.install.pack(side='left')
        self.manual = ttk.Button(actions, text='Şimdi kontrol et', command=self.check)
        self.manual.pack(side='left', padx=8)
        ttk.Button(actions, text='Sürüm notları ↗', style='Flat.TButton',
                   command=self.notes).pack(side='right')
        ttk.Label(frame, text='Güncelleme geçmişi', style='Section.TLabel').pack(anchor='w', pady=(2, 8))
        history = ttk.Frame(frame)
        history.pack(fill='both', expand=True)
        self.table = ttk.Treeview(history, columns=('time', 'version', 'result'),
                                  show='headings', height=5)
        for key, title, size in [('time', 'Tarih', 145), ('version', 'Sürüm', 147), ('result', 'İşlem', 215)]:
            self.table.column(key, width=size, minwidth=85)
            self.table.heading(key, text=title, anchor='w')
        scroll = ttk.Scrollbar(history, command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.table.pack(fill='both', expand=True)
        self.refresh()
        return win

    def refresh(self):
        if not self.exists():
            return
        self.manual.configure(state='disabled' if self.job or self.package else 'normal')
        can_install = self.frozen and self.release and self.release.compatible and not self.job
        self.install.configure(state='normal' if can_install else 'disabled',
                               text='Kur ve yeniden başlat' if self.package else 'İndir ve kur')
        self.table.delete(*self.table.get_children())
        for row in self.store.history or [['—', '—', 'Henüz kayıt yok']]:
            self.table.insert('', 'end', values=row)

    def record(self, tag, text):
        try:
            self.store.record(tag, text)
        except OSError:
            self.status.set(self.status.get() + ' Geçmiş kaydedilemedi.')
        self.refresh()

    def toggle(self):
        try:
            self.store.save(self.enabled.get(), self.store.history)
        except OSError:
            self.enabled.set(self.store.enabled)
            self.status.set('Ayar kaydedilemedi. Klasör izinlerini kontrol edin.')
            return
        if not self.job and not self.release:
            self.status.set('Açılışta kontrol açık.' if self.store.enabled else 'Otomatik kontrol kapalı.')

    def notes(self):
        url = release_url(DEFAULT_REPOSITORY)
        if self.release:
            url += '/tag/' + self.release.tag
        if not webbrowser.open_new_tab(url):
            self.status.set('Tarayıcı açılamadı.')

    def start(self):
        if not self.started and self.store.enabled:
            self.check(automatic=True)

    def run(self, job, func):
        self.job = job
        self.progress.set(0)
        self.refresh()

        def work():
            try:
                self.events.put(('done', func()))
            except updates.UpdateError as exc:
                self.events.put(('error', str(exc)))
            except Exception:
                self.events.put(('error', 'GitHub’a ulaşılamadı. Bağlantıyı kontrol edip tekrar deneyin.'))

        threading.Thread(target=work, name='WiFiPilot-update', daemon=True).start()

    def check(self, automatic=False):
        if self.job or self.package:
            return
        self.started = True
        self.status.set('GitHub sürümleri kontrol ediliyor…')
        self.run('auto' if automatic else 'manual', updates.check)

    def approve(self):
        if (self.job or not self.frozen or not self.release or not self.release.compatible
                or self.handoff):
            return
        if not self.idle():
            self.status.set('Kurulum için devam eden ölçümün bitmesini bekleyin.')
            return
        if self.package:
            self.finish()
            return
        release = self.release
        if not self.dialogs.askyesno(
                'WiFiPilot | Güncellemeyi onayla',
                f'v{VERSION} → {release.tag}\n\nGitHub üzerinden {release.size / 1048576:.1f} MB '
                'indirilecek. İmza doğrulandıktan sonra WiFiPilot kapanıp yeniden açılacak. '
                'Ayarlarınız ve yerel veritabanınız korunacak.\n\nİndirip kurmak istiyor musunuz?',
                parent=self.window, default='no'):
            self.status.set(f'{release.tag} ertelendi. Hazır olduğunuzda yükleyebilirsiniz.')
            self.record(release.tag, 'Ertelendi')
            return
        self.status.set('İmzalı güncelleme indiriliyor…')
        self.run('download', lambda: updates.download(
            release, lambda n, total: self.events.put(('progress', 100*n/total))))

    def tick(self):
        while not self.events.empty():
            kind, value = self.events.get_nowait()
            if kind == 'progress':
                self.progress.set(value)
                continue
            job, self.job = self.job, None
            if job == 'auto' and not self.store.enabled:
                self.status.set('Otomatik kontrol kapalı.')
                self.refresh()
            elif kind == 'error':
                self.status.set(value)
                self.progress.set(0)
                self.record(self.release.tag if job == 'download' else 'v'+VERSION,
                            'İndirme başarısız' if job == 'download' else 'Kontrol başarısız')
            elif job == 'download':
                self.package = value
                self.finish()
            else:
                self.release = value
                if not value:
                    self.status.set('WiFiPilot güncel. Daha yeni bir sürüm bulunamadı.')
                    if job == 'manual':
                        self.record('v'+VERSION, 'Güncel')
                else:
                    message = f'Yeni sürüm var  ·  {value.tag}'
                    if not self.frozen or not value.compatible:
                        message += '  ·  Elle indirmek için sürüm notlarını açın.'
                    else:
                        message += f'  ·  {value.size / 1048576:.1f} MB'
                    self.status.set(message)
                    if not self.store.history or self.store.history[0][1] != value.tag:
                        self.record(value.tag, 'Yeni sürüm bulundu')
                    if job == 'auto':
                        self.notify(value.tag)
                self.refresh()

    def finish(self):
        if not self.idle() or not self.exists():
            self.status.set('İndirme tamamlandı. Hazır olduğunuzda kurulumu başlatın.')
            self.refresh()
            return
        try:
            plan = update_install.prepare(Path(sys.executable), self.release, self.package)
            self.package = None
            if self.close():
                self.handoff = plan
            else:
                update_install.discard(plan[0].parent)
        except (OSError, updates.UpdateError) as exc:
            self.package = None
            self.status.set(str(exc) if isinstance(exc, updates.UpdateError) else
                            'Dosya yazılamadı. Yazma izninizi veya boş alanı kontrol edin.')
            self.record(self.release.tag, 'Hazırlık başarısız')
        self.refresh()

    def launch(self):
        if self.handoff:
            try:
                update_install.handoff(self.handoff, self.release)
            except (OSError, updates.UpdateError):
                update_install.discard(self.handoff[0].parent)
                self.store.record(self.release.tag, 'Kurulum başlatılamadı')
                raise
