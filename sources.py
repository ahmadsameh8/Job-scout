"""Read-only, bounded source adapters. No cookies or logged-in scraping."""
import concurrent.futures
import contextlib
import ipaddress
import json
import ssl
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.parse as U
import urllib.request as R
import browser_scan
import focus_sources
import urllib.robotparser
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from core import Store,analyze,canonical,plain,queue_for,relevant,now
from matching import CORE, FRESH, HIRING, SEED, VERIFIED, WATCH, lines, recent, timestamp

AGENT='JobScout/2.0 (personal low-volume job discovery)'
SOCIAL_HOSTS = ('linkedin.com', 'x.com', 'twitter.com')
API_HOSTS = {'www.bing.com', 'api.ashbyhq.com', 'boards-api.greenhouse.io', 'api.lever.co', 'api.eu.lever.co',
             'api.x.com', 'api.search.brave.com', 'himalayas.app', 'remotive.com', 'remoteok.com',
             'hn.algolia.com', 'google.serper.dev', 'serpapi.com', 'jobicy.com',
             'weworkremotely.com'}


def is_social_host(host):
    return any(host == h or host.endswith('.' + h) for h in SOCIAL_HOSTS)


class HTTP:
    """Polite, bounded HTTP client: public hosts only, per-host delay, size cap, optional robots.txt."""

    def __init__(self, config):
        self.timeout = config.get('http_timeout', 10)
        self.max_response = max(5_000_000, min(20_000_000, config.get('max_response_bytes', 10_000_000)))
        self.delay = config.get('per_host_delay', 1)
        self.host_delays = config.get('host_delays', {})
        self.last = {}
        self.robot = {}
        self.lock = threading.Lock()
        # Hosts that may be reachable only through a proxy (DNS fails locally but the proxy resolves them).
        self.proxy_hosts = set(API_HOSTS)
        for s in config.get('pages', []) + config.get('rss_feeds', []) + config.get('funding_feeds', []):
            h = U.urlsplit(s['url']).hostname
            if h:
                self.proxy_hosts.update({h, h.removeprefix('www.'), 'www.' + h.removeprefix('www.')})

    def validate(self, url):
        """Reject credentials, odd ports, social sites (except the X API) and private network targets."""
        p = U.urlsplit(url)
        h = p.hostname
        if p.scheme not in ('http', 'https') or not h or p.username or p.password or p.port not in (None, 80, 443):
            raise ValueError('Public HTTP(S) URLs only')
        linkedin_public_search = h == 'www.linkedin.com' and p.path.startswith('/jobs-guest/')
        if is_social_host(h) and h != 'api.x.com' and not linkedin_public_search:
            raise ValueError('Use the public index, API or manual intake for social posts')
        if h == 'localhost' or h.endswith(('.local', '.internal', '.localhost')):
            raise ValueError('Local network URLs are blocked')
        try:
            literal = ipaddress.ip_address(h)
        except ValueError:
            literal = None
        if literal and not literal.is_global:
            raise ValueError('Private IP addresses are blocked')
        try:
            addresses = socket.getaddrinfo(h, p.port or 443, type=socket.SOCK_STREAM)
            if any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
                raise ValueError('Private network target blocked')
        except socket.gaierror:
            if not (R.getproxies() and h in self.proxy_hosts):
                raise
        return p

    def allowed_by_robots(self, p, url):
        root = U.urlunsplit((p.scheme, p.netloc, '/robots.txt', '', ''))
        if root not in self.robot:
            rp = urllib.robotparser.RobotFileParser(root)
            try:
                rp.parse(self.get(root)[0].splitlines())
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise ValueError('robots.txt unavailable; page skipped') from None
                rp.parse([])
            self.robot[root] = rp
        return self.robot[root].can_fetch(AGENT, url)

    def wait_turn(self, host):
        with self.lock:
            pause = self.host_delays.get(host, self.delay) - (time.monotonic() - self.last.get(host, 0))
            if pause > 0:
                time.sleep(pause)
            self.last[host] = time.monotonic()

    def get(self, url, headers=None, robots=False, data=None):
        p = self.validate(url)
        if robots and not self.allowed_by_robots(p, url):
            raise ValueError('Disallowed by robots.txt')
        self.wait_turn(p.hostname)
        client = self

        class Redirect(R.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, hdrs, newurl):
                client.validate(newurl)
                if headers and U.urlsplit(newurl).netloc != p.netloc:
                    raise ValueError('Authenticated cross-origin redirect blocked')
                return super().redirect_request(req, fp, code, msg, hdrs, newurl)

        req = R.Request(url, data=data, headers={'User-Agent': AGENT, **(headers or {})})
        context = ssl.create_default_context()
        if not ssl.get_default_verify_paths().cafile and Path('/etc/ssl/cert.pem').is_file():
            context.load_verify_locations('/etc/ssl/cert.pem')
        with R.build_opener(Redirect(), R.HTTPSHandler(context=context)).open(req, timeout=self.timeout) as response:
            data = response.read(self.max_response + 1)
            if len(data) > self.max_response:
                raise ValueError('Response exceeds configured size limit')
            return data.decode(response.headers.get_content_charset() or 'utf-8', errors='replace'), response.geturl()

    def json(self, url, headers=None, body=None):
        """GET `url`, or POST `body` (a JSON-serialisable value) when given."""
        if body is None:
            return json.loads(self.get(url, headers)[0])
        return json.loads(self.get(url, {'Content-Type': 'application/json', **(headers or {})},
                                   data=json.dumps(body).encode())[0])


