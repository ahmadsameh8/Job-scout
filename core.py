"""Storage, URL identity, transparent matching and conservative eligibility evidence."""
import csv
import hashlib
import html
import io
import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

from matching import (
    CONFIRM, ELIGIBLE, EXCLUDED, FRESH, VERIFIED, WATCH,
    engagement, job_markets, location_evidence, recent, role_relevant, timestamp,
)

STATUSES = ['new','shortlisted','applied','replied','interview','rejected','archived']
CANADA = re.compile(r'\b(canada|canadian|toronto|montr[eé]al|vancouver|ottawa|waterloo|calgary|edmonton|qu[eé]bec|ontario|british columbia|winnipeg|halifax|saskatoon|guelph|kitchener)\b',re.I)
ROLE = re.compile(r'\b(ai|ml|nlp|llms?|rag|machine learning|research engineer|research assistant|research scientist|research intern|data scientist|applied scientist|founding engineer|software engineer|full.stack|backend engineer|msc|master.s|graduate students?)\b',re.I)

def now(): return datetime.now(timezone.utc).isoformat(timespec='seconds')

def canonical(url):
    p=urlsplit(url.strip()); host=(p.hostname or '').lower().removeprefix('www.')
    if p.scheme not in ('https','http') or not host or p.username or p.password: raise ValueError('Public HTTP(S) URL required')
    if host in ('twitter.com','mobile.twitter.com','x.com','mobile.x.com'):
        m=re.search(r'/status/(\d+)',p.path)
        if m:return 'https://x.com/i/status/'+m[1]
    if host=='linkedin.com' or host.endswith('.linkedin.com'):
        host='linkedin.com'; m=re.search(r'activity[-:](\d+)',p.path)
        if m:return 'https://linkedin.com/feed/update/urn:li:activity:'+m[1]
    if host in ('boards.greenhouse.io','job-boards.greenhouse.io'):
        host = 'job-boards.greenhouse.io'
    if host == 'jobs.ashbyhq.com':
        p = p._replace(path='/'+p.path.lstrip('/').partition('/')[0].lower()+
                       ('/'+p.path.lstrip('/').partition('/')[2].rstrip('/').removesuffix('/apply') if '/' in p.path.lstrip('/') else ''))
    query=urlencode(sorted((k,v) for k,v in parse_qsl(p.query) if not k.lower().startswith('utm_') and k.lower() not in {'trk','gh_src','source','src','ref','trackingid','displaymode','embed','workplacetype'}))
    port=':'+str(p.port) if p.port and p.port not in (80,443) else ''
    return urlunsplit(('https',host+port,p.path.rstrip('/') or '/',query,''))

class Text(HTMLParser):
    def __init__(self): super().__init__(convert_charrefs=True); self.parts=[]; self.skip=0
    def handle_starttag(self,tag,attrs):
        if tag in ('script','style','noscript','svg'):self.skip+=1
        if tag in ('div','p','br','li','h1','h2','h3','section'):self.parts.append('\n')
    def handle_endtag(self,tag):
        if tag in ('script','style','noscript','svg'):self.skip=max(0,self.skip-1)
        if tag in ('div','p','li','h1','h2','h3','section'):self.parts.append('\n')
    def handle_data(self,data):
        if not self.skip:self.parts.append(data)
    def text(self):
        lines=[re.sub(r'\s+',' ',s).strip() for s in ''.join(self.parts).splitlines()]
        return '\n'.join(dict.fromkeys(s for s in lines if s))
def plain(s):
    p=Text(); p.feed(html.unescape(s or '')); return p.text()

