#!/usr/bin/env python3
"""Build shareable Job Scout packages for Windows and Linux.

    python3 scripts/package.py              # writes dist/JobScout-windows.zip and dist/JobScout-linux.tar.gz
    python3 scripts/package.py --no-python  # Windows zip without the bundled Python (friends install it)

The Windows zip bundles Python's official "embeddable" build (downloaded once from python.org, checked against a
pinned SHA-256, cached in dist/.cache) so friends need to install nothing. Only the files listed below are packaged (never data/, .env, tests or your database), and the shared
config.json has your name and Mac browser path removed. Works from any OS; needs no extra packages.
"""
import argparse
import io
import json
import hashlib
import tarfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / 'scripts' / 'packaging'
TOP = 'JobScout'
STAMP = (2026, 1, 1, 0, 0, 0)  # fixed timestamp: identical input gives an identical archive

# Python.org's embeddable build for 64-bit Windows 10/11. The hash was checked against the MD5 published on
# https://www.python.org/downloads/release/python-31210/ (fe8ef205f2e9c3ba44d0cf9954e1abd3).
PYTHON_EMBED = {
    'url': 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip',
    'sha256': '4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3',
}

CODE = ['scout.py', 'core.py', 'matching.py', 'sources.py', 'focus_sources.py', 'browser_scan.py', 'web.py']
STATIC = ['index.html', 'app.js', 'style.css', 'social-roles.json']

TARGETS = {
    'windows': {'archive': 'JobScout-windows.zip', 'launcher': ('Start-Windows.bat', False), 'readme': 'README-windows.txt', 'crlf': True},
    'linux': {'archive': 'JobScout-linux.tar.gz', 'launcher': ('start-linux.sh', True), 'readme': 'README-linux.txt', 'crlf': False},
}


def shared_config():
    """config.json without anything personal to the author or specific to their machine."""
    config = json.loads((ROOT / 'config.json').read_text(encoding='utf-8'))
    config.get('profile', {}).pop('name', None)
    config.get('browser_scan', {}).pop('executable_path', None)  # a macOS path; Chrome is used instead
    return json.dumps(config, indent=2, ensure_ascii=False) + '\n'


def keys_template():
    return ('# Optional API keys. LinkedIn search works without any of them.\n'
            '# Get a free key at https://serper.dev to enable the Google and X searches.\n'
            '# Paste it after the = sign (no quotes), save this file, then restart Job Scout.\n'
            'SERPER_API_KEY=\n')


PYTHON_NOTE_BUNDLED = {'windows': 'Python is included in this download, so there is nothing else to install.\n'
                                  'Needs 64-bit Windows 10 or 11.'}
PYTHON_NOTE_SYSTEM = {'windows': 'This needs Python 3.10 or newer. If it is missing, the window offers to install it for you (free).'}


def fetch_python_embed(cache_dir):
    """Download (once) and verify the embeddable Python zip; returns its bytes."""
    cache = cache_dir / PYTHON_EMBED['url'].rsplit('/', 1)[1]
    if cache.is_file() and hashlib.sha256(cache.read_bytes()).hexdigest() == PYTHON_EMBED['sha256']:
        return cache.read_bytes()
    print('Downloading ' + PYTHON_EMBED['url'], flush=True)
    with urllib.request.urlopen(PYTHON_EMBED['url'], timeout=120) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != PYTHON_EMBED['sha256']:
        raise SystemExit('Downloaded Python does not match the pinned SHA-256; refusing to package it.')
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(data)
    return data


def runtime_files(embed_zip):
    """The embeddable Python as python/... files. Its ._pth file is rewritten so Python also finds the
    Job Scout modules one folder up (an embeddable Python ignores the script's own folder)."""
    files = []
    with zipfile.ZipFile(io.BytesIO(embed_zip)) as z:
        for name in sorted(z.namelist()):
            data = z.read(name)
            if name.endswith('._pth'):
                data = (name[:-len('._pth')] + '.zip\n.\n..\n').encode()
            files.append((f'{TOP}/python/{name}', data, False))
    return files


def files_for(target, python_embed=None):
    """Return [(path inside the package, bytes, executable)] for one platform."""
    spec = TARGETS[target]
    items = [(name, (ROOT / name).read_bytes(), False) for name in CODE]
    items += [('static/' + name, (ROOT / 'static' / name).read_bytes(), False) for name in STATIC]
    items.append(('config.json', shared_config().encode('utf-8'), False))
    items.append(('keys.env', keys_template().encode('utf-8'), False))
    launcher, executable = spec['launcher']
    items.append((launcher, (PACKAGING / launcher).read_bytes(), executable))
    readme = (PACKAGING / spec['readme']).read_bytes().decode('utf-8')
    note = PYTHON_NOTE_BUNDLED if python_embed else PYTHON_NOTE_SYSTEM
    items.append(('README.txt', readme.replace('{PYTHON_NOTE}', note.get(target, '')).encode('utf-8'), False))
    if spec['crlf']:  # Windows batch files and Notepad want CRLF
        crlf = {launcher, 'README.txt', 'keys.env'}
        items = [(n, b.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n') if n in crlf else b, x) for n, b, x in items]
    files = [(f'{TOP}/{n}', b, x) for n, b, x in items]
    if python_embed and target == 'windows':
        files += runtime_files(python_embed)
    return files


def build(target, out_dir, python_embed=None):
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / TARGETS[target]['archive']
    files = files_for(target, python_embed)
    if path.suffix == '.zip':
        with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
            for name, data, executable in files:
                info = zipfile.ZipInfo(name, STAMP)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = (0o755 if executable else 0o644) << 16
                z.writestr(info, data)
    else:
        with tarfile.open(path, 'w:gz') as t:
            for name, data, executable in files:
                info = tarfile.TarInfo(name)
                info.size, info.mode, info.mtime = len(data), 0o755 if executable else 0o644, 1767225600
                t.addfile(info, io.BytesIO(data))
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=Path, default=ROOT / 'dist')
    parser.add_argument('--target', choices=[*TARGETS, 'all'], default='all')
    parser.add_argument('--no-python', action='store_true', help='do not bundle Python in the Windows zip')
    args = parser.parse_args()
    for target in (TARGETS if args.target == 'all' else [args.target]):
        embed = fetch_python_embed(args.out / '.cache') if target == 'windows' and not args.no_python else None
        path = build(target, args.out, embed)
        print(f'{path}  ({path.stat().st_size / 1024 / 1024:.1f} MB)')


if __name__ == '__main__':
    main()
