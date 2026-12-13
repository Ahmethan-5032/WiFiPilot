"""Desktop opt-in, session lifecycle and main-thread action dispatch."""
import time
from mobile_control import MobileServer, PORT


def dispatch(action, *, blocked, busy, choose, pause, cancel):
    name, value = action
    if name == 'cancel' and busy and not blocked:
        cancel(); return 'İptal isteği gönderildi.'
    if blocked or busy: return 'Masaüstü meşgul veya kontrol kullanılamıyor; istek reddedildi.'
    if name == 'profile':
        choose(value); return 'Profil seçildi: '+value
    if name == 'pause':
        pause(); return 'Otomatik izleme 30 dakika duraklatıldı.'
    return 'İptal edilecek aktif test yok.'


class MobilePanel:
    def __init__(self, root, tk, ttk, messagebox):
        self.root,self.tk,self.ttk,self.messagebox=root,tk,ttk,messagebox
        self.server=None; self.window=None
    def open(self):
        if self.window is not None and self.window.winfo_exists(): self.window.lift(); return
        tk,ttk=self.tk,self.ttk
        self.window=tk.Toplevel(self.root); self.window.title('WiFiPilot | Mobil kontrol'); self.window.geometry('650x430')
        f=ttk.Frame(self.window,padding=16); f.pack(fill='both',expand=True)
        ttk.Label(f,text='Mobil kontrol merkezi',style='Section.TLabel').pack(anchor='w')
        ttk.Label(f,text='Varsayılan kapalı. Oturum en çok 2 saat geçerli. Sunucu yalnızca 127.0.0.1 üzerinde açılır. iPhone erişimi için Tailscale Serve HTTPS gerekir. Funnel veya port yönlendirme kullanma.',wraplength=600).pack(anchor='w',pady=8)
        self.control=tk.BooleanVar(value=False)
        ttk.Checkbutton(f,text='Profil seçimi, duraklatma ve test iptali izni ver',variable=self.control).pack(anchor='w')
        self.info=tk.StringVar(value='Kapalı')
        ttk.Label(f,textvariable=self.info,wraplength=600).pack(anchor='w',pady=8)
        self.key=tk.StringVar()
        ttk.Label(f,text='Oturum anahtarı (yalnızca güvendiğin cihazda kullan)').pack(anchor='w')
        ttk.Entry(f,textvariable=self.key,state='readonly',width=62).pack(fill='x',pady=4)
        b=ttk.Frame(f); b.pack(fill='x')
        ttk.Button(b,text='Oturumu başlat / yenile',command=self.start).pack(side='left')
        ttk.Button(b,text='Oturumu sonlandır',command=self.close).pack(side='left',padx=5)
        ttk.Label(f,text=f'Yerel test: http://127.0.0.1:{PORT}\nTailscale: tailscale serve http://127.0.0.1:{PORT}\nTelefonunda gösterilen HTTPS adresini Safari ile aç. Ctrl+C ile Serve durdurulur. Oturum anahtarını URL’ye ekleme.',wraplength=600).pack(anchor='w',pady=12)
        self.render()
    def render(self):
        try:
            if self.window is None or not self.window.winfo_exists(): return
        except self.tk.TclError: return
        if self.server and self.server.session.active():
            s=self.server.session; self.key.set(s.token); self.control.set(s.control)
            self.info.set('Etkin • '+('Kontrol izinli' if s.control else 'Salt okunur')+' • '+str(max(0,int((s.deadline-s.clock())/60)))+' dk kaldı')
        else:
            self.key.set(''); self.info.set('Kapalı / süre doldu')
    def start(self):
        control=self.control.get()
        if not self.messagebox.askyesno('Mobil oturum','Yerel ağ durumu ve seçili ağ adı, oturum anahtarını bilen kişilere gösterilebilir. '+('Kontrol komutları da kabul edilecek. ' if control else '')+'Oturum 2 saat sonra kapanır. Başlatılsın mı?',parent=self.window): return
        self.close()
        try: self.server=MobileServer(control)
        except OSError:
            self.messagebox.showerror('Mobil kontrol','Yerel port açılamadı. Önceki sunucu kapanmamış veya port kullanımda olabilir; yeniden dene.',parent=self.window)
        self.render()
    def close(self):
        if self.server: self.server.close(); self.server=None
        self.render()
    def tick(self, state, handler):
        if self.server is None: return
        session=self.server.session
        if not session.active(): self.close(); return
        session.publish(state)
        action=session.take()
        if action is not None:
            try: result=handler(action)
            except Exception: result='Masaüstü komutu tamamlanamadı.'
            session.complete(result)
