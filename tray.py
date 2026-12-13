"""Native Windows notification area, no third-party packages.
All Win32 calls run on the tray thread; Tk receives only queued events.
"""
import ctypes as C
from pathlib import Path
import os
import queue
import threading

U32=C.c_uint32
I32=C.c_int32
PTR=C.c_void_p
UPTR=C.c_size_t
IPTR=C.c_ssize_t

class POINT(C.Structure):
    _fields_=[('x',I32),('y',I32)]

class MSG(C.Structure):
    _fields_=[('hwnd',PTR),('message',U32),('wParam',UPTR),('lParam',IPTR),('time',U32),('pt',POINT),('lPrivate',U32)]

class NID(C.Structure):
    _fields_=[('cbSize',U32),('hWnd',PTR),('uID',U32),('uFlags',U32),('uCallbackMessage',U32),('hIcon',PTR),('szTip',C.c_uint16*128),('dwState',U32),('dwStateMask',U32),('szInfo',C.c_uint16*256),('uTimeoutOrVersion',U32),('szInfoTitle',C.c_uint16*64),('dwInfoFlags',U32),('guidItem',C.c_ubyte*16),('hBalloonIcon',PTR)]

def utf16_into(array, text):
    raw=str(text).replace('\x00',' ').encode('utf-16-le',errors='replace')[:(len(array)-1)*2]
    # Do not split a surrogate pair at the capacity limit.
    if raw and 0xD800<=int.from_bytes(raw[-2:],'little')<=0xDBFF: raw=raw[:-2]
    C.memset(C.addressof(array),0,C.sizeof(array))
    if raw: C.memmove(C.addressof(array),raw,len(raw))

def menu_items(auto=False, paused=False, busy=False, failed=False, closing=False):
    enabled=not (busy or failed or closing)
    return [(1,'WiFiPilot’u aç',not closing),(2,'Otomatik geçişi '+('kapat' if auto else 'aç'),enabled),
            (3,'Devam et' if paused else '30 dk duraklat',enabled),(4,'Testi iptal et',busy and not closing),
            (5,'Çıkış',not closing)]

def tooltip(connection,auto=False,paused=False,busy=False,failed=False,closing=False):
    status='Kapatılıyor' if closing else 'Hata' if failed else 'Ölçüm' if busy else 'Duraklatıldı' if paused else 'Otomatik' if auto else 'Manuel'
    return f'WiFiPilot | {status}\n{connection}'

