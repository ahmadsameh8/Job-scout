"""Tests for the rule cache, URL alias table, Himalayas source, index provider choice and error reporting."""
import json
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import core
from core import Store, derive
from scout import Collector
from sources import collect, find_official_link, himalayas, hn_hiring, jobicy, remoteok, remotive, search, search_provider, weworkremotely

PROFILE = {'target_max_years': 3, 'skills': [{'name': 'Python', 'terms': ['Python'], 'weight': 8}]}
NOW = int(time.time())


def himalayas_job(title, restrictions, **kw):
    return {'title': title, 'companyName': 'Acme', 'guid': f'https://himalayas.app/companies/acme/jobs/{title.lower().replace(" ", "-")}',
            'applicationLink': 'https://acme.example/apply', 'locationRestrictions': restrictions,
            'employmentType': 'Full Time', 'pubDate': str(NOW - 3600), 'expiryDate': str(NOW + 86400 * 30),
            'description': '<p>Build LLM and RAG systems in Python for our AI platform.</p>', **kw}


class FakeHimalayas:
    def __init__(self, jobs):
        self.jobs, self.urls = jobs, []

    def json(self, url, headers=None):
        self.urls.append(url)
        return {'jobs': self.jobs}


class HimalayasTests(unittest.TestCase):
    def test_location_restrictions_become_eligibility_evidence(self):
        http = FakeHimalayas([
            himalayas_job('AI Engineer', []),
            himalayas_job('LLM Engineer', ['Germany', 'Egypt', 'France']),
            himalayas_job('ML Engineer', ['United States']),
            himalayas_job('NLP Engineer', [], expiryDate=str(NOW - 60)),
        ])
        items = himalayas(http, 'machine learning', 'Egypt', pages=3)
        self.assertEqual(len(http.urls), 1, 'A short page ends pagination')
        self.assertIn('country=Egypt', http.urls[0])
        self.assertEqual([i['title'] for i in items], ['AI Engineer', 'LLM Engineer', 'ML Engineer'])
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / 'jobs.sqlite')
            try:
                for i in items:
                    store.save(i, 'himalayas:machine learning', PROFILE)
                groups = {j['title']: (j['analysis']['eligibility'], j['discovered_via']) for j in store.jobs()}
            finally:
                store.close()
        self.assertEqual(groups['AI Engineer'], ('Egypt eligible', 'Himalayas remote board'))
        self.assertEqual(groups['LLM Engineer'][0], 'Egypt eligible')
        self.assertEqual(groups['ML Engineer'][0], 'Excluded')


class ProviderTests(unittest.TestCase):
    def test_auto_without_keys_skips_broken_public_index(self):
        class NoNetwork:
            def get(self, url, **kw):
                raise AssertionError('No index request expected: ' + url)
        config = json.loads((Path(__file__).resolve().parents[1] / 'config.json').read_text())
        config = {'search': config['search'], 'x': config['x']}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'X_BEARER_TOKEN': '', 'BRAVE_API_KEY': '', 'SERPER_API_KEY': '', 'SERPAPI_API_KEY': ''}):
            self.assertIsNone(search_provider(config['search']))
            report = collect(config, Path(tmp) / 'jobs.sqlite', NoNetwork())
        self.assertEqual(report['social_queries'], 0)
        self.assertIn('BRAVE_API_KEY', report['social_warning'])

    def test_auto_prefers_brave_with_key(self):
        with patch.dict(os.environ, {'BRAVE_API_KEY': 'k'}):
            self.assertEqual(search_provider({'provider': 'auto'}), 'brave')
        self.assertEqual(search_provider({'provider': 'bing_rss'}), 'bing_rss')


class RuleCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'jobs.sqlite'
        self.store = Store(self.path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def save(self, **kw):
        item = dict(url='https://example.com/jobs/1', title='AI Engineer', company='Acme', location='Remote, Worldwide',
                    body='Build LLM systems in Python.', verification='listed', **kw)
        return self.store.save(item, 'ashby:acme', PROFILE, True)[0]

    def test_cache_matches_fresh_computation_and_is_reused(self):
        self.save()
        first = self.store.jobs()[0]
        cached = self.store.db.execute('SELECT COUNT(*) FROM derived').fetchone()[0]
        self.assertEqual(cached, 1)
        with patch('core.derive', side_effect=AssertionError('cache miss')):
            again = self.store.jobs()[0]
        self.assertEqual(first['analysis']['eligibility'], again['analysis']['eligibility'])
        self.assertEqual(derive(first)['eligibility'], first['analysis']['eligibility'])

    def test_changed_inputs_recompute(self):
        self.save()
        self.assertEqual(self.store.jobs()[0]['group'], 'Apply today')
        self.save(**{'hiring_policy': 'Must be based in the United States.'})
        self.assertEqual(self.store.jobs()[0]['group'], 'Excluded')

    def test_rules_version_change_recomputes(self):
        self.save()
        self.store.jobs()
        with patch.object(core, 'RULES_VERSION', 'changed'), patch('core.derive', wraps=core.derive) as spy:
            self.store.jobs()
        self.assertEqual(spy.call_count, 1)

    def test_legacy_url_aliases_migrate(self):
        uid = self.save()
        self.store.db.execute('DELETE FROM url_aliases')
        self.store.db.execute("INSERT INTO settings VALUES ('url:https://old.example/post', ?)", (uid,))
        self.store.db.commit()
        self.store.close()
        self.store = Store(self.path)
        self.assertEqual(self.store.lookup('https://old.example/post'), uid)
        self.assertIsNone(self.store.db.execute("SELECT 1 FROM settings WHERE key LIKE 'url:%'").fetchone())


class CollectorTests(unittest.TestCase):
    def test_failure_is_recorded_for_dashboard(self):
        collector = Collector({}, '/nonexistent/db')
        with patch('scout.collect', side_effect=RuntimeError('Another collector is active')):
            with self.assertRaises(RuntimeError):
                collector()
        status = collector.status()
        self.assertFalse(status['active'])
        self.assertIn('Another collector is active', status['error'])
        self.assertTrue(status['finished'])


if __name__ == '__main__':
    unittest.main()


class RoutedHTTP:
    def __init__(self, routes):
        self.routes = routes

    def json(self, url, headers=None):
        return next(v for k, v in self.routes.items() if k in url)


class JobBoardTests(unittest.TestCase):
    def test_remotive_and_remoteok_map_to_listed_remote_jobs(self):
        items = remotive(RoutedHTTP({'remotive.com': {'jobs': [
            {'url': 'https://remotive.com/j/1', 'title': 'ML Engineer', 'company_name': 'Acme',
             'candidate_required_location': 'Worldwide', 'description': '<p>Python LLM work</p>',
             'publication_date': '2026-11-17T10:00:00', 'job_type': 'full_time'},
            {'title': 'No URL'}]}}), 'ml')
        self.assertEqual([(i['title'], i['location'], i['verification']) for i in items],
                         [('ML Engineer', 'Remote; Worldwide', 'listed')])
        items = remoteok(RoutedHTTP({'remoteok.com': [
            {'legal': 'API terms'},
            {'url': 'https://remoteok.com/j/2', 'position': 'AI Engineer', 'company': 'Beta', 'location': '',
             'description': 'LLM', 'date': '2026-11-17T10:00:00+00:00'}]}), 'ai')
        self.assertEqual([(i['title'], i['location']) for i in items], [('AI Engineer', 'Remote')])

    def test_hn_hiring_keeps_only_top_level_comments_of_latest_thread(self):
        http = RoutedHTTP({
            'author_whoishiring': {'hits': [
                {'objectID': '1', 'title': 'Ask HN: Who wants to be hired? (November 2026)'},
                {'objectID': '2', 'title': 'Ask HN: Who is hiring? (November 2026)'}]},
            'story_2': {'hits': [
                {'objectID': '10', 'parent_id': 2, 'created_at': '2026-11-17T10:00:00Z',
                 'comment_text': 'Acme | ML Engineer | Remote (Worldwide) | Seed<p>Build LLM tools'},
                {'objectID': '11', 'parent_id': 10, 'comment_text': 'A reply, not a job'}]}})
        items = hn_hiring(http, 'LLM')
        self.assertEqual([(i['company'], i['title'], i['location']) for i in items],
                         [('Acme', 'ML Engineer', 'Remote (Worldwide)')])
        self.assertTrue(items[0]['url'].endswith('item?id=10'))


class GoogleProviderTests(unittest.TestCase):
    def test_auto_picks_serper_then_serpapi_without_brave(self):
        with patch.dict(os.environ, {'BRAVE_API_KEY': '', 'SERPER_API_KEY': 'k', 'SERPAPI_API_KEY': 'k2'}):
            self.assertEqual(search_provider({'provider': 'auto'}), 'serper')
        with patch.dict(os.environ, {'BRAVE_API_KEY': '', 'SERPER_API_KEY': '', 'SERPAPI_API_KEY': 'k2'}):
            self.assertEqual(search_provider({'provider': 'auto'}), 'serpapi')

    def test_serper_posts_key_in_header_and_filters_to_site(self):
        calls = []

        class Http:
            def json(self, url, headers=None, body=None):
                calls.append((url, headers, body))
                return {'organic': [{'link': 'https://www.linkedin.com/jobs/view/1', 'title': 'ML Engineer', 'snippet': 'x'},
                                    {'link': 'https://example.com/other', 'title': 'Noise', 'snippet': 'y'}]}
        with patch.dict(os.environ, {'SERPER_API_KEY': 'secret'}):
            items = search(Http(), 'serper', 'site:linkedin.com/jobs/view "ML"')
        self.assertEqual([i['url'] for i in items], ['https://www.linkedin.com/jobs/view/1'])
        self.assertEqual(calls[0][1], {'X-API-KEY': 'secret'})
        self.assertEqual(calls[0][2]['q'], 'site:linkedin.com/jobs/view "ML"')


class FakeNode:
    def __init__(self, text='', attrs=None, children=None):
        self.text, self.attrs, self.children = text, attrs or {}, children or {}

    def inner_text(self):
        return self.text

    def get_attribute(self, name):
        return self.attrs.get(name)

    def query_selector(self, selector):
        return self.children.get(selector)


class FakePage:
    def __init__(self, pages):
        self.pages, self.url, self.visited, self.waited, self.body = pages, '', [], 0, ''

    def goto(self, url, **kw):
        self.url = url
        self.visited.append(url)

    def wait_for_timeout(self, ms):
        self.waited += ms

    def query_selector_all(self, selector):
        return self.pages.get(self.url, []) if selector == 'li.card' else []

    def inner_text(self, selector):
        return self.body

    def bring_to_front(self):
        pass


def job_card(title, href):
    return FakeNode(children={'.t': FakeNode(title), '.c': FakeNode('Acme'), '.l': FakeNode('Remote'),
                              'a': FakeNode(attrs={'href': href}), 'time': FakeNode(attrs={'datetime': '2026-11-17'})})


SITE = {'name': 'Board', 'url': 'https://board.example/jobs?q={q}', 'card': 'li.card',
        'fields': {'title': '.t', 'company': '.c', 'location': '.l', 'link': 'a', 'date': 'time'}}


class BrowserScanTests(unittest.TestCase):
    def opener(self, page):
        from contextlib import contextmanager

        @contextmanager
        def open_page(profile_dir, channel, executable_path=None):
            yield page
        return open_page

    def test_parses_cards_dedupes_and_strips_tracking_query(self):
        import browser_scan
        card = job_card('ML Engineer', '/jobs/1?trk=abc')
        page = FakePage({'https://board.example/jobs?q=ml': [card], 'https://board.example/jobs?q=ai': [card]})
        settings = {'sites': [SITE], 'queries': ['ml', 'ai'], 'seconds_between_pages': [0, 0]}
        items = browser_scan.scan(settings, '/unused', self.opener(page))
        self.assertEqual([(i['url'], i['title'], i['company']) for i in items],
                         [('https://board.example/jobs/1', 'ML Engineer', 'Acme')])
        self.assertEqual(len(page.visited), 2)

    def test_blocked_site_is_skipped_and_reported_not_bypassed(self):
        import browser_scan
        page = FakePage({})
        page.body = 'Please verify you are human'
        settings = {'sites': [SITE], 'queries': ['ml'], 'pause_seconds': 0, 'seconds_between_pages': [0, 0]}
        with self.assertRaisesRegex(ValueError, 'needs you'):
            browser_scan.scan(settings, '/unused', self.opener(page))
        self.assertEqual(len(page.visited), 1, 'No retries or workarounds after a block')
        self.assertEqual(page.waited, 1500, 'Pause 0 skips without waiting for a person')

    def test_person_solving_the_check_lets_the_scan_continue(self):
        import browser_scan
        page = FakePage({})
        page.body = 'captcha'
        original = page.wait_for_timeout

        def solve_after_wait(ms):
            original(ms)
            page.pages['https://board.example/jobs?q=ml'] = [job_card('NLP Engineer', '/jobs/2')]
        page.wait_for_timeout = solve_after_wait
        settings = {'sites': [SITE], 'queries': ['ml'], 'pause_seconds': 10, 'seconds_between_pages': [0, 0]}
        items = browser_scan.scan(settings, '/unused', self.opener(page))
        self.assertEqual([i['title'] for i in items], ['NLP Engineer'])

    def test_scan_is_planned_only_for_a_browser_refresh(self):
        from sources import plan_tasks
        config = {'browser_scan': {'sites': [SITE], 'queries': ['ml']}, 'search': {'enabled': False}, 'x': {'enabled': False}}
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d) / 'jobs.sqlite')
            try:
                scheduled, _ = plan_tasks(config, store, None, None, [])
                clicked, _ = plan_tasks(config, store, None, None, [], browser=True)
            finally:
                store.close()
        self.assertNotIn('browser:scan', [t[0] for t in scheduled])
        self.assertIn('browser:scan', [t[0] for t in clicked])

    def test_collector_and_dashboard_pass_the_browser_flag(self):
        with patch('scout.collect', return_value={'ok': True}) as mocked:
            collector = Collector({}, '/db')
            with patch('builtins.print'):
                collector()
                collector(browser=True)
        self.assertFalse(mocked.call_args_list[0].kwargs['browser'])
        self.assertTrue(mocked.call_args_list[1].kwargs['browser'])


