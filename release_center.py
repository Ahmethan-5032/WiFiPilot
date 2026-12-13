"""User-initiated navigation to a locally selected GitHub release page.
No updater, background requests, download, installation or remote commands.
"""
import re
import webbrowser

VERSION = '3.1.0-preview'
DEFAULT_REPOSITORY = 'Ahmethan-5032/WiFiPilot'
_OWNER = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?\Z', re.ASCII)
_REPO = re.compile(r'[A-Za-z0-9_.-]{1,100}\Z', re.ASCII)


def release_url(value):
    if not isinstance(value, str) or len(value) > 145:
        raise ValueError('GitHub depo adı geçersiz.')
    parts = value.strip().split('/')
    if len(parts) != 2 or not _OWNER.fullmatch(parts[0]) or not _REPO.fullmatch(parts[1]) or parts[1] in ('.', '..'):
        raise ValueError('Depoyu kullanıcı/depo biçiminde gir.')
    return 'https://github.com/' + '/'.join(parts) + '/releases'


def open_releases(value, opener=None):
    url = release_url(value)
    return (opener or webbrowser.open_new_tab)(url)


def show_release_center(root, tk, ttk, messagebox):
    window = tk.Toplevel(root)
    window.title('WiFiPilot | Sürüm merkezi')
    window.geometry('650x330')
    frame = ttk.Frame(window, padding=16); frame.pack(fill='both', expand=True)
    ttk.Label(frame, text='Kurulu sürüm: ' + VERSION, style='Section.TLabel').pack(anchor='w')
    ttk.Label(frame, text='Yayımlayanın GitHub depo adını gir. Yeni sürümleri takip etmek için GitHub üzerinde Watch → Custom → Releases seç. Güncellemeler yalnızca senin başlattığın işlemle kurulur.', wraplength=600).pack(anchor='w', pady=12)
    repo = tk.StringVar(value=DEFAULT_REPOSITORY)
    ttk.Label(frame, text='GitHub deposu (kullanıcı/depo)').pack(anchor='w')
    ttk.Entry(frame, textvariable=repo, width=52).pack(anchor='w', pady=5)
    def navigate():
        try:
            url = release_url(repo.get())
            if messagebox.askyesno('Sürüm sayfası', 'Tarayıcıda bu sayfa açılsın mı?\n' + url, parent=window):
                if not open_releases(repo.get()):
                    messagebox.showwarning('Sürüm merkezi', 'Tarayıcı açılamadı. GitHub üzerinden depoya git.', parent=window)
        except (ValueError, OSError, webbrowser.Error) as exc:
            messagebox.showerror('Sürüm merkezi', str(exc), parent=window)
    ttk.Button(frame, text='Sürüm sayfasını aç', command=navigate).pack(anchor='w', pady=8)
    ttk.Label(frame, text='Bu panel arka planda güncelleme indirmez, dosya değiştirmez veya çalıştırmaz. Depo henüz yayımlanmadıysa sayfa erişilemeyebilir.', wraplength=600).pack(anchor='w', pady=8)
    return window
