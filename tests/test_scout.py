import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import re
from core import Store,analyze,canonical,relevant,export_csv,CANADA
from matching import job_markets
from sources import HTTP,board,collect,collection_lock,page,parse_rss,search,x_search

PROFILE={'target_max_years':3,'skills':[{'name':'Python','terms':['Python'],'weight':8},{'name':'RAG','terms':['RAG','retrieval'],'weight':12}]}
def item(**kw):return dict(url='https://example.com/job/1',title='AI Engineer',location='Toronto, Canada',company='Test',body='Python RAG. Visa sponsorship is not available.',verification='listed',**kw)

class EvidenceTests(unittest.TestCase):
    def test_no_is_not_support(self):
        a=analyze(item(),PROFILE);self.assertEqual(a['support'],'not_supported');self.assertTrue(a['evidence'])
    def test_question_is_not_support(self):
        a=analyze({'body':'Do you require visa sponsorship? Relocation support may be available.'},PROFILE);self.assertEqual(a['support'],'unknown')
    def test_explicit_support_and_conflict(self):
        self.assertEqual(analyze({'body':'We offer visa sponsorship.'},PROFILE)['support'],'stated_support')
        self.assertEqual(analyze({'body':'Visa sponsorship is available. We do not sponsor visas.'},PROFILE)['support'],'conflicting')
    def test_can_is_not_canada(self):self.assertFalse(CANADA.search('You can work on AI in California'))
    def test_employer_boilerplate_not_canadian_location(self):
        job = dict(title='AI Engineer', body='We have offices in Canada.', location='San Francisco', verification='listed')
        self.assertTrue(relevant(job))
        self.assertEqual(job_markets(job['location']), ['us'])
        self.assertEqual(analyze(job, {})['eligibility'], 'Excluded')
    def test_french_experience_and_deferred_pay(self):
        a=analyze({'title':'Senior AI Engineer','body':'7+ years of experience required. Fluent in English and French. Fully deferred cash comp.'},PROFILE)
        self.assertEqual(a['years'],7);self.assertEqual(len(a['flags']),3)
    def test_french_optional_is_not_requirement(self):self.assertEqual(analyze({'body':'French is a plus. English is mandatory.'},PROFILE)['flags'],[])
    def test_funded_msc_separate_from_funded_company(self):
        self.assertEqual(analyze({'title':'Professor recruiting','body':'I am recruiting MSc students in NLP.'},PROFILE)['track'],'funded_study')
        self.assertEqual(analyze({'title':'AI Engineer','body':'Our funded startup prefers an MSc.'},PROFILE)['track'],'job')
    def test_score_explainable_and_bounded(self):
        a=analyze(item(),PROFILE);self.assertEqual(a['matched'],['Python','RAG']);self.assertTrue(0<=a['fit']<=100)

class IdentityTests(unittest.TestCase):
    def test_tracking_removed_job_ids_preserved(self):
        self.assertEqual(canonical('https://www.example.com/jobs/?gh_jid=123&utm_source=x'),'https://example.com/jobs?gh_jid=123')
        self.assertNotEqual(canonical('https://example.com/?gh_jid=123'),canonical('https://example.com/?gh_jid=124'))
    def test_cross_platform_x_and_linkedin_activity(self):
        self.assertEqual(canonical('https://twitter.com/a/status/123?s=20'),canonical('https://x.com/b/status/123'))
        self.assertEqual(canonical('https://ca.linkedin.com/posts/joe_hiring-activity-123-abc'),canonical('https://linkedin.com/feed/update/urn:li:activity:123/'))
    def test_unsafe_urls(self):
        for url in ['javascript:alert(1)','https://user:pass@example.com','http://localhost/a','http://127.0.0.1/a','http://169.254.169.254/a']:
            with self.assertRaises(ValueError):HTTP({}).validate(url)
    def test_csv_formula_escaped(self):
        with tempfile.TemporaryDirectory() as d:
            s=Store(Path(d)/'test.sqlite');i=item();i['title']='=cmd()';s.save(i,'test',PROFILE)
            self.assertIn("'=cmd()",export_csv(s.jobs()));s.close()

