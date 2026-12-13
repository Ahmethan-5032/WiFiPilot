"""Presentation-only network table and metric cards; no network side effects."""
from dataclasses import dataclass

COLUMNS = ('ssid','signal','rf','speed','delay','jitter','fail','score','status')
TITLES = ('Ağ (SSID)','Sinyal','Aday puanı','Mbps','HTTPS ms','Sapma ms','Hata %','Puan','Durum')
WIDTHS = (210,75,95,85,90,85,75,75,285)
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
        bar=ttk.Frame(parent); bar.pack(fill='x',pady=(0,6))
        ttk.Label(bar,text='Ağ ara:').pack(side='left')
        ttk.Entry(bar,textvariable=self.search,width=25).pack(side='left',padx=6)
        ttk.Button(bar,text='Temizle',command=lambda:self.search.set('')).pack(side='left',padx=(0,12))
        ttk.Combobox(bar,textvariable=self.filter,values=FILTERS,state='readonly',width=20).pack(side='left')
        ttk.Label(bar,textvariable=self.count).pack(side='right')
        self.selection_info=tk.StringVar(master=parent,value='Bir ağ seçerek durumunu inceleyebilirsin.')
        detail=ttk.Frame(parent); detail.pack(side='bottom',fill='x',pady=(6,0))
        ttk.Label(detail,textvariable=self.selection_info,style='Muted.TLabel',wraplength=850).pack(anchor='w')
        self.container=ttk.Frame(parent); self.container.pack(fill='both',expand=True)
        self.tree=ttk.Treeview(self.container,columns=COLUMNS,show='headings',selectmode='browse',height=6)
        for col,width in zip(COLUMNS,WIDTHS):
            self.tree.column(col,width=width,minwidth=65,anchor='w' if col in ('ssid','status') else 'center',stretch=col in ('ssid','status'))
        y=ttk.Scrollbar(self.container,orient='vertical',command=self.tree.yview); x=ttk.Scrollbar(self.container,orient='horizontal',command=self.tree.xview)
        self.tree.configure(yscrollcommand=y.set,xscrollcommand=x.set)
        self.tree.grid(row=0,column=0,sticky='nsew'); y.grid(row=0,column=1,sticky='ns'); x.grid(row=1,column=0,sticky='ew')
        self.container.rowconfigure(0,weight=1); self.container.columnconfigure(0,weight=1)
        self.tree.tag_configure('connected',background='#17413f',foreground='#e0f9ef')
        self.tree.tag_configure('unapproved',foreground='#9baabd')
        self.tree.tag_configure('stale',foreground='#f1c27b')
        self.search.trace_add('write',lambda *_:self.refresh()); self.filter.trace_add('write',lambda *_:self.refresh())
        self.tree.bind('<<TreeviewSelect>>',lambda _event:self.update_selection())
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
        self.rows=rows; self.refresh()
    def refresh(self):
        for col,title in zip(COLUMNS,TITLES):
            self.tree.heading(col,text=title+(' ▼' if self.descending else ' ▲') if col==self.sort else title,command=lambda c=col:self.sort_by(c))
        visible=filter_sort(self.rows,self.search.get(),self.filter.get(),self.sort,self.descending)
        selected=self.tree.selection(); fraction=self.tree.yview()[0] if self.tree.get_children() else 0
        wanted={r.raw.hex() for r in visible}
        for iid in self.tree.get_children():
            if iid not in wanted: self.tree.delete(iid)
        def fmt(v): return '—' if v is None else f'{v:.1f}'
        for index,r in enumerate(visible):
            iid=r.raw.hex(); vals=(r.name,f'%{r.signal}',fmt(r.rf),fmt(r.speed),fmt(r.delay),fmt(r.jitter),fmt(r.fail),fmt(r.score),r.status)
            tags=('connected',) if r.connected else ('stale',) if r.measured and not r.fresh else ('unapproved',) if not r.approved else ()
            if self.tree.exists(iid): self.tree.item(iid,values=vals,tags=tags); self.tree.move(iid,'',index)
            else: self.tree.insert('','end',iid=iid,values=vals,tags=tags)
        if selected and self.tree.exists(selected[0]): self.tree.selection_set(selected[0])
        self.tree.yview_moveto(fraction)
        self.count.set(f'{len(visible)} / {len(self.rows)} ağ • {sum(r.approved for r in self.rows)} onaylı')
        self.update_selection()
