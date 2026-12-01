"""Focused collection: LinkedIn jobs, X posts and Google results only.

- LinkedIn: the public, logged-out job search (the same HTML LinkedIn serves to anyone who
  scrolls https://www.linkedin.com/jobs/search). No key needed. Kept to a few requests per refresh.
- Google: via Serper.dev (SERPER_API_KEY, free tier) or SerpApi. Google blocks direct scripted
  requests, so without a key this source is skipped and the dashboard says so.
- X: the X API (X_BEARER_TOKEN) when present, otherwise Google results restricted to x.com.
"""
import os
import re
import time
import urllib.error
import threading
import urllib.parse as U
from datetime import datetime, timedelta, timezone
from html import unescape
from html.parser import HTMLParser

from core import canonical, plain, required_years

LINKEDIN_DETAIL = 'https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/'
LINKEDIN_SEARCH = 'https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?'
PLATFORM_PREFIXES = {'linkedin_jobs:': 'LinkedIn', 'google:': 'Google', 'x:': 'X', 'x_google:': 'X'}
# Search engines (not aggregators): direct employer application pages only.
EMPLOYER_SITES = ('site:jobs.lever.co OR site:boards.greenhouse.io OR site:job-boards.greenhouse.io '
                  'OR site:jobs.ashbyhq.com OR site:apply.workable.com')


def platform_of(source):
    for prefix, name in PLATFORM_PREFIXES.items():
        if source.startswith(prefix):
            return name
    if source.startswith('linkedin'):
        return 'LinkedIn'
    if source.startswith('x_index:'):
        return 'X'
    return None


class LinkedInCards(HTMLParser):
    """Reads job cards from LinkedIn's public job-search HTML fragment."""
    FIELDS = {'base-search-card__title': 'title', 'base-search-card__subtitle': 'company',
              'job-search-card__location': 'location'}

    def __init__(self):
        super().__init__()
        self.jobs, self.current, self.field, self.depth = [], None, None, 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = (a.get('class') or '').split()
        if tag == 'div' and 'base-card' in classes:
            self.current = {}
            self.jobs.append(self.current)
        if self.current is None:
            return
        if tag == 'a' and 'base-card__full-link' in classes and a.get('href'):
            self.current['url'] = a['href']
        if tag == 'time' and a.get('datetime'):
            self.current['published'] = a['datetime']
        if 'data-entity-urn' in a and 'jobPosting' in a['data-entity-urn']:
            self.current['job_id'] = a['data-entity-urn'].rsplit(':', 1)[-1]
        for css, name in self.FIELDS.items():
            if css in classes:
                self.field = name

    def handle_endtag(self, tag):
        if tag in ('h3', 'h4', 'span', 'a') and self.field:
            self.field = None

    def handle_data(self, data):
        if self.current is not None and self.field and data.strip():
            text = ' '.join(data.split())
            self.current[self.field] = (self.current.get(self.field, '') + ' ' + text).strip()


def linkedin_job_url(card):
    """Clean, stable link: https://www.linkedin.com/jobs/view/<id>/ (no tracking parameters)."""
    job_id = card.get('job_id') or (re.search(r'-(\d{6,})(?:\?|/|$)', card.get('url', '')) or [None, None])[1]
    if job_id:
        return f'https://www.linkedin.com/jobs/view/{job_id}/'
    return card.get('url', '').split('?')[0]


def _linkedin_get(http, url, retries=2):
    """LinkedIn answers 429 when requests come too fast: wait and try again a couple of times."""
    for attempt in range(retries + 1):
        try:
            return http.get(url, headers={'Accept-Language': 'en-US,en;q=0.9'})[0]
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == retries:
                raise
            time.sleep(15 * (attempt + 1))


class Budget:
    """Thread-safe counter shared by all LinkedIn searches in one refresh."""

    def __init__(self, n):
        self.n, self.lock = n, threading.Lock()

    def take(self):
        with self.lock:
            if self.n <= 0:
                return False
            self.n -= 1
            return True


def linkedin_details(http, job_id):
    """Full description and the 'Seniority level' of one public LinkedIn job page."""
    text = _linkedin_get(http, LINKEDIN_DETAIL + job_id)
    m = re.search(r'show-more-less-html__markup[^>]*>(.*?)</div>', text, re.S)
    level = re.search(r'Seniority level\s*</h3>\s*<span[^>]*>\s*([^<]+?)\s*<', text)
    return (plain(m[1]) if m else ''), (level[1] if level else '')