class MoreBoardTests(unittest.TestCase):
    def test_jobicy_maps_region_and_job_type(self):
        items = jobicy(RoutedHTTP({'jobicy.com': {'jobs': [
            {'url': 'https://jobicy.com/jobs/1', 'jobTitle': 'AI Engineer', 'companyName': 'Acme', 'jobGeo': 'Worldwide',
             'jobType': ['Full-Time'], 'jobDescription': '<p>LLM</p>', 'pubDate': '2026-11-18T04:00:00+00:00'},
            {'jobTitle': 'No url'}]}}), 'ai')
        self.assertEqual([(i['title'], i['location'], i['employment_type']) for i in items],
                         [('AI Engineer', 'Remote; Worldwide', 'Full-Time')])

    def test_weworkremotely_splits_company_and_reads_region(self):
        xml = """<rss><channel><item><title>Acme: ML Engineer</title><region>Anywhere in the World</region>
        <pubDate>Mon, 26 Oct 2026 07:31:27 +0000</pubDate><link>https://weworkremotely.com/remote-jobs/acme-ml</link>
        <description>&lt;p&gt;Python&lt;/p&gt;</description></item>
        <item><title>No link</title></item></channel></rss>"""

        class Http:
            def get(self, url, **kw):
                return xml, url
        items = weworkremotely(Http(), 'remote-programming-jobs')
        self.assertEqual([(i['company'], i['title'], i['location']) for i in items],
                         [('Acme', 'ML Engineer', 'Remote; Anywhere in the World')])
        self.assertTrue(items[0]['published'].startswith('2026-10-26'))


class FindOfficialLinkTests(unittest.TestCase):
    def test_malformed_url_in_a_post_does_not_break_link_detection(self):
        body = 'See http://[broken and https://jobs.ashbyhq.com/acme/1b9f3c3e-aaaa-bbbb-cccc-1234567890ab'
        self.assertIsNone(find_official_link({'body': 'Apply at http://[oops'}))
        find_official_link({'body': body})  # must not raise
