"""Tkinter live dashboard; all widget calls occur on the GUI thread."""
from collections import deque
import time
import math


class Dashboard:
    def __init__(self, root, tk, ttk, messagebox, segments, stats, label, mac_text, toggle, close):
        self.window=tk.Toplevel(root)
        self.window.title('WiFiPilot | Canlı ağ monitörü')
        self.window.geometry('1060x740'); self.window.minsize(760,600)
        self.samples=deque(maxlen=180); self.probes=deque(maxlen=60)
        self.generation=0; self.segments=segments; self.stats=stats
        self.label=label; self.mac_text=mac_text; self.toggle=toggle; self.on_close=close
        self.closed=False; self.timer=None
        frame=ttk.Frame(self.window,padding=14); frame.pack(fill='both',expand=True)
        ttk.Label(frame,text='CANLI AĞ MONİTÖRÜ',font=('Segoe UI',19,'bold')).pack(anchor='w')
        self.info=tk.StringVar(value='İlk adaptör örneği bekleniyor…')
        self.metrics=tk.StringVar(value='—')
        self.quality=tk.StringVar(value='HTTPS kontrolleri kapalı.')
        ttk.Label(frame,textvariable=self.info).pack(anchor='w',pady=(4,0))
        ttk.Label(frame,textvariable=self.metrics,font=('Segoe UI',11,'bold')).pack(anchor='w',pady=4)
        bar=ttk.Frame(frame); bar.pack(fill='x')
        self.active=tk.BooleanVar(value=False)
        def change():
            if self.active.get() and not messagebox.askyesno('HTTPS ölçümü','Onaylı açık ağdayken yaklaşık 15 saniyede bir gstatic.com adresine HTTPS isteği yapılır. Ağ değiştirilmez, hız testi yapılmaz. Etkinleştirilsin mi?',parent=self.window):
                self.active.set(False); return
            self.toggle(self.active.get()); self.refresh()
        ttk.Checkbutton(bar,text='Canlı HTTPS gecikme kontrolü (isteğe bağlı)',variable=self.active,command=change).pack(side='left')
        ttk.Button(bar,text='Grafikleri temizle',command=self.clear).pack(side='right')
        ttk.Label(frame,textvariable=self.quality).pack(anchor='w',pady=3)
        grids=ttk.Frame(frame); grids.pack(fill='both',expand=True)
        self.canvases=[]
        for i in range(4):
            c=tk.Canvas(grids,background='#17232f',highlightthickness=0,width=350,height=200)
            c.grid(row=i//2,column=i%2,sticky='nsew',padx=4,pady=4)
            c.bind('<Configure>',lambda _e:self.refresh())
            self.canvases.append(c)
        for n in range(2):
            grids.columnconfigure(n,weight=1,uniform='graph'); grids.rowconfigure(n,weight=1,uniform='graph')
        ttk.Label(frame,text='Son 5 dakika • ~5 sn sayaç örneği • test trafiği dahil • boşluk = ölçüm yok / ağ veya test durumu değişti').pack(anchor='w',pady=(5,0))
        ttk.Label(frame,text='Trafik hızı kapasite testi değildir. HTTPS süresi ICMP ping değildir; başarılı istek oranı paket kaybı değildir.').pack(anchor='w')
        self.window.protocol('WM_DELETE_WINDOW',self.close)
        self.tick()

    def exists(self): return not self.closed and bool(self.window.winfo_exists())
    def close(self):
        if self.closed: return
        self.closed=True
        if self.timer is not None: self.window.after_cancel(self.timer)
        self.on_close(); self.window.destroy()
    def clear(self):
        self.samples.clear(); self.probes.clear()
        if self.active.get(): self.toggle(True)  # invalidate any queued earlier probe
        self.refresh()
    def add_sample(self,value): self.samples.append(value); self.refresh()
    def add_probe(self,value): self.probes.append(value); self.refresh()
    def tick(self):
        if self.closed: return
        if self.window.state()!='iconic': self.refresh()
        self.timer=self.window.after(2000,self.tick)
    @staticmethod
    def fmt(v,suffix='',digits=1): return '—' if v is None else f'{v:.{digits}f}{suffix}'
    def refresh(self):
        if self.closed or self.window.state()=='iconic': return
        now=time.monotonic(); sample=self.samples[-1] if self.samples else None
        fresh=sample is not None and 0<=now-sample.timestamp<=15
        key=sample.key if fresh else None
        if sample and fresh:
            self.info.set((f'{self.label(key[0])} | BSSID {self.mac_text(key[1])} | ' if key else '')+sample.status+(' | TEST TRAFİĞİ' if sample.testing else ''))
        else: self.info.set('İlk örnek bekleniyor / ölçüm güncel değil.')
        if key:
            self.metrics.set(f'↓ {self.fmt(sample.rx," Mbps",2)}     ↑ {self.fmt(sample.tx," Mbps",2)}     Sinyal {self.fmt(sample.signal,"%",0)}     Link {self.fmt(sample.link," Mbps")}')
        else: self.metrics.set('↓ —     ↑ —     Sinyal —     Link —')
        median,jitter,success,count=self.stats(self.probes,key,now,self.generation)
        if self.active.get():
            self.quality.set(f'HTTPS medyan {self.fmt(median," ms")} | ardışık sapma {self.fmt(jitter," ms")} | başarı {self.fmt(success,"%",0)} ({count}/10 örnek)')
        else: self.quality.set('HTTPS kontrolleri kapalı.')
        specs=[('Adaptör trafiği (Mbps)',self.samples,[('rx','İndirme','#55c5ed'),('tx','Yükleme','#fbbf6e')],1,False,15),
               ('Sinyal kalitesi (%)',self.samples,[('signal','Sinyal','#74d9ae')],100,True,15),
               ('Alım link hızı (Mbps)',self.samples,[('link','Fiziksel link','#b8a3fa')],1,False,15),
               ('HTTPS ilk yanıt (ms)',self.probes,[('latency','TTFB','#f1a6a6')],10,False,30)]
        for i,(title,data,fields,floor,fixed,gap) in enumerate(specs):
            curves=[(name,color,self.segments(data,field,key,now,gap,self.generation if i==3 else None)) for field,name,color in fields]
            self.draw(self.canvases[i],title,curves,now,floor,fixed)
    @staticmethod
    def draw(c,title,curves,now,floor,fixed):
        c.delete('all'); w=c.winfo_width(); h=c.winfo_height()
        if w<100 or h<90: return
        c.create_text(12,12,text=title,anchor='nw',fill='#e2e8f0',font=('Segoe UI',10,'bold'))
        x=12
        for name,color,_ in curves:
            c.create_line(x,39,x+15,39,fill=color,width=3)
            item=c.create_text(x+21,39,text=name,anchor='w',fill='#cbd5e1',font=('Segoe UI',9))
            x=c.bbox(item)[2]+15
        left=54; right=w-15; top=53; bottom=h-26
        vals=[v for _,_,segments in curves for segment in segments for _,v in segment]
        peak=max([floor]+vals)
        if not fixed:
            power=10**math.floor(math.log10(peak))
            peak=next((m*power for m in (1,2,5,10) if m*power>=peak),10*power)
        for j in range(5):
            y=bottom-(bottom-top)*j/4; val=peak*j/4
            c.create_line(left,y,right,y,fill='#324454')
            c.create_text(left-6,y,text=f'{val:g}',fill='#a8b9c9',anchor='e',font=('Segoe UI',8))
        for seconds in (300,180,60,0):
            xx=right-(right-left)*seconds/300
            c.create_line(xx,top,xx,bottom,fill='#324454')
            c.create_text(xx,bottom+12,text=f'-{seconds//60} dk' if seconds else 'Şimdi',fill='#a8b9c9',font=('Segoe UI',8))
        for _,color,segments in curves:
            for segment in segments:
                coords=[]
                for t,v in segment:
                    xx=right-(right-left)*(now-t)/300; yy=bottom-(bottom-top)*max(0,min(peak,v))/peak
                    coords.extend([xx,yy])
                if len(coords)>=4: c.create_line(*coords,fill=color,width=2)
                if coords:
                    xx,yy=coords[-2:]; c.create_oval(xx-2,yy-2,xx+2,yy+2,fill=color,outline='')
        if not vals: c.create_text((left+right)/2,(top+bottom)/2,text='Ölçüm bekleniyor',fill='#a8b9c9',font=('Segoe UI',10))