def analyze(item,profile):
    title=item.get('title',''); body=item.get('body',''); full=title+'\n'+item.get('location','')+'\n'+body
    lines=[s.strip() for s in re.split(r'[\n.!?]+',body) if s.strip()]
    no=re.compile(r'(?:no|not available|not offered|without|unable to|cannot|do not|does not|won.t)[^\n.!?]{0,65}(?:sponsor|immigration assistance|work.permit support)|(?:sponsor|sponsorship)[^\n.!?]{0,35}(?:not available|not offered)',re.I)
    yes=re.compile(r'(?:offer|provide|available|full)[^\n.!?]{0,35}(?:visa sponsorship|work.permit support)|(?:visa sponsorship|work.permit support)[^\n.!?]{0,25}(?:available|provided|offered)|we sponsor[^\n.!?]{0,25}(?:visas|work permits)',re.I)
    neg=[s for s in lines if no.search(s)]; pos=[s for s in lines if yes.search(s) and not no.search(s) and not re.search(r'do you|would you|will you',s,re.I)]
    support='conflicting' if neg and pos else 'not_supported' if neg else 'stated_support' if pos else 'unknown'
    evidence=(neg+pos)[:3]; flags=[]
    patterns=[
        (r'must[^\n]{0,45}(?:legally authori[sz]ed|have[^\n]{0,15}work authori)|needs canadian work authorization|(?:citizens?|permanent residents?)[^\n]{0,15}only|canada.based applicants only','Existing Canadian status/location requested'),
        (r'(?:fluent|fluency|bilingual)[^\n]{0,45}french|french[^\n]{0,25}(?:required|mandatory)','French requirement'),
        (r'(?:must|required|requires?|need to)[^\n]{0,50}(?:pursuing a phd|phd student|ph\.d)|phd[^\n]{0,25}(?:required|mandatory)','PhD requirement'),
        (r'(?:hold|completed|earned)[^\n]{0,20}(?:phd[^\n]{0,15}/[^\n]{0,10}master|master.s degree|master in)|master.s degree[^\n]{0,20}(?:required|mandatory)','Completed graduate degree requested'),
        (r'fully deferred|equity.only|unpaid|no (?:cash )?salary','Deferred/equity-only/unpaid compensation'),
        (r'security clearance|citizenship required','Citizenship/clearance conditions')]
    for pattern,label in patterns:
        hit=next((s for s in lines if re.search(pattern,s,re.I)),None)
        if hit:flags.append(label); evidence.append(hit)
    years=[]
    for s in lines:
        if 'experience' in s.lower() and not re.search(r'preferred|bonus|nice.to.have',s,re.I):
            years.extend(int(v) for v in re.findall(r'\b(\d{1,2})(?:\s*\+|\s*[-–]\s*\d{1,2})?\s+years?',s,re.I))
    years=max(years) if years else None
    ceiling=profile.get('target_max_years',3)
    if years and years>ceiling:flags.append(f'Experience mentions {years}+ years')
    matched=[]; fit=20
    for skill in profile.get('skills',[]):
        if any(re.search(r'(?<!\w)'+re.escape(w)+r'(?!\w)',full,re.I) for w in skill['terms']):
            matched.append(skill['name']);fit+=skill['weight']
    if re.search(r'\b(ai|ml|nlp|llm|research engineer|machine learning)\b',title,re.I):fit+=10
    if re.search(r'junior|intern|early.career|new grad|entry.level',title,re.I):fit+=5
    if re.search(r'\b(senior|staff|principal|head|director|lead)\b',title,re.I):fit-=20
    if years and years>ceiling:fit-=min(30,6*(years-ceiling))
    study=bool(re.search(r'funded\s+(?:msc|master.s|graduate (?:student|position))|funding for[^\n.!?]{0,35}(?:msc|master.s|graduate (?:student|position))|(?:recruiting|seeking|looking for)[^\n.!?]{0,50}(?:msc|master.s|graduate) students?',full,re.I))
    if re.search(r'\b(?:mid.level|intermediate|associate)\b', title, re.I):fit+=5
    track, employment, overlap = engagement(item)
    eligibility, location_quote = location_evidence(item)
    if item.get('queue') == WATCH:
        eligibility, location_quote, track = None, '', 'watch'
    if re.search(r'\bfull[ -]?time\b', item.get('employment_type') or '', re.I) and track == 'job':fit+=8
    return dict(eligibility=eligibility, location_evidence=location_quote, employment=employment,
        timezone_overlap=overlap, canada=bool(CANADA.search(item.get('location') or '')), fit=max(0,min(100,fit)),support=support,matched=matched,flags=flags,
        evidence=list(dict.fromkeys(s[:350] for s in evidence)),years=years,
        track='funded_study' if study and track == 'job' else track)