def board(http,spec):
    kind=spec['type']; slug=U.quote(spec['board'],safe=''); result=[]
    if kind=='ashby':
        data=http.json('https://api.ashbyhq.com/posting-api/job-board/'+slug+'?includeCompensation=true')
        if not isinstance(data.get('jobs'),list):raise ValueError('Incomplete Ashby response')
        for j in data['jobs']:
            if j.get('isListed') is False:continue
            locations=[j.get('location','')]+[s.get('location','') for s in j.get('secondaryLocations',[])]
            if j.get('isRemote') or j.get('workplaceType') == 'Remote':
                locations.append('Remote')
            if j.get('workplaceType') in ('Hybrid', 'OnSite'):
                locations.append(j['workplaceType'])
            for a in [j.get('address') or {}]+[s.get('address') or {} for s in j.get('secondaryLocations',[])]:
                code = (a.get('postalAddress',a) or {}).get('addressCountry')
                labels = {'CAN':'Canada','CA':'Canada','EG':'Egypt','EGY':'Egypt'}
                if code in labels or code in ('Canada','Egypt'):
                    locations.append(labels.get(code,code))
            result.append(dict(url=j['jobUrl'],title=j['title'],location='; '.join(filter(None,locations)),body=j.get('descriptionPlain') or plain(j.get('descriptionHtml','')),published=j.get('publishedAt'),apply_url=j.get('applyUrl'),
                               employment_type=j.get('employmentType'),workplace_type=j.get('workplaceType')))
    elif kind=='greenhouse':
        data=http.json('https://boards-api.greenhouse.io/v1/boards/'+slug+'/jobs?content=true')
        if not isinstance(data.get('jobs'),list):raise ValueError('Incomplete Greenhouse response')
        result=[dict(url=j['absolute_url'],title=j['title'],location=j.get('location',{}).get('name',''),body=plain(j.get('content',''))) for j in data['jobs']]
    elif kind=='lever':
        skip=0;host='api.eu.lever.co' if spec.get('region')=='eu' else 'api.lever.co'
        while True:
            data=http.json(f'https://{host}/v0/postings/{slug}?mode=json&limit=100&skip={skip}')
            if not isinstance(data,list):raise ValueError('Incomplete Lever response')
            for j in data:
                body=j.get('descriptionPlain') or plain(j.get('description',''))
                body+='\n'+'\n'.join(s.get('text','')+'\n'+plain(s.get('content','')) for s in j.get('lists',[]))
                body+='\n'+(j.get('additionalPlain') or plain(j.get('additional','')))
                categories = j.get('categories', {})
                locations = categories.get('allLocations') or [categories.get('location')]
                result.append(dict(url=j['hostedUrl'],title=j['text'],location='; '.join(filter(None,[*locations,j.get('workplaceType')])),
                                   body=body, apply_url=j.get('applyUrl'),employment_type=categories.get('commitment')))
            if len(data)<100:break
            skip+=100
            if skip>=10000:raise ValueError('Pagination cap; reconciliation skipped')
    else:raise ValueError('Unknown board type')
    for j in result:
        j.update(company=spec['company'],verification='listed', hiring_policy=spec.get('hiring_policy',''))
        if spec.get('funding_url'):
            j['funding_url'] = spec['funding_url']
    return result

def parse_rss(text, source_dates=False):
    root=ET.fromstring(text); ns='{http://www.w3.org/2005/Atom}';result=[]
    for entry in root.findall('.//item')+root.findall(ns+'entry'):
        def get(*tags):
            for tag in tags:
                e=entry.find(tag)
                if e is not None:return (e.text or e.attrib.get('href','')).strip()
            return ''
        url=get('link',ns+'link');p=U.urlsplit(url)
        if p.hostname in ('google.com','www.google.com') and p.path=='/url':url=U.parse_qs(p.query).get('url',U.parse_qs(p.query).get('q',[url]))[0]
        if not url.startswith(('http://','https://')):continue
        raw = get('description',ns+'content',ns+'summary')
        item = dict(url=url,title=plain(get('title',ns+'title')),body=plain(raw),verification='snippet')
        if source_dates:
            published = get('pubDate',ns+'published')
            dt = timestamp(published)
            if published and not dt:
                try: dt = parsedate_to_datetime(published)
                except (ValueError,TypeError): pass
            item['published'] = dt.isoformat() if dt else None
        result.append(item)
    return result # feed/index timestamp is NOT asserted as original post date

