"""Windows handoff. Only a verified WiFiPilot portable executable can replace an older copy."""
import ctypes as C
import hashlib
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from auto_update import VERSION, MANIFEST, UpdateError, UpdateStore, authenticate, version_key
from preferences import InstanceLock

logger = logging.getLogger('wifipilot')
STAGE = re.compile(r'WiFiPilot-update-[a-z0-9_]{8,32}')


def file_hash(path):
    digest = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(256 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def product_version(path):
    dll = C.WinDLL('version.dll', winmode=0x800)
    length = dll.GetFileVersionInfoSizeW(str(path), None)
    if not 0 < length <= 1024 * 1024:
        raise UpdateError('Windows sürüm bilgisi bulunamadı.')
    buf = C.create_string_buffer(length)
    if not dll.GetFileVersionInfoW(str(path), 0, length, buf):
        raise UpdateError('EXE bilgileri okunamadı.')

    def field(name):
        value, size = C.c_wchar_p(), C.c_uint()
        if not dll.VerQueryValueW(buf, '\\StringFileInfo\\040904B0\\' + name,
                                  C.byref(value), C.byref(size)):
            raise UpdateError('WiFiPilot sürüm bilgisi eksik.')
        return value.value

    if field('ProductName') != 'WiFiPilot' or field('OriginalFilename') != 'WiFiPilot.exe':
        raise UpdateError('Hedef uygulama WiFiPilot değil.')
    return field('ProductVersion')


def safe_target(target, version):
    if (target.suffix.lower() != '.exe' or ':' in target.name or not target.is_file()
            or target.is_symlink() or target.resolve() != target
            or product_version(target) != version):
        raise UpdateError('Hedef WiFiPilot sürümü eşleşmedi.')


def check_file(path, release):
    if (path.stat().st_size != release.size or file_hash(path) != release.digest
            or product_version(path) != release.tag[1:]):
        raise UpdateError('İndirilen program sürümü veya özeti geçersiz.')


def spawn(exe, *args, wait=False):
    # Start an independent PyInstaller process that may outlive its parent.
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1')
    command = [str(exe), *args]
    if wait:
        subprocess.run(command, env=env, cwd=exe.parent, check=True, timeout=90)
    else:
        subprocess.Popen(command, env=env, cwd=exe.parent)


def prepare(target, release, package, current=VERSION):
    """Stage on the same volume, without touching the running file or user data."""
    safe_target(target, current)
    raw, data = package
    signed = authenticate(raw, release.tag)
    if (version_key(signed.tag) <= version_key('v' + current)
            or len(data) != signed.size or hashlib.sha256(data).hexdigest() != signed.digest):
        raise UpdateError('Güncelleme doğrulanamadı.')
    folder = Path(tempfile.mkdtemp(prefix='WiFiPilot-update-', dir=target.parent))
    helper = folder / 'WiFiPilot.exe'
    try:
        (folder / MANIFEST).write_bytes(raw)
        helper.write_bytes(data)
        check_file(helper, signed)
        return helper, target.name, current, file_hash(target)
    except Exception:
        discard(folder)
        raise


def handoff(plan, release):
    helper, name, version, before = plan
    with (helper.parent / MANIFEST).open('rb') as f:
        signed = authenticate(f.read(4097), release.tag)
    check_file(helper, signed)
    spawn(helper, '--apply-update', name, version, before)


def discard(folder):
    # Never recursively delete a directory supplied on the command line.
    if not STAGE.fullmatch(folder.name) or folder.resolve() != folder:
        return
    try:
        for name in ('WiFiPilot.exe', MANIFEST, 'next.tmp'):
            (folder / name).unlink(missing_ok=True)
        folder.rmdir()
    except OSError:
        pass


def cleanup(exe, name):
    """Called by the restarted app. Wait for the one-file helper to exit."""
    if not STAGE.fullmatch(name):
        return
    folder = exe.parent / name
    try:
        if folder.resolve() != folder or file_hash(folder / 'WiFiPilot.exe') != file_hash(exe):
            return
        for _ in range(60):
            discard(folder)
            if not folder.exists():
                return
            time.sleep(0.5)
    except OSError:
        pass


def replace_retry(source, target):
    # The bootloader may still hold the EXE briefly after the instance lock closes.
    for attempt in range(60):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == 59:
                raise
            time.sleep(0.25)


def replace_and_test(helper, target, before, release):
    folder = helper.parent
    new = folder / 'next.tmp'
    backup = folder / 'previous.bak'
    with helper.open('rb') as src, new.open('xb') as dst:
        shutil.copyfileobj(src, dst)
    check_file(new, release)
    with target.open('rb') as src, backup.open('xb') as dst:
        shutil.copyfileobj(src, dst)
    if file_hash(backup) != before or file_hash(target) != before:
        raise UpdateError('Uygulama indirme sırasında değişti.')
    replace_retry(new, target)
    try:
        check_file(target, release)
        spawn(target, '--self-test', wait=True)
    except Exception:
        # Preserve the backup if Windows cannot restore it immediately.
        if file_hash(backup) == before:
            replace_retry(backup, target)
        raise
    try:
        backup.unlink()
    except OSError:
        logger.warning('WiFiPilot update backup retained')


def apply_update(helper, directory, arguments):
    """Run in the new signed helper, never in the old running application."""
    test_only = len(arguments) == 4 and arguments[-1] == '--self-test'
    lock = InstanceLock(directory / 'instance.lock')
    try:
        if len(arguments) != (4 if test_only else 3):
            raise UpdateError('Geçersiz güncelleme isteği.')
        name, old, digest = arguments[:3]
        folder = helper.parent
        if (not STAGE.fullmatch(folder.name) or helper.name != 'WiFiPilot.exe'
                or helper.resolve() != helper or Path(name).name != name or ':' in name
                or version_key('v' + old) >= version_key('v' + VERSION)):
            raise UpdateError('Güncelleme hedefi geçersiz.')
        target = folder.parent / name
        with (folder / MANIFEST).open('rb') as f:
            release = authenticate(f.read(4097), 'v' + VERSION)
        check_file(helper, release)
        for _ in range(100):
            if lock.acquire():
                break
            time.sleep(0.25)
        else:
            raise UpdateError('WiFiPilot hâlâ çalışıyor.')
        safe_target(target, old)
        if file_hash(target) != digest:
            raise UpdateError('Hedef dosya değişti.')
        store = UpdateStore(directory)
        store.record(release.tag, 'Kurulum başladı')
        try:
            replace_and_test(helper, target, digest, release)
        except Exception:
            store.record(release.tag, 'Kurulum başarısız')
            raise
        try:
            store.record(release.tag, 'Kuruldu')
        except OSError:
            logger.warning('Update history unavailable')
        lock.close()
        if not test_only:
            spawn(target, '--cleanup-update', folder.name)
        return 0
    except Exception:
        logger.exception('WiFiPilot update failed')
        if not test_only:
            C.windll.user32.MessageBoxW(None,
                'Güncelleme tamamlanamadı. WiFiPilot’u yeniden açın. Gerekirse GitHub sürüm paketini kullanın.',
                'WiFiPilot | Güncelleme', 0x30)
        return 1
    finally:
        lock.close()
