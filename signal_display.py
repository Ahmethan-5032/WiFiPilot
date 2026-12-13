"""Animated Wi-Fi dashboard. All drawing is on the Tk thread, with one timer."""
import math
import time
import tkinter as tk
from tkinter import font, ttk

from dashboard_layout import BG, TEXT, MUTED, CYAN, SURFACE


def ease(value):
    return 1 - (1 - min(1, max(0, value))) ** 3


def strength(signal):
    if signal is None:
        return 0
    return 1 + (signal >= 25) + (signal >= 50) + (signal >= 75)


def elide(value, face, width):
    if face.measure(value) <= width:
        return value
    lo, hi = 0, len(value)
    while lo < hi:
        middle = (lo + hi + 1) // 2
        if face.measure(value[:middle] + '…') <= width:
            lo = middle
        else:
            hi = middle - 1
    return value[:lo] + '…'


def canvas(parent, height, **options):
    return tk.Canvas(parent, width=1, height=height, bg=BG, highlightthickness=0,
                     borderwidth=0, takefocus=False, **options)


def rounded(c, x, y, w, h, r, fill):
    c.create_polygon(x+r,y, x+w-r,y, x+w,y, x+w,y+r, x+w,y+h-r, x+w,y+h,
                     x+w-r,y+h, x+r,y+h, x,y+h, x,y+h-r, x,y+r, x,y,
                     smooth=True, fill=fill, outline='')