def search(http,provider,query):
    if provider=='bing_rss':
        data=parse_rss(http.get('https://www.bing.com/search?'+U.urlencode({'format':'rss','q':query}))[0])
    elif provider=='brave':
        key=os.environ.get('BRAVE_API_KEY')
        if not key:raise ValueError('BRAVE_API_KEY missing; no request made')
        response=http.json('https://api.search.brave.com/res/v1/web/search?'+U.urlencode({'q':query,'count':20,'freshness':'pw'}),{'X-Subscription-Token':key})
        data=[dict(url=j['url'],title=plain(j.get('title','')),body=plain(j.get('description','')),verification='snippet') for j in response.get('web',{}).get('results',[])]
    elif provider=='serper':
        key=os.environ.get('SERPER_API_KEY')
        if not key:raise ValueError('SERPER_API_KEY missing; no request made')
        response=http.json('https://google.serper.dev/search',{'X-API-KEY':key},{'q':query,'num':20,'tbs':'qdr:w'})
        data=[dict(url=j['link'],title=plain(j.get('title','')),body=plain(j.get('snippet','')),verification='snippet') for j in response.get('organic',[])]
    elif provider=='serpapi':
        key=os.environ.get('SERPAPI_API_KEY')
        if not key:raise ValueError('SERPAPI_API_KEY missing; no request made')
        response=http.json('https://serpapi.com/search.json?'+U.urlencode({'engine':'google','q':query,'num':20,'tbs':'qdr:w','api_key':key}))
        if response.get('error'):raise ValueError('SerpApi error: '+str(response['error'])[:100])
        data=[dict(url=j['link'],title=plain(j.get('title','')),body=plain(j.get('snippet','')),verification='snippet') for j in response.get('organic_results',[])]
    else:raise ValueError('Unknown search provider')
    sites=re.findall(r'site:([^\s)]+)',query)
    def allowed(url):
        p=U.urlsplit(url);h=(p.hostname or '').lower()
        for s in sites:
            domain,_,path=s.partition('/')
            if (h==domain or h.endswith('.'+domain)) and (not path or p.path.startswith('/'+path)):
                if domain in ('x.com','twitter.com'):
                    return bool(re.search(r'/status/\d+(?:/|$)',p.path))
                return True
        return not sites
    return [j for j in data if allowed(j['url'])]

def x_search(http,query,limit=25):
    token=os.environ.get('X_BEARER_TOKEN')
    if not token:raise ValueError('X_BEARER_TOKEN missing; no request made')
    params={'query':query,'max_results':max(10,min(100,limit)),'tweet.fields':'created_at,author_id,entities,note_tweet',
            'expansions':'author_id','user.fields':'username','sort_order':'recency'}
    data=http.json('https://api.x.com/2/tweets/search/recent?'+U.urlencode(params),{'Authorization':'Bearer '+token})
    if data.get('errors'):raise ValueError('X access/query error')
    users={u['id']:u['username'] for u in data.get('includes',{}).get('users',[])}
    result = []
    for post in data.get('data', []):
        author = users.get(post.get('author_id'))
        content = post.get('note_tweet') or post
        body = content['text']
        result.append(dict(url=f"https://x.com/{author or 'i'}/status/{post['id']}",title='Hiring post'+(' from @'+author if author else ''),
                           body=body,published=post.get('created_at'),verification='imported',queue=FRESH))
        for entity in content.get('entities', {}).get('urls', []):
            url = entity.get('expanded_url', '')
            if ats_spec(url) and ats_job_url(url):
                result[-1]['official_url'] = url
                break
        if author and re.search(r"\b(?:we(?:'re| are) hiring|i(?:'m| am) hiring|my team is hiring|join our team)\b",body,re.I):
            result[-1]['contact_url'] = 'https://x.com/'+author
    return result,bool(data.get('meta',{}).get('next_token'))

def page(http,spec):
    text,_=http.get(spec['url'],robots=True);body=plain(text)
    if len(body)<100:raise ValueError('Insufficient page text; may require JavaScript')
    if spec.get('start_text'):
        start=body.find(spec['start_text'])
        if start<0:raise ValueError('Role heading changed; check page configuration')
        body=body[start:]
    if spec.get('end_text'):
        end=body.find(spec['end_text'],len(spec.get('start_text','')))
        if end>=0:body=body[:end]
    closed=bool(re.search(r'no longer accepting applications|job (?:has been|is) (?:closed|removed)|position (?:has been|is) filled',body,re.I))
    # Teaser-only HTML shells must not be treated as full employer descriptions.
    state='closed' if closed else 'page_checked' if len(body)>=450 else 'snippet'
    return [dict(url=spec['url'],title=spec['title'],company=spec.get('company',''),location=spec.get('location',''),body=body,
                 verification=state, employment_type=spec.get('employment_type'),hiring_policy=spec.get('hiring_policy'),
                 apply_url=spec.get('apply_url'))]

class PageLinks(HTMLParser):
    def __init__(self, content, url):
        super().__init__()
        self.base = url
        self.links = []
        self.data = []
        self.script = None
        self.feed(content)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'a' and attrs.get('href'):
            self.links.append(U.urljoin(self.base, attrs['href']))
        if tag == 'script' and attrs.get('type') == 'application/ld+json':
            self.script = []

    def handle_data(self, data):
        if self.script is not None:
            self.script.append(data)

    def handle_endtag(self, tag):
        if tag == 'script' and self.script is not None:
            try:
                self.data.append(json.loads(''.join(self.script)))
            except ValueError:
                pass
            self.script = None


