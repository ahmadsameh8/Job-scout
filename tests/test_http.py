"""Local integration checks with a real server; no external network requests."""
import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from core import Store

class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.db=Path(cls.tmp.name)/'test.sqlite'
        store=Store(cls.db);cls.uid,_=store.save(dict(url='https://example.com/job',title='QA AI Engineer',location='Toronto',body='Python RAG',company='Test',verification='listed'),'fixture',{});store.close()
        sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1];sock.close()
        cls.base=f'http://127.0.0.1:{port}';cls.password='test-password-long-enough'
        cls.auth='Basic '+base64.b64encode(('scout:'+cls.password).encode()).decode()
        cls.client=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        cls.process=subprocess.Popen([sys.executable,str(Path(__file__).resolve().parents[1]/'scout.py'),'--db',str(cls.db),'serve','--port',str(port)],env={**os.environ,'SCOUT_PASSWORD':cls.password},stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        for _ in range(80):
            try:
                with cls.client.open(cls.base+'/healthz',timeout=.5) as r:
                    if r.status==200:break
            except urllib.error.URLError:time.sleep(.05)
        else:
            cls.process.terminate();raise RuntimeError('Test dashboard did not start')
    @classmethod
    def tearDownClass(cls):
        cls.process.terminate();cls.process.wait(timeout=10);cls.process.stderr.close();cls.tmp.cleanup()
    def request(self,path,data=None,headers=None):
        h={'Authorization':self.auth,**(headers or {})}
        if data is not None:h.update({'Content-Type':'application/json','X-Scout-Request':'1'})
        request=urllib.request.Request(self.base+path,data=json.dumps(data).encode() if data is not None else None,headers=h)
        return self.client.open(request,timeout=3)
    def test_authentication(self):
        with self.assertRaises(urllib.error.HTTPError) as e:self.client.open(self.base+'/api/jobs')
        self.assertEqual(e.exception.code,401)
    def test_static_and_json_endpoints(self):
        for path in ['/','/app.js','/style.css','/api/jobs','/api/runs','/api/dashboard','/export.csv']:
            with self.request(path) as r:self.assertEqual(r.status,200);self.assertTrue(r.read());self.assertIn("frame-ancestors 'none'",r.headers['Content-Security-Policy'])
    def test_application_notes_persist(self):
        with self.request('/api/status',{'id':self.uid,'status':'applied','notes':'Contacted founder'}) as r:self.assertEqual(r.status,200)
        with self.request('/api/jobs') as r:j=json.load(r)['jobs'][0]
        self.assertEqual(j['status'],'applied');self.assertEqual(j['notes'],'Contacted founder')
        self.assertTrue(j.get('applied_at'), 'The tracker should expose the recorded application date')
        with self.request('/api/status',{'id':self.uid,'status':'rejected'}) as r:self.assertEqual(r.status,200)
        with self.request('/api/jobs') as r:rejected=json.load(r)['jobs'][0]
        self.assertEqual(rejected['applied_at'],j['applied_at'])
    def test_dashboard_combines_payload(self):
        with self.request('/api/dashboard') as r:data=json.load(r)
        self.assertEqual({'board','jobs','runs','alerts','metrics','collection'},set(data))
        self.assertEqual(data['metrics']['days'],14)
        self.assertFalse(data['collection']['active'])
    def test_cross_site_rejected(self):
        with self.assertRaises(urllib.error.HTTPError) as e:self.request('/api/status',{'id':self.uid},headers={'Origin':'https://evil.example'})
        self.assertEqual(e.exception.code,403)
    def test_invalid_status_rejected(self):
        with self.assertRaises(urllib.error.HTTPError) as e:self.request('/api/status',{'id':self.uid,'status':'bogus'})
        self.assertEqual(e.exception.code,400)
    def test_no_path_traversal(self):
        with self.assertRaises(urllib.error.HTTPError) as e:self.request('/../../config.json')
        self.assertEqual(e.exception.code,404)

if __name__=='__main__':unittest.main()
