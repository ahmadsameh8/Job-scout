#!/usr/bin/env python3
"""Install the Job Scout background service in the macOS user session."""
import argparse
import getpass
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
HELPER = BUILD / 'job-scout-wake'
LSREGISTER = '/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister'
DOMAIN = f'gui/{os.getuid()}'
SERVICE = f'{DOMAIN}/{LABEL}'
TARGET = Path.home() / 'Library' / 'LaunchAgents' / f'{LABEL}.plist'


def loaded():
    return subprocess.run(['launchctl', 'print', SERVICE], capture_output=True).returncode == 0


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
    args = parser.parse_args()
    if sys.platform != 'darwin':
        parser.error('Use this installer on macOS only.')
    was_loaded = loaded()
    if args.uninstall:
        if args.configure_x or args.configure_brave:
            parser.error('Credentials can be set when installing the service.')
        if was_loaded:
            subprocess.run(['launchctl', 'bootout', SERVICE], check=True)
        TARGET.unlink(missing_ok=True)
        print('Job Scout background service removed.')
        return

    hours = float(json.loads((ROOT / 'config.json').read_text()).get('interval_hours', 4))
    if hours < 1:
        parser.error('Set interval_hours to at least 1.')
    if not HELPER.is_file() or (args.desktop and not ARCHIVE.is_file()):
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
        'ProgramArguments': [sys.executable, str(ROOT / 'scout.py'), 'run', '--wake-helper', str(HELPER)],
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
    ):
        if not enabled:
            continue
        if not sys.stdin.isatty():
            parser.error('Enter credentials interactively in Terminal.')
        value = getpass.getpass(f'{name}: ').strip()
        if not value or any(char.isspace() for char in value):
            parser.error(f'Enter a valid single-line {name}.')
        environment[variable] = value
    if environment:
        job['EnvironmentVariables'] = environment

    if was_loaded:
        subprocess.run(['launchctl', 'bootout', SERVICE], check=True)
    try:
        write_plist(plistlib.dumps(job))
        subprocess.run(['launchctl', 'bootstrap', DOMAIN, str(TARGET)], check=True)
    except (OSError, subprocess.CalledProcessError):
        if previous is not None:
            write_plist(previous)
            if was_loaded:
                subprocess.run(['launchctl', 'bootstrap', DOMAIN, str(TARGET)], check=False)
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
    print(f'Job Scout starts at login and collects every {hours:g} hours and after wake.')


if __name__ == '__main__':
    main()