class Tray(threading.Thread):
    def __init__(self,events):
        super().__init__(daemon=True); self.events=events; self.commands=queue.Queue(); self.stop=threading.Event(); self.ready=threading.Event()
    def update(self,connection,**state): self.commands.put(('state',(connection,state)))
    def notify(self,title,body): self.commands.put(('notify',(title,body)))
    def close(self): self.stop.set()
    def emit(self,kind,value=None): self.events.put((kind,value))
    def run(self):
        try: self._run()
        except Exception as e: self.emit('tray_error',str(e))
        finally: self.ready.clear()
    def _run(self):
        if os.name!='nt': raise RuntimeError('Bildirim alanı Windows gerektirir.')
        u=C.WinDLL('user32',use_last_error=True); k=C.WinDLL('kernel32',use_last_error=True); s=C.WinDLL('shell32',use_last_error=True)
        WNDPROC=C.WINFUNCTYPE(IPTR,PTR,U32,UPTR,IPTR)
        class WC(C.Structure):
            _fields_=[('style',U32),('proc',WNDPROC),('clsExtra',I32),('wndExtra',I32),('instance',PTR),('icon',PTR),('cursor',PTR),('background',PTR),('menu',C.c_wchar_p),('name',C.c_wchar_p)]
        def bind(dll,name,restype,*args):
            f=getattr(dll,name); f.restype=restype; f.argtypes=args; return f
        instance=bind(k,'GetModuleHandleW',PTR,C.c_wchar_p)(None)
        register=bind(u,'RegisterClassW',C.c_uint16,C.POINTER(WC))
        unregister=bind(u,'UnregisterClassW',I32,C.c_wchar_p,PTR)
        create=bind(u,'CreateWindowExW',PTR,U32,C.c_wchar_p,C.c_wchar_p,U32,I32,I32,I32,I32,PTR,PTR,PTR,PTR)
        destroy=bind(u,'DestroyWindow',I32,PTR)
        default=bind(u,'DefWindowProcW',IPTR,PTR,U32,UPTR,IPTR)
        shell=bind(s,'Shell_NotifyIconW',I32,U32,C.POINTER(NID))
        load_icon=bind(u,'LoadIconW',PTR,PTR,PTR)
        register_msg=bind(u,'RegisterWindowMessageW',U32,C.c_wchar_p)
        peek=bind(u,'PeekMessageW',I32,C.POINTER(MSG),PTR,U32,U32,U32)
        translate=bind(u,'TranslateMessage',I32,C.POINTER(MSG))
        dispatch=bind(u,'DispatchMessageW',IPTR,C.POINTER(MSG))
        make_menu=bind(u,'CreatePopupMenu',PTR)
        add_menu=bind(u,'AppendMenuW',I32,PTR,U32,UPTR,C.c_wchar_p)
        destroy_menu=bind(u,'DestroyMenu',I32,PTR)
        cursor=bind(u,'GetCursorPos',I32,C.POINTER(POINT))
        foreground=bind(u,'SetForegroundWindow',I32,PTR)
        track=bind(u,'TrackPopupMenu',U32,PTR,U32,I32,I32,I32,PTR,PTR)
        post=bind(u,'PostMessageW',I32,PTR,U32,UPTR,IPTR)
        taskbar=register_msg('TaskbarCreated'); callback=0x8001
        connection='Hazırlanıyor'; state={}; added=False
        read_icon=bind(u,'LoadImageW',PTR,PTR,C.c_wchar_p,U32,I32,I32,U32)
        free_icon=bind(u,'DestroyIcon',I32,PTR)
        icon_path=Path(__file__).resolve().parent/'ui'/'wifipilot.ico'
        icon=None
        def data(hwnd,flags=0):
            n=NID(); n.cbSize=C.sizeof(n); n.hWnd=hwnd; n.uID=1; n.uFlags=flags; return n
        def install(hwnd):
            n=data(hwnd,1|2|4); n.uCallbackMessage=callback; n.hIcon=icon
            utf16_into(n.szTip,tooltip(connection,**state)); return bool(shell(0,C.byref(n)))
        def show_menu(hwnd):
            menu=make_menu()
            if not menu: return
            try:
                for item,title,enabled in menu_items(**state):
                    add_menu(menu,0 if enabled else 3,item,title)
                p=POINT()
                if not cursor(C.byref(p)): return
                foreground(hwnd)
                selected=track(menu,0x100|0x2,p.x,p.y,0,hwnd,None)
                post(hwnd,0,0,0)
                shell(3,C.byref(data(hwnd))) # NIM_SETFOCUS
                if selected: self.emit('tray_action',selected)
            finally: destroy_menu(menu)
        @WNDPROC
        def proc(hwnd,msg,wp,lp):
            nonlocal added
            try:
                if msg==taskbar and taskbar:
                    added=install(hwnd)
                    if added:
                        self.ready.set(); self.emit('tray_ready')
                    else:
                        self.ready.clear(); self.emit('tray_error','Explorer yeniden başladı; simge geri yüklenemedi.')
                    return 0
                if msg==callback:
                    # Legacy callback protocol: lParam is the mouse event.
                    if lp==0x202: self.emit('tray_action',1) # left up
                    elif lp==0x205: show_menu(hwnd) # right up
                    return 0
            except Exception as e: self.emit('tray_error',str(e))
            return default(hwnd,msg,wp,lp)
        cls='WiFiPilotTray_'+str(os.getpid()); wc=WC(); wc.proc=proc; wc.instance=instance; wc.name=cls
        if not register(C.byref(wc)): raise C.WinError(C.get_last_error())
        hwnd=None; own_icon=None
        try:
            hwnd=create(0,cls,'WiFiPilot',0,0,0,0,0,None,None,instance,None)
            if not hwnd: raise C.WinError(C.get_last_error())
            own_icon=read_icon(None,str(icon_path),1,16,16,0x10)
            icon=own_icon or load_icon(None,32512)
            added=install(hwnd)
            if not added: raise RuntimeError('Windows bildirim alanına simge eklenemedi.')
            self.ready.set(); self.emit('tray_ready')
            msg=MSG()
            while not self.stop.is_set():
                while peek(C.byref(msg),None,0,0,1):
                    if msg.message==0x12: self.stop.set(); break
                    translate(C.byref(msg)); dispatch(C.byref(msg))
                try:
                    while True:
                        kind,value=self.commands.get_nowait()
                        if kind=='state':
                            connection,state=value
                            if added:
                                n=data(hwnd,4); utf16_into(n.szTip,tooltip(connection,**state)); shell(1,C.byref(n))
                        elif kind=='notify' and added:
                            n=data(hwnd,0x10); utf16_into(n.szInfoTitle,value[0]); utf16_into(n.szInfo,value[1]); n.dwInfoFlags=1
                            shell(1,C.byref(n))
                except queue.Empty: pass
                self.stop.wait(.08)
        finally:
            if hwnd:
                if added: shell(2,C.byref(data(hwnd)))
                destroy(hwnd)
            if own_icon: free_icon(own_icon)
            unregister(cls,instance)
