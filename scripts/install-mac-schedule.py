#!/usr/bin/env python3
"""Install the Job Scout dashboard service in the macOS user session (it never searches on its own)."""
import argparse
import getpass
import time
import re
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LABEL = 'local.ahmad.canada-job-scout'
BUNDLE_ID = 'local.ahmad.job-scout'
BUILD = ROOT / 'data' / 'macos'
BUNDLE_NAME = 'Job Scout.app'
ARCHIVE = BUILD / 'JobScout-mac.zip'
LSREGISTER = '/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister'
DOMAIN = f'gui/{os.getuid()}'
SERVICE = f'{DOMAIN}/{LABEL}'
TARGET = Path.home() / 'Library' / 'LaunchAgents' / f'{LABEL}.plist'


def loaded():
    return subprocess.run(['launchctl', 'print', SERVICE], capture_output=True).returncode == 0


def clean_secret(value):
    """Drop bracketed-paste markers (ESC[200~ / ESC[201~) and other control characters a paste can add."""
    value = re.sub(r'\x1b\[20[01]~', '', value)
    return ''.join(ch for ch in value if ch.isprintable()).strip()


def stop_service():
    subprocess.run(['launchctl', 'bootout', SERVICE], check=False)
    for _ in range(50):  # bootout returns before launchd has fully removed the job
        if not loaded():
            return
        time.sleep(0.2)


def start_service():
    """bootstrap fails with error 5 while a previous instance is still shutting down: retry briefly."""
    for attempt in range(6):
        result = subprocess.run(['launchctl', 'bootstrap', DOMAIN, str(TARGET)], capture_output=True, text=True)
        if result.returncode == 0 or loaded():
            return
        time.sleep(1 + attempt)
    raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)


def write_plist(contents):
    with tempfile.NamedTemporaryFile(dir=TARGET.parent, delete=False) as file:
        staged = Path(file.name)
        file.write(contents)
    try:
        staged.replace(TARGET)
    finally:
        staged.unlink(missing_ok=True)


def install_desktop_app(desktop):
    with tempfile.TemporaryDirectory(dir=desktop.parent, prefix='.job-scout-') as temp:
        staged = Path(temp) / desktop.name
        backup = Path(temp) / 'Previous.app'
        subprocess.run(['/usr/bin/ditto','-x','-k',str(ARCHIVE),temp],check=True)
        subprocess.run(['/usr/bin/codesign','--verify','--strict',str(staged)],check=True)
        if desktop.exists():
            desktop.rename(backup)
        try:
            staged.rename(desktop)
        except OSError:
            if backup.exists():
                backup.rename(desktop)
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--desktop', action='store_true', help='Also install Job Scout.app on the Desktop')
    mode.add_argument('--uninstall', action='store_true', help='Stop and remove the background service')
    parser.add_argument('--configure-x', action='store_true', help='Enter an X API token privately and start the service')
    parser.add_argument('--configure-brave', action='store_true', help='Enter a Brave Search API key privately and start the service')
    parser.add_argument('--configure-serper', action='store_true', help='Enter a Serper.dev API key privately and start the service')
    parser.add_argument('--configure-serpapi', action='store_true', help='Enter a SerpApi key privately and start the service')
    args = parser.parse_args()
    if sys.platform != 'darwin':
        parser.error('Use this installer on macOS only.')
    was_loaded = loaded()
    if args.uninstall:
        if args.configure_x or args.configure_brave or args.configure_serper or args.configure_serpapi:
            parser.error('Credentials can be set when installing the service.')
        if was_loaded:
            subprocess.run(['launchctl', 'bootout', SERVICE], check=True)
        TARGET.unlink(missing_ok=True)
        print('Job Scout background service removed.')
        return

    if args.desktop and not ARCHIVE.is_file():
        subprocess.run([str(ROOT / 'scripts' / 'build-mac-app.sh')], check=True)

    desktop = Path.home() / 'Desktop' / BUNDLE_NAME
    if args.desktop and (desktop.exists() or desktop.is_symlink()):
        info = desktop / 'Contents' / 'Info.plist'
        if desktop.is_symlink() or not info.is_file() or plistlib.loads(info.read_bytes()).get('CFBundleIdentifier') != BUNDLE_ID:
            parser.error(f'An unrelated item already exists at {desktop}.')
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    previous = TARGET.read_bytes() if TARGET.exists() else None
    job = {
        'Label': LABEL,
        'ProgramArguments': [sys.executable, str(ROOT / 'scout.py'), 'serve'],
        'WorkingDirectory': str(ROOT),
        'RunAtLoad': True,
        'KeepAlive': True,
        'ThrottleInterval': 15,
        'AssociatedBundleIdentifiers': [BUNDLE_ID],
        'StandardOutPath': str(ROOT / 'data' / 'schedule.log'),
        'StandardErrorPath': str(ROOT / 'data' / 'schedule-errors.log'),
    }
    environment = (plistlib.loads(previous).get('EnvironmentVariables') or {}) if previous else {}
    for enabled, name, variable in (
        (args.configure_x, 'X API bearer token', 'X_BEARER_TOKEN'),
        (args.configure_brave, 'Brave Search API key', 'BRAVE_API_KEY'),
        (args.configure_serper, 'Serper API key', 'SERPER_API_KEY'),
        (args.configure_serpapi, 'SerpApi key', 'SERPAPI_API_KEY'),
    ):
        if not enabled:
            continue
        if not sys.stdin.isatty():
            parser.error('Enter credentials interactively in Terminal.')
        value = clean_secret(getpass.getpass(f'{name}: '))
        if not value or any(char.isspace() for char in value):
            parser.error(f'Enter a valid single-line {name}.')
        environment[variable] = value
    if environment:
        job['EnvironmentVariables'] = environment

    contents = plistlib.dumps(job)  # build before stopping anything, so a bad value can't leave it stopped
    if was_loaded:
        stop_service()
    try:
        write_plist(contents)
        start_service()
    except (OSError, subprocess.CalledProcessError):
        if previous is not None:
            write_plist(previous)
            if was_loaded:
                start_service()
        else:
            TARGET.unlink(missing_ok=True)
        raise

    if args.desktop:
        install_desktop_app(desktop)
        print(f'Installed {desktop}')

    old_bundle = BUILD / BUNDLE_NAME
    old_info = old_bundle / 'Contents' / 'Info.plist'
    if (not old_bundle.is_symlink() and old_info.is_file()
            and plistlib.loads(old_info.read_bytes()).get('CFBundleIdentifier') == BUNDLE_ID):
        subprocess.run([LSREGISTER,'-u',str(old_bundle)],check=False)
        shutil.rmtree(old_bundle)
    print('Job Scout starts at login. It only searches for jobs when you click Refresh.')


if __name__ == '__main__':
    main()
