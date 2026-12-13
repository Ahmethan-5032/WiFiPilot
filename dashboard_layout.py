"""WiFiPilot desktop shell. Assets are packaged with the app, no web fonts."""
from pathlib import Path
import tkinter as tk
from tkinter import ttk as widgets

BG = '#0a1120'
SURFACE = '#111e33'
TEXT = '#f1f6ff'
MUTED = '#9baeca'
ACCENT = '#79ded1'
CYAN = '#62e4ff'
ASSETS = Path(__file__).resolve().parent / 'ui'
SYMBOLS = ('wifi', 'pulse', 'log', 'motion', 'tray', 'exit', 'scan', 'speed',
           'compare', 'check', 'remove', 'search', 'delay', 'link', 'download',
           'signal', 'pause', 'info', 'filter', 'play', 'shield', 'tune', 'pc',
           'list', 'mobile', 'plus')


class Artwork:
    def __init__(self, root):
        self.root = root
        self.sheets = {}
        self.tiles = {}

    def sheet(self, name):
        if name not in self.sheets:
            self.sheets[name] = tk.PhotoImage(master=self.root, file=str(ASSETS / (name+'.png')))
        return self.sheets[name]

    def tile(self, name, i, width, height, row=0):
        key = (name, i, row)
        if key not in self.tiles:
            image = tk.PhotoImage(master=self.root, width=width, height=height)
            image.tk.call(image, 'copy', self.sheet(name), '-from', i*width, row*height,
                          (i+1)*width, (row+1)*height)
            self.tiles[key] = image
        return self.tiles[key]

    def icon(self, name, color=0):
        return self.tile('symbols', SYMBOLS.index(name), 20, 20, color)


def configure_theme(root, ttk):
    root.configure(bg=BG)
    root.option_add('*Toplevel.background', BG)
    style = ttk.Style(root)
    if hasattr(root, 'pilot_art'):
        return style
    art = root.pilot_art = Artwork(root)
    root.iconphoto(True, art.sheet('logo'))
    style.theme_use('clam')
    style.configure('.', font=('Segoe UI', -14), background=BG, foreground=TEXT,
                    bordercolor='#233753', lightcolor=BG, darkcolor=BG, focuscolor=CYAN)
    style.configure('TFrame', background=BG)
    style.configure('TLabel', background=BG, foreground=TEXT)
    style.configure('Muted.TLabel', foreground=MUTED)
    style.configure('Fine.TLabel', foreground=MUTED, font=('Segoe UI', -12))
    style.configure('Title.TLabel', font=('Segoe UI', -23, 'bold'), foreground=TEXT)
    style.configure('Section.TLabel', font=('Segoe UI Semibold', -18))
    style.configure('Tag.TLabel', font=('Segoe UI Semibold', -12), foreground=CYAN)
    for i, name in enumerate(('TButton', 'Primary.TButton', 'Flat.TButton', 'Active.TButton', 'Tool.TButton')):
        pics = [art.tile('buttons', 4*i+j, 26, 26) for j in range(4)]
        part = 'Pilot%d.border' % i
        style.element_create(part, 'image', pics[0], ('disabled',pics[3]), ('pressed',pics[2]),
                             ('active',pics[1]), ('focus',pics[2]), border=9, padding=0, sticky='nsew')
        style.layout(name, [(part, {'sticky':'nswe', 'children':[
            ('Button.padding', {'sticky':'nswe','children':[('Button.label', {'sticky':'nswe'})]})
        ]})])
        color = (TEXT, '#ffffff', MUTED, CYAN, TEXT)[i]
        style.configure(name, font=('Segoe UI Semibold', -14), padding=(11,7), width=0,
                        foreground=color, anchor='center', background=BG)
        style.map(name, foreground=[('disabled','#70849e'), ('active','#ffffff')],
                  background=[('disabled', BG), ('active', '#0b1221')])
    style.configure('Tool.TButton', anchor='w', padding=(8,10))
    style.configure('TCheckbutton', background=BG, foreground=TEXT, padding=(0,3))
    style.map('TCheckbutton', background=[('active',BG)], foreground=[('disabled', '#687b96'),('active',CYAN)])
    switches = [art.tile('switch',i,36,20) for i in range(6)]
    style.element_create('Switch.indicator','image',switches[0],('disabled','selected',switches[5]),
                         ('disabled',switches[2]),('selected',switches[3]),width=42,sticky='w')
    style.layout('Switch.TCheckbutton', [('Checkbutton.padding',{'sticky':'nswe','children':[
        ('Switch.indicator',{'side':'left'}), ('Checkbutton.focus',{'side':'left','children':[
            ('Checkbutton.label',{'sticky':'nswe'})]})]})])
    for name in ('TEntry', 'TCombobox'):
        style.configure(name, fieldbackground=SURFACE, background=SURFACE, bordercolor='#273c58',
                        foreground=TEXT, insertcolor=TEXT, arrowcolor=CYAN, arrowsize=12,
                        lightcolor=SURFACE, darkcolor=SURFACE, padding=(8,6))
        style.map(name, fieldbackground=[('disabled',BG),('readonly',SURFACE)],
                  bordercolor=[('focus','#398ad9')], foreground=[('disabled',MUTED), ('readonly',TEXT)])
    root.option_add('*TCombobox*Listbox.background', SURFACE)
    root.option_add('*TCombobox*Listbox.foreground', TEXT)
    style.configure('TNotebook', background=BG, borderwidth=0)
    style.configure('TNotebook.Tab', background='#253445', foreground=MUTED, padding=(18,9))
    style.map('TNotebook.Tab', background=[('selected', SURFACE), ('active', '#30465b')], foreground=[('selected', TEXT)])
    style.layout('Deck.TNotebook.Tab', [])
    style.configure('Deck.TNotebook', tabmargins=0, padding=0, borderwidth=0, bordercolor=BG)
    style.configure('TSeparator', background='#253650', bordercolor='#253650', lightcolor=BG, darkcolor=BG)
    style.configure('Treeview', background=SURFACE, fieldbackground=SURFACE, foreground=TEXT,
                    borderwidth=0, rowheight=34)
    style.configure('Network.Treeview', rowheight=41, font=('Segoe UI',-14))
    style.configure('Treeview.Heading', font=('Segoe UI Semibold', -13), background='#192a44',
                    foreground='#a9bfde', relief='flat', padding=(3,7), borderwidth=0)
    style.map('Treeview', background=[('selected', '#234980')], foreground=[('selected', '#ffffff')])
    style.map('Treeview.Heading', background=[('active', '#284367')])
    for direction in ('Vertical', 'Horizontal'):
        key = direction + '.TScrollbar'
        style.configure(key, troughcolor=SURFACE, background='#314966', borderwidth=0,
                        arrowsize=10, arrowcolor=MUTED, lightcolor='#314966', darkcolor='#314966')
        style.map(key,background=[('active','#526d90')])
    style.configure('Card.TFrame', background=SURFACE)
    style.configure('CardTitle.TLabel', background=SURFACE, foreground=MUTED, font=('Segoe UI Semibold', -13))
    style.configure('CardValue.TLabel', background=SURFACE, foreground=ACCENT, font=('Segoe UI Semibold', -24))
    for name,color in (('Status',ACCENT), ('Warning','#ffca88'), ('Error','#ffa0a9')):
        style.configure(name+'.TLabel', font=('Segoe UI Semibold', -14), foreground=color)
    style.configure('Horizontal.TProgressbar', background='#45cbe6', troughcolor=SURFACE,
                    thickness=6, borderwidth=0)
    return style


