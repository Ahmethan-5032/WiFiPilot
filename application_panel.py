"""User-controlled, session-local recommendation window."""
from application_intelligence import (INTERVAL_MS, DEFAULT_TEXT, load_rules, save_rules,
                                      parse_rules, process_names, match_rules, recommend)

class ApplicationPanel:
    def __init__(self, root, tk, ttk, messagebox, path, apply, can_apply, scanner=process_names):
        self.window=tk.Toplevel(root); self.window.title('WiFiPilot | Uygulama zekâsı')
        self.window.geometry('720x640'); self.window.minsize(560,480)
        self.path=path; self.apply=apply; self.can_apply=can_apply; self.scanner=scanner
        self.messagebox=messagebox; self.timer=None; self.suggestion=None
        self.text, bad=load_rules(path); self.rules=parse_rules(self.text)
        self.enabled=tk.BooleanVar(value=False); self.status=tk.StringVar(value='Kural dosyası okunamadı; varsayılanlar kullanılıyor.' if bad else 'Algılama kapalı.')
        frame=ttk.Frame(self.window,padding=12); frame.pack(fill='both',expand=True)
        ttk.Label(frame,text='Yalnızca eşleşen EXE adları gösterilir; süreç geçmişi saklanmaz.',wraplength=540).pack(anchor='w')
        ttk.Label(frame,text='Çalışıyor olmak aktif indirme, oyun veya görüşme kanıtı değildir.',wraplength=540).pack(anchor='w',pady=(2,8))
        ttk.Checkbutton(frame,text='Bu pencere açıkken 15 saniyede bir algıla',variable=self.enabled,command=self.toggle).pack(anchor='w')
        self.tree=ttk.Treeview(frame,columns=('exe','profile','priority'),show='headings',height=5)
        for col,title,width in (('exe','Eşleşen uygulama',260),('profile','Önerilen profil',120),('priority','Öncelik',80)):
            self.tree.heading(col,text=title); self.tree.column(col,width=width)
        self.tree.pack(fill='x',pady=6)
        ttk.Label(frame,textvariable=self.status,wraplength=540).pack(anchor='w')
        self.button=ttk.Button(frame,text='Öneriyi uygula',command=self.apply_current,state='disabled'); self.button.pack(anchor='w',pady=4)
        ttk.Label(frame,text='Kurallar (EXE;profil;öncelik) — yüksek değer önce gelir').pack(anchor='w',pady=(8,2))
        self.editor=tk.Text(frame,height=8,wrap='none',bg='#192534',fg='#e8eef5',insertbackground='#e8eef5'); self.editor.pack(fill='both',expand=True)
        self.editor.insert('1.0',self.text)
        bar=ttk.Frame(frame); bar.pack(fill='x',pady=6)
        ttk.Button(bar,text='Kuralları kaydet',command=self.save).pack(side='left')
        ttk.Button(bar,text='Varsayılanları getir',command=self.defaults).pack(side='left',padx=5)
        ttk.Button(bar,text='Kapat',command=self.close).pack(side='right')
        self.window.protocol('WM_DELETE_WINDOW',self.close)
    def exists(self): return bool(self.window.winfo_exists())
    def clear(self):
        self.tree.delete(*self.tree.get_children()); self.suggestion=None; self.button.configure(state='disabled')
    def cancel(self):
        if self.timer is not None: self.window.after_cancel(self.timer); self.timer=None
    def toggle(self):
        self.cancel(); self.clear()
        if self.enabled.get(): self.refresh()
        else: self.status.set('Algılama kapalı.')
    def refresh(self):
        self.timer=None; self.clear()
        if not self.enabled.get(): return
        try:
            matches=match_rules(self.scanner(),self.rules)
            self.suggestion=recommend(matches)
            for row in matches: self.tree.insert('','end',values=(row.exe,row.mode,row.priority))
            if self.suggestion: self.status.set('Öneri: '+self.suggestion+' (manuel uygulama)'); self.button.configure(state='normal')
            else: self.status.set('Eşleşme yok.' if not matches else 'En yüksek öncelikte çakışma: otomatik öneri yok.')
        except (OSError,RuntimeError,AttributeError): self.status.set('Yerel işlem envanteri okunamadı; öneri yok.')
        self.timer=self.window.after(INTERVAL_MS,self.refresh)
    def apply_current(self):
        if not self.enabled.get() or not self.suggestion or not self.can_apply(): return
        # Recheck before applying: do not act on a stale suggestion.
        old=self.suggestion; self.cancel(); self.refresh()
        if self.suggestion==old and self.can_apply(): self.apply(old)
    def save(self):
        try:
            text=self.editor.get('1.0','end-1c'); rules=parse_rules(text); save_rules(self.path,text)
        except (ValueError,OSError) as exc: self.messagebox.showerror('Kurallar',str(exc),parent=self.window); return
        self.rules=rules; self.toggle()
        if not self.enabled.get(): self.status.set('Kurallar kaydedildi; algılama kapalı.')
    def defaults(self):
        self.editor.delete('1.0','end'); self.editor.insert('1.0',DEFAULT_TEXT)
    def close(self):
        self.cancel(); self.clear(); self.window.destroy()