def ats_spec(url, company=''):
    parsed = U.urlsplit(url or '')
    host = parsed.hostname
    parts = parsed.path.strip('/').split('/')
    if host == 'jobs.ashbyhq.com':
        kind = 'ashby'
    elif host in ('boards.greenhouse.io', 'job-boards.greenhouse.io', 'job-boards.eu.greenhouse.io'):
        kind = 'greenhouse'
    elif host in ('jobs.lever.co','jobs.eu.lever.co'):
        kind = 'lever'
    else:
        return None
    slug = parts[0]
    if not re.fullmatch(r'[a-zA-Z0-9._-]{1,90}', slug) or slug in ('embed','.','..'):
        return None
    result = dict(type=kind,board=slug,company=company or slug)
    if host == 'jobs.eu.lever.co':
        result['region'] = 'eu'
    return result


def ats_job_url(url):
    return len(U.urlsplit(url).path.strip('/').split('/')) >= 2


def funding_feed(http, spec):
    results = []
    for item in parse_rss(http.get(spec['url'])[0], source_dates=True):
        if not recent(item['published'], days=30) or not SEED.search(item['body']) or not CORE.search(item['body']):
            continue
        title = item['title']
        name = re.search(r"^(?:why (?:we|i) (?:invested in|are backing) |(?:our )?investment in )([^:–—]+)|^(.{2,65}?) (?:raises|raised|secures|announces)\b", title, re.I)
        if not name:
            continue
        company = (name[1] or name[2]).strip()
        # Preserve the announcement even if its article cannot be read by this client.
        links = []
        if U.urlsplit(item['url']).hostname == U.urlsplit(spec['url']).hostname:
            try:
                article, resolved = http.get(item['url'],robots=True)
                links = PageLinks(article,resolved).links
            except (OSError,ValueError):
                pass
        slug = re.sub(r'[^a-z0-9]','',company.lower())
        def employer_link(url):
            p = U.urlsplit(url)
            host = (p.hostname or '').removeprefix('www.').split('.')[0].replace('-','')
            ats = ats_spec(url)
            return (host == slug or ats and ats['board'].replace('-','').lower() == slug)
        careers = next((u for u in links if employer_link(u) and
                        (ats_spec(u) or re.search(r'/careers\b|/jobs\b',U.urlsplit(u).path,re.I))),None)
        if not careers:
            home = next((u for u in links if employer_link(u)),None)
            if home:
                careers = U.urljoin(home,'/careers')
        item.update(queue=WATCH,company=company,careers_url=careers, stage='pre-seed' if re.search(r'pre[ -]?seed',item['body'],re.I) else 'seed',
                    product=next((s for s in lines(item['body']) if re.search(r'platform|build|develop|product',s,re.I)), ''),
                    team=next((s for s in lines(item['body']) if re.search(r'founder|co-founder|engineering team',s,re.I)), ''))
        results.append(item)
    return results


def watch_careers(http, spec):
    careers = spec['careers_url']
    content, resolved = http.get(careers, robots=True)
    page_links = PageLinks(content, resolved)
    company = spec['company']
    boards = {}
    for url in [resolved, *page_links.links]:
        found = ats_spec(url, spec.get('board_company') or company)
        if found:
            boards[(found['type'],found['board'])] = found
    results = []
    for ats in list(boards.values())[:3]:
        results.extend(board(http,ats))
    # Custom career pages can expose their open roles through JobPosting structured data.
    graph = list(page_links.data)
    for node in graph:
        if isinstance(node,list):
            graph.extend(node)
        elif isinstance(node,dict) and isinstance(node.get('@graph'),list):
            graph.extend(node['@graph'])
        elif isinstance(node,dict) and node.get('@type') == 'JobPosting' and node.get('title'):
            valid_through = timestamp(node.get('validThrough'))
            if valid_through and valid_through < datetime.now(timezone.utc):
                continue
            location = node.get('jobLocation') or []
            location = location if isinstance(location,list) else [location]
            codes = [a.get('addressLocality') or a.get('addressCountry','') for a in
                     (entry.get('address', {}) for entry in location) if isinstance(a,dict)]
            allowed = node.get('applicantLocationRequirements') or []
            allowed = allowed if isinstance(allowed,list) else [allowed]
            names = [entry['name'] for entry in allowed if isinstance(entry,dict) and isinstance(entry.get('name'),str)]
            if str(node.get('jobLocationType','')).upper() == 'TELECOMMUTE':
                codes.append('Remote')
            url = U.urljoin(resolved,node.get('url') or resolved)
            kind = node.get('employmentType') or ''
            results.append(dict(url=url,title=node['title'],body=plain(node.get('description','')),
                                company=company,location='; '.join(str(c) for c in codes if c),
                                hiring_policy='Hiring countries: '+', '.join(names) if names else '',
                                employment_type=', '.join(kind) if isinstance(kind,list) else kind,
                                published=node.get('datePosted'),verification='listed'))
    for item in results:
        item['funding_url'] = spec['url']
    return results


MAX_POST_AGE_DAYS = 7
HIMALAYAS_SEARCH = 'https://himalayas.app/jobs/api/search?'


