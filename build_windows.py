"""Build a standalone Windows EXE and optionally install for this user."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import venv

from auto_update import VERSION
ROOT = Path(__file__).resolve().parent


def run(args, **kwargs):
    subprocess.run([str(x) for x in args], check=True, **kwargs)


def install(exe, local):
    import winreg
    from preferences import InstanceLock, startup_value, startup_command, RUN_KEY, RUN_NAME
    data = local/'WiFiPilot'
    dest = local/'Programs'/'WiFiPilot'
    lock = InstanceLock(data/'instance.lock')
    if not lock.acquire():
        raise RuntimeError('Close WiFiPilot completely from its tray menu and retry.')
    try:
        dest.mkdir(parents=True, exist_ok=True)
        target = dest/'WiFiPilot.exe'
        temp = dest/'WiFiPilot.new'
        try:
            shutil.copyfile(exe, temp)
            os.replace(temp, target)
        finally:
            if temp.exists(): temp.unlink()
        shutil.copyfile(ROOT/'Kaldir.ps1', dest/'Kaldir.ps1')
        shutil.copyfile(ROOT/'Kaldir.cmd', dest/'Kaldir.cmd')
        shutil.copyfile(ROOT/'OKU_BENI.txt', dest/'OKU_BENI.txt')
        env = dict(os.environ, WIFIPILOT_INSTALL=str(dest))
        # Use literal environment paths rather than interpolating them into shell code.
        script = "$ErrorActionPreference='Stop'; $p=$env:WIFIPILOT_INSTALL; " \
            "$w=New-Object -ComObject WScript.Shell; " \
            "foreach($folder in @('DesktopDirectory','Programs')) { " \
            "$d=[Environment]::GetFolderPath($folder); " \
            "if ($d) { $s=$w.CreateShortcut((Join-Path $d 'WiFiPilot.lnk')); " \
            "$s.TargetPath=Join-Path $p 'WiFiPilot.exe'; $s.WorkingDirectory=$p; $s.Save() } }"
        run(['powershell.exe','-NoProfile','-NonInteractive','-Command',script], env=env)
        ps = Path(os.environ['SystemRoot'])/'System32'/'WindowsPowerShell'/'v1.0'/'powershell.exe'
        uninstall = subprocess.list2cmdline([str(ps), '-NoProfile', '-File', str(dest/'Kaldir.ps1')])
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Uninstall\WiFiPilot',0,winreg.KEY_SET_VALUE) as key:
            for name,value in {'DisplayName':'WiFiPilot','DisplayVersion':VERSION,'Publisher':'WiFiPilot',
                'InstallLocation':str(dest),'DisplayIcon':str(target),'UninstallString':uninstall}.items():
                winreg.SetValueEx(key,name,0,winreg.REG_SZ,value)
            for name,value in {'NoModify':1,'NoRepair':1,'EstimatedSize':max(1,target.stat().st_size//1024)}.items():
                winreg.SetValueEx(key,name,0,winreg.REG_DWORD,value)
        old = startup_value()
        if old:
            command = startup_command(target, frozen=True)
            if old != command:
                print('An existing WiFiPilot startup entry was found.')
                if input('Update it to the installed EXE? [y/N]: ').strip().lower() in ('y','e'):
                    with winreg.OpenKey(winreg.HKEY_CURRENT_USER,RUN_KEY,0,winreg.KEY_SET_VALUE) as key:
                        winreg.SetValueEx(key,RUN_NAME,0,winreg.REG_SZ,command)
                else:
                    print('Old startup entry unchanged; manage it in Preferences.')
        print('Installed:',target)
        print('Settings preserved:',data)
    finally:
        lock.close()
    return target


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--build-only',action='store_true')
    args=parser.parse_args()
    if os.name!='nt' or sys.version_info < (3,10):
        raise RuntimeError('Windows and Python 3.10+ required for building (Python 3.12 recommended).')
    local=Path(os.environ['LOCALAPPDATA'])
    # A fresh isolated virtual environment avoids changing globally installed packages.
    with tempfile.TemporaryDirectory(prefix='WiFiPilot-build-') as folder:
        work=Path(folder)
        venv.EnvBuilder(with_pip=True).create(work/'venv')
        python=work/'venv'/'Scripts'/'python.exe'
        run([python,'-m','pip','install','-r',ROOT/'requirements-build.txt'])
        run([python,'-m','unittest','discover','-v'],cwd=ROOT)
        run([python,ROOT/'freeze_windows.py','--noconfirm','--clean','--onefile','--windowed',
            '--name','WiFiPilot','--icon',ROOT/'ui'/'wifipilot.ico',
            '--add-data',str(ROOT/'ui')+';ui','--version-file',ROOT/'version_info.txt','--noupx',
            '--distpath',work/'dist','--workpath',work/'work','--specpath',work/'spec',ROOT/'wifipilot.py'],cwd=ROOT)
        exe=work/'dist'/'WiFiPilot.exe'
        run([exe,'--self-test'],timeout=120)
        if args.build_only:
            output=ROOT/'dist'; output.mkdir(exist_ok=True)
            shutil.copyfile(exe,output/'WiFiPilot.exe')
            print('Standalone EXE:',output/'WiFiPilot.exe')
        else:
            target=install(exe,local)
            if input('Start WiFiPilot now? [y/N]: ').strip().lower() in ('y','e'):
                subprocess.Popen([str(target)],cwd=target.parent)

if __name__=='__main__':
    try: main()
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        print('Build/install failed:',exc,file=sys.stderr)
        sys.exit(1)
