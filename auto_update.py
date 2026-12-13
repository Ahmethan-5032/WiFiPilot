"""Bounded GitHub release discovery, signed downloads and private local history."""
import base64
import ctypes as C
import hashlib
import json
import os
import re
import struct
import tempfile
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

VERSION = '3.2.2-preview'
REPOSITORY = 'Ahmethan-5032/WiFiPilot'
RELEASES = f'https://github.com/{REPOSITORY}/releases'
API = f'https://api.github.com/repos/{REPOSITORY}/releases?per_page=100'
MANIFEST = 'WiFiPilot-update.json'
MAX_EXE = 128 * 1024 * 1024
TAG = re.compile(r'v(0|[1-9]\d{0,4})\.(0|[1-9]\d{0,4})(?:\.(0|[1-9]\d{0,4}))?(-preview)?', re.ASCII)
# Public RSA-3072 modulus. The signing key stays in the publisher's certificate store.
MODULUS = base64.b64decode(
    '6ZWto5fosBnalI6jfc+8R0aCT+FNJ7oIPyPXJObNItTgE1KmVijtK7VASsqKEApzlX07Sx7wGY42/yTO'
    'Z5vpgPQjWpPZ1I4Z1eV/ZidcCO6M/t0TgUSLCHSNMPIsrTU5GOOYfw9Z/rDXlmqjFb/eSjV2Y5fPO5Pi'
    'cIOgwWPu/V8gQja5Ngd9TcCmCevxxdjDpoXUojg9pfVBp7HdicaqPjz8Lj/3LPwXxZODwQPb7Y/E7Ehj'
    'jj6LW+xeAPXt8/uObz3Q4KByMzWcIQjos22eMX3/BDyDWh3ll0GczKVF54WS7Av9yK+MX6VDfU8WzF++'
    '8ZWDKQ4MY2aRNQ0MHuq0uedWWhPWLljVkeJW3jK1hJnb4tHd3JT278RvT1X1/lmAJXGRuNRS+ATWUtTu'
    'BMUG3jILekBYV7EwiAGZOFgUtrxkFKhfx6NrEA2Iiewl6UbgC0U/O18lHm0by6ZITysHh7tqfUQv3CoM'
    'Rkrj+2Rw0wKN/gG4WRpN50ch0nIA/yDZ'
)


class UpdateError(Exception):
    """A short message safe to show without logging URLs or local paths."""


def version_key(tag):
    match = TAG.fullmatch(tag) if isinstance(tag, str) else None
    if not match:
        raise UpdateError('Sürüm etiketi geçersiz.')
    major, minor, patch, preview = match.groups()
    return int(major), int(minor), int(patch or 0), not preview


def exe_name(tag):
    version_key(tag)
    return f'WiFiPilot-{tag}-Windows-x64.exe'


@dataclass(frozen=True)
class Release:
    tag: str
    size: int
    digest: str

    @property
    def compatible(self):
        return self.size > 0


def latest(rows, current=VERSION):
    """Don't use /latest, which skips preview releases. Stable users stay on stable."""
    if not isinstance(rows, list):
        raise UpdateError('GitHub sürüm listesi okunamadı.')
    best = version_key('v' + current)
    stable = best[-1]
    found = None
    for row in rows:
        if not isinstance(row, dict) or row.get('draft') is not False:
            continue
        tag = row.get('tag_name')
        try:
            key = version_key(tag)
        except UpdateError:
            continue
        if key <= best or (stable and (not key[-1] or row.get('prerelease') is not False)):
            continue
        best = key
        found = Release(tag, 0, '')
        assets = row.get('assets')
        if not isinstance(assets, list):
            continue
        names = {a.get('name'): a for a in assets if isinstance(a, dict)
                 and isinstance(a.get('name'), str) and a.get('state') == 'uploaded'}
        exe = names.get(exe_name(tag), {})
        size, digest = exe.get('size'), exe.get('digest') or ''
        if (MANIFEST in names and type(size) is int and 0 < size <= MAX_EXE
                and isinstance(digest, str) and (not digest or re.fullmatch('sha256:[0-9a-f]{64}', digest))):
            found = Release(tag, size, digest.removeprefix('sha256:'))
    return found


class GitHubRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if url.scheme != 'https' or url.netloc not in (
            'github.com', 'release-assets.githubusercontent.com', 'objects.githubusercontent.com'
        ):
            raise UpdateError('GitHub dışındaki yönlendirme reddedildi.')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, limit, progress=None):
    request = urllib.request.Request(url, headers={'User-Agent': 'WiFiPilot/' + VERSION,
                                                  'Accept': 'application/vnd.github+json' if url == API
                                                  else 'application/octet-stream'})
    deadline = time.monotonic() + (180 if progress else 20)
    opener = urllib.request.build_opener(GitHubRedirect())
    with opener.open(request, timeout=12) as response:
        if response.status != 200 or int(response.headers.get('Content-Length', 0)) > limit:
            raise UpdateError('Beklenmeyen yanıt veya dosya boyutu.')
        data = bytearray()
        while True:
            if time.monotonic() > deadline:
                raise UpdateError('GitHub bağlantısı zaman aşımına uğradı.')
            chunk = response.read(min(128 * 1024, limit + 1 - len(data)))
            if not chunk:
                return data
            data.extend(chunk)
            if len(data) > limit:
                raise UpdateError('İndirme sınırı aşıldı.')
            if progress:
                progress(len(data), limit)