def himalayas(http, query, country='Egypt', pages=2):
    """Remote roles from Himalayas whose structured location rules admit `country`.

    Himalayas returns 20 results per page; an empty locationRestrictions list means worldwide.
    """
    results = []
    for page_number in range(1, max(1, pages) + 1):
        params = {'q': query, 'country': country}
        if page_number > 1:
            params['page'] = page_number
        data = http.json(HIMALAYAS_SEARCH + U.urlencode(params))
        jobs = data.get('jobs')
        if not isinstance(jobs, list):
            raise ValueError('Incomplete Himalayas response')
        for j in jobs:
            url = j.get('guid') or j.get('applicationLink')
            if not url or not j.get('title'):
                continue
            expiry = _epoch(j.get('expiryDate'))
            if expiry and expiry < datetime.now(timezone.utc):
                continue
            allowed = [c for c in j.get('locationRestrictions') or [] if isinstance(c, str)]
            if not allowed:
                location, policy = 'Remote, Worldwide', 'Hiring countries: worldwide'
            elif any(c.casefold() == country.casefold() for c in allowed):
                location = f'Remote; {country}'
                policy = f'Hiring countries: {", ".join(allowed[:12])}' + (f' and {len(allowed) - 12} more including {country}' if len(allowed) > 12 else '')
            else:
                location, policy = 'Remote; ' + ', '.join(allowed[:8]), 'Hiring countries: ' + ', '.join(allowed)
            published = _epoch(j.get('pubDate'))
            results.append(dict(
                url=url, title=j['title'], company=j.get('companyName') or '', location=location,
                body=plain(j.get('description') or j.get('excerpt') or ''), hiring_policy=policy,
                published=published.isoformat() if published else None,
                apply_url=j.get('applicationLink'), employment_type=j.get('employmentType'),
                workplace_type='Remote', verification='listed',
            ))
        if len(jobs) < 20:
            break
    return results


def remotive(http, query):
    """Remote roles from Remotive (many are startups); location text is Remotive's hiring-region field."""
    data = http.json('https://remotive.com/api/remote-jobs?' + U.urlencode({'search': query, 'limit': 50}))
    if not isinstance(data.get('jobs'), list):
        raise ValueError('Incomplete Remotive response')
    results = []
    for j in data['jobs']:
        if not j.get('url') or not j.get('title'):
            continue
        region = (j.get('candidate_required_location') or '').strip()
        results.append(dict(
            url=j['url'], title=j['title'], company=j.get('company_name') or '',
            location='Remote; ' + region if region else 'Remote',
            body=plain(j.get('description') or ''), published=j.get('publication_date'),
            employment_type=(j.get('job_type') or '').replace('_', ' ') or None,
            workplace_type='Remote', verification='listed'))
    return results


def remoteok(http, tag):
    """Remote roles from RemoteOK for one tag (first array element is a legal notice, not a job)."""
    data = http.json('https://remoteok.com/api?' + U.urlencode({'tag': tag}))
    if not isinstance(data, list):
        raise ValueError('Incomplete RemoteOK response')
    results = []
    for j in data:
        if not isinstance(j, dict) or not j.get('url') or not j.get('position'):
            continue
        region = (j.get('location') or '').strip()
        results.append(dict(
            url=j['url'], title=j['position'], company=j.get('company') or '',
            location='Remote; ' + region if region else 'Remote',
            body=plain(j.get('description') or ''), published=j.get('date'),
            apply_url=j.get('apply_url'), workplace_type='Remote', verification='listed'))
    return results


def jobicy(http, tag):
    """Remote roles from Jobicy for one tag; `jobGeo` is its hiring region."""
    data = http.json('https://jobicy.com/api/v2/remote-jobs?' + U.urlencode({'count': 50, 'tag': tag}))
    if not isinstance(data.get('jobs'), list):
        raise ValueError('Incomplete Jobicy response')
    results = []
    for j in data['jobs']:
        if not j.get('url') or not j.get('jobTitle'):
            continue
        region = (j.get('jobGeo') or '').strip()
        kind = j.get('jobType')
        results.append(dict(
            url=j['url'], title=plain(j['jobTitle']), company=plain(j.get('companyName') or ''),
            location='Remote; ' + region if region else 'Remote',
            body=plain(j.get('jobDescription') or j.get('jobExcerpt') or ''), published=j.get('pubDate'),
            employment_type=', '.join(kind) if isinstance(kind, list) else (kind or None),
            workplace_type='Remote', verification='listed'))
    return results


def weworkremotely(http, category):
    """Remote roles from a We Work Remotely category RSS feed ("Company: Title", plus a region element)."""
    root = ET.fromstring(http.get(f'https://weworkremotely.com/categories/{U.quote(category, safe="-")}.rss')[0])
    results = []
    for entry in root.findall('.//item'):
        def get(tag):
            node = entry.find(tag)
            return (node.text or '').strip() if node is not None else ''
        url, raw_title = get('link'), plain(get('title'))
        if not url.startswith('https://') or not raw_title:
            continue
        company, _, title = raw_title.partition(': ')
        if not title:
            company, title = '', raw_title
        published = get('pubDate')
        try:
            published = parsedate_to_datetime(published).isoformat()
        except (ValueError, TypeError):
            published = None
        region = get('region')
        results.append(dict(
            url=url, title=title, company=company, location='Remote; ' + region if region else 'Remote',
            body=plain(get('description')), published=published, workplace_type='Remote', verification='listed'))
    return results


