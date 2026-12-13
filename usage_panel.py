"""Local opt-in traffic history dashboard."""
from datetime import date, timedelta
import sqlite3
from usage_intelligence import UsageSampler, projection, ssid_label


def gb(n): return f'{n/1e9:,.3f} GB'

class UsagePanel:
    def __init__(self,root,tk,ttk,messagebox,filedialog,store,factory,app_stop):
        self.root=root; self.tk=tk; self.ttk=ttk; self.messagebox=messagebox; self.filedialog=filedialog
        self.store=store; self.factory=factory; self.app_stop=app_stop; self.sampler=None; self.window=None; self.timer=None
    def stop(self):
        if self.sampler: self.sampler.halt.set()
    def shutdown(self):
        self.stop()
        if self.sampler: self.sampler.join(timeout=10)
    def toggle(self):
        if self.sampler and self.sampler.is_alive():
            self.stop()
        elif not self.app_stop.is_set():
            self.sampler=UsageSampler(self.factory,self.store,self.app_stop); self.sampler.start()
        self.refresh()
    def open(self):
        if self.window and self.window.winfo_exists(): self.window.deiconify(); self.window.lift(); return
        tk,ttk=self.tk,self.ttk
        w=self.window=tk.Toplevel(self.root); w.title('WiFiPilot | Veri tüketimi'); w.geometry('940x700'); w.minsize(760,610); w.configure(bg='#101722')
        body=ttk.Frame(w,padding=14); body.pack(fill='both',expand=True)
        ttk.Label(body,text='Wi-Fi veri tüketimi',style='Title.TLabel').pack(anchor='w')
        ttk.Label(body,text='Yerel kayıt • 30 sn örnekleme • İnternet ve yerel ağ trafiği birlikte • Boşluklar dahil edilmez',wraplength=700).pack(anchor='w',pady=5)
        bar=ttk.Frame(body); bar.pack(fill='x',pady=5)
        self.button=ttk.Button(bar,text='Kaydı başlat',command=self.toggle); self.button.pack(side='left')
        self.period=tk.StringVar(value='Bu ay')
        combo=ttk.Combobox(bar,textvariable=self.period,values=('Bugün','Bu hafta','Bu ay','Bu yıl'),state='readonly',width=14); combo.pack(side='left',padx=8); combo.bind('<<ComboboxSelected>>',lambda _:self.refresh())
        ttk.Button(bar,text='CSV kaydet',command=self.export).pack(side='left',padx=4)
        ttk.Button(bar,text='Geçmişi temizle',command=self.clear).pack(side='right')
        self.status=tk.StringVar(); self.summary=tk.StringVar(); self.details=tk.StringVar(); self.warning=tk.StringVar()
        for var in (self.status,self.summary,self.details): ttk.Label(body,textvariable=var,wraplength=700).pack(anchor='w',pady=3)
        threshold=ttk.Frame(body); threshold.pack(fill='x',pady=4)
        ttk.Label(threshold,text='Aylık uyarı eşiği (GB, 0 = kapalı):').pack(side='left')
        self.limit=tk.StringVar(value='0'); ttk.Entry(threshold,textvariable=self.limit,width=9).pack(side='left',padx=5)
        ttk.Label(threshold,textvariable=self.warning,style='Warning.TLabel',wraplength=380).pack(side='left')
        ttk.Label(body,text='Son 7 gün • toplam veri (GB)',style='Section.TLabel').pack(anchor='w',pady=4)
        self.chart=tk.Canvas(body,height=130,bg='#192534',highlightthickness=0); self.chart.pack(fill='x')
        frame=ttk.Frame(body); frame.pack(fill='both',expand=True,pady=8)
        cols=('adapter','ssid','rx','tx','total'); self.tree=ttk.Treeview(frame,columns=cols,show='headings',height=7)
        for key,title,width in zip(cols,('Adaptör','Wi-Fi ağı','Alınan','Gönderilen','Toplam'),(230,200,115,115,115)):
            self.tree.heading(key,text=title); self.tree.column(key,width=width,minwidth=65,stretch=True)
        self.tree.pack(side='left',fill='both',expand=True); scroll=ttk.Scrollbar(frame,command=self.tree.yview); scroll.pack(side='right',fill='y'); self.tree.configure(yscrollcommand=scroll.set)
        w.protocol('WM_DELETE_WINDOW',self.hide); self.refresh()
    def hide(self):
        if self.timer is not None: self.window.after_cancel(self.timer); self.timer=None
        self.window.destroy(); self.window=None
    def refresh(self):
        if not self.window or not self.window.winfo_exists(): return
        if self.timer is not None: self.window.after_cancel(self.timer); self.timer=None
        running=bool(self.sampler and self.sampler.is_alive()); stopping=running and self.sampler.halt.is_set()
        self.button.configure(text='Durduruluyor…' if stopping else 'Kaydı durdur' if running else 'Kaydı başlat',state='disabled' if stopping else 'normal')
        session=self.sampler.snapshot() if self.sampler else (0,0,'Kapalı; kayıt isteğe bağlıdır')
        self.status.set(f'{session[2]} | Bu kayıt oturumu: ↓ {gb(session[0])} / ↑ {gb(session[1])}')
        try:
            totals,rows,hourly,daily,monthly=self.store.report(self.period.get()); rx,tx,days=totals
            self.summary.set(f'{self.period.get()}: ↓ {gb(rx)} / ↑ {gb(tx)} / Toplam {gb(rx+tx)} | Kayıtlı gün: {days}')
            peak=max(hourly,key=lambda row:row[1])[0] if hourly and any(n for _,n in hourly) else None
            estimated=projection(*monthly,date.today())
            self.details.set('En çok kayıtlı veri: '+(f'{peak:02}:00–{peak:02}:59' if peak is not None else '—')+' | Ay sonu kayıtlı veri eğilimi: '+(gb(estimated) if estimated is not None else 'Yetersiz veri'))
            try:
                limit=float(self.limit.get().replace(',','.'))
                self.warning.set('Kayıtlı aylık veri eşiği aşıldı' if limit>0 and monthly[0]>=limit*1e9 else '')
            except ValueError: self.warning.set('Geçersiz eşik')
            self.tree.delete(*self.tree.get_children())
            for guid,adapter,ssid,a,b,n in rows[:1000]: self.tree.insert('','end',values=(adapter+' / '+guid[:8],ssid_label(ssid),gb(a),gb(b),gb(a+b)))
            self.draw(daily)
        except (OSError,sqlite3.Error,ValueError) as exc: self.summary.set('Geçmiş okunamadı: '+str(exc))
        self.timer=self.window.after(5000,self.refresh)
    def draw(self,daily):
        c=self.chart; c.delete('all'); width=max(500,c.winfo_width()); height=130; today=date.today()
        data={day:(rx+tx)/1e9 for day,rx,tx in daily}; top=max([.001,*data.values()]); step=(width-16)/7
        for i in range(7):
            day=today-timedelta(days=6-i); val=data.get(day.isoformat()); x=8+(i+.5)*step
            if val is not None:
                h=75*val/top; c.create_rectangle(x-step*.28,94-h,x+step*.28,94,fill='#36a99a',outline=''); c.create_text(x, max(9,86-h),text=f'{val:.2f}',fill='#e8eef5')
            else: c.create_text(x,85,text='—',fill='#a9b9cc')
            c.create_text(x,112,text=day.strftime('%d.%m'),fill='#a9b9cc')
    def export(self):
        path=self.filedialog.asksaveasfilename(parent=self.window,defaultextension='.csv',filetypes=[('CSV','*.csv')],initialfile='WiFiPilot-Tuketim.csv')
        if path:
            try: self.store.export(path,self.period.get())
            except (OSError,sqlite3.Error,ValueError) as exc: self.messagebox.showerror('CSV',str(exc),parent=self.window)
    def clear(self):
        if self.sampler and self.sampler.is_alive():
            self.messagebox.showinfo('Geçmiş','Önce kaydı durdurun.',parent=self.window); return
        if self.messagebox.askyesno('Geçmiş','Yerel veri tüketimi kayıtları silinsin mi? Dışa aktarılan CSV dosyaları silinmez.',parent=self.window):
            try: self.store.clear(); self.sampler=None; self.refresh()
            except (OSError,sqlite3.Error) as exc: self.messagebox.showerror('Geçmiş',str(exc),parent=self.window)
