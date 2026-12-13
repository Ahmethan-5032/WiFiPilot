"""Presentation-only network table and metric cards; no network side effects."""
from dataclasses import dataclass
from signal_display import strength

COLUMNS = ('ssid','signal','rf','speed','delay','jitter','fail','score','status')
TITLES = ('Ağ (SSID)','Sinyal','Aday puanı','Mbps','HTTPS ms','Sapma ms','Hata %','Puan','Durum')
WIDTHS = (175,67,109,72,88,87,65,63,205)
FILTERS = ('Tüm ağlar','Onaylı ağlar','Onaysız ağlar','Ölçülmüş ağlar')

@dataclass(frozen=True)
class Row:
    raw: bytes
    name: str
    signal: int
    rf: float | None
    speed: float | None
    delay: float | None
    jitter: float | None
    fail: float | None
    score: float | None
    status: str
    approved: bool
    connected: bool
    fresh: bool
    measured: bool


def rows_from_snapshot(snapshot, mode, now, max_age, label, score):
    networks, results, current, approved, ranks = snapshot
    rows = []
    for n in networks:
        connected = bool(current and current.raw == n.raw)
        allowed = n.raw in approved
        r = results.get(n.raw)
        if r and connected and r.bssid and r.bssid != current.bssid:
            r = None
        fresh = bool(r and 0 <= now-r.timestamp <= max_age)
        measured = bool(r and r.mbps is not None)
        state = ('Onaylı' if allowed else 'Onaysız') + (' / bağlı' if connected else '')
        if r:
            state += ' / ' + r.status
            if not fresh: state += ' • eski'
            elif measured: state += f' ({int((now-r.timestamp)/60)} dk)'
        rows.append(Row(n.raw, label(n.raw), n.signal, ranks.get(n.raw,(n.signal,))[0],
                        r.mbps if r else None, r.latency if r else None, r.jitter if r else None,
                        r.failure*100 if r else None, score(r,mode) if r and fresh else None,
                        state, allowed, connected, fresh, measured))
    return rows


def filter_sort(rows, query='', filter_name=FILTERS[0], sort='rf', descending=True):
    q=query.strip().casefold().replace('i\u0307','i')
    def eligible(row):
        if q and q not in row.name.casefold().replace('i\u0307','i'): return False
        if filter_name == FILTERS[1]: return row.approved
        if filter_name == FILTERS[2]: return not row.approved
        if filter_name == FILTERS[3]: return row.measured
        return True
    selected=[r for r in rows if eligible(r)]
    field='name' if sort=='ssid' else sort
    if field not in ('name','signal','rf','speed','delay','jitter','fail','score','status'): field='rf'
    def key(r):
        value=getattr(r,field)
        return value.casefold() if isinstance(value,str) else value
    present=[r for r in selected if key(r) is not None]
    missing=[r for r in selected if key(r) is None]
    # Stable tie-breaker; missing values always last, in either direction.
    present.sort(key=lambda r:(r.name.casefold(),r.raw))
    present.sort(key=key,reverse=descending)
    return present+sorted(missing,key=lambda r:(r.name.casefold(),r.raw))


def metric_values(rows, current):
    if current is None: return ("—",)*4
    active=next((r for r in rows if r.raw==current.raw and r.connected and r.fresh),None)
    return (f'%{current.signal}' if current else '—',
            f'{current.rx_mbps:.1f} Mbps' if current else '—',
            f'{active.speed:.1f} Mbps' if active and active.speed is not None else '—',
            f'{active.delay:.1f} ms' if active and active.delay is not None else '—')


def budget_percent(used, limit):
    return min(100,max(0,100*used/limit)) if limit>0 else 0


