import base64
import hmac
import json
import os
import threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from core import Store,export_csv

def serve(db,host='127.0.0.1',port=8765,collect_fn=None,profile=None):
    password=os.environ.get('SCOUT_PASSWORD','')
    if host not in ('127.0.0.1','localhost','::1') and len(password)<16:raise ValueError('Set SCOUT_PASSWORD (16+ characters) for a non-localhost bind')
    static=Path(__file__).parent/'static';busy=threading.Lock()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def auth(self):
            if not password:return True
            expected='Basic '+base64.b64encode(('scout:'+password).encode()).decode()
            if hmac.compare_digest(self.headers.get('Authorization',''),expected):return True
            self.send_response(401);self.send_header('WWW-Authenticate','Basic realm="Job Scout"');self.send_header('Content-Length','0');self.end_headers();return False
        def send(self,data,status=200,mime='application/json; charset=utf-8',headers=None):
            if not isinstance(data,(str,bytes)):data=json.dumps(data,ensure_ascii=False)
            if isinstance(data,str):data=data.encode()
            self.send_response(status)
            for k,v in {'Content-Type':mime,'Content-Length':str(len(data)),'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','X-Frame-Options':'DENY','Referrer-Policy':'no-referrer','Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'",**(headers or {})}.items():self.send_header(k,v)
            self.end_headers();self.wfile.write(data)
        def do_GET(self):
            path=urlsplit(self.path).path
            if path=='/healthz':return self.send({'ok':True})
            if not self.auth():return
            files={'/':('index.html','text/html'),'/app.js':('app.js','text/javascript'),'/style.css':('style.css','text/css'),
                   '/social-roles.json':('social-roles.json','application/json')}
            if path in files:
                name,mime=files[path];return self.send((static/name).read_bytes(),mime=mime+'; charset=utf-8')
            store=Store(db)
            try:
                if path=='/api/jobs':return self.send({'jobs':store.jobs()})
                if path=='/api/metrics':return self.send({'days':14,'sources':store.metrics()})
                if path=='/api/alerts':return self.send({'alerts':store.alerts()})
                if path=='/api/runs':
                    runs=[dict(r) for r in store.db.execute('SELECT * FROM runs ORDER BY id DESC LIMIT 10')]
                    for r in runs:r['summary']=json.loads(r['summary'])
                    return self.send({'runs':runs})
                if path=='/export.csv':return self.send('\ufeff'+export_csv(store.jobs()),mime='text/csv; charset=utf-8',headers={'Content-Disposition':'attachment; filename="scout-jobs.csv"'})
                return self.send({'error':'Not found'},404)
            finally:store.close()
        def do_POST(self):
            if not self.auth():return
            origin=self.headers.get('Origin')
            if self.headers.get('X-Scout-Request')!='1' or not self.headers.get('Content-Type','').startswith('application/json') or (origin and urlsplit(origin).netloc!=self.headers.get('Host')):return self.send({'error':'Cross-origin or invalid request'},403)
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=20000:raise ValueError('Invalid body size')
                data=json.loads(self.rfile.read(size))
                if not isinstance(data,dict):raise ValueError('JSON object required')
                path=urlsplit(self.path).path
                if path=='/api/collect' and collect_fn:
                    scope = data.get('scope')
                    if scope not in (None,'social'):
                        raise ValueError('Unknown collection scope')
                    if not busy.acquire(blocking=False):return self.send({'error':'Collection already active'},409)
                    def work():
                        try:collect_fn(scope)
                        except Exception:pass
                        finally:busy.release()
                    threading.Thread(target=work,daemon=True).start();return self.send({'queued':True},202)
                if path=='/api/intake':
                    if data.get('verification') or data.get('queue') not in (None,'fresh_hiring','startup_watchlist'):
                        raise ValueError('Choose a manual hiring post or funding announcement')
                    store=Store(db)
                    try:
                        uid,created=store.intake(data,profile or {})
                        store.publish_alerts()
                    finally:store.close()
                    return self.send({'id':uid,'created':created},201 if created else 200)
                if path=='/api/alerts':
                    store=Store(db)
                    try:
                        with store.db:
                            store.db.execute('UPDATE alerts SET seen=1 WHERE job_id=?',(data.get('id'),))
                    finally:store.close()
                    return self.send({'ok':True})
                if path=='/api/status':
                    store=Store(db)
                    try:
                        if not store.db.execute('SELECT 1 FROM jobs WHERE id=?',(data.get('id'),)).fetchone():return self.send({'error':'Not found'},404)
                        store.update(data['id'],data.get('status'),data.get('notes'))
                    finally:store.close()
                    return self.send({'ok':True})
                return self.send({'error':'Not found'},404)
            except (ValueError,TypeError) as e:return self.send({'error':str(e)},400)
    server=ThreadingHTTPServer((host,port),Handler)
    print(f'Dashboard: http://{host}:{server.server_port}',flush=True)
    try:server.serve_forever()
    finally:server.server_close()