def relevant(item):
    return role_relevant(item)


def queue_for(item, source):
    if item.get('queue') == WATCH:
        return WATCH
    host = urlsplit(item['url']).hostname or ''
    if host in ('x.com', 'twitter.com', 'linkedin.com') or host.endswith(('.linkedin.com', '.twitter.com', '.x.com')):
        return FRESH
    if item.get('verification') in ('listed', 'page_checked', 'closed', 'not_listed'):
        return VERIFIED
    return FRESH


def source_group(source, queue):
    if queue == WATCH or source.startswith('funding:'):
        return 'Startup watchlist'
    if queue == VERIFIED:
        return 'Verified openings'
    if source.startswith('x:'):
        return 'X recent search'
    if source.startswith('x_index:'):
        return 'X public index'
    if source.startswith('linkedin:'):
        return 'LinkedIn manual' if source == 'linkedin:manual' else 'LinkedIn alert'
    if source.startswith('linkedin_search:') or 'site:linkedin.com' in source:
        return 'LinkedIn public index'
    return 'Manual hiring post'


class Store:
    def __init__(self,path):
        Path(path).parent.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(path,timeout=30);self.db.row_factory=sqlite3.Row
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,url TEXT UNIQUE,title TEXT,company TEXT,location TEXT,body TEXT,published TEXT,first_seen TEXT,last_seen TEXT,fit INTEGER,analysis TEXT,verification TEXT,track TEXT,status TEXT DEFAULT 'new',notes TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS sources(job_id TEXT,source TEXT,url TEXT,last_seen TEXT,missing INTEGER DEFAULT 0,authoritative INTEGER DEFAULT 0,PRIMARY KEY(job_id,source));
        CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY,started TEXT,finished TEXT,summary TEXT);
        CREATE TABLE IF NOT EXISTS job_details(job_id TEXT PRIMARY KEY, data TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events(job_id TEXT, kind TEXT, occurred TEXT, PRIMARY KEY(job_id,kind));
        CREATE TABLE IF NOT EXISTS alerts(job_id TEXT PRIMARY KEY, created TEXT, seen INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS archived_posts(url TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
        ''');self.db.commit()
    def close(self):self.db.close()
    def setting(self,key,default='0'):
        row=self.db.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone();return row[0] if row else default
    def set_setting(self,key,value):self.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',(key,str(value)));self.db.commit()
    def details(self, uid):
        row = self.db.execute('SELECT data FROM job_details WHERE job_id=?', (uid,)).fetchone()
        return json.loads(row[0]) if row else {}

    def lookup(self, url):
        row = self.db.execute('SELECT id FROM jobs WHERE url=?', (url,)).fetchone()
        return row[0] if row else self.setting('url:'+url, None)

    def matching_card(self, item, queue, official):
        identity = tuple((item.get(key) or '').strip() for key in ('company','title','location'))
        if queue == WATCH or not all(identity):
            return None
        candidates = []
        for row in self.db.execute(
            'SELECT id,url,verification FROM jobs WHERE company=? COLLATE NOCASE AND title=? COLLATE NOCASE AND location=? COLLATE NOCASE',
            identity,
        ):
            details = self.details(row['id'])
            other = details.get('queue') or queue_for(dict(row), '')
            if queue == VERIFIED and other == FRESH and not details.get('official_url'):
                candidates.append(row['id'])
            elif queue == FRESH and other == VERIFIED and not official and row['verification'] in ('listed','page_checked'):
                candidates.append(row['id'])
        return candidates[0] if len(candidates) == 1 else None

    def merge(self, keep, remove):
        other = self.db.execute('SELECT * FROM jobs WHERE id=?', (remove,)).fetchone()
        self.db.execute('UPDATE settings SET value=? WHERE key LIKE ? AND value=?', (keep, 'url:%', remove))
        self.db.execute('UPDATE OR IGNORE sources SET job_id=? WHERE job_id=?', (keep, remove))
        self.db.execute('DELETE FROM sources WHERE job_id=?', (remove,))
        self.db.execute(
            'INSERT INTO events SELECT ?,kind,occurred FROM events WHERE job_id=? '
            'ON CONFLICT(job_id,kind) DO UPDATE SET occurred=MIN(excluded.occurred,events.occurred)', (keep, remove)
        )
        self.db.execute('DELETE FROM events WHERE job_id=?', (remove,))
        self.db.execute('UPDATE OR IGNORE alerts SET job_id=? WHERE job_id=?', (keep, remove))
        self.db.execute('DELETE FROM alerts WHERE job_id=?', (remove,))
        row = self.db.execute('SELECT status,notes FROM jobs WHERE id=?', (keep,)).fetchone()
        status = max((row['status'], other['status']), key=STATUSES.index)
        notes = '\n'.join(dict.fromkeys(filter(None, (row['notes'], other['notes']))))
        self.db.execute('UPDATE jobs SET status=?, notes=?, first_seen=MIN(first_seen,?) WHERE id=?',
                        (status, notes, other['first_seen'], keep))
        self.db.execute('DELETE FROM job_details WHERE job_id=?', (remove,))
        self.db.execute('DELETE FROM jobs WHERE id=?', (remove,))

    def save(self, item, source, profile, authoritative=False):
        url = canonical(item['url'])
        queue = queue_for(item, source)
        verification = 'announcement' if queue == WATCH else item.get('verification','snippet')
        official = None if queue == WATCH else item.get('official_url')
        if queue == VERIFIED:
            official = official or url
        official = canonical(official) if official else None
        stamp = now()
        quality = {'snippet':0,'imported':1,'page_checked':2,'listed':3,'not_listed':3,'closed':4}
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            by_url = self.lookup(url)
            by_official = self.lookup(official) if official else None
            uid = (by_official or by_url or self.matching_card(item,queue,official)
                   or hashlib.sha256((official or url).encode()).hexdigest()[:20])
            inherited = {}
            if by_url and by_official and by_url != by_official:
                inherited = self.details(by_url)
                original = self.db.execute('SELECT first_seen FROM jobs WHERE id=?',(by_url,)).fetchone()[0]
                existing = self.db.execute('SELECT first_seen FROM jobs WHERE id=?',(uid,)).fetchone()[0]
                if original > existing:
                    inherited.pop('discovered_via',None)
                self.merge(uid, by_url)
            old = self.db.execute('SELECT * FROM jobs WHERE id=?',(uid,)).fetchone()
            details = self.details(uid)
            posts = {**inherited.get('posts', {}), **details.get('posts', {})}
            details = {**inherited, **details, 'posts':posts}
            if inherited.get('discovered_via'):
                details['discovered_via'] = inherited['discovered_via']
            for key in ('careers_url', 'contact_url', 'apply_url'):
                if item.get(key) and (key != 'apply_url' or not details.get(key) or queue == VERIFIED):
                    canonical(item[key])  # validate while preserving the employer’s exact route
                    details[key] = item[key]
            for key in ('product', 'team', 'stage', 'board_company', 'funding_url'):
                if item.get(key):
                    details[key] = str(item[key])[:1000]
            details.setdefault('queue', queue)
            details.setdefault('discovered_via', 'Startup watchlist' if item.get('funding_url') else source_group(source,queue))
            if official:
                details['official_url'] = official
            if queue == FRESH:
                prior = posts.get(url, {})
                posts[url] = {'url': item['url'], 'published': item.get('published') or prior.get('published'),
                              'first_seen': prior.get('first_seen', stamp)}
            if not old or quality.get(verification,0) >= quality.get(old['verification'],0):
                details['queue'] = queue
                for key in ('employment_type', 'hiring_policy', 'workplace_type'):
                    if key in item:
                        details[key] = item[key]
                    elif queue == VERIFIED:
                        details.pop(key, None)
                a = analyze({**details, **item, 'queue':queue}, profile)
                values = (uid, (official if queue == VERIFIED else url), item.get('title') or '', item.get('company') or '', item.get('location') or '',
                          (item.get('body') or '')[:50000], item.get('published'), stamp, stamp, a['fit'],
                          json.dumps(a), verification, a['track'])
                self.db.execute('''INSERT INTO jobs(id,url,title,company,location,body,published,first_seen,last_seen,fit,analysis,verification,track)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                    url=excluded.url,title=excluded.title,company=excluded.company,location=excluded.location,body=excluded.body,
                    published=CASE WHEN jobs.url<>excluded.url THEN excluded.published ELSE COALESCE(excluded.published,jobs.published) END,
                    last_seen=excluded.last_seen,fit=excluded.fit,analysis=excluded.analysis,verification=excluded.verification,track=excluded.track''',values)
            else:
                self.db.execute('UPDATE jobs SET last_seen=? WHERE id=?',(stamp,uid))
            for alias in set(filter(None, (url, official))):
                self.db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)', ('url:'+alias,uid))
            self.db.execute('INSERT OR REPLACE INTO job_details VALUES (?,?)', (uid, json.dumps(details)))
            self.db.execute('''INSERT INTO sources(job_id,source,url,last_seen,missing,authoritative) VALUES(?,?,?,?,0,?)
                ON CONFLICT(job_id,source) DO UPDATE SET last_seen=excluded.last_seen,missing=0,url=excluded.url,
                authoritative=MAX(sources.authoritative,excluded.authoritative)''',(uid,source,item['url'],stamp,int(authoritative)))
            return uid, old is None

    def intake(self, item, profile):
        if not isinstance(item,dict) or not isinstance(item.get('url'),str):
            raise ValueError('An original post or announcement URL is required')
        item = dict(item)
        for key in ('title','company','location','body','published','official_url','apply_url',
                    'contact_url','careers_url','team','product','stage','hiring_policy','employment_type'):
            if item.get(key) is not None and not isinstance(item[key],str):
                raise ValueError(f'{key} must be text')
        if not item.get('title','').strip():
            raise ValueError('A role or announcement title is required')
        if item.get('published') and not timestamp(item['published']):
            raise ValueError('Use an ISO date or timestamp, such as 2026-11-17')
        if item.get('queue') == WATCH and not role_relevant(item):
            raise ValueError('Enter a company, seed or pre-seed stage, and an announcement date within 30 days')
        source = 'manual_import'
        if item.get('queue') == WATCH:
            source = 'funding:manual'
        elif (urlsplit(item['url']).hostname or '').endswith('linkedin.com'):
            source = 'linkedin:manual'
        item.setdefault('verification','imported')
        return self.save(item,source,profile)

    def event(self, uid, kind, stamp):
        self.db.execute('INSERT OR IGNORE INTO events VALUES (?,?,?)', (uid,kind,stamp))

    def reconcile(self,source,present):
        for row in self.db.execute('SELECT * FROM sources WHERE source=? AND authoritative=1',(source,)).fetchall():
            if row['job_id'] in present:continue
            self.db.execute('UPDATE sources SET missing=missing+1 WHERE job_id=? AND source=?',(row['job_id'],source))
            active=self.db.execute('SELECT 1 FROM sources WHERE job_id=? AND authoritative=1 AND missing<2',(row['job_id'],)).fetchone()
            if not active and row['missing']>=1:self.db.execute("UPDATE jobs SET verification='not_listed' WHERE id=?",(row['job_id'],))
        self.db.commit()
    def jobs(self):
        result = []
        watch = {}
        archived = {r['url'] for r in self.db.execute('SELECT url FROM archived_posts')}
        for r in self.db.execute("""
            SELECT jobs.*, events.occurred AS applied_at
            FROM jobs LEFT JOIN events ON events.job_id=jobs.id AND events.kind='applied'
            ORDER BY fit DESC, first_seen DESC
        """):
            j = dict(r)
            j['analysis'] = json.loads(j['analysis'])
            details = self.details(j['id'])
            j.update(details)
            j['queue'] = details.get('queue') or queue_for(j, '')
            if 'eligibility' not in j['analysis']:
                j['analysis'] = {**analyze(j,{}), **j['analysis']}
            if j['queue'] != WATCH:
                eligibility, wording = location_evidence(j)
                j['analysis'].update(eligibility=eligibility, location_evidence=wording)
            j['markets'] = job_markets(j['location'])
            j['target_match'] = j['queue'] == WATCH or j['queue'] == FRESH or role_relevant(j)
            if j['queue'] == VERIFIED:
                j.setdefault('official_url', j['url'])
            j['sources'] = [dict(v) for v in self.db.execute('SELECT source,url,last_seen FROM sources WHERE job_id=?',(j['id'],))]
            if j['queue'] == FRESH and not j.get('posts'):
                j['posts'] = {j['url']:dict(url=j['url'],published=j['published'],first_seen=j['first_seen'])}
            posts = j.get('posts', {})
            current_posts = [post for url,post in posts.items() if url not in archived]
            j['posts'] = sorted(posts.values(), key=lambda p:p.get('published') or p['first_seen'], reverse=True)
            j['queues'] = [] if j['queue'] == FRESH else [j['queue']]
            if posts:
                j['queues'].append(FRESH if current_posts else 'old_posts')
            j['apply_instructions'] = next((line[:300] for line in (j['body'] or '').splitlines()
                if re.search(r'\b(?:to apply|apply by|apply via|send (?:your|us))\b',line,re.I)
                and re.search(r'\b[\w.+-]+@[\w.-]+\.[a-z]{2,}|\b(?:careers page|application form|easy apply|CV|portfolio)\b',line,re.I)), '')
            j['application_url'] = j.get('apply_url') or (j.get('official_url') if j['verification'] in ('listed','page_checked') else None)
            state = j['analysis']['eligibility']
            closed = j['verification'] in ('closed', 'not_listed')
            j['group'] = ('Watch' if j['queue'] == WATCH or closed else 'Apply today' if state == ELIGIBLE
                          else 'Confirm location' if state == CONFIRM else EXCLUDED)
            j['next_step'] = {
                'Watch':'Recheck the careers page during the 30-day watch window.' if j['queue'] == WATCH else 'Review the employer page for an updated opening.',
                EXCLUDED:'Location requirements exclude Egypt.',
                'Confirm location':'Ask whether the employer can hire or contract with someone based in Egypt.',
                'Apply today':j['apply_instructions'] or ('Apply manually through the employer’s application route.'
                    if j['application_url'] else 'Follow the application instructions in the original hiring post.'),
            }[j['group']]
            skills = j['analysis']['matched']
            j['fit_reason'] = 'Matches Ahmad’s experience with '+', '.join(skills[:2])+'.' if skills else 'Title matches the target AI engineering work.'
            skill = skills[0] if skills else 'applied AI'
            practical = {
                'RAG & search': 'Describe a retrieval failure you diagnosed and how you evaluated the change.',
                'LLMs & NLP': 'Choose a real model failure and explain how you turned it into an evaluation case.',
                'Agents': 'Describe how you tested one tool-call failure and what you changed in the workflow.',
                'Python': 'Walk through one Python API or pipeline you built, including how you handled a failure case.',
                'Legal / document AI': 'Explain how you checked extraction quality on difficult documents or OCR output.',
                'Research': 'Describe the baseline and one evaluation choice from a research project.',
            }
            topic = next((practical[s] for s in reversed(skills) if s in practical),
                         'Describe one technical tradeoff from your work and how you checked that it helped.')
            j['talking_points'] = [
                f'Link a {skill} project and identify the component you built that is most relevant to {j["title"][:90]}.',
                topic,
            ]
            j['active_watch'] = j['queue'] == WATCH and recent(j['published'], days=30)
            if j['active_watch']:
                watch.setdefault(j['company'].casefold(), []).append(j)
            j['fresh'] = any(recent(p.get('published'), days=1) for p in current_posts) or (
                j['queue'] == VERIFIED and recent(j['published'], days=1)
            )
            j['urgent'] = bool(j['fresh'] and j['fit'] >= 65 and state == ELIGIBLE and j['target_match'] and not closed
                               and j['status'] in ('new', 'shortlisted') and j['track'] in ('job','research_assistant','contract')
                               and (j['application_url'] or j['posts']))
            result.append(j)
        for j in result:
            for funding in watch.get(j['company'].casefold(), []):
                if j['queue'] == VERIFIED and j['first_seen'] > funding['first_seen']:
                    j['funding_url'] = funding['url']
                    funding.setdefault('opening_urls', []).append(j['official_url'])
                    break
        return sorted(result, key=lambda j:(j['analysis']['eligibility'] == EXCLUDED,
                      j['track']=='part_time', bool(j['analysis']['years'] and j['analysis']['years']>5),
                      not j['fresh'], -j['fit']))

    def archive_posts(self, urls):
        with self.db:
            rows = self.db.executemany('INSERT OR IGNORE INTO archived_posts(url) VALUES (?)',
                                       ((url,) for url in urls))
        return rows.rowcount

    def publish_alerts(self):
        with self.db:
            for job in self.jobs():
                if job['analysis']['eligibility'] == ELIGIBLE and job['target_match'] and job['verification'] not in ('closed','not_listed'):
                    self.event(job['id'],'eligible',now())
                if job['urgent']:
                    self.db.execute('INSERT OR IGNORE INTO alerts(job_id,created) VALUES (?,?)', (job['id'],now()))

    def alerts(self):
        visible = {j['id'] for j in self.jobs() if j['urgent']}
        return [dict(r) for r in self.db.execute('SELECT * FROM alerts WHERE seen=0 ORDER BY created DESC')
                if r['job_id'] in visible]

    def metrics(self, days=14):
        columns = {'eligible':'egypt_eligible','applied':'applications','replied':'replies','interview':'interviews'}
        since = (datetime.now(timezone.utc)-timedelta(days=days)).isoformat()
        eligible = {j['id'] for j in self.jobs() if j['analysis']['eligibility'] == ELIGIBLE and j['target_match']}
        counts = {}
        for row in self.db.execute('SELECT job_id,kind FROM events WHERE occurred>=?', (since,)):
            if row['kind'] == 'eligible' and row['job_id'] not in eligible:
                continue
            details = self.details(row['job_id'])
            source = details.get('discovered_via', 'Existing leads')
            metrics = counts.setdefault(source, dict.fromkeys(columns.values(),0))
            metrics[columns[row['kind']]] += 1
        return counts

    def update(self,uid,status=None,notes=None):
        if status is not None:
            if status not in STATUSES:raise ValueError('Invalid status')
            self.db.execute('UPDATE jobs SET status=? WHERE id=?',(status,uid))
            if status in ('applied','replied','interview'):
                self.event(uid,status,now())
        if notes is not None:self.db.execute('UPDATE jobs SET notes=? WHERE id=?',(str(notes)[:10000],uid))
        self.db.commit()

def export_csv(jobs):
    out=io.StringIO(newline='');fields=['company','title','location','eligibility','location_evidence','timezone_overlap','employment','fit','verification','status','url','official_url','published','first_seen','queue','next_step','notes'];writer=csv.DictWriter(out,fieldnames=fields);writer.writeheader()
    for j in jobs:
        row={k:j.get(k,'') for k in fields};row.update({k:j['analysis'].get(k,'') for k in ('eligibility','location_evidence','timezone_overlap','employment')})
        for k,v in row.items():
            s=str(v);row[k]="'"+s if s.lstrip().startswith(('=','+','-','@','\t','\r')) else s
        writer.writerow(row)
    return out.getvalue()
