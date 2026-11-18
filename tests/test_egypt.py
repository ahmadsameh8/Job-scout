import tempfile
import unittest
from pathlib import Path

from core import Store, analyze, now, relevant
from matching import job_markets


class EgyptScoutTests(unittest.TestCase):
    def test_us_restriction_overrides_global(self):
        a = analyze({'location': 'Remote worldwide', 'body': 'Applicants must be based in the United States.'}, {})
        self.assertEqual(a.get('eligibility'), 'Excluded')

    def test_emea_requires_confirmation(self):
        a = analyze({'location': 'Remote (EMEA)'}, {})
        self.assertEqual(a.get('eligibility'), 'Needs confirmation')

    def test_global_no_egypt_mention(self):
        a = analyze({'location': 'Remote, Global'}, {})
        self.assertEqual(a.get('eligibility'), 'Egypt eligible')

    def test_relevant_ai_and_unrelated_engineer(self):
        self.assertTrue(relevant({'location': 'Anywhere', 'title': 'AI Evaluations Engineer'}))
        self.assertFalse(relevant({'location': 'Remote', 'title': 'Backend Engineer', 'body': 'Payroll and payments'}))

    def test_regional_ai_role_keeps_egypt_eligibility_separate(self):
        job = dict(title='Forward Deployed Engineer', location='Vienna, Austria', verification='listed',
                   body='Build multimodal retrieval and RAG pipelines for enterprise users.')
        self.assertTrue(relevant(job))
        self.assertEqual(analyze(job, {})['eligibility'], 'Excluded')
        self.assertEqual(job_markets(job['location']), ['austria', 'europe'])
        self.assertFalse(relevant({**job, 'body': 'Deploy payroll products and payment integrations.'}))
        self.assertEqual(job_markets('Warszawa'), ['poland', 'europe'])
        self.assertEqual(job_markets('Toronto; US Remote'), ['canada', 'us'])

    def test_social_and_listing_merge_with_tracking(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'jobs.sqlite')
            try:
                listing = 'https://jobs.ashbyhq.com/example/123'
                post = dict(url='https://x.com/a/status/1', title='AI Engineer', company='Example',
                            official_url=listing, published=now(), location='Remote globally')
                uid, _ = store.save(post, 'manual_import', {})
                store.update(uid, 'applied', 'Sent through employer')
                store.save(dict(url=listing, title='AI Engineer', company='Example',
                                location='Remote US only', verification='listed'), 'ashby:example', {}, True)
                [job] = store.jobs()
                self.assertEqual((job['id'], job['status'], job['official_url']), (uid, 'applied', listing))
                self.assertEqual(len(job['sources']), 2)
                self.assertEqual(job['analysis']['eligibility'], 'Excluded')
                self.assertEqual(sum(v['applications'] for v in store.metrics().values()), 1)
            finally:
                store.close()

    def test_seed_round_stays_watch(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'jobs.sqlite')
            try:
                store.save(dict(url='https://example.com/seed', title='AI startup announces seed',
                                company='Example', queue='startup_watchlist', published=now(),
                                careers_url='https://example.com/careers'), 'funding:company', {})
                [job] = store.jobs()
                self.assertEqual(job['group'], 'Watch')
                self.assertEqual(job['queue'], 'startup_watchlist')
                self.assertFalse(job['urgent'])
                self.assertEqual(store.metrics(), {})
            finally:
                store.close()

    def test_remote_country_metadata_overrides_generic_global_copy(self):
        a = analyze({'location': 'United States (Remote); Canada (Remote); Remote',
                     'body': 'This role is remote and can be executed globally.'}, {})
        self.assertEqual(a['eligibility'], 'Excluded')

    def test_global_customers_are_not_hiring_evidence(self):
        a = analyze({'location': 'Remote', 'body': 'We help customers work from anywhere.'}, {})
        self.assertEqual(a['eligibility'], 'Needs confirmation')

    def test_attractive_full_time_job_stays_outside_unrelated_design(self):
        self.assertFalse(relevant({'title': 'Senior Product Designer', 'location': 'Remote, Global',
                                   'body': 'Build AI tooling for internal teams.'}))

    def test_exact_employer_title_and_location_can_merge(self):
        with tempfile.TemporaryDirectory() as tmp:
            with_store = Store(Path(tmp) / 'jobs.sqlite')
            try:
                role = dict(company='Example', title='ML Engineer', location='Remote worldwide')
                with_store.save(dict(role, url='https://x.com/a/status/5'), 'manual_import', {})
                with_store.save(dict(role, url='https://jobs.ashbyhq.com/example/1', verification='listed'),
                                'ashby:example', {}, True)
                self.assertEqual(len(with_store.jobs()), 1)
            finally:
                with_store.close()

    def test_only_fresh_strong_eligible_posts_alert(self):
        profile = {'skills':[{'name':'Python','terms':['Python'],'weight':45}]}
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 'jobs.sqlite')
            try:
                for index, published, location in [
                    (1, now(), 'Remote, Global'),
                    (2, None, 'Remote, Global'),
                    (3, now(), 'Remote, EMEA'),
                ]:
                    store.save(dict(url=f'https://x.com/a/status/{index}', title='AI Engineer',
                                    location=location, published=published, body='Python'),
                               'x:test', profile)
                store.publish_alerts()
                store.publish_alerts()
                [alert] = store.alerts()
                [job] = [job for job in store.jobs() if job['id'] == alert['job_id']]
                self.assertTrue(job['url'].endswith('/1'))
            finally:
                store.close()

    def test_worldwide_role_with_optional_offices(self):
        a = analyze({'location':'Poland; United Kingdom; United States; Remote',
                     'body':'This role is remote and can be executed globally. If you prefer, you can work from our offices.'}, {})
        self.assertEqual(a['eligibility'], 'Egypt eligible')
