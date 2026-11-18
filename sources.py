"""Read-only, bounded source adapters. No cookies or logged-in scraping."""
import concurrent.futures
import contextlib
import fcntl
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
import urllib.robotparser
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from core import Store,analyze,canonical,plain,queue_for,relevant,now
from matching import CORE, FRESH, HIRING, SEED, VERIFIED, WATCH, lines, recent, timestamp

AGENT='JobScout/2.0 (personal low-volume job discovery)'
class HTTP:
    def __init__(self,config):
        self.timeout=config.get('http_timeout',10);self.max_response=max(5_000_000,min(20_000_000,config.get('max_response_bytes',10_000_000)));self.delay=config.get('per_host_delay',1);self.last={};self.robot={};self.lock=threading.Lock()
        self.proxy_hosts={'www.bing.com','api.ashbyhq.com','boards-api.greenhouse.io','api.lever.co','api.eu.lever.co','api.x.com','api.search.brave.com'}
        for s in config.get('pages',[])+config.get('rss_feeds',[])+config.get('funding_feeds',[]):
            h=U.urlsplit(s['url']).hostname
            if h:self.proxy_hosts.update({h,h.removeprefix('www.'),'www.'+h.removeprefix('www.')})
    def validate(self,url):
        p=U.urlsplit(url);h=p.hostname
        if p.scheme not in ('http','https') or not h or p.username or p.password or p.port not in (None,80,443):raise ValueError('Public HTTP(S) URLs only')
        if h=='linkedin.com' or h.endswith('.linkedin.com') or h in ('x.com','twitter.com') or h.endswith(('.x.com','.twitter.com')):
            if h != 'api.x.com':raise ValueError('Use the public index, API or manual intake for social posts')
        if h=='localhost' or h.endswith(('.local','.internal','.localhost')):raise ValueError('Local network URLs are blocked')
        try:literal=ipaddress.ip_address(h)
        except ValueError:literal=None
        if literal and not literal.is_global:raise ValueError('Private IP addresses are blocked')
        try:
            addresses=socket.getaddrinfo(h,p.port or 443,type=socket.SOCK_STREAM)
            if any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):raise ValueError('Private network target blocked')
        except socket.gaierror:
            if not (R.getproxies() and h in self.proxy_hosts):raise
        return p
    def get(self,url,headers=None,robots=False):
        p=self.validate(url)
        if robots:
            if p.hostname=='linkedin.com' or p.hostname.endswith(('.linkedin.com','.x.com','.twitter.com')) or p.hostname in ('x.com','twitter.com'):raise ValueError('Use search/API/import for social posts')
            root=U.urlunsplit((p.scheme,p.netloc,'/robots.txt','',''))
            if root not in self.robot:
                rp=urllib.robotparser.RobotFileParser(root)
                try:rp.parse(self.get(root)[0].splitlines())
                except urllib.error.HTTPError as e:
                    if e.code==404:rp.parse([])
                    else:raise ValueError('robots.txt unavailable; page skipped') from None
                self.robot[root]=rp
            if not self.robot[root].can_fetch(AGENT,url):raise ValueError('Disallowed by robots.txt')
        with self.lock:
            pause=self.delay-(time.monotonic()-self.last.get(p.hostname,0))
            if pause>0:time.sleep(pause)
            self.last[p.hostname]=time.monotonic()
        client=self
        class Redirect(R.HTTPRedirectHandler):
            def redirect_request(self,req,fp,code,msg,hdrs,newurl):
                client.validate(newurl)
                if headers and U.urlsplit(newurl).netloc!=p.netloc:raise ValueError('Authenticated cross-origin redirect blocked')
                return super().redirect_request(req,fp,code,msg,hdrs,newurl)
        req=R.Request(url,headers={'User-Agent':AGENT,**(headers or {})})
        context = ssl.create_default_context()
        if not ssl.get_default_verify_paths().cafile and Path('/etc/ssl/cert.pem').is_file():
            context.load_verify_locations('/etc/ssl/cert.pem')
        with R.build_opener(Redirect(), R.HTTPSHandler(context=context)).open(req,timeout=self.timeout) as response:
            data=response.read(self.max_response+1)
            if len(data)>self.max_response:raise ValueError('Response exceeds configured size limit')
            return data.decode(response.headers.get_content_charset() or 'utf-8',errors='replace'),response.geturl()
    def json(self,url,headers=None):return json.loads(self.get(url,headers)[0])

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
        response=http.json('https://api.search.brave.com/res/v1/web/search?'+U.urlencode({'q':query,'count':20,'freshness':'pm'}),{'X-Subscription-Token':key})
        data=[dict(url=j['url'],title=plain(j.get('title','')),body=plain(j.get('description','')),verification='snippet') for j in response.get('web',{}).get('results',[])]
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