def linkedin_jobs(http, query, location='Worldwide', remote=False, days=7, pages=1, known=frozenset(), budget=None):
    """Public LinkedIn job search, newest first. New jobs get their full description (for experience checks)."""
    results = []
    for page in range(max(1, min(3, pages))):
        params = {'keywords': query, 'location': location, 'f_TPR': f'r{int(days) * 86400}',
                  'sortBy': 'DD', 'start': page * 10}
        if remote:
            params['f_WT'] = '2'
        text = _linkedin_get(http, LINKEDIN_SEARCH + U.urlencode(params))
        parser = LinkedInCards()
        parser.feed(text)
        cards = [c for c in parser.jobs if c.get('title') and (c.get('url') or c.get('job_id'))]
        for c in cards:
            url = linkedin_job_url(c)
            results.append(dict(
                url=url, apply_url=url, title=unescape(c['title']), company=unescape(c.get('company', '')),
                location=unescape(c.get('location', '')) + (' (Remote)' if remote and 'remote' not in c.get('location', '').lower() else ''),
                body=f"{c['title']} at {c.get('company', '')}. {c.get('location', '')}. Found on LinkedIn job search for “{query}” in {location}.",
                published=c.get('published'), verification='listed'))
            job_id = url.rstrip('/').rsplit('/', 1)[-1]
            if canonical(url) not in known and budget and budget.take():
                try:
                    description, level = linkedin_details(http, job_id)
                    if description:
                        results[-1]['body'] = description[:20000]
                    results[-1]['seniority'] = level
                except Exception:
                    pass  # Keep the card; the title-based rules still apply.
        if len(cards) < 10:
            break
    return results


# ---- Freshness and experience rules ------------------------------------------------------
TOO_SENIOR_TITLE = re.compile(r'\b(?:staff|principal|lead|head|director|manager|vp|vice president|chief|distinguished)\b', re.I)
SENIOR_TITLE = re.compile(r'\b(?:senior|sr\.?)(?=\s|/|$)', re.I)


def post_date(url):
    """Exact time of a LinkedIn post or X post, decoded from its ID (both embed a millisecond timestamp)."""
    m = re.search(r'activity[-:](\d{15,})', url or '')
    if m:
        return datetime.fromtimestamp((int(m[1]) >> 22) / 1000, timezone.utc)
    m = re.search(r'(?:x|twitter)\.com/[^/]+/status/(\d{15,})', url or '')
    if m:
        return datetime.fromtimestamp(((int(m[1]) >> 22) + 1288834974657) / 1000, timezone.utc)
    return None


def age_days(item, reference=None):
    """Days between posting and `reference` (default now); None when the date is unknown."""
    posted = post_date(item.get('url'))
    if not posted and item.get('published'):
        try:
            posted = datetime.fromisoformat(str(item['published']).replace('Z', '+00:00'))
        except ValueError:
            posted = None
    if not posted:
        return None
    if posted.tzinfo is None:
        posted = posted.replace(tzinfo=timezone.utc)
    ref = reference or datetime.now(timezone.utc)
    if isinstance(ref, str):
        ref = datetime.fromisoformat(ref)
    return (ref - posted) / timedelta(days=1)


def experience_years(item):
    lines = [s.strip() for s in re.split(r'[\n.!?•|]+', (item.get('title') or '') + '\n' + (item.get('body') or '')) if s.strip()]
    return required_years(lines)


def rejection(item, max_age_days=7, max_years=4, reference=None):
    """Why a job breaks the freshness / experience rules, or None when it is fine."""
    age = age_days(item, reference)
    if age is not None and age > max_age_days:
        return f'posted {age:.0f} days ago'
    title = item.get('title') or ''
    years = experience_years(item)
    if years is not None and years > max_years:
        return f'asks for {years}+ years'
    if TOO_SENIOR_TITLE.search(title) or item.get('seniority') in ('Director', 'Executive'):
        return 'senior title'
    if SENIOR_TITLE.search(title) and years is None:
        return 'senior title with no stated years'
    return None


def filtered(fn, max_age_days, max_years):
    """Wrap a source so it only returns jobs that pass `rejection`."""
    def run(*args):
        result = fn(*args)
        items, extra = (result if isinstance(result, tuple) else (result, None))
        kept = [i for i in items if not rejection(i, max_age_days, max_years)]
        return (kept, extra) if isinstance(result, tuple) else kept
    return run


def google_provider():
    for name, variable in (('serper', 'SERPER_API_KEY'), ('serpapi', 'SERPAPI_API_KEY'), ('brave', 'BRAVE_API_KEY')):
        if os.environ.get(variable):
            return name
    return None


