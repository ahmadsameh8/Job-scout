"""Manual-only refresh, and the Windows/Linux packages built by scripts/package.py."""
import hashlib
import importlib.util
import io
import json
import os
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

spec = importlib.util.spec_from_file_location('package', ROOT / 'scripts' / 'package.py')
package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class NoAutoRefresh(unittest.TestCase):
    def test_run_serves_without_searching(self):
        """`run` used to start collecting at once and every few hours. Now it only serves the dashboard."""
        port = free_port()
        with tempfile.TemporaryDirectory() as tmp:
            # The old flags are still accepted, so a launcher installed by an earlier version keeps working.
            process = subprocess.Popen(
                [sys.executable, str(ROOT / 'scout.py'), '--db', str(Path(tmp) / 'jobs.sqlite'), 'run', '--port', str(port),
                 '--interval-hours', '1', '--wake-helper', '/nonexistent'],
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            try:
                base = f'http://127.0.0.1:{port}'
                for _ in range(50):
                    try:
                        urllib.request.urlopen(base + '/healthz', timeout=0.5).close()
                        break
                    except OSError:
                        time.sleep(0.1)
                else:
                    self.fail('server did not start: ' + process.stderr.read().decode())
                time.sleep(2)  # the old loop marked itself active within milliseconds of starting
                board = json.load(urllib.request.urlopen(base + '/api/board', timeout=3))
                self.assertFalse(board['collection']['active'])
                self.assertIsNone(board['last_run'])
                self.assertIsNone(process.poll())
            finally:
                process.terminate()
                process.wait(timeout=5)
                process.stderr.close()

    def test_dashboard_only_polls_while_searching(self):
        js = (ROOT / 'static' / 'app.js').read_text(encoding='utf-8')
        self.assertNotIn('setInterval', js)
        self.assertEqual(js.count('setTimeout(load'), 1)
        self.assertIn('state.data?.collection?.active', js.split('setTimeout(load')[0].splitlines()[-1])


class EnvFile(unittest.TestCase):
    def test_load_env(self):
        import scout
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'keys.env'
            path.write_text('﻿# comment\nSCOUT_T_A=one\nSCOUT_T_B = "two words"\nSCOUT_T_EMPTY=\nSCOUT_T_KEEP=file\n', encoding='utf-8')
            os.environ['SCOUT_T_KEEP'] = 'real'
            try:
                scout.load_env(Path(tmp) / 'missing.env', path)
                self.assertEqual(os.environ['SCOUT_T_A'], 'one')
                self.assertEqual(os.environ['SCOUT_T_B'], 'two words')
                self.assertNotIn('SCOUT_T_EMPTY', os.environ)  # a blank template line must not set anything
                self.assertEqual(os.environ['SCOUT_T_KEEP'], 'real')  # real environment variables win
            finally:
                for k in ('SCOUT_T_A', 'SCOUT_T_B', 'SCOUT_T_EMPTY', 'SCOUT_T_KEEP'):
                    os.environ.pop(k, None)


class Packages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name)
        cls.windows = package.build('windows', cls.out)
        cls.linux = package.build('linux', cls.out)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def names(self, path):
        if path.suffix == '.zip':
            return set(zipfile.ZipFile(path).namelist())
        return set(tarfile.open(path).getnames())

    def read(self, path, name):
        if path.suffix == '.zip':
            return zipfile.ZipFile(path).read(name)
        return tarfile.open(path).extractfile(name).read()

    def test_only_allowlisted_files(self):
        common = {f'JobScout/{n}' for n in package.CODE + ['config.json', 'keys.env', 'README.txt']}
        common |= {f'JobScout/static/{n}' for n in package.STATIC}
        self.assertEqual(self.names(self.windows), common | {'JobScout/Start-Windows.bat'})
        self.assertEqual(self.names(self.linux), common | {'JobScout/start-linux.sh'})

    def test_nothing_personal_is_shipped(self):
        secrets = [b'ahmad', b'abdelaal', b'/users/', b'gmail', b'/applications/brave']
        for path in (self.windows, self.linux):
            for name in self.names(path):
                data = self.read(path, name).lower()
                for secret in secrets:
                    self.assertNotIn(secret, data, f'{secret!r} found in {name} of {path.name}')

    def test_shared_config(self):
        config = json.loads(self.read(self.linux, 'JobScout/config.json'))
        self.assertNotIn('name', config['profile'])
        self.assertNotIn('executable_path', config['browser_scan'])
        self.assertNotIn('interval_hours', config)
        self.assertTrue(config['roles'])
        self.assertTrue(config['profile']['skills'])

    def test_launchers(self):
        bat = self.read(self.windows, 'JobScout/Start-Windows.bat')
        self.assertEqual(bat.count(b'\n'), bat.count(b'\r\n'))  # CRLF only: cmd.exe mis-parses labels in LF files
        self.assertIn(b'scout.py app', bat)
        sh = self.read(self.linux, 'JobScout/start-linux.sh')
        self.assertNotIn(b'\r', sh)
        self.assertTrue(sh.startswith(b'#!/bin/sh'))
        self.assertTrue(tarfile.open(self.linux).getmember('JobScout/start-linux.sh').mode & 0o111)
        info = zipfile.ZipFile(self.windows).getinfo('JobScout/Start-Windows.bat')
        self.assertTrue(info.external_attr >> 16)

    def test_package_is_self_contained(self):
        """Extract on its own and run it: catches a module missing from the file list."""
        with tempfile.TemporaryDirectory() as tmp:
            tarfile.open(self.linux).extractall(tmp, filter='data') if sys.version_info >= (3, 12) else tarfile.open(self.linux).extractall(tmp)
            folder = Path(tmp) / 'JobScout'
            result = subprocess.run([sys.executable, 'scout.py', '--db', str(folder / 'x.sqlite'), 'doctor'],
                                    cwd=folder, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertGreater(json.loads(result.stdout)['queries'], 0)

    def test_launcher_prefers_bundled_python(self):
        bat = self.read(self.windows, 'JobScout/Start-Windows.bat').decode()
        self.assertLess(bat.index('python\\python.exe'), bat.index('py -3'))
        self.assertIn(b'Python 3.10', self.read(self.windows, 'JobScout/README.txt'))  # no bundle: tells them to install

    def test_build_is_reproducible(self):
        with tempfile.TemporaryDirectory() as tmp:
            again = package.build('linux', Path(tmp))
            self.assertEqual(self.read(again, 'JobScout/scout.py'), self.read(self.linux, 'JobScout/scout.py'))


def fake_embed():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as z:
        z.writestr('python.exe', b'MZ')
        z.writestr('python312.zip', b'stdlib')
        z.writestr('python312._pth', 'python312.zip\n.\n\n#import site\n')
    return buffer.getvalue()


class BundledPython(unittest.TestCase):
    def test_runtime_is_added_and_can_import_the_app(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = package.build('windows', Path(tmp), fake_embed())
            z = zipfile.ZipFile(path)
            self.assertTrue({'JobScout/python/python.exe', 'JobScout/python/python312.zip'} <= set(z.namelist()))
            pth = z.read('JobScout/python/python312._pth').decode()
            self.assertEqual(pth.split(), ['python312.zip', '.', '..'])  # '..' is the folder holding scout.py
            self.assertIn(b'nothing else to install', z.read('JobScout/README.txt'))

    def test_linux_never_gets_the_windows_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            names = tarfile.open(package.build('linux', Path(tmp), fake_embed())).getnames()
            self.assertFalse([n for n in names if '/python/' in n])

    def test_download_is_pinned_and_complete(self):
        """Only runs when a build has already cached the real download (no network in tests)."""
        cached = ROOT / 'dist' / '.cache' / package.PYTHON_EMBED['url'].rsplit('/', 1)[1]
        if not cached.is_file():
            self.skipTest('Python download not cached; run scripts/package.py first')
        data = cached.read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(), package.PYTHON_EMBED['sha256'])
        names = {n for n, _, _ in package.runtime_files(data)}
        for needed in ('python.exe', 'python312.dll', 'python312.zip', '_sqlite3.pyd', '_ssl.pyd', 'sqlite3.dll', 'LICENSE.txt'):
            self.assertIn(f'JobScout/python/{needed}', names)
        stdlib = set(zipfile.ZipFile(io.BytesIO(zipfile.ZipFile(io.BytesIO(data)).read('python312.zip'))).namelist())
        for module in ('sqlite3/__init__.pyc', 'ssl.pyc', 'http/server.pyc', 'webbrowser.pyc', 'encodings/utf_8.pyc'):
            self.assertIn(module, stdlib)


if __name__ == '__main__':
    unittest.main()