def alert_feed(http,spec):
    result = parse_rss(http.get(spec['url'])[0])
    for item in result:
        item['queue'] = FRESH
    return result


@contextlib.contextmanager
def collection_lock(path):
    p=Path(str(path)+'.lock');p.parent.mkdir(parents=True,exist_ok=True)
    with p.open('a') as f:
        try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError('Another collector is active') from None
        try:yield
        finally:fcntl.flock(f,fcntl.LOCK_UN)


def configured_queries(settings, key='queries'):
    templates = settings.get(key + '_templates', [])
    queries = list(settings.get(key, []))
    if templates:
        groups = json.loads(Path(__file__).with_name('static').joinpath('social-roles.json').read_text())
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


def collect(config,path,http=None,only=None):
    with collection_lock(path):
        store=Store(path);http=http or HTTP(config);started=now()
        runid=store.db.execute('INSERT INTO runs(started,summary) VALUES(?,?)',(started,'{}')).lastrowid;store.db.commit()
        tasks=[]
        social_only = (only or '').casefold() == 'social'
        def add(name,fn,args,auth=False,social=False):
            if only is None or (social_only and social) or (not social_only and only.casefold() in name.casefold()):
                tasks.append((name,fn,args,auth))
        for entry in config.get('funding_announcements',[]):
            if recent(entry.get('published'),days=30):
                add('funding:curated:'+entry['company'],lambda item:[{**item,'queue':WATCH}],(entry,))
        for s in config.get('funding_feeds',[]):
            add('funding:'+s['url'],funding_feed,(http,s))
        known = {(s['type'],s['board'].casefold(),s.get('region')):s for s in config.get('boards',[]) if s.get('enabled',True)}
        discovered = {}
        existing_jobs = store.jobs()
        previous_posts = {canonical(post['url']) for job in existing_jobs if FRESH in job['queues']
                          for post in job['posts']} if social_only else set()
        for job in existing_jobs:
            if job['queue'] == WATCH and not job['active_watch']:
                continue
            url = job.get('careers_url') or job.get('official_url')
            found = ats_spec(url,job.get('board_company') or job['company'])
            if found:
                if job['active_watch']:
                    found['funding_url'] = job['url']
                discovered.setdefault((found['type'],found['board'].casefold(),found.get('region')),found)
            elif job['active_watch'] and job.get('careers_url'):
                add('watch:'+job['careers_url'],watch_careers,(http,job))
        for key,spec in list(discovered.items())[:12]:
            known.setdefault(key,spec)
        for s in config.get('pages',[]):
            if s.get('enabled',True):add('page:'+s['url'],page,(http,s))
        for s in config.get('rss_feeds',[]):
            linkedin_alert = s.get('kind') == 'linkedin'
            add(('linkedin:' if linkedin_alert else 'rss:')+s['url'],alert_feed,(http,s),social=linkedin_alert)
        settings=config.get('search',{});queries=configured_queries(settings)
        provider = settings.get('provider','bing_rss')
        if provider == 'auto':
            provider = 'brave' if os.environ.get('BRAVE_API_KEY') else 'bing_rss'
        if settings.get('enabled',True) and queries:
            if social_only:
                for query in queries:
                    add(provider+':'+query,search,(http,provider,query),social=True)
            elif only is None or only.casefold() in provider or only.casefold() == 'linkedin':
                cap = max(1, min(100, settings.get('queries_per_run', 12)))
                for q in rotate_queries(store, queries, 'search_cursor', cap):
                    add(provider+':'+q,search,(http,provider,q))
        x=config.get('x',{})
        source_filter = (only or '').casefold()
        if x.get('enabled',True) and os.environ.get('X_BEARER_TOKEN'):
            if not source_filter or social_only or source_filter in 'x:':
                queries = configured_queries(x)
                if not social_only:
                    queries = rotate_queries(store, queries, 'x_search_cursor', max(1,min(10,x.get('queries_per_run',2))))
                for q in queries:
                    add('x:'+q,x_search,(http,q,x.get('max_results',25)),social=True)
        elif x.get('enabled',True) and settings.get('enabled',True) and (not source_filter or social_only or source_filter in f'x_index:{provider}:'):
            queries = configured_queries(x, 'index_queries')
            if not social_only:
                queries = rotate_queries(store, queries, 'x_index_cursor', max(1,min(100,x.get('index_queries_per_run',3))))
            for query in queries:
                add(f'x_index:{provider}:{query}',search,(http,provider,query),social=True)
        for s in known.values():
            add(s['type']+':'+s['board'],board,(http,s),True)
        report=dict(started=started,sources=[],new=0,refreshed=0,candidates=0,scope=only or 'all')
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=max(1,min(4,config.get('workers',3)))) as pool:
                futures={pool.submit(fn,*args):(name,auth) for name,fn,args,auth in tasks}
                for future in futures:
                    name,auth=futures[future]
                    try:
                        result=future.result();truncated=False
                        if isinstance(result,tuple):result,truncated=result
                        ids=[];new=0
                        report['candidates']+=len(result)
                        for item in result:
                            item['queue'] = queue_for(item,name)
                            if item['queue'] == FRESH and not item.get('official_url'):
                                for link in re.findall(r"""https?://[^\s<>"']+""",item.get('body','')):
                                    link = link.rstrip(').,;')
                                    if ats_spec(link) and ats_job_url(link):
                                        item['official_url'] = link
                                        break
                            if not relevant(item):
                                previous = store.lookup(canonical(item['url'])) if auth else None
                                if previous:
                                    ids.append(previous)
                                continue
                            if (item['queue'] == FRESH and item.get('published') and not recent(item['published'],days=1)
                                    and analyze(item,config.get('profile',{}))['fit'] < 65):
                                continue
                            uid,fresh=store.save(item,name,config.get('profile',{}),auth);ids.append(uid);new+=int(fresh)
                        if auth:store.reconcile(name,ids)
                        report['new']+=new;report['refreshed']+=len(ids)-new
                        note='X page cap reached; more results may exist' if truncated else 'No indexed social matches; coverage is incomplete' if not result and name.startswith(('bing_rss:','brave:','x_index:')) else ''
                        report['sources'].append(dict(source=name,status='ok',found=len(result),kept=len(ids),note=note))
                    except Exception as e:
                        error='HTTP '+str(e.code) if isinstance(e,urllib.error.HTTPError) else str(e)[:150] if isinstance(e,(ValueError,KeyError)) else str(e.reason)[:140] if isinstance(e,urllib.error.URLError) else type(e).__name__+': source unavailable'
                        report['sources'].append(dict(source=name,status='error',error=error))
            report.update(finished=now(),ok=sum(s['status']=='ok' for s in report['sources']))
            report['failed']=len(tasks)-report['ok'];report['total_saved']=store.db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0]
            social=[s for s in report['sources'] if s['source'].startswith(('bing_rss:','brave:','x:','x_index:'))]
            report['social_queries']=len(social);report['social_leads']=sum(s.get('kept',0) for s in social)
            platforms = {
                'LinkedIn':[s for s in social if 'site:linkedin.com' in s['source']],
                'X':[s for s in social if s['source'].startswith(('x:','x_index:'))],
            }
            report['social_platforms'] = {
                name:{'queries':len(found),'kept':sum(s.get('kept',0) for s in found),
                      'failed':sum(s['status']!='ok' for s in found)}
                for name,found in platforms.items() if found
            }
            report['social_warning'] = ('X is using a public search index. Connect an X API token for direct recent search.'
                                        if any(s['source'].startswith('x_index:') for s in social) else '')
            if social_only:
                report['posts_archived'] = store.archive_posts(previous_posts) if report['ok'] else 0
            store.publish_alerts()
            current = [j for j in store.jobs() if j['target_match']
                       and (j['last_seen'] >= started or j['active_watch'])
                       and (j['active_watch'] or j['queue'] != WATCH)]
            report['digest'] = {group:sum(j['group']==group for j in current)
                                for group in ('Apply today','Confirm location','Watch','Excluded')}
            report['alerts'] = len(store.alerts())
            store.db.execute('UPDATE runs SET finished=?,summary=? WHERE id=?',(now(),json.dumps(report),runid));store.db.commit();return report
        finally:store.close()