def hn_hiring(http, query):
    """Startup hiring comments from the latest monthly 'Ask HN: Who is hiring?' thread.

    Comments are free text ("Company | Role | Location | ..."), so they go to the fresh-posts queue.
    """
    threads = http.json('https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=6')
    thread = next((h for h in threads.get('hits', []) if 'who is hiring' in (h.get('title') or '').casefold()), None)
    if not thread:
        raise ValueError('No Who is hiring thread found')
    params = {'tags': 'comment,story_' + thread['objectID'], 'query': query, 'hitsPerPage': 100}
    data = http.json('https://hn.algolia.com/api/v1/search_by_date?' + U.urlencode(params))
    if not isinstance(data.get('hits'), list):
        raise ValueError('Incomplete Hacker News response')
    results = []
    for h in data['hits']:
        text = plain(h.get('comment_text') or '')
        if not text or h.get('parent_id') != int(thread['objectID']):
            continue  # skip replies; only top-level comments are job posts
        head = [p.strip() for p in text.split('\n', 1)[0].split('|')]
        results.append(dict(
            url='https://news.ycombinator.com/item?id=' + h['objectID'],
            title=head[1] if len(head) > 1 and head[1] else head[0][:120],
            company=head[0][:80], location=head[2] if len(head) > 2 else '',
            body=text, published=h.get('created_at')))
    return results