class NetworkView:
    def __init__(self, parent, tk, ttk):
        self.rows=[]; self.sort='rf'; self.descending=True
        self.search=tk.StringVar(master=parent); self.filter=tk.StringVar(master=parent,value=FILTERS[0]); self.count=tk.StringVar(master=parent)
        self.scanning=False
        self.art=getattr(parent.winfo_toplevel(),'pilot_art',None)
        self.bar=bar=ttk.Frame(parent); bar.pack(fill='x',pady=(0,6))
        ttk.Label(bar,text='Ağ ara',image=self.art.icon('search') if self.art else '',
                  compound='left',style='Muted.TLabel').pack(side='left')
        ttk.Entry(bar,textvariable=self.search,width=15).pack(side='left',padx=6)
        ttk.Button(bar,text='Temizle',style='Flat.TButton',padding=4,command=lambda:self.search.set('')).pack(side='left',padx=(0,12))
        ttk.Combobox(bar,textvariable=self.filter,values=FILTERS,state='readonly',width=15).pack(side='left')

        self.selection_info=tk.StringVar(master=parent,value='Bir ağ seçerek durumunu inceleyebilirsin.')
        detail=ttk.Frame(parent); detail.pack(side='bottom',fill='x',pady=(6,0))
        ttk.Label(detail,textvariable=self.count,style='Tag.TLabel').pack(side='right')
        ttk.Label(detail,textvariable=self.selection_info,style='Muted.TLabel',wraplength=700).pack(side='left')
        self.container=ttk.Frame(parent); self.container.pack(fill='both',expand=True)
        self.bars = {}
        for connected in (True,False):
            for level in range(1,5):
                image=tk.PhotoImage(master=parent,width=28,height=18)
                for i in range(4):
                    color=('#63efc1' if connected else '#65b9ff') if i<level else '#344968'
                    image.put(color,to=(3+i*5,12-i*3,6+i*5,16))
                self.bars[connected,level]=image
        self.tree=ttk.Treeview(self.container,columns=COLUMNS,displaycolumns=COLUMNS[1:],
                               show='tree headings',selectmode='browse',height=6,style='Network.Treeview')
        self.tree.column('#0',width=WIDTHS[0],minwidth=140,anchor='w')
        self.tree.heading('#0',command=lambda:self.sort_by('ssid'))
        for col,width in zip(COLUMNS,WIDTHS):
            self.tree.column(col,width=width,minwidth=60,anchor='w' if col in ('ssid','status') else 'center',stretch=col in ('ssid','status'))
        y=ttk.Scrollbar(self.container,orient='vertical',command=self.tree.yview); x=ttk.Scrollbar(self.container,orient='horizontal',command=self.tree.xview)
        def scroll_x(start, end):
            x.set(start,end)
            needed=float(start)>0 or float(end)<1
            if needed and not x.winfo_manager(): x.grid()
            elif not needed and x.winfo_manager(): x.grid_remove()
        self.tree.configure(yscrollcommand=y.set,xscrollcommand=scroll_x)
        self.tree.grid(row=0,column=0,sticky='nsew'); y.grid(row=0,column=1,sticky='ns'); x.grid(row=1,column=0,sticky='ew')
        self.container.rowconfigure(0,weight=1); self.container.columnconfigure(0,weight=1)
        self.tree.tag_configure('connected',background='#10383f',foreground='#85f4d6')
        self.tree.tag_configure('unapproved',foreground='#9baabd')
        self.tree.tag_configure('stale',foreground='#f1c27b')
        self.tree.tag_configure('alternate',background='#14223a')
        self.tree.tag_configure('hover',background='#1c3354')
        self.hover=''
        self.tree.bind('<Motion>', self.hover_row)
        self.tree.bind('<Leave>', lambda e:self.hover_row(None))
        self.empty=ttk.Label(self.tree, text='', style='CardTitle.TLabel', compound='top',
                             image=self.art.icon('wifi',1) if self.art else '', justify='center')
        self.search.trace_add('write',lambda *_:self.refresh()); self.filter.trace_add('write',lambda *_:self.refresh())
        self.tree.bind('<<TreeviewSelect>>',lambda _event:self.update_selection())
        for col in COLUMNS:
            self.tree.heading(col,command=lambda c=col:self.sort_by(c))
        self.refresh()

    def hover_row(self,event):
        iid=self.tree.identify_row(event.y) if event else ''
        if iid==self.hover: return
        if self.hover and self.tree.exists(self.hover):
            self.tree.item(self.hover,tags=tuple(t for t in self.tree.item(self.hover,'tags') if t!='hover'))
        self.hover=iid
        if iid:
            self.tree.item(iid,tags=('hover',)+tuple(self.tree.item(iid,'tags') or ()))

    def scan_state(self, scanning):
        self.scanning=scanning
        self.refresh()

    def update_selection(self):
        ids=self.tree.selection()
        row=next((r for r in self.rows if ids and r.raw.hex()==ids[0]),None)
        if row is None:
            self.selection_info.set('Bir ağ seçerek durumunu inceleyebilirsin.'); return
        approval='Onaylı' if row.approved else 'Onaysız — test için kullanım iznini doğrula'
        measured=('Güncel ölçüm' if row.fresh else 'Eski ölçüm') if row.measured else 'Hız ölçümü yok'
        self.selection_info.set(f'{row.name}  |  {approval}  |  Sinyal %{row.signal}  |  {measured}'+('  |  Bağlı' if row.connected else ''))
    def sort_by(self, col):
        if col==self.sort: self.descending=not self.descending
        else: self.sort=col; self.descending=col not in ('ssid','status','delay','jitter','fail')
        self.refresh()
    def update(self, rows):
        if self.rows!=rows:
            self.rows=rows; self.refresh()
    def refresh(self):
        for col,title in zip(COLUMNS,TITLES):
            self.tree.heading(col,text=title+(' ▼' if self.descending else ' ▲') if col==self.sort else title)
        self.tree.heading('#0',text=self.tree.heading('ssid')['text'])
        visible=filter_sort(self.rows,self.search.get(),self.filter.get(),self.sort,self.descending)
        selected=self.tree.selection(); fraction=self.tree.yview()[0] if self.tree.get_children() else 0
        wanted={r.raw.hex() for r in visible}
        for iid in self.tree.get_children():
            if iid not in wanted: self.tree.delete(iid)
        def fmt(v): return '—' if v is None else f'{v:.1f}'
        for index,r in enumerate(visible):
            iid=r.raw.hex(); vals=(r.name,f'%{r.signal}',fmt(r.rf),fmt(r.speed),fmt(r.delay),fmt(r.jitter),fmt(r.fail),fmt(r.score),r.status)
            tags=('connected',) if r.connected else ('stale',) if r.measured and not r.fresh else ('unapproved',) if not r.approved else ()
            if index%2: tags+=('alternate',)
            if iid==self.hover: tags=('hover',)+tags
            item=dict(text=r.name,image=self.bars[r.connected,max(1,strength(r.signal))],values=vals,tags=tags)
            if self.tree.exists(iid):
                self.tree.item(iid,**item)
                self.tree.move(iid,'',index)
            else:
                self.tree.insert('','end',iid=iid,**item)
        if selected and self.tree.exists(selected[0]): self.tree.selection_set(selected[0])
        if visible:
            self.empty.place_forget()
        else:
            message = ('Ağlar taranıyor…' if self.scanning else 'Eşleşen ağ bulunamadı' if self.rows
                       else 'Listelenecek açık ağ yok\nYalnızca parolasız ağlar burada görünür.')
            self.empty.configure(text=message)
            self.empty.place(relx=.5,rely=.58,anchor='center')
        self.tree.yview_moveto(fraction)
        self.count.set(f'{len(visible)} / {len(self.rows)} ağ • {sum(r.approved for r in self.rows)} onaylı')
        self.update_selection()
