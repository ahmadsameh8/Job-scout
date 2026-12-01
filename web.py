"""Local dashboard server: static files plus a small JSON API over the SQLite store."""
import base64
import hmac
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from core import Store, export_csv, now
from focus_sources import platform_of, post_date, rejection, tidy_result

STATIC = Path(__file__).parent / 'static'
STATIC_FILES = {
    '/': ('index.html', 'text/html'),
    '/app.js': ('app.js', 'text/javascript'),
    '/style.css': ('style.css', 'text/css'),
    '/social-roles.json': ('social-roles.json', 'application/json'),
}
SECURITY_HEADERS = {
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
    'X-Frame-Options': 'DENY',
    'Referrer-Policy': 'no-referrer',
    'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                               "frame-ancestors 'none'; base-uri 'none'",
}
MAX_BODY = 20_000


def database_fingerprint(db):
    """Cheap change detector: SQLite writes touch the main file or its WAL."""
    parts = []
    for suffix in ('', '-wal'):
        try:
            stat = os.stat(str(db) + suffix)
            parts.append((stat.st_mtime_ns, stat.st_size))
        except FileNotFoundError:
            parts.append(None)
    return tuple(parts)


class DashboardCache:
    """Reuse the computed job list while the database is unchanged (the page polls every 20 s)."""

    def __init__(self, db, limits=None):
        self.db = db
        self.limits = limits or {}
        self.lock = threading.Lock()
        self.key = None
        self.value = None

    def get(self):
        with self.lock:
            key = database_fingerprint(self.db)
            if key != self.key or self.value is None:
                store = Store(self.db)
                try:
                    jobs = store.jobs()
                    runs = [dict(r) for r in store.db.execute('SELECT * FROM runs ORDER BY id DESC LIMIT 10')]
                    for run in runs:
                        run['summary'] = json.loads(run['summary'])
                    self.value = {'board': build_board(store, jobs, **self.limits), 'jobs': jobs, 'runs': runs, 'alerts': store.alerts(jobs),
                                  'metrics': {'days': 14, 'sources': store.metrics(jobs=jobs)}}
                finally:
                    store.close()
                # Keyed on the state *before* the build, so a concurrent write is never missed.
                self.key = key
            return self.value


APPLIED = ('applied', 'replied', 'interview', 'rejected')


def board_job(j):
    platforms = sorted({p for p in (platform_of(s['source']) for s in j['sources']) if p})
    link = j.get('apply_url') or j.get('official_url') or j['url']
    title, company, location = j['title'], j['company'], j['location']
    if ('Google' in platforms or 'X' in platforms) and 'LinkedIn' not in platforms or not company:
        title, company, location = tidy_result(title, company, location, j.get('body'), j['url'])
    return {'id': j['id'], 'title': title or 'Untitled role', 'company': company, 'location': location,
            'url': link, 'platforms': platforms or ['Other'],
            'published': j['published'] or (post_date(j['url']) and post_date(j['url']).isoformat()), 'first_seen': j['first_seen'],
            'status': j['status'], 'applied_at': j.get('applied_at'), 'fit': j['fit'],
            'eligibility': j['analysis'].get('eligibility')}


def build_board(store, jobs, focused=True, max_age_days=7, max_years=4):
    """Three lists: New (first seen since the last Refresh click), Old, and Applied."""
    since = store.setting('new_since', '')
    if not since:
        row = store.db.execute('SELECT started FROM runs WHERE finished IS NOT NULL ORDER BY id DESC LIMIT 1').fetchone()
        since = row[0] if row else ''
    new, old, applied = [], [], []
    for j in jobs:
        if j['status'] in APPLIED:
            applied.append(board_job(j))
            continue
        if j['status'] == 'archived' or j['analysis'].get('eligibility') == 'Excluded':
            continue
        if rejection(j, max_age_days, max_years, reference=j['first_seen']):
            continue  # already old when found, or asks for too much experience
        card = board_job(j)
        if focused and card['platforms'] == ['Other'] and not any(s['source'] in ('manual_import', 'linkedin:manual') for s in j['sources']):
            continue  # Leads from the old aggregator sources are no longer shown.
        (new if j['first_seen'] >= since else old).append(card)
    # Jobs open to Egypt first, then newest posting first.
    new.sort(key=lambda c: (c['eligibility'] == 'Egypt eligible', c['published'] or '', c['fit']), reverse=True)
    old.sort(key=lambda c: c['first_seen'], reverse=True)
    applied.sort(key=lambda c: c['applied_at'] or c['first_seen'], reverse=True)
    return {'since': since, 'new': new, 'old': old[:400], 'old_total': len(old), 'applied': applied}


