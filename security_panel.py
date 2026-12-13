"""Local security dashboard; only explicit button requests trigger traffic."""
from security_center import assess, report, valid_key

class SecurityPanel:
    def __init__(self,root,tk,ttk,messagebox,filedialog,store,enqueue,available):
        self.root=root; self.tk=tk; self.ttk=ttk; self.mb=messagebox; self.fd=filedialog
        self.store=store; self.enqueue=enqueue; self.available=available; self.window=None
        self.current=None; self.aps=[]; self.approved=set(); self.error=None; self.active=None; self.history=[]; self.key=None; self.pending=False
    def update(self,current,aps,approved,error):
        key=(current.raw,current.bssid,current.is_open) if current else None
        if key!=self.key: self.active=None; self.pending=False
        self.key=key; self.current=current; self.aps=aps; self.approved=set(approved); self.error=error
        self.render()
    def result(self,key,lines):
        if key==self.key:
            self.pending=False; self.active=lines
            if lines: self.history=(self.history+[lines])[-30:]
        self.render()
    def open(self):
        if self.window and self.window.winfo_exists(): self.window.lift(); return
        w=self.window=self.tk.Toplevel(self.root); w.title('WiFiPilot | Güvenlik ve gizlilik'); w.geometry('800x640'); w.minsize(620,460)
        body=self.ttk.Frame(w,padding=14); body.pack(fill='both',expand=True)
        self.ttk.Label(body,text='Güvenlik ve gizlilik',style='Title.TLabel').pack(anchor='w')
        bar=self.ttk.Frame(body); bar.pack(fill='x',pady=8)
        self.button=self.ttk.Button(bar,text='HTTPS kontrolü',command=self.check); self.button.pack(side='left')
        self.ttk.Button(bar,text='BSSID işaretle',command=self.mark).pack(side='left',padx=4)
        self.ttk.Button(bar,text='Kayıtları temizle',command=self.clear).pack(side='left',padx=4)
        self.ttk.Button(bar,text='TXT raporu',command=self.export).pack(side='left',padx=4)
        self.text=self.tk.Text(body,wrap='word',bg='#192534',fg='#e8eef5',state='disabled'); self.text.pack(fill='both',expand=True)
        self.render()
    def passive(self): return assess(self.current,self.aps,self.approved,self.store.keys,self.error)
    def render(self):
        if not self.window or not self.window.winfo_exists(): return
        self.button.configure(state='normal' if not self.pending and self.available() and self.current and self.current.is_open and self.current.raw in self.approved else 'disabled')
        text=report(self.passive(),self.active)+f'\nTanıdık BSSID: {len(self.store.keys)} / 256; oturum kontrol geçmişi: {len(self.history)} / 30.\n'
        if self.history: text+='\nSon 5 kontrol (oturum):\n'+'\n'.join(row[0] for row in self.history[-5:])+'\n'
        if self.store.error: text+='Tanıdık kayıt dosyası okunamadı; kayıt yok kabul edildi.\n'
        text+='\nGizlilik: bu panel paket içeriği, tarayıcı geçmişi veya giriş bilgisi toplamaz. Tanıdık işaretleri yerel familiar.json dosyasındadır. Diğer kayıtlar için Öğrenme, Veri tüketimi ve Tercihler panellerini kullan. HTTPS kontrolü harici test hedefine bağlanır.\n'
        self.text.configure(state='normal'); self.text.delete('1.0','end'); self.text.insert('end',text); self.text.configure(state='disabled')
    def check(self):
        if self.pending or not self.available() or not self.current or not self.current.is_open or self.current.raw not in self.approved: return
        if self.mb.askyesno('HTTPS kontrolü','Onaylı mevcut ağdan sabit test hedefine istek gönderilsin mi? Giriş ekranı izlenmez.',parent=self.window):
            self.pending=True; self.active=('Kontrol bekleniyor…',); self.enqueue('security_check',self.key); self.render()
    def mark(self):
        if not self.current: return
        key=(self.current.raw,self.current.bssid)
        if not valid_key(*key): return
        if not self.mb.askyesno('Tanıdık BSSID','İşletmeye doğrulattığın erişim noktasını tanıdık olarak işaretle veya mevcut işareti kaldır. Bu, ağ onayı veya güvenlik garantisi değildir. Devam?',parent=self.window): return
        try: self.store.update(self.store.keys ^ {key})
        except (OSError,ValueError) as e: self.mb.showerror('Kayıt',str(e),parent=self.window)
        self.render()
    def clear(self):
        if self.pending: return
        if not self.mb.askyesno('Temizle','Tanıdık BSSID işaretleri ve bu oturumun güvenlik sonuçları temizlensin mi? Diğer kayıtlar değişmez.',parent=self.window): return
        try: self.store.update(set())
        except (OSError,ValueError) as e: self.mb.showerror('Kayıt',str(e),parent=self.window); return
        self.active=None; self.history=[]; self.render()
    def export(self):
        name=self.fd.asksaveasfilename(parent=self.window,defaultextension='.txt',filetypes=[('TXT','*.txt')])
        if name:
            try:
                from pathlib import Path
                Path(name).write_text(report(self.passive(),self.active),encoding='utf-8')
            except OSError as e: self.mb.showerror('Rapor',str(e),parent=self.window)