def check(current=VERSION):
    return latest(json.loads(fetch(API, 4 * 1024 * 1024)), current)


def verify_signature(message, signature):
    """Verify RSA PKCS#1 v1.5/SHA-256 with Windows CNG, independent of the Windows trust store."""
    if len(signature) != len(MODULUS):
        return False
    dll = C.WinDLL('bcrypt.dll', winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
    alg, key = C.c_void_p(), C.c_void_p()
    # BCRYPT_RSAPUBLIC_BLOB, exponent 65537, big-endian modulus.
    blob = struct.pack('<6I', 0x31415352, len(MODULUS)*8, 3, len(MODULUS), 0, 0) + b'\1\0\1' + MODULUS
    digest = hashlib.sha256(message).digest()
    padding = C.c_wchar_p('SHA256')
    try:
        if dll.BCryptOpenAlgorithmProvider(C.byref(alg), 'RSA', None, 0):
            return False
        if dll.BCryptImportKeyPair(alg, None, 'RSAPUBLICBLOB', C.byref(key), blob, len(blob), 0):
            return False
        return dll.BCryptVerifySignature(key, C.byref(padding), digest, len(digest),
                                         signature, len(signature), 2) == 0
    finally:
        if key.value:
            dll.BCryptDestroyKey(key)
        if alg.value:
            dll.BCryptCloseAlgorithmProvider(alg, 0)


def authenticate(raw, tag):
    version_key(tag)
    if len(raw) > 4096:
        raise UpdateError('Güncelleme belgesi çok büyük.')
    try:
        obj = json.loads(raw)
        size, digest = obj['size'], obj['sha256']
        if (obj['tag'] != tag or type(size) is not int or not 0 < size <= MAX_EXE
                or not re.fullmatch('[0-9a-f]{64}', digest)):
            raise ValueError
        signature = base64.b64decode(obj['signature'], validate=True)
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        raise UpdateError('Güncelleme belgesi geçersiz.') from exc
    message = f'WiFiPilot/windows-x64/v1\n{tag}\n{size}\n{digest}\n'.encode('ascii')
    if not verify_signature(message, signature):
        raise UpdateError('Yayıncı anahtarıyla güncelleme imzası doğrulanamadı.')
    return Release(tag, size, digest)


def download(release, progress, current=VERSION):
    if not release.compatible or version_key(release.tag) <= version_key('v' + current):
        raise UpdateError('Kurulabilir yeni sürüm bulunamadı.')
    prefix = f'{RELEASES}/download/{release.tag}/'
    raw = fetch(prefix + MANIFEST, 4096)
    signed = authenticate(raw, release.tag)
    if signed.size != release.size or (release.digest and signed.digest != release.digest):
        raise UpdateError('İmzalı dosya bilgileri GitHub sürümüyle eşleşmiyor.')
    data = fetch(prefix + exe_name(release.tag), signed.size, progress)
    if len(data) != signed.size or hashlib.sha256(data).hexdigest() != signed.digest:
        raise UpdateError('Dosya eksik veya SHA-256 değeri hatalı. Kurulum durduruldu.')
    return raw, data


class UpdateStore:
    """Independent from preferences, approved networks, measurement files and SQLite."""
    def __init__(self, directory):
        self.path = Path(directory) / 'updates.json'
        self.enabled, self.history = True, []
        try:
            if self.path.stat().st_size > 64 * 1024:
                raise ValueError
            saved = json.loads(self.path.read_text(encoding='utf-8'))
            self.enabled = saved.get('enabled') is True
            self.history = [r for r in saved.get('history', []) if isinstance(r, list) and len(r) == 3
                            and all(isinstance(v, str) and len(v) <= 120 for v in r)][:30]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, AttributeError, RecursionError):
            self.enabled = False

    def save(self, enabled, history):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=self.path.parent,
                                         prefix='updates-', delete=False) as f:
            temp = Path(f.name)
        try:
            temp.write_text(json.dumps(dict(enabled=enabled, history=history),
                                       ensure_ascii=False), encoding='utf-8')
            os.replace(temp, self.path)
            self.enabled, self.history = enabled, history
        finally:
            temp.unlink(missing_ok=True)

    def record(self, tag, result):
        row = [datetime.now().strftime('%d.%m.%Y %H:%M'), tag, result[:120]]
        self.save(self.enabled, [row] + self.history[:29])