def serve(db, host='127.0.0.1', port=8765, collect_fn=None, profile=None, collection_status=None, limits=None,
          on_ready=None):
    password = os.environ.get('SCOUT_PASSWORD', '')
    if host not in ('127.0.0.1', 'localhost', '::1') and len(password) < 16:
        raise ValueError('Set SCOUT_PASSWORD (16+ characters) for a non-localhost bind')
    busy = threading.Lock()
    cache = DashboardCache(db, limits)
    expected_auth = 'Basic ' + base64.b64encode(('scout:' + password).encode()).decode()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def handle(self):
            try:
                super().handle()
            except (BrokenPipeError, ConnectionResetError):
                pass  # The browser closed the tab or navigated away mid-response.

        def authorized(self):
            if not password or hmac.compare_digest(self.headers.get('Authorization', ''), expected_auth):
                return True
            self.send_response(401)
            self.send_header('WWW-Authenticate', 'Basic realm="Job Scout"')
            self.send_header('Content-Length', '0')
            self.end_headers()
            return False

        def send(self, data, status=200, mime='application/json; charset=utf-8', headers=None):
            if not isinstance(data, (str, bytes)):
                data = json.dumps(data, ensure_ascii=False)
            if isinstance(data, str):
                data = data.encode()
            self.send_response(status)
            for key, value in {'Content-Type': mime, 'Content-Length': str(len(data)),
                               **SECURITY_HEADERS, **(headers or {})}.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(data)

        def collection(self):
            status = dict(collection_status() if collection_status else {})
            status['active'] = status.get('active') or busy.locked()
            return status

        # ---- GET -------------------------------------------------------
        def do_GET(self):
            path = urlsplit(self.path).path
            if path == '/healthz':
                return self.send({'ok': True})
            if not self.authorized():
                return
            if path in STATIC_FILES:
                name, mime = STATIC_FILES[path]
                return self.send((STATIC / name).read_bytes(), mime=mime + '; charset=utf-8')
            if path == '/api/dashboard':
                return self.send({**cache.get(), 'collection': self.collection()})
            if path == '/api/board':
                value = cache.get()
                last = value['runs'][0] if value['runs'] else None
                return self.send({**value['board'], 'collection': self.collection(),
                                  'last_run': last and {'started': last['started'], 'finished': last['finished'],
                                                        'new': last['summary'].get('new', 0),
                                                        'platforms': last['summary'].get('platforms', {}),
                                                        'warning': last['summary'].get('social_warning', '')}})
            if path == '/api/jobs':
                return self.send({'jobs': cache.get()['jobs']})
            if path == '/api/metrics':
                return self.send(cache.get()['metrics'])
            if path == '/api/alerts':
                return self.send({'alerts': cache.get()['alerts']})
            if path == '/api/runs':
                return self.send({'runs': cache.get()['runs']})
            if path == '/export.csv':
                return self.send('﻿' + export_csv(cache.get()['jobs']), mime='text/csv; charset=utf-8',
                                 headers={'Content-Disposition': 'attachment; filename="scout-jobs.csv"'})
            return self.send({'error': 'Not found'}, 404)

        # ---- POST ------------------------------------------------------
        def read_json(self):
            origin = self.headers.get('Origin')
            if (self.headers.get('X-Scout-Request') != '1'
                    or not self.headers.get('Content-Type', '').startswith('application/json')
                    or (origin and urlsplit(origin).netloc != self.headers.get('Host'))):
                raise PermissionError('Cross-origin or invalid request')
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= MAX_BODY:
                raise ValueError('Invalid body size')
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError('JSON object required')
            return data

        def do_POST(self):
            if not self.authorized():
                return
            try:
                data = self.read_json()
                route = {
                    '/api/collect': self.post_collect,
                    '/api/intake': self.post_intake,
                    '/api/alerts': self.post_alert_seen,
                    '/api/status': self.post_status,
                }.get(urlsplit(self.path).path)
                if not route:
                    return self.send({'error': 'Not found'}, 404)
                return route(data)
            except PermissionError as e:
                return self.send({'error': str(e)}, 403)
            except (ValueError, TypeError) as e:
                return self.send({'error': str(e)}, 400)

        def post_collect(self, data):
            if not collect_fn:
                return self.send({'error': 'Collection is not available in serve mode'}, 404)
            scope = data.get('scope')
            if scope not in (None, 'social'):
                raise ValueError('Unknown collection scope')
            if not busy.acquire(blocking=False):
                return self.send({'error': 'Collection already active'}, 409)

            store = Store(db)
            try:
                store.set_setting('new_since', now())  # everything found before this click moves to Old
            finally:
                store.close()

            def work():
                try:
                    collect_fn(scope, browser=False)
                except Exception:
                    pass  # collect_fn records the error in collection_status for the dashboard.
                finally:
                    busy.release()
            threading.Thread(target=work, daemon=True).start()
            return self.send({'queued': True}, 202)

        def post_intake(self, data):
            if data.get('verification') or data.get('queue') not in (None, 'fresh_hiring', 'startup_watchlist'):
                raise ValueError('Choose a manual hiring post or funding announcement')
            store = Store(db)
            try:
                uid, created = store.intake(data, profile or {})
                store.publish_alerts()
            finally:
                store.close()
            return self.send({'id': uid, 'created': created}, 201 if created else 200)

        def post_alert_seen(self, data):
            store = Store(db)
            try:
                with store.db:
                    store.db.execute('UPDATE alerts SET seen=1 WHERE job_id=?', (data.get('id'),))
            finally:
                store.close()
            return self.send({'ok': True})

        def post_status(self, data):
            store = Store(db)
            try:
                if not store.db.execute('SELECT 1 FROM jobs WHERE id=?', (data.get('id'),)).fetchone():
                    return self.send({'error': 'Not found'}, 404)
                store.update(data['id'], data.get('status'), data.get('notes'))
            finally:
                store.close()
            return self.send({'ok': True})

    server = ThreadingHTTPServer((host, port), Handler)
    print(f'Dashboard: http://{host}:{server.server_port}', flush=True)
    if on_ready:
        on_ready(server.server_port)
    try:
        server.serve_forever()
    finally:
        server.server_close()