def _epoch(value):
    try:
        return datetime.fromtimestamp(int(value), timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def alert_feed(http,spec):
    result = parse_rss(http.get(spec['url'])[0])
    for item in result:
        item['queue'] = FRESH
    return result


def _try_lock(f):
    """Take an exclusive, non-blocking lock on an open file (POSIX flock, or msvcrt on Windows)."""
    if os.name == 'nt':
        import msvcrt
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(f):
    if os.name == 'nt':
        import msvcrt
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(f, fcntl.LOCK_UN)


@contextlib.contextmanager
def collection_lock(path):
    p=Path(str(path)+'.lock');p.parent.mkdir(parents=True,exist_ok=True)
    with p.open('a') as f:
        try:_try_lock(f)
        except OSError:raise RuntimeError('Another collector is active') from None
        try:yield
        finally:_unlock(f)


def configured_queries(settings, key='queries'):
    templates = settings.get(key + '_templates', [])
    queries = list(settings.get(key, []))
    if templates:
        groups = json.loads(Path(__file__).with_name('static').joinpath('social-roles.json').read_text(encoding='utf-8'))
        queries.extend(template.replace('{role}', role)
                       for roles in groups.values() for role in roles for template in templates)
    return list(dict.fromkeys(queries))


def rotate_queries(store, queries, cursor, limit):
    if len(queries) <= limit:
        return queries
    start = int(store.setting(cursor)) % len(queries)
    rotated = (queries[start:] + queries[:start])[:limit]
    store.set_setting(cursor, (start + limit) % len(queries))
    return rotated


SOCIAL_PREFIXES = ('bing_rss:', 'brave:', 'x:', 'x_index:')
INDEX_PREFIXES = ('bing_rss:', 'brave:', 'x_index:')
NO_INDEX_WARNING = ('LinkedIn/X post search is off: the free Bing index no longer honours site: filters. '
                    'Set SERPER_API_KEY, SERPAPI_API_KEY, BRAVE_API_KEY (or an X API token) to enable it, or use the direct search links.')


class TaskPlan:
    """Collects (name, fn, args, authoritative) tasks, honouring the --source / scope filter."""

    def __init__(self, only):
        self.only = (only or '').casefold() or None
        self.social_only = self.only == 'social'
        self.tasks = []

    def selected(self, name, social=False):
        if self.only is None:
            return True
        if self.social_only:
            return social
        return self.only in name.casefold()

    def add(self, name, fn, args, auth=False, social=False):
        if self.selected(name, social):
            self.tasks.append((name, fn, args, auth))

    def add_rotating(self, store, prefix, queries, cursor, cap, fn, make_args, social=False):
        """Scheduled runs take `cap` queries in rotation; on-demand social search runs them all."""
        if not any(self.selected(prefix + q, social) for q in queries):
            return  # Don't advance the rotation cursor for filtered-out sources.
        if not self.social_only:
            queries = rotate_queries(store, queries, cursor, cap)
        for q in queries:
            self.add(prefix + q, fn, make_args(q), social=social)


def search_provider(settings):
    provider = settings.get('provider', 'auto')
    if provider == 'auto':
        # Bing's RSS index ignores site: and quoted phrases, so it only returns unrelated pages.
        for name, variable in (('brave', 'BRAVE_API_KEY'), ('serper', 'SERPER_API_KEY'), ('serpapi', 'SERPAPI_API_KEY')):
            if os.environ.get(variable):
                return name
        return None
    return provider


def plan_tasks(config, store, http, only, existing_jobs, browser=False):
    plan = TaskPlan(only)
    if config.get('focused'):
        # LinkedIn / Google / X only (see focus_sources.py).
        warnings = focus_sources.plan_focused(config, plan, store, http, search, x_search)
        return plan.tasks, ' '.join(warnings)
    for entry in config.get('funding_announcements', []):
        if recent(entry.get('published'), days=30):
            plan.add('funding:curated:' + entry['company'], lambda item: [{**item, 'queue': WATCH}], (entry,))
    for s in config.get('funding_feeds', []):
        plan.add('funding:' + s['url'], funding_feed, (http, s))

    # Employer boards: configured ones plus boards discovered from saved leads (capped).
    known = {(s['type'], s['board'].casefold(), s.get('region')): s
             for s in config.get('boards', []) if s.get('enabled', True)}
    discovered = {}
    for job in existing_jobs:
        if job['queue'] == WATCH and not job['active_watch']:
            continue
        url = job.get('careers_url') or job.get('official_url')
        found = ats_spec(url, job.get('board_company') or job['company'])
        if found:
            if job['active_watch']:
                found['funding_url'] = job['url']
            discovered.setdefault((found['type'], found['board'].casefold(), found.get('region')), found)
        elif job['active_watch'] and job.get('careers_url'):
            plan.add('watch:' + job['careers_url'], watch_careers, (http, job))
    for key, spec in list(discovered.items())[:12]:
        known.setdefault(key, spec)

    for s in config.get('pages', []):
        if s.get('enabled', True):
            plan.add('page:' + s['url'], page, (http, s))
    for s in config.get('rss_feeds', []):
        linkedin_alert = s.get('kind') == 'linkedin'
        plan.add(('linkedin:' if linkedin_alert else 'rss:') + s['url'], alert_feed, (http, s), social=linkedin_alert)

    remote = config.get('himalayas', {})
    if remote.get('enabled', True):
        country = remote.get('country', 'Egypt')
        for q in remote.get('queries', []):
            plan.add('himalayas:' + q, himalayas, (http, q, country, remote.get('pages', 2)))

    boards = config.get('job_boards', {})
    if boards.get('enabled', True):
        for q in boards.get('remotive_queries', []):
            plan.add('remotive:' + q, remotive, (http, q))
        for t in boards.get('remoteok_tags', []):
            plan.add('remoteok:' + t, remoteok, (http, t))
        for t in boards.get('jobicy_tags', []):
            plan.add('jobicy:' + t, jobicy, (http, t))
        for c in boards.get('wwr_categories', []):
            plan.add('wwr:' + c, weworkremotely, (http, c))
        for q in boards.get('hn_queries', []):
            plan.add('hn:' + q, hn_hiring, (http, q))

    scan_settings = config.get('browser_scan', {})
    if browser and scan_settings.get('enabled', True):  # Only when the user clicked Refresh: it opens a window.
        engine = re.sub(r'\W+', '-', Path(scan_settings.get('executable_path') or scan_settings.get('channel', 'chrome')).stem.lower())
        profile_dir = Path(__file__).with_name('data') / ('browser-profile-' + engine)  # one profile per browser
        plan.add('browser:scan', browser_scan.scan, (scan_settings, profile_dir))

    settings = config.get('search', {})
    provider = search_provider(settings)
    index_enabled = settings.get('enabled', True) and provider is not None
    if index_enabled:
        cap = max(1, min(100, settings.get('queries_per_run', 12)))
        plan.add_rotating(store, provider + ':', configured_queries(settings), 'search_cursor', cap,
                          search, lambda q: (http, provider, q), social=plan.social_only)

    x = config.get('x', {})
    if x.get('enabled', True) and os.environ.get('X_BEARER_TOKEN'):
        cap = max(1, min(10, x.get('queries_per_run', 2)))
        plan.add_rotating(store, 'x:', configured_queries(x), 'x_search_cursor', cap,
                          x_search, lambda q: (http, q, x.get('max_results', 25)), social=True)
    elif x.get('enabled', True) and index_enabled:
        cap = max(1, min(100, x.get('index_queries_per_run', 3)))
        plan.add_rotating(store, f'x_index:{provider}:', configured_queries(x, 'index_queries'), 'x_index_cursor', cap,
                          search, lambda q: (http, provider, q), social=True)

    for s in known.values():
        plan.add(s['type'] + ':' + s['board'], board, (http, s), True)
    warning = '' if index_enabled or os.environ.get('X_BEARER_TOKEN') else NO_INDEX_WARNING
    return plan.tasks, warning


def find_official_link(item):
    """A hiring post that links an ATS job page can be merged with that listing."""
    for link in re.findall(r"""https?://[^\s<>"']+""", item.get('body', '')):
        link = link.rstrip(').,;')
        try:
            if ats_spec(link) and ats_job_url(link):
                return link
        except ValueError:
            continue  # Free-text posts can contain malformed URLs such as "http://[...".
    return None


def save_results(store, config, name, auth, result):
    """Filter and store one source's items; returns (ids seen, new count)."""
    profile = config.get('profile', {})
    ids, new = [], 0
    for item in result:
        item['queue'] = queue_for(item, name)
        if item['queue'] == FRESH and not item.get('official_url'):
            link = find_official_link(item)
            if link:
                item['official_url'] = link
        if not relevant(item):
            # Authoritative boards still count it as present so it is not marked closed.
            previous = store.lookup(canonical(item['url'])) if auth else None
            if previous:
                ids.append(previous)
            continue
        # Hard cap: never keep a post older than this many days (items with no date are kept).
        if item.get('published') and not recent(item['published'], days=MAX_POST_AGE_DAYS):
            continue
        # Social posts go stale in a day; a monthly Who-is-hiring thread stays current for its whole month.
        max_age = 35 if name.startswith('hn:') else 7 if name.startswith('linkedin_jobs:') else 1
        if (item['queue'] == FRESH and item.get('published') and not recent(item['published'], days=max_age)
                and analyze(item, profile)['fit'] < 65):
            continue
        uid, created = store.save(item, name, profile, auth)
        ids.append(uid)
        new += int(created)
    if auth:
        store.reconcile(name, ids)
    return ids, new


def describe_error(e):
    if isinstance(e, urllib.error.HTTPError):
        return 'HTTP ' + str(e.code)
    if isinstance(e, (ValueError, KeyError)):
        return str(e)[:150]
    if isinstance(e, urllib.error.URLError):
        return str(e.reason)[:140]
    return type(e).__name__ + ': source unavailable'


def summarize(report, store, tasks, started, social_only, previous_posts, index_warning):
    report.update(finished=now(), ok=sum(s['status'] == 'ok' for s in report['sources']))
    report['failed'] = len(tasks) - report['ok']
    report['total_saved'] = store.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0]
    social = [s for s in report['sources'] if s['source'].startswith(SOCIAL_PREFIXES)]
    report['social_queries'] = len(social)
    report['social_leads'] = sum(s.get('kept', 0) for s in social)
    platforms = {
        'LinkedIn': [s for s in social if 'site:linkedin.com' in s['source']],
        'X': [s for s in social if s['source'].startswith(('x:', 'x_index:'))],
    }
    report['social_platforms'] = {
        name: {'queries': len(found), 'kept': sum(s.get('kept', 0) for s in found),
               'failed': sum(s['status'] != 'ok' for s in found)}
        for name, found in platforms.items() if found
    }
    by_platform = {}
    for s in report['sources']:
        name = focus_sources.platform_of(s['source'])
        if name:
            stats = by_platform.setdefault(name, {'searches': 0, 'found': 0, 'new': 0, 'failed': 0, 'errors': []})
            stats['searches'] += 1
            stats['found'] += s.get('found', 0)
            stats['new'] += s.get('new', 0)
            if s['status'] != 'ok':
                stats['failed'] += 1
                stats['errors'] = (stats['errors'] + [s.get('error', '')])[:3]
    report['platforms'] = by_platform
    report['social_warning'] = index_warning or (
        'X is using a public search index. Connect an X API token for direct recent search.'
        if any(s['source'].startswith('x_index:') for s in social) else '')
    if social_only:
        report['posts_archived'] = store.archive_posts(previous_posts) if report['ok'] else 0
    jobs = store.jobs()
    store.publish_alerts(jobs)
    current = [j for j in jobs if j['target_match']
               and (j['last_seen'] >= started or j['active_watch'])
               and (j['active_watch'] or j['queue'] != WATCH)]
    report['digest'] = {group: sum(j['group'] == group for j in current)
                        for group in ('Apply today', 'Confirm location', 'Watch', 'Excluded')}
    report['alerts'] = len(store.alerts(jobs))