class Banner:
    def __init__(self, parent, art):
        self.art = art
        self.surface = c = canvas(parent, 166)
        c.pack(fill='x')
        self.title_font = font.Font(root=c, family='Segoe UI', size=-33, weight='bold')
        self.detail_font = font.Font(root=c, family='Segoe UI', size=-14)
        self.values = None
        self.level = 0
        self.busy = self.scanning = self.failed = False
        self.adapter = 'Adaptör hazırlanıyor…'
        self.name = ''
        self.address = ''
        self.ready = False
        self.sprites = [art.tile('waves', i, 100, 100) for i in range(5)]
        c.bind('<Configure>', lambda e: self.paint())

    def paint(self):
        c = self.surface
        w, h = c.winfo_width(), c.winfo_height()
        if w < 100:
            return
        c.delete('all')
        mid = h//2
        self.center = (w-300, mid)
        c.create_rectangle(0,0,w,h,fill='#10203a',outline='')
        c.create_image(w,mid,anchor='e',image=self.art.sheet('spectrum'))
        self.wifi = c.create_image(w-300, mid-3, image=self.sprites[self.level])
        self.sweep = [c.create_arc(w-383,mid-83,w-217,mid+83,style='arc',extent=9,
                                   width=2,outline=color) for color in
                      ('#9defff','#5eceed','#4ba6df','#397fc1','#2a5fa6')]
        self.lights = [c.create_image(-80,-80,image=self.art.sheet('light')) for _ in range(8)]
        if self.failed:
            state, color = 'BAŞLATILAMADI', '#ff9b9b'
        elif self.scanning:
            state, color = 'AĞLAR TARANIYOR', CYAN
        elif self.busy:
            state, color = 'ÖLÇÜM SÜRÜYOR', '#ffcf86'
        elif self.level:
            state, color = 'BAĞLI', '#66eccd'
        else:
            state, color = ('BAĞLANTI YOK' if self.ready else 'HAZIRLANIYOR'), MUTED
        self.dot = c.create_oval(28,mid-55,37,mid-46,fill=color,outline='')
        c.create_text(46,mid-51,text=state,fill=color,anchor='w',font=('Segoe UI',-12,'bold'))
        title = self.name if self.level else 'Bağlı ağ yok' if self.ready else 'Wi-Fi bağlantısı'
        width = max(220, w-490)
        c.create_text(26,mid-18,text=elide(title,self.title_font,width),
                      anchor='w',font=self.title_font,fill=TEXT)
        c.create_text(28,mid+18,text=elide(self.adapter,self.detail_font,width),
                      anchor='w',font=self.detail_font,fill='#c3d5ef')
        if self.address:
            c.create_text(28,mid+46,text='BSSID   ' + self.address, fill='#86a5ca',
                          font=('Consolas',-13),anchor='w')
        elif self.ready:
            c.create_text(28,mid+46,text='Bağlantıyı Windows Wi-Fi menüsünden seçin.',
                          anchor='w',font=self.detail_font,fill=MUTED)
        # Clip the four corners of the responsive background.
        for x,y,a,b in ((0,0,1,1),(w,0,-1,1),(0,h,1,-1),(w,h,-1,-1)):
            pts=[x,y]
            for j in range(13):
                angle=math.pi*j/24
                pts.extend((x+a*16*(1-math.sin(angle)), y+b*16*(1-math.cos(angle))))
            c.create_polygon(pts,fill=BG,outline='')
        self.animate(0,False)

    def update(self, name, address, signal, adapter, ready, scanning, busy, failed):
        values = (name, address, strength(signal), adapter, ready, scanning, busy, failed)
        if values != self.values:
            self.values = values
            (self.name,self.address,self.level,self.adapter,self.ready,
             self.scanning,self.busy,self.failed) = values
            self.paint()

    def animate(self, t, moving):
        if not hasattr(self, 'center'):
            return
        c = self.surface
        x,y = self.center
        phase = t
        bars = 1 + int(t*2.5)%4 if moving and self.scanning else self.level
        c.itemconfigure(self.wifi,image=self.sprites[bars])
        for i, arc in enumerate(self.sweep):
            c.itemconfigure(arc, start=-math.degrees(phase)+9*i,
                            state='normal' if moving and (self.scanning or self.busy) else 'hidden')
        for i, light in enumerate(self.lights):
            if i < 3:
                angle = phase + i * math.tau / 3
                dx, dy = 83*math.cos(angle), 83*math.sin(angle)
            else:
                # Travel along the two curves in the background illustration.
                p = ((phase*.12 + i*.207) % .75) + .25
                if i % 2:
                    dy = 7 + 44*math.sin(3.8*math.pi*p+.34) + 14*math.sin(7*p)
                else:
                    dy = -17 + 50*math.sin(4.26*math.pi*p+.7) + 22*math.sin(21*p)
                dx = p*1040-740
                if abs(dx) < 65 and abs(dy) < 65:
                    dx = 400
            c.coords(light,x+dx,y+dy)
        r = 4.5 + math.sin(phase*3)*1.25
        c.coords(self.dot,32-r,y-51-r,32+r,y-51+r)


