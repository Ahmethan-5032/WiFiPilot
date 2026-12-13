"""Local bounded diagnostics and a non-network Windows bundle smoke test."""
import ctypes
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import shutil


def configure_logging(directory):
    logger = logging.getLogger('wifipilot')
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if logger.handlers:
        return
    try:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(directory/'diagnostics.log', maxBytes=512*1024,
                                      backupCount=2, encoding='utf-8')
        handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
        logger.addHandler(handler)
    except OSError:
        logger.addHandler(logging.NullHandler())


def report_crash(exc, tb=None):
    logging.getLogger('wifipilot').error('Application error',
        exc_info=(type(exc), exc, tb if tb is not None else exc.__traceback__))
    try:
        ctypes.windll.user32.MessageBoxW(None, 'WiFiPilot bir hatayla karşılaştı.\n'
            'Yerel diagnostics.log dosyasını kontrol edin.', 'WiFiPilot', 0x10)
    except (AttributeError, OSError):
        pass


def smoke_test():
    logger = logging.getLogger('wifipilot')
    root = None
    try:
        import tkinter as tk
        import release_center, auto_update, update_install
        import tray, live_dashboard, adaptive, preferences, network_diagnostics, network_view, speed_intelligence, latency_intelligence, bufferbloat, predictive, multi_adapter, repair_center, connection_profiles, performance, dashboard_layout, application_intelligence, application_panel, autonomous_profiles, switching, access_point_intelligence, adapter_trial, usage_intelligence, usage_panel, security_center, security_panel, mobile_control, mobile_panel, release_center, adapter_capabilities, performance_panel, signal_display, sqlite3, winreg
        for name in ('wlanapi.dll', 'user32.dll', 'shell32.dll', 'kernel32.dll', 'iphlpapi.dll'):
            ctypes.WinDLL(name)
        if not shutil.which('curl.exe'):
            raise RuntimeError('Windows curl.exe not found')
        root = tk.Tk()
        root.withdraw()
        from tkinter import ttk
        dashboard_layout.configure_theme(root, ttk)
        preview = signal_display.SignalDisplay(
            root, dashboard_layout.DashboardLayout(root, ttk), False, lambda: None)
        preview.art.sheet('spectrum')
        preview.art.sheet('light')
        root.update_idletasks()
        preview.stop()
        logger.info('Bundle smoke test passed (no Wi-Fi connection or traffic)')
        return 0
    except Exception:
        logger.exception('Bundle smoke test failed')
        return 1
    finally:
        if root is not None:
            root.destroy()