class StorageTests(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'jobs.sqlite';self.s=Store(self.path)
    def tearDown(self):self.s.close();self.tmp.cleanup()
    def test_refresh_keeps_status_notes_and_stronger_evidence(self):
        uid,fresh=self.s.save(item(),'ashby:test',PROFILE,True);self.assertTrue(fresh);self.s.update(uid,'applied','Founder contacted')
        weaker=item();weaker.update(url=weaker['url']+'?utm_source=x',body='Visa sponsorship is available.',verification='snippet')
        self.s.save(weaker,'search',PROFILE);j=self.s.jobs()[0]
        self.assertEqual(len(self.s.jobs()),1);self.assertEqual(j['status'],'applied');self.assertEqual(j['notes'],'Founder contacted');self.assertEqual(j['analysis']['support'],'not_supported');self.assertEqual(len(j['sources']),2)
    def test_missing_twice_and_reopening(self):
        uid,_=self.s.save(item(),'ashby:test',PROFILE,True);self.s.reconcile('ashby:test',[]);self.assertEqual(self.s.jobs()[0]['verification'],'listed')
        self.s.reconcile('ashby:test',[]);self.assertEqual(self.s.jobs()[0]['verification'],'not_listed')
        self.s.save(item(),'ashby:test',PROFILE,True);self.assertEqual(self.s.jobs()[0]['verification'],'listed')
    def test_failed_source_does_not_close_jobs(self):
        self.s.save(item(),'ashby:test',PROFILE,True)
        class Fail:
            def json(self,*a):raise TimeoutError()
        r=collect({'boards':[{'type':'ashby','board':'test','company':'Test'}],'search':{'enabled':False}},self.path,Fail())
        self.assertEqual(r['failed'],1);self.assertEqual(self.s.jobs()[0]['verification'],'listed')
    def test_concurrent_collector_lock(self):
        with collection_lock(self.path):
            with self.assertRaises(RuntimeError):
                with collection_lock(self.path):pass
    def test_invalid_workflow_status(self):
        uid,_=self.s.save(item(),'test',PROFILE)
        with self.assertRaises(ValueError):self.s.update(uid,'invalid')

class AdapterTests(unittest.TestCase):
    def test_default_collection_queries_linkedin_and_x_public_indexes_without_token(self):
        class PublicIndex:
            def get(self,url):
                self.assert_index(url)
                if 'site%3Ax.com' in url:
                    post = 'https://x.com/example/status/123'
                elif 'site%3Atwitter.com' in url:
                    post = 'https://twitter.com/example/status/123'
                elif 'site%3Alinkedin.com%2Fposts' in url:
                    post = 'https://linkedin.com/posts/example-activity-123'
                else:
                    post = 'https://linkedin.com/jobs/view/123'
                return (f'<rss><channel><item><title>AI Engineer</title><link>{post}</link>'
                        '<description>Hiring an AI Engineer for worldwide remote work.</description></item></channel></rss>',url)

            @staticmethod
            def assert_index(url):
                if not url.startswith('https://www.bing.com/search?'):
                    raise AssertionError('The public index needs no direct social fetch')

        config = json.loads((Path(__file__).resolve().parents[1]/'config.json').read_text())
        config = {name:config[name] for name in ('search','x')}
        config['search'] = {**config['search'], 'provider': 'bing_rss'}  # opt-in public index
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'X_BEARER_TOKEN':'','BRAVE_API_KEY': '', 'SERPER_API_KEY': '', 'SERPAPI_API_KEY': ''}):
            path = Path(tmp)/'jobs.sqlite'
            report = collect(config,path,PublicIndex())
            self.assertEqual(report['social_platforms']['LinkedIn']['kept'],3)
            self.assertEqual(report['social_platforms']['X']['kept'],3)
            store = Store(path)
            try:
                self.assertEqual({job['discovered_via'] for job in store.jobs()},
                                 {'LinkedIn public index','X public index'})
            finally:
                store.close()

    def test_on_demand_social_search_runs_all_social_queries_and_skips_employer_boards(self):
        class Index:
            def __init__(self):
                self.queries = []

            def get(self,url):
                if not url.startswith('https://www.bing.com/search?'):
                    raise AssertionError(f'Unexpected source: {url}')
                self.queries.append(parse_qs(urlsplit(url).query)['q'][0])
                return '<rss><channel></channel></rss>',url

        config = json.loads((Path(__file__).resolve().parents[1]/'config.json').read_text())
        roles_path = Path(__file__).resolve().parents[1]/'static'/'social-roles.json'
        roles = {title for group in json.loads(roles_path.read_text()).values() for title in group}
        config['focused'] = False  # legacy all-sources mode
        config['search'] = {**config['search'], 'provider': 'bing_rss'}  # opt-in public index
        index = Index()
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'X_BEARER_TOKEN':'','BRAVE_API_KEY': '', 'SERPER_API_KEY': '', 'SERPAPI_API_KEY': ''}):
            report = collect(config,Path(tmp)/'jobs.sqlite',index,only='social')
        for site in ('linkedin.com/jobs/view', 'linkedin.com/posts', 'x.com'):
            queries = [query for query in index.queries if query.startswith('site:' + site + ' ')]
            self.assertCountEqual([re.findall(r'"([^"]+)"', query)[0] for query in queries], roles)
        self.assertEqual(report['ok'],report['social_queries'])
        self.assertEqual(report['failed'],0)

    def test_x_api_runs_every_title_on_demand_and_rotates_scheduled_queries(self):
        config = json.loads((Path(__file__).resolve().parents[1]/'config.json').read_text())
        config = {'x': config['x'], 'workers': 1}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'X_BEARER_TOKEN': 'test'}), patch('sources.x_search', return_value=[]) as search:
            path = Path(tmp)/'jobs.sqlite'
            for _ in range(2):
                collect(config, path)
            scheduled = [call.args[1] for call in search.call_args_list]
            self.assertEqual(len(scheduled), 4)
            self.assertEqual(len(set(scheduled)), 4)
            search.reset_mock()
            collect(config, path, only='social')
            manual = [call.args[1] for call in search.call_args_list]
            self.assertEqual(len(manual), len(set(manual)))
            self.assertTrue(set(scheduled).issubset(manual))
            self.assertTrue(any(query.startswith('"NLP Engineer" ') for query in manual))

    def test_on_demand_search_moves_previous_posts_to_history(self):
        old_url = 'https://linkedin.com/jobs/view/123'
        new_url = 'https://linkedin.com/jobs/view/456'
        official = 'https://example.com/jobs/ai-engineer'
        class Index:
            def get(self,url):
                items = ''.join(f'<item><title>AI Engineer</title><link>{post}</link>'
                                '<description>Hiring an AI Engineer for worldwide remote work.</description></item>'
                                for post in (old_url,new_url))
                return '<rss><channel>'+items+'</channel></rss>',url

        config = {'search':{'provider':'bing_rss','queries':['site:linkedin.com/jobs/view remote AI engineer']},'x':{'enabled':False}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'jobs.sqlite'
            store = Store(path)
            store.save(dict(url=old_url,official_url=official,title='AI Engineer',company='Example'),'linkedin:manual',{})
            store.save(dict(url=official,title='AI Engineer',company='Example',location='Remote Worldwide',verification='listed'),'board',{})
            store.close()
            report = collect(config,path,Index(),only='social')
            self.assertEqual(report.get('posts_archived'),1)
            store = Store(path)
            try:
                jobs = {job['url']:job for job in store.jobs()}
                self.assertEqual(jobs[official]['queues'],['verified_openings','old_posts'])
                self.assertEqual(jobs[new_url]['queues'],['fresh_hiring'])
                self.assertEqual(jobs[official]['posts'][0]['url'],old_url)
            finally:
                store.close()

    def test_failed_search_keeps_fresh_posts_and_empty_success_moves_them(self):
        class Index:
            def get(self,url):
                if self.offline:
                    raise TimeoutError()
                return '<rss><channel></channel></rss>',url

        index = Index()
        config = {'search':{'provider':'bing_rss','queries':['site:linkedin.com/jobs/view remote AI engineer']},'x':{'enabled':False}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'jobs.sqlite'
            store = Store(path)
            try:
                store.save(dict(url='https://linkedin.com/jobs/view/123',title='AI Engineer'),'linkedin:manual',{})
                index.offline = True
                self.assertEqual(collect(config,path,index,only='social')['posts_archived'],0)
                self.assertEqual(store.jobs()[0]['queues'],['fresh_hiring'])
                index.offline = False
                self.assertEqual(collect(config,path,index,only='social')['posts_archived'],1)
                self.assertEqual(store.jobs()[0]['queues'],['old_posts'])
            finally:
                store.close()

    def test_rss_date_unverified(self):
        i=parse_rss('<rss><channel><item><title>Hiring</title><link>https://x.com/a/status/4</link><description>Toronto Python</description><pubDate>today</pubDate></item></channel></rss>')[0]
        self.assertNotIn('published',i);self.assertEqual(i['verification'],'snippet')
    def test_ashby_country_and_unlisted(self):
        class H:
            def json(self,url):return {'jobs':[{'title':'AI Engineer','jobUrl':'https://example.com/1','location':'Remote','address':{'postalAddress':{'addressCountry':'CAN'}},'descriptionPlain':'Python RAG'},{'title':'Secret','isListed':False}]}
        items=board(H(),{'type':'ashby','board':'test','company':'Test'});self.assertEqual(len(items),1);self.assertIn('Canada',items[0]['location'])
    def test_greenhouse_html_extraction(self):
        class H:
            def json(self,url):return {'jobs':[{'absolute_url':'https://example.com/1','title':'AI Engineer','location':{'name':'Toronto'},'content':'&lt;p&gt;Python RAG&lt;/p&gt;'}]}
        i=board(H(),{'type':'greenhouse','board':'test','company':'Test'})[0];self.assertEqual(i['body'],'Python RAG')
    def test_lever_additional_terms(self):
        class H:
            def json(self,url):return [{'hostedUrl':'https://example.com/1','text':'ML Engineer','categories':{'location':'Canada'},'descriptionPlain':'Python','lists':[{'text':'Requirements','content':'<p>RAG</p>'}],'additionalPlain':'Visa sponsorship is not available.'}]
        i=board(H(),{'type':'lever','board':'test','company':'Test'})[0];self.assertIn('sponsorship',i['body']);self.assertIn('RAG',i['body'])
    def test_page_boundary_avoids_other_roles_pay(self):
        class H:
            def get(self,url,**kwargs):return ('<h1>Careers</h1><h2>AI Engineer</h2><p>Toronto Python RAG opportunity building systems with our engineering team and researchers.</p><h2>Sales</h2><p>Equity-only unpaid.</p>',url)
        i=page(H(),{'url':'https://example.com/careers','title':'AI Engineer','start_text':'AI Engineer','end_text':'Sales'})[0];self.assertNotIn('unpaid',i['body']);self.assertEqual(i['verification'],'snippet')
    def test_search_enforces_site_filter(self):
        class H:
            def get(self,url):return ('<rss><channel><item><title>Hiring AI Canada</title><link>https://evil-linkedin.com/posts/foo</link></item><item><title>Hiring AI Canada</title><link>https://ca.linkedin.com/posts/foo</link></item></channel></rss>',url)
        rows=search(H(),'bing_rss','site:linkedin.com/posts Canada AI');self.assertEqual(len(rows),1);self.assertIn('ca.linkedin.com',rows[0]['url'])
    def test_missing_x_key_no_network(self):
        with patch.dict(os.environ,{'X_BEARER_TOKEN':''}):
            with self.assertRaises(ValueError):x_search(None,'hiring')
    def test_query_rotation_and_dedup(self):
        class H:
            def get(self,url):return ('<rss><channel><item><title>AI Engineer Toronto</title><link>https://linkedin.com/posts/a-activity-123-x</link><description>Python RAG hiring Canada</description></item></channel></rss>',url)
        with tempfile.TemporaryDirectory() as d:
            db=Path(d)/'test.sqlite';config={'profile':PROFILE,'search':{'provider':'bing_rss','queries_per_run':1,'queries':['site:linkedin.com/posts Toronto AI','site:linkedin.com/posts Canada AI']}}
            self.assertEqual(collect(config,db,H())['new'],1);s=Store(db);self.assertEqual(s.setting('search_cursor'),'1');uid=s.jobs()[0]['id'];s.update(uid,'shortlisted');s.close()
            self.assertEqual(collect(config,db,H())['new'],0);s=Store(db);self.assertEqual(s.jobs()[0]['status'],'shortlisted');s.close()

if __name__=='__main__':unittest.main()