class Metrics:
    specifications = (
        ('Sinyal gücü', 'signal', 3, '#63efc1', '#153c3d'),
        ('Bağlantı hızı', 'link', 6, '#6db7ff', '#173657'),
        ('Son hız testi', 'download', 4, '#b2a1ff', '#2c2850'),
        ('HTTPS yanıtı', 'pulse', 5, '#ffbd83', '#402e31'),
    )

    def __init__(self, parent, art):
        self.art = art
        self.surface = canvas(parent,78)
        self.surface.pack(fill='x',pady=(10,0))
        self.surface.bind('<Configure>', lambda e: self.paint())
        self.values = self.previous = (None,)*4
        self.started = 0
        self.items = []

    def paint(self):
        c = self.surface
        w,h = c.winfo_width(),c.winfo_height()
        self.items = []
        c.delete('all')
        for i,(title,icon,tint,color,shade) in enumerate(self.specifications):
            x = round(i*(w+10)/4)
            right = round((i+1)*(w+10)/4)-10
            rounded(c,x,0,right-x,h,13,SURFACE)
            rounded(c,x+16,h//2-19,38,38,11,shade)
            c.create_image(x+35,h//2,image=self.art.icon(icon,tint))
            c.create_text(x+68,h//2-14,text=title,fill='#acbed8',anchor='w',
                          font=('Segoe UI Semibold',-13))
            self.items.append(c.create_text(x+67,h//2+10,text='—',anchor='w',
                                             font=('Segoe UI Semibold',-23),fill=color))
        self.animate(1)

    def set_values(self, values, now, moving):
        if self.values != values:
            self.previous, self.values = self.values, values
            self.started = now if moving else 0
            self.animate(0 if moving else 1)

    def animate(self, fraction):
        for i,(item,value,old) in enumerate(zip(self.items,self.values,self.previous)):
            if value is None:
                text = '—'
            else:
                if fraction < 1 and old != value:
                    value = (old or 0) + (value - (old or 0))*ease(fraction)
                text = f'%{value:.0f}' if i==0 else f'{value:.1f} ' + ('ms' if i==3 else 'Mbps')
            self.surface.itemconfigure(item,text=text)
        if fraction >= 1:
            self.started = 0


class SignalDisplay:
    """The animation timer does no network or disk work and owns no worker state."""
    def __init__(self, root, layout, enabled, persist):
        self.root, self.layout = root, layout
        self.art = root.pilot_art
        self.motion = tk.BooleanVar(root, value=enabled)
        self.persist = persist
        self.scanning = self.battery = False
        self.timer = None
        self.slide = None
        self.windows = {}
        self.active = None
        self.last_frame = time.monotonic()
        self.phase = 0
        top = ttk.Frame(layout.header)
        top.pack(fill='x',pady=(10,5))
        ttk.Label(top,image=self.art.sheet('logo')).pack(side='left')
        ttk.Label(top,text='WiFiPilot',style='Title.TLabel').pack(side='left',padx=(9,24))
        self.nav = ttk.Frame(top)
        self.nav.pack(side='left')
        self.buttons = []
        notebook = layout.notebook
        for index, (tab, icon) in enumerate(zip(notebook.tabs(), ('wifi','pulse','log'))):
            b = ttk.Button(self.nav, text=notebook.tab(tab,'text'), style='Flat.TButton',
                           image=self.art.icon(icon), compound='left', cursor='hand2',
                           command=lambda t=tab: notebook.select(t))
            b.pack(side='left',padx=2)
            self.buttons.append(b)
            root.bind(f'<Control-Key-{index+1}>',lambda e,t=tab: notebook.select(t),add='+')
        self.actions = ttk.Frame(top)
        self.actions.pack(side='right')
        ttk.Checkbutton(top, variable=self.motion, style='Switch.TCheckbutton',
                        text='Animasyon',cursor='hand2',command=self.motion_changed).pack(side='right',padx=8)
        self.rail = canvas(layout.header, 3)
        self.rail.pack(fill='x',pady=(0,10))
        self.line = self.rail.create_line(0,1,1,1,width=3,capstyle='round',fill=CYAN)
        self.rail.bind('<Configure>',lambda e:self.place_indicator())
        self.nav.bind('<Configure>',lambda e:self.place_indicator())
        for b in self.buttons:
            b.bind('<Configure>',lambda e:self.place_indicator())
        self.banner = Banner(layout.header,self.art)
        self.metrics = Metrics(layout.header,self.art)
        notebook.bind('<<NotebookTabChanged>>',self.changed,add='+')
        root.bind('<Configure>',self.resize,add='+')
        self.changed()
        root.bind_class('Toplevel','<Map>',self.reveal,add='+')
        self.tick()

    def resize(self, event):
        if event.widget is not self.root:
            return
        short = event.height < 780
        height = 134 if short else 166
        if int(self.banner.surface['height']) != height:
            self.banner.surface.configure(height=height)
            self.metrics.surface.configure(height=66 if short else 78)

    def motion_changed(self):
        if not self.motion.get():
            self.stop()
            self.settle()
        else:
            self.wake()
        self.persist()

    def reveal(self, event):
        window = event.widget
        if (self.motion.get() and isinstance(window, tk.Toplevel)
                and window.winfo_toplevel().master is self.root and window not in self.windows):
            try:
                window.attributes('-alpha', .65)
                self.windows[window] = time.monotonic()
                self.wake()
            except tk.TclError:
                pass

    def place_indicator(self, progress=1):
        if self.active is None:
            return
        b = self.buttons[self.active]
        left = self.nav.winfo_x() + b.winfo_x() + 11
        right = left + b.winfo_width() - 22
        if self.slide is not None:
            _,x1,x2 = self.slide
            left, right = x1+(left-x1)*progress, x2+(right-x2)*progress
        self.rail.coords(self.line,left,1,right,1)

    def changed(self, event=None):
        nb = self.layout.notebook
        selected = nb.index('current')
        if selected == self.active:
            return
        if self.active is not None and self.motion.get():
            old = self.rail.coords(self.line)
            self.slide = (time.monotonic(),old[0],old[2])
        self.active = selected
        if selected == 0:
            self.metrics.surface.pack(fill='x',pady=(10,0))
        else:
            self.metrics.surface.pack_forget()
        for i,b in enumerate(self.buttons):
            b.configure(style='Active.TButton' if i==selected else 'Flat.TButton',
                        image=self.art.icon(('wifi','pulse','log')[i],1 if i==selected else 0))
        self.place_indicator(0 if self.slide else 1)
        if self.slide:
            self.wake()

    def set_link(self, c, rows):
        fresh = next((r for r in rows if r.connected and r.fresh),None)
        values = (c.signal if c else None, c.rx_mbps if c else None,
                  fresh.speed if fresh else None, fresh.delay if fresh else None)
        self.metrics.set_values(values,time.monotonic(),self.motion.get())

    def state(self, c, name, address, adapter, ready, busy, failed, battery):
        self.battery = battery
        self.banner.update(name, address, c.signal if c else None, adapter,
                           ready, self.scanning, busy, failed)

    def settle(self):
        self.slide = None
        self.place_indicator()
        self.layout.notebook.configure(padding=0)
        self.metrics.animate(1)
        self.banner.animate(self.phase,False)
        for win in self.windows:
            if win.winfo_exists():
                win.attributes('-alpha',1)
        self.windows.clear()

    def wake(self):
        if self.timer is None:
            self.timer = self.root.after_idle(self.tick)

    def tick(self):
        self.timer = None
        if not self.motion.get():
            self.settle()
            return
        now = time.monotonic()
        for win, started in list(self.windows.items()):
            progress = ease((now-started)/.22)
            if win.winfo_exists():
                win.attributes('-alpha',.65 + .35*progress)
            if progress>=1 or not win.winfo_exists():
                del self.windows[win]
        visible = self.root.state() not in ('withdrawn','iconic')
        if visible:
            elapsed = min(.2,now-self.last_frame)
            self.phase += elapsed*(2.1 if self.scanning or self.banner.busy else .52)
            self.last_frame = now
            self.banner.animate(self.phase, True)
            if self.metrics.started:
                self.metrics.animate((now-self.metrics.started)/.5)
            if self.slide:
                progress = ease((now-self.slide[0])/.28)
                self.place_indicator(progress)
                self.layout.notebook.configure(padding=(0,round((1-progress)*10),0,0))
                if progress>=1:
                    self.slide = None
        transition = self.slide or self.windows or self.metrics.started
        delay = 22 if transition else 40 if self.scanning or self.banner.busy else 60
        if self.battery and not transition:
            delay = 145
        if not visible and not self.windows:
            delay = 650
        self.timer = self.root.after(delay,self.tick)

    def stop(self):
        if self.timer:
            self.root.after_cancel(self.timer)
            self.timer = None
