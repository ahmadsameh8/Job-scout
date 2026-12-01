import os
import time
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import Store, now
from focus_sources import LinkedInCards, linkedin_jobs, platform_of, post_date, rejection, tidy_result
from sources import collect
from web import build_board

CARD = '''<li><div class="base-card base-search-card" data-entity-urn="urn:li:jobPosting:4494798688">
<a class="base-card__full-link" href="https://eg.linkedin.com/jobs/view/ai-engineer-at-areeb-4494798688?position=1&refId=abc&trackingId=xyz"></a>
<h3 class="base-search-card__title">  AI Engineer  </h3>
<h4 class="base-search-card__subtitle"><a href="#">Areeb Technology</a></h4>
<span class="job-search-card__location">Cairo, Egypt</span>
<time class="job-search-card__listdate" datetime="%s">1 day ago</time></div></li>'''


class FakeHTTP:
    def __init__(self, pages):
        self.pages, self.urls = pages, []

    def get(self, url, headers=None, robots=False, data=None):
        self.urls.append(url)
        return self.pages.get('linkedin', ''), url


class FocusedTests(unittest.TestCase):
    def test_linkedin_card_parses_to_clean_link(self):
        parser = LinkedInCards()
        parser.feed(CARD % '2026-11-25')
        self.assertEqual(parser.jobs[0]['title'], 'AI Engineer')
        self.assertEqual(parser.jobs[0]['company'], 'Areeb Technology')
        http = FakeHTTP({'linkedin': CARD % '2026-11-25'})
        job = linkedin_jobs(http, 'AI engineer', 'Egypt')[0]
        self.assertEqual(job['url'], 'https://www.linkedin.com/jobs/view/4494798688/')
        self.assertEqual(job['location'], 'Cairo, Egypt')

    def test_tidy_search_results(self):
        self.assertEqual(tidy_result("Remote job's' Post", '', '', 'Remote job opportunity: Future is hiring a Applied AI '
                                     'Engineer. Salary: $215K, Remote locations: United States', 'https://linkedin.com/feed/update/1'),
                         ('Applied AI Engineer', 'Future', 'Remote'))
        self.assertEqual(tidy_result('Job Application for Senior AI Engineer at Osano', '', '', 'A fully remote company.',
                                     'https://job-boards.greenhouse.io/osano/jobs/5482136008'),
                         ('Senior AI Engineer', 'Osano', 'Remote'))
        self.assertEqual(tidy_result('AI Data Engineer - About Monster Energy', '', '', 'Certified data engineer.',
                                     'https://job-boards.greenhouse.io/monsterenergy/jobs/1')[:2],
                         ('AI Data Engineer', 'Monster Energy'))
        self.assertEqual(tidy_result("Reeba Saini's Post", '', '', 'Hiring: AI/ML Engineer Location: Remote Rate: $50/hr',
                                     'https://linkedin.com/feed/update/2'),
                         ('AI/ML Engineer', 'Shared by Reeba Saini', 'Remote'))

    def test_post_dates_decoded_from_ids(self):
        self.assertEqual(post_date('https://linkedin.com/feed/update/urn:li:activity:7528618533786693632').date().isoformat(), '2026-11-18')
        self.assertEqual(post_date('https://x.com/i/status/2119810488628285703').date().isoformat(), '2026-11-09')
        self.assertIsNone(post_date('https://job-boards.greenhouse.io/osano/jobs/5482136008'))

    def test_freshness_and_experience_rules(self):
        ref = '2026-11-29T12:00:00+00:00'
        ok = {'url': 'https://www.linkedin.com/jobs/view/1/', 'title': 'AI Engineer', 'published': '2026-11-25',
              'body': 'You have 4 years of experience with Python.'}
        self.assertIsNone(rejection(ok, reference=ref))
        self.assertIn('days ago', rejection({**ok, 'published': '2026-11-10'}, reference=ref))
        self.assertIn('days ago', rejection({'url': 'https://x.com/i/status/2119810488628285703', 'title': 'Post'}, reference=ref))
        self.assertIn('5+', rejection({**ok, 'body': 'Experience: 5+ years in ML.'}, reference=ref))
        self.assertIsNone(rejection({**ok, 'body': '3-5 years of experience.'}, reference=ref))
        self.assertEqual(rejection({**ok, 'title': 'Staff ML Engineer'}, reference=ref), 'senior title')
        self.assertIsNone(rejection({**ok, 'title': 'Senior AI Engineer', 'body': '3+ years of experience'}, reference=ref))
        self.assertIsNotNone(rejection({**ok, 'title': 'Senior AI Engineer', 'body': 'Build agents.'}, reference=ref))

    def test_platform_names(self):
        self.assertEqual(platform_of('linkedin_jobs:AI @ Egypt'), 'LinkedIn')
        self.assertEqual(platform_of('google:"AI"'), 'Google')
        self.assertEqual(platform_of('x_google:site:x.com'), 'X')
        self.assertIsNone(platform_of('jobicy:ai'))

    def test_focused_collect_without_keys_runs_linkedin_only_and_warns(self):
        today = now()[:10]
        config = {'focused': True, 'roles': ['AI engineer'],
                  'linkedin': {'locations': [{'location': 'Egypt'}]}, 'host_delays': {}}
        http = FakeHTTP({'linkedin': CARD % today})
        env = {k: '' for k in ('SERPER_API_KEY', 'SERPAPI_API_KEY', 'BRAVE_API_KEY', 'X_BEARER_TOKEN')}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, env):
            report = collect(config, Path(tmp) / 'jobs.sqlite', http)
        self.assertEqual([s['source'] for s in report['sources']], ['linkedin_jobs:AI engineer @ Egypt'])
        self.assertEqual(report['new'], 1)
        self.assertEqual(report['platforms']['LinkedIn']['new'], 1)
        self.assertIn('SERPER_API_KEY', report['social_warning'])

    def test_refresh_moves_previous_jobs_to_old_and_applied_has_own_tab(self):
        today = now()[:10]
        config = {'focused': True, 'roles': ['AI engineer'],
                  'linkedin': {'locations': [{'location': 'Egypt'}]}, 'host_delays': {}}
        env = {k: '' for k in ('SERPER_API_KEY', 'SERPAPI_API_KEY', 'BRAVE_API_KEY', 'X_BEARER_TOKEN')}
        second = (CARD % today).replace('4494798688', '4494909146').replace('AI Engineer', 'Junior AI Engineer')
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, env):
            db = Path(tmp) / 'jobs.sqlite'
            collect(config, db, FakeHTTP({'linkedin': CARD % today}))
            store = Store(db)
            board = build_board(store, store.jobs())
            self.assertEqual([j['title'] for j in board['new']], ['AI Engineer'])
            time.sleep(1.1)  # timestamps have one-second precision
            store.set_setting('new_since', now())  # what clicking Refresh does
            store.close()
            time.sleep(1.1)
            collect(config, db, FakeHTTP({'linkedin': (CARD % today) + second}))
            store = Store(db)
            board = build_board(store, store.jobs())
            self.assertEqual([j['title'] for j in board['new']], ['Junior AI Engineer'])
            self.assertEqual([j['title'] for j in board['old']], ['AI Engineer'])
            store.update(board['old'][0]['id'], 'applied')
            board = build_board(store, store.jobs())
            self.assertEqual(board['old'], [])
            self.assertEqual([j['title'] for j in board['applied']], ['AI Engineer'])
            store.close()


if __name__ == '__main__':
    unittest.main()