def status_style(failed, closing, busy, paused):
    if failed: return 'Error.TLabel'
    if closing or busy or paused: return 'Warning.TLabel'
    return 'Status.TLabel'


class DashboardLayout:
    def __init__(self, root, ttk):
        self.frame = ttk.Frame(root, padding=(20,0,20,10))
        self.frame.pack(fill='both', expand=True)
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(2, weight=1)
        self.header = ttk.Frame(self.frame)
        self.header.grid(row=0, column=0, sticky='ew')
        self.actions = ttk.Frame(self.frame)
        self.actions.grid(row=1, column=0, sticky='ew', pady=(9, 9))
        self.notebook = ttk.Notebook(self.frame, style='Deck.TNotebook')
        self.notebook.grid(row=2, column=0, sticky='nsew')
        self.networks = ttk.Frame(self.notebook)
        self.tools = ttk.Frame(self.notebook)
        self.activity = ttk.Frame(self.notebook)
        for page, title in ((self.networks, 'Ağlar'), (self.tools, 'Tanılama ve araçlar'), (self.activity, 'Olay günlüğü')):
            self.notebook.add(page, text=title)
        self.notebook.enable_traversal()
        self.footer = ttk.Frame(self.frame)
        self.footer.grid(row=3, column=0, sticky='ew', pady=(6,0))

    def arrange_tools(self):
        """Keep original control instances and bindings while adapting the grid."""
        icons = {
            'Ağ tanılama':'pulse', 'ICMP Ping':'delay', 'Yük altında ping':'speed',
            'Bağlantı performansı':'signal', 'CSV geçmişi':'log', 'Öğrenme':'list',
            'RF analizörü':'wifi', 'Canlı grafikler':'compare', 'Adaptörler':'pc',
            'Sağlık merkezi':'pulse', 'Güvenlik ve gizlilik':'shield',
            'Mobil kontrol':'mobile', 'Sürüm merkezi':'download', 'Adaptör yetenekleri':'tune',
        }
        art = self.tools.winfo_toplevel().pilot_art
        for section in self.tools.winfo_children():
            if not isinstance(section, widgets.Frame):
                continue
            children = section.pack_slaves()
            if not children or not all(isinstance(w, widgets.Button) for w in children):
                continue
            for button in children:
                button.pack_forget()
            for index, button in enumerate(children):
                section.columnconfigure(index, weight=1, uniform='tool')
                button.grid(row=0, column=index, sticky='ew', padx=(0,6) if index<len(children)-1 else 0)
                icon = icons.get(button.cget('text'), 'pulse')
                button.configure(style='Tool.TButton', cursor='hand2', compound='left',
                                 image=art.icon(icon, (1,6,4,3,5)[index%5]))