def plan_focused(config, plan, store, http, search, x_search):
    """Add LinkedIn / Google / X tasks to `plan`. Returns a list of human-readable warnings."""
    warnings = []
    roles = config.get('roles') or ['AI engineer']
    age, years = config.get('max_age_days', 7), config.get('max_years', 4)
    linkedin_jobs_f = filtered(linkedin_jobs, age, years)
    search_f, x_search_f = filtered(search, age, years), filtered(x_search, age, years)
    known = {canonical(r[0]) for r in store.db.execute(
        "SELECT url FROM jobs WHERE url LIKE '%linkedin.com/jobs/view/%' "
        "UNION SELECT url FROM url_aliases WHERE url LIKE '%linkedin.com/jobs/view/%'")}
    budget = Budget(config.get('linkedin', {}).get('max_details', 40))

    li = config.get('linkedin', {})
    if li.get('enabled', True):
        for role in li.get('queries') or roles:
            for loc in li.get('locations') or [{'location': 'Worldwide', 'remote': True}]:
                name = f"linkedin_jobs:{role} @ {loc['location']}{' remote' if loc.get('remote') else ''}"
                plan.add(name, linkedin_jobs_f, (http, role, loc['location'], loc.get('remote', False),
                                                 min(li.get('days', 7), age), li.get('pages', 1), known, budget), social=True)

    provider = google_provider()
    google = config.get('google', {})
    if google.get('enabled', True):
        if provider:
            for role in google.get('queries') or roles:
                for template in google.get('templates') or []:
                    q = template.replace('{role}', role).replace('{employer_sites}', EMPLOYER_SITES)
                    plan.add('google:' + q, search_f, (http, provider, q), social=True)
        else:
            warnings.append('Google search is off: add a free SERPER_API_KEY (serper.dev) to turn it on.')

    x = config.get('x', {})
    if x.get('enabled', True):
        if os.environ.get('X_BEARER_TOKEN'):
            for role in x.get('queries') or roles:
                q = x.get('api_template', '"{role}" (hiring OR "join our team") -is:retweet lang:en').replace('{role}', role)
                plan.add('x:' + q, x_search_f, (http, q, x.get('max_results', 25)), social=True)
        elif provider:
            for role in x.get('queries') or roles:
                q = x.get('google_template', 'site:x.com "{role}" hiring').replace('{role}', role)
                plan.add('x_google:' + q, search_f, (http, provider, q), social=True)
        else:
            warnings.append('X search is off: it needs the same free SERPER_API_KEY (or an X API token).')
    return warnings


# ---- Tidy Google / X results for display ---------------------------------------------------
# Search results only carry a page title and a snippet, e.g. "Reeba Saini's Post" + "Hiring: AI/ML
# Engineer Location: Remote ...". These helpers pull a readable role, company and location out.
ATS_SLUG = re.compile(r'^https?://(?:job-boards\.|boards\.)?(?:greenhouse\.io|jobs\.lever\.co|jobs\.ashbyhq\.com|'
                      r'apply\.workable\.com)/([^/?#]+)', re.I)
ROLE_WORD = r'(?:Engineer|Scientist|Developer|Researcher|Architect|Specialist)'
ROLE = re.compile(r"(?:(?:Senior|Sr\.?|Junior|Jr\.?|Mid/Senior|Mid-Level|Staff|Lead|Principal|Advanced|Founding|Applied)\s+)*"
                  r"(?:[A-Z][\w/&+.-]*\s+){0,4}" + ROLE_WORD + r"(?:\s*\([^)]{1,40}\))?")
JUNK_TITLE = re.compile(r"(?:'s?'? Post\b|^Post$|posted this|^Posted\b|^\$|^Jobspresso$|- hiring$)", re.I)
POSTER = re.compile(r"^(.{2,40}?)(?:'s?'? Post\b| posted this)", re.I)
HIRER = re.compile(r"(?:^|[.!|:]\s*)((?:The\s+)?[A-Z][\w.&'-]*(?:\s+[A-Z][\w.&'-]*){0,3})\s+(?:is|are)\s+(?:now\s+)?(?:hiring|seeking|looking for)", re.M)
HIRER_CAPS = re.compile(r"\b([A-Z][A-Z0-9.&'-]+(?:\s+[A-Z][A-Z0-9.&'-]+){0,2})\s+IS\s+HIRING\b")
LABELLED_COMPANY = re.compile(r'\bCompany:\s*([^•|\n.]{2,40})')
DASH_HIRING = re.compile(r'^([A-Z][\w.&-]*(?:\s+[A-Z][\w.&-]*){0,2})\s+-\s+hiring$', re.I)
AT_COMPANY = re.compile(r'\bat\s+([A-Z][\w.&-]*(?:\s+[A-Z][\w.&-]*){0,2})\s*$')
LOCATION = re.compile(r'\bLocation(?:s)?[:.]\s*([^|•\n.]{2,45})')
STOP_LOCATION = re.compile(r'\s+(?:Duration|Employment|Experience|Rate|Salary|Compensation|Work Type|Required)\b.*', re.I)


