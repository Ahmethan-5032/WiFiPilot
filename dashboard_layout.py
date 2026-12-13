"""Presentation-only dashboard shell. No network or persistent settings access."""

BG = '#101722'
SURFACE = '#192534'
TEXT = '#e8eef5'
MUTED = '#a9b9cc'
ACCENT = '#79ded1'


def configure_theme(root, ttk):
    root.configure(bg=BG)
    style = ttk.Style(root)
    style.theme_use('clam')
    style.configure('.', font=('Segoe UI', 10), background=BG, foreground=TEXT)
    style.configure('TFrame', background=BG)
    style.configure('TLabel', background=BG, foreground=TEXT)
    style.configure('Muted.TLabel', foreground=MUTED)
    style.configure('Title.TLabel', font=('Segoe UI', 23, 'bold'), foreground=TEXT)
    style.configure('Section.TLabel', font=('Segoe UI', 13, 'bold'))
    style.configure('TButton', padding=(10, 7), background='#26394c', foreground=TEXT, bordercolor='#405267')
    style.map('TButton', background=[('disabled', '#1a2734'), ('active', '#38536c')], foreground=[('disabled', '#8492a3')])
    style.configure('Primary.TButton', background='#17685f', foreground='#ffffff')
    style.map('Primary.TButton', background=[('disabled', '#1a2734'), ('active', '#227e72')])
    style.configure('TCheckbutton', background=BG, foreground=TEXT)
    style.map('TCheckbutton', background=[('active', BG)], foreground=[('disabled', MUTED), ('active', '#ffffff')])
    for name in ('TEntry', 'TCombobox'):
        style.configure(name, fieldbackground=SURFACE, foreground=TEXT, insertcolor=TEXT, padding=5)
        style.map(name, fieldbackground=[('readonly', SURFACE), ('disabled', BG)], foreground=[('readonly', TEXT), ('disabled', MUTED)])
    root.option_add('*TCombobox*Listbox.background', SURFACE)
    root.option_add('*TCombobox*Listbox.foreground', TEXT)
    style.configure('TNotebook', background=BG, borderwidth=0)
    style.configure('TNotebook.Tab', background='#253445', foreground=MUTED, padding=(18, 9))
    style.map('TNotebook.Tab', background=[('selected', SURFACE), ('active', '#30465b')], foreground=[('selected', TEXT)])
    style.configure('Treeview', background=SURFACE, fieldbackground=SURFACE, foreground=TEXT, rowheight=32)
    style.configure('Treeview.Heading', font=('Segoe UI', 10, 'bold'), background='#27394b', foreground=TEXT, padding=5)
    style.map('Treeview', background=[('selected', '#285e80')], foreground=[('selected', '#ffffff')])
    style.map('Treeview.Heading', background=[('active', '#38536c')])
    style.configure('Card.TFrame', background=SURFACE)
    style.configure('CardTitle.TLabel', background=SURFACE, foreground=MUTED, font=('Segoe UI', 10))
    style.configure('CardValue.TLabel', background=SURFACE, foreground=ACCENT, font=('Segoe UI', 19, 'bold'))
    style.configure('Status.TLabel', font=('Segoe UI', 11, 'bold'), foreground=ACCENT)
    style.configure('Warning.TLabel', font=('Segoe UI', 11, 'bold'), foreground='#f7cb82')
    style.configure('Error.TLabel', font=('Segoe UI', 11, 'bold'), foreground='#ffaaaa')
    style.configure('Horizontal.TProgressbar', background='#36a99a', troughcolor=SURFACE)
    return style


def status_style(failed, closing, busy, paused):
    if failed: return 'Error.TLabel'
    if closing or busy or paused: return 'Warning.TLabel'
    return 'Status.TLabel'


class DashboardLayout:
    def __init__(self, root, ttk):
        self.frame = ttk.Frame(root, padding=14)
        self.frame.pack(fill='both', expand=True)
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(2, weight=1)
        self.header = ttk.Frame(self.frame)
        self.header.grid(row=0, column=0, sticky='ew')
        self.actions = ttk.Frame(self.frame)
        self.actions.grid(row=1, column=0, sticky='ew', pady=(0, 8))
        self.notebook = ttk.Notebook(self.frame)
        self.notebook.grid(row=2, column=0, sticky='nsew')
        self.networks = ttk.Frame(self.notebook, padding=10)
        self.tools = ttk.Frame(self.notebook, padding=10)
        self.activity = ttk.Frame(self.notebook, padding=10)
        for page, title in ((self.networks, 'Ağlar'), (self.tools, 'Tanılama ve araçlar'), (self.activity, 'Olay günlüğü')):
            self.notebook.add(page, text=title)
        self.notebook.enable_traversal()
        self.footer = ttk.Frame(self.frame)
        self.footer.grid(row=3, column=0, sticky='ew', pady=(8, 0))
