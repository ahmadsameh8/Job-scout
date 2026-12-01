#!/usr/bin/env python3
"""International remote job collector for Egypt (Windows, macOS, Linux). Python 3.10+; no pip dependencies.

Nothing is searched on its own: jobs are collected only when you click Refresh in the dashboard
(or run `scout.py collect`).
"""
import argparse
import errno
import importlib.util
import json
import os
import sqlite3
import sys
import threading
import urllib.request
import webbrowser
from pathlib import Path

from core import Store, export_csv, now
from sources import collect, configured_queries
from web import serve

ROOT = Path(__file__).resolve().parent


def parse_args(argv):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config', default=str(ROOT / 'config.json'))
    p.add_argument('--db', default=os.environ.get('SCOUT_DB', str(ROOT / 'data' / 'jobs.sqlite')))
    commands = p.add_subparsers(dest='command', required=True)
    commands.add_parser('collect').add_argument('--source')
    commands.add_parser('doctor')
    commands.add_parser('metrics')
    for name in ('run', 'serve', 'app'):
        c = commands.add_parser(name, help={'app': 'start the dashboard and open it in your browser',
                                            'run': 'same as serve (kept for old launchers)'}.get(name))
        c.add_argument('--host', default='127.0.0.1')
        c.add_argument('--port', type=int, default=8765)
        if name == 'run':  # Accepted and ignored so a launcher installed by an older version keeps working.
            c.add_argument('--interval-hours', type=float, help=argparse.SUPPRESS)
            c.add_argument('--wake-helper', type=Path, help=argparse.SUPPRESS)
    c = commands.add_parser('export')
    c.add_argument('--format', choices=['json', 'csv'], default='csv')
    c.add_argument('--output', required=True)
    commands.add_parser('backup').add_argument('--output', required=True)
    commands.add_parser('import').add_argument('file')
    return p.parse_args(argv)


class Collector:
    """Runs one collection at a time and remembers the outcome for the dashboard."""

    def __init__(self, config, db, default_source=None):
        self.config = config
        self.db = db
        self.default_source = default_source
        self.lock = threading.Lock()
        self.state = {'active': False, 'scope': None, 'started': None, 'finished': None, 'error': None}

    def status(self):
        return dict(self.state)

    def __call__(self, scope=None, browser=False):
        with self.lock:
            self.state.update(active=True, scope=scope or 'all', started=now(), error=None)
            try:
                report = collect(self.config, self.db, only=scope or self.default_source, browser=browser)
            except Exception as e:
                self.state['error'] = f'{type(e).__name__}: {e}'
                print('Collection failed: ' + self.state['error'], file=sys.stderr, flush=True)
                raise
            finally:
                self.state.update(active=False, finished=now())
        print(json.dumps(report, indent=2), flush=True)
        return report


def doctor(config, db):
    search = config.get('search', {})
    print(json.dumps(dict(
        python=sys.version.split()[0], database=db,
        queries=len(configured_queries(search)), provider=search.get('provider'),
        boards=len(config.get('boards', [])), pages=len(config.get('pages', [])),
        brave_key_present=bool(os.environ.get('BRAVE_API_KEY')),
        serper_key_present=bool(os.environ.get('SERPER_API_KEY')),
        serpapi_key_present=bool(os.environ.get('SERPAPI_API_KEY')),
        browser_scan_sites=len(config.get('browser_scan', {}).get('sites', [])),
        playwright_installed=importlib.util.find_spec('playwright') is not None,
        x_enabled=config.get('x', {}).get('enabled', False),
        x_token_present=bool(os.environ.get('X_BEARER_TOKEN')),
    ), indent=2))


def store_command(args, config, db):
    store = Store(db)
    try:
        if args.command == 'metrics':
            print(json.dumps(store.metrics(), indent=2))
        elif args.command == 'export':
            jobs = store.jobs()
            content = (export_csv(jobs) if args.format == 'csv'
                       else json.dumps({'exported': now(), 'jobs': jobs}, indent=2, ensure_ascii=False))
            Path(args.output).write_text(content, encoding='utf-8')
            print(f'Exported {len(jobs)} leads')
        elif args.command == 'backup':
            target_path = Path(args.output).expanduser().resolve()
            if str(target_path) == db:
                raise ValueError('Backup path must differ from live database')
            with sqlite3.connect(target_path) as target:
                store.db.backup(target)
            print('Consistent SQLite backup created')
        elif args.command == 'import':
            data = json.loads(Path(args.file).read_text(encoding='utf-8'))
            items = data.get('jobs', []) if isinstance(data, dict) else data
            if not isinstance(items, list):
                raise ValueError('Import must be a list or {jobs:[...]}')
            for item in items:
                uid, _ = store.intake(item, config.get('profile', {}))
                store.update(uid, item.get('status'), item.get('notes'))
                if item.get('first_seen'):
                    store.db.execute('UPDATE jobs SET first_seen=? WHERE id=?', (item['first_seen'], uid))
            store.db.commit()
            store.publish_alerts()
            print(f'Imported {len(items)} leads')
    finally:
        store.close()


def load_env(*paths):
    """Read KEY=VALUE lines (API keys) from the given files into os.environ; real environment variables win."""
    for path in paths:
        try:
            lines = Path(path).read_text(encoding='utf-8-sig').splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, value = line.split('=', 1)
            key, value = key.strip(), value.strip().strip('"\'')
            if key and value and key not in os.environ:
                os.environ[key] = value


def dashboard_running(host, port):
    try:
        with urllib.request.urlopen(f'http://{host}:{port}/healthz', timeout=2) as response:
            return response.status == 200
    except OSError:
        return False


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to a legacy code page.
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')
    load_env(ROOT / '.env', ROOT / 'keys.env')
    args = parse_args(argv)
    config = json.loads(Path(args.config).read_text(encoding='utf-8'))
    db = str(Path(args.db).expanduser().resolve())
    collector = Collector(config, db, getattr(args, 'source', None))

    if args.command == 'doctor':
        doctor(config, db)
        return 0
    if args.command == 'collect':
        return 0 if collector()['ok'] else 2
    if args.command in ('import', 'export', 'backup', 'metrics'):
        store_command(args, config, db)
        return 0

    # serve / run / app: only the dashboard starts. Searching happens when Refresh is clicked.
    url = f'http://{args.host}:{args.port}'
    on_ready = None
    if args.command == 'app':
        if dashboard_running(args.host, args.port):
            print(f'Job Scout is already running: {url}', flush=True)
            webbrowser.open(url)
            return 0
        on_ready = lambda port: webbrowser.open(f'http://{args.host}:{port}')
    limits = {'focused': bool(config.get('focused')), 'max_age_days': config.get('max_age_days', 7),
              'max_years': config.get('max_years', 4)}
    try:
        serve(db, args.host, args.port, collector, config.get('profile', {}), collector.status, limits, on_ready=on_ready)
    except OSError as e:
        if e.errno not in (errno.EADDRINUSE, errno.EACCES, 10048, 10013):  # 100xx: the Windows equivalents
            raise
        raise RuntimeError(f'Cannot listen on port {args.port}: another program is using it. '
                           f'Try --port {args.port + 1}.') from None
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        pass
    except Exception as e:
        print('Error: ' + str(e), file=sys.stderr)
        raise SystemExit(1)