def _key(text):
    return re.sub(r'[^a-z0-9]', '', text.lower())


def _company_from_slug(slug, text):
    """`monsterenergy` + "About Monster Energy" -> "Monster Energy"; else a tidied slug."""
    want = _key(slug)
    words = re.findall(r"[A-Za-z0-9][\w.&'-]*", text[:400])
    for n in (4, 3, 2, 1):
        for i in range(len(words) - n + 1):
            phrase = ' '.join(words[i:i + n])
            k = _key(phrase)
            if len(k) >= 3 and (k == want or (want.startswith(k) and len(k) >= len(want) - 4)) and phrase[0].isupper():
                return phrase
    stem = re.sub(r'(?:inc|llc|hq|jobs|careers)$', '', want) or want
    return stem[:1].upper() + stem[1:]


def _role(text):
    for pattern in (r'(?:Title|Hiring|hiring for|hiring a|hiring an|Position|Role)\s*[:|-]?\s*(' + ROLE.pattern + ')',
                    r'(' + ROLE.pattern + ')'):
        m = re.search(pattern, text)
        if m:
            role = ' '.join(m[1].split())
            return re.sub(r'^(?:We|WE|Remote|REMOTE|Now|NOW|Is|A|An)\s+', '', role)
    return None


def tidy_result(title, company, location, body, url):
    """Readable (title, company, location) for a search-engine result. Leaves good data alone."""
    title, company, location, body = (title or '').strip(), (company or '').strip(), (location or '').strip(), body or ''
    on_x = re.match(r'^(.{2,40}?) on (?:X|Twitter):\s*["“]?\s*(.*)$', title)
    if on_x:  # 'Hire Nxt on X: "TERNUVO AI IS HIRING! AI Engineer ...' -> poster + the post's text
        title, body = '', on_x[2] + '\n' + body
        company = company or ''
        poster_name = on_x[1]
    else:
        poster_name = None
    slug = ATS_SLUG.match(url or '')
    if not company and slug:
        company = _company_from_slug(slug[1], title + ' ' + body)
    if not company:
        m = (LABELLED_COMPANY.search(body) or HIRER_CAPS.search(body) or DASH_HIRING.search(title) or HIRER.search(body)
             or HIRER.search(title) or AT_COMPANY.search(title))
        if m and not re.match(r'(?:We|I|My team|Our team|Who|WE)\b', m[1]):
            company = m[1].strip()
            if company.isupper() and len(company) > 3:
                company = ' '.join(w if len(w) <= 3 else w.capitalize() for w in company.split())
    poster = POSTER.search(title)
    poster_text = poster[1].strip() if poster else poster_name
    if not title or JUNK_TITLE.search(title) or not re.search(ROLE_WORD, title, re.I):
        title = _role(body) or _role(title) or title
    else:
        title = re.sub(r'^(?:Job Application for|We.re Hiring:?|HIRING:?|Hiring:?)\s+', '', title, flags=re.I)
        title = re.sub(r"^.{2,40}?'s Post - ", '', title)
        if company:
            esc = re.escape(company)
            title = re.sub(rf'\s+at\s+{esc}$|\s*[-|–]\s*(?:About\s+)?{esc}.*$|^{esc}\s*[-|–]\s*', '', title, flags=re.I)
        title = re.sub(r'\s*\|\s*[^|]*$', '', title) if title.count('|') == 1 else title
        if title.count('(') > title.count(')'):
            title += ')'
    if not company and poster_text and not JUNK_TITLE.search(poster_text + 'x'):
        company = 'Shared by ' + poster_text
    if not location:
        m = LOCATION.search(body)
        if m:
            location = STOP_LOCATION.sub('', m[1]).strip(' ,;-')
            if len(location) > 30 and ' (' in location:
                location = location.split(' (')[0] + ' (' + location.split(' (')[1].split(' /')[0].split(',')[0] + ')'
        elif re.search(r'\b(?:worldwide|work from anywhere|remote global|globally)\b', body, re.I):
            location = 'Remote (worldwide)'
        elif re.search(r'\bremote\b', body + ' ' + title, re.I):
            location = 'Remote'
    if not title and on_x:
        title = re.sub(r'\s*(?:\.\.\.|…)\s*$', '', on_x[2]).strip(' "”') or 'Hiring post'
    if title.isupper() and len(title) > 12:
        title = ' '.join(w if w in ('AI', 'ML', 'LLM', 'NLP', 'RAG') else w.capitalize() for w in title.split())
    return title[:140], company.strip(' .,;:-')[:60], location[:60]