def collect(config, path, http=None, only=None, browser=False):
    with collection_lock(path):
        store = Store(path)
        http = http or HTTP(config)
        started = now()
        runid = store.db.execute('INSERT INTO runs(started,summary) VALUES(?,?)', (started, '{}')).lastrowid
        store.db.commit()
        try:
            social_only = (only or '').casefold() == 'social'
            existing_jobs = store.jobs()
            tasks, index_warning = plan_tasks(config, store, http, only, existing_jobs, browser)
            # Before an on-demand social search, remember current posts so they can move to "Old posts".
            previous_posts = {canonical(post['url']) for job in existing_jobs if FRESH in job['queues']
                              for post in job['posts']} if social_only else set()
            report = dict(started=started, sources=[], new=0, refreshed=0, candidates=0, scope=only or 'all')
            workers = max(1, min(4, config.get('workers', 3)))
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {pool.submit(fn, *args): (name, auth) for name, fn, args, auth in tasks}
                for future in futures:  # Saved in submission order so results are deterministic.
                    name, auth = futures[future]
                    try:
                        result, truncated = future.result(), False
                        if isinstance(result, tuple):
                            result, truncated = result
                        report['candidates'] += len(result)
                        ids, new = save_results(store, config, name, auth, result)
                        report['new'] += new
                        report['refreshed'] += len(ids) - new
                        if getattr(result, 'note', ''):
                            note = result.note
                        elif truncated:
                            note = 'X page cap reached; more results may exist'
                        elif not result and name.startswith(INDEX_PREFIXES):
                            note = 'No indexed social matches; coverage is incomplete'
                        else:
                            note = ''
                        report['sources'].append(dict(source=name, status='ok', found=len(result), kept=len(ids), new=new, note=note))
                    except Exception as e:
                        report['sources'].append(dict(source=name, status='error', error=describe_error(e)))
            summarize(report, store, tasks, started, social_only, previous_posts, index_warning)
            store.db.execute('UPDATE runs SET finished=?,summary=? WHERE id=?', (now(), json.dumps(report), runid))
            store.db.commit()
            return report
        finally:
            store.close()
