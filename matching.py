"""Evidence-based role intake and Egypt eligibility."""
import re
from datetime import datetime, timedelta, timezone

ELIGIBLE = 'Egypt eligible'
CONFIRM = 'Needs confirmation'
EXCLUDED = 'Excluded'
FRESH = 'fresh_hiring'
VERIFIED = 'verified_openings'
WATCH = 'startup_watchlist'

GLOBAL = re.compile(
    r'\b(?:world\W?wide|work from (?:almost )?anywhere|work from any country|anywhere in the world|'
    r'remote from anywhere|globally remote|remote(?:ly)? (?:across|around) the (?:world|globe)|'
    r'remote[^.!?\n]{0,40}\b(?:work|executed|based|located) globally|'
    r'remote globally|remote[ ,:;()/–-]+(?:global|international)|(?:global|international)[ ,:;()/–-]+(?:fully )?remote|'
    r'(?:global|international) and (?:fully )?remote|'
    r'globally distributed remote|location independent|all countries|no (?:country|location|geographic(?:al)?) restrictions)\b', re.I
)
EGYPT = re.compile(r'\b(?:egypt|cairo|giza|alexandria, egypt)\b', re.I)
REMOTE = re.compile(r'\b(?:remote|anywhere|worldwide|distributed|work from home|home[ -]based)\b', re.I)
REGION = re.compile(r'\b(?:emea|mena|africa|middle east|europe|asia|apac|americas|latam|north america)\b', re.I)
MARKETS = {
    'egypt': re.compile(r'\b(?:Egypt|Cairo|Giza|Alexandria, Egypt)\b', re.I),
    'canada': re.compile(r'\b(?:Canada|Toronto|Montr[eé]al|Vancouver|Ottawa|Waterloo|Calgary|Edmonton|Qu[eé]bec|Ontario|British Columbia|Winnipeg|Halifax|Saskatoon|Guelph|Kitchener)\b', re.I),
    'us': re.compile(r'(?<!\w)(?:US|USA|U\.S\.(?:A\.?)?)(?!\w)|\b(?i:United States|New York|San Francisco|San Jose|Seattle|California|Palo Alto|Los Angeles|Austin|Boston|Chicago|Washington,? DC|Denver)\b'),
    'europe': re.compile(r'\b(?:Europe|EU|United Kingdom|UK|Germany|France|Spain|Portugal|Netherlands|Belgium|Ireland|Sweden|Denmark|Finland|Norway|Switzerland|Italy|Czechia|Romania|Greece|Estonia|Lithuania|Latvia|London|Paris|Berlin|Munich|Amsterdam|Madrid|Barcelona|Zurich|Zürich|Stockholm|Helsinki|Dublin|Prague)\b', re.I),
    'austria': re.compile(r'\b(?:Austria|Österreich|Vienna|Wien|Linz|Graz|Salzburg|Innsbruck)\b', re.I),
    'poland': re.compile(r'\b(?:Poland|Polska|Warsaw|Warszawa|Krak[oó]w|Cracow|Wrocław|Wroclaw|Gdańsk|Gdansk|Poznań|Poznan|Łódź|Katowice)\b', re.I),
}
FOREIGN = (
    r'(?:united states|u\.?s\.?a?\.?|canada|united kingdom|u\.?k\.?|europe(?:an union)?|eu|'
    r'france|germany|spain|portugal|netherlands|poland|austria|sweden|ireland|switzerland|australia|india|'
    r'china|japan|singapore|israel|united arab emirates|uae|saudi arabia|turkey|pakistan|brazil|mexico|'
    r'new zealand|south africa|argentina|colombia|peru|north america|latam|americas|apac|mexico|'
    r'ontario|qu[eé]bec|british columbia|south korea|korea|paris|london|amsterdam|madrid|barcelona|berlin|munich|warsaw|z[uü]rich|lausanne|linz|vienna|'
    r'new york|san francisco|palo alto|seattle|los angeles|austin|boston|sydney|melbourne|seoul|toronto|montr[eé]al)'
)
ALLOWLIST = re.compile(
    r'\b(?:(?:must|need to) (?:be |currently |already |able to )*(?:based|located|reside|live|work) (?:in|within|from)|'
    r'(?:only|exclusively) (?:hire|hiring|consider|accept|available|open|in|from|to)|'
    r'(?:hiring|eligible|supported|approved|accepted|allowed) (?:countries|locations)\s*[:–-]|'
    r'(?:restricted|limited) to|(?:work authorization|right to work) (?:in|for)|'
    r'(?:remote|position|role) (?:is )?(?:available|open) (?:only )?(?:in|to applicants from))', re.I
)
ONLY_FOREIGN = re.compile(rf'\b{FOREIGN}\s*(?:[-–]\s*)?(?:only|residents only|citizens only)\b', re.I)
ONSITE = re.compile(r'\b(?:on[ -]?site|hybrid|in[ -]office)\b', re.I)
CORE = re.compile(r'\b(?:ai|gen[ -]?ai|ml|nlp|llms?|agents?|agentic|machine learning|deep learning|applied ml|'
                  r'ai evaluations?|foundation models?|language models?|applied (?:ai|scientist)|computer vision|'
                  r'rag|retrieval[ -]augmented generation|multimodal|model inference|search relevance|mlops)\b', re.I)
TECH = re.compile(r'\b(?:engineer(?:ing)?|developer|scientist|research assistant|researcher|programmer|'
                  r'machine learning|mlops|ai evals|ai evaluations?)\b', re.I)
ADJACENT = re.compile(r'\b(?:python|back[ -]?end|software|product|founding|full[ -]?stack|research|data|forward[ -]deployed|search|inference|platform|solutions)\b', re.I)
WORK = re.compile(r'\b(?:build\w*|develop\w*|ship\w*|implement\w*|integrat\w*|design\w*|'
                  r'train\w*|deploy\w*|experience with|working with)\b', re.I)
UNPAID = re.compile(r'\b(?:fully deferred|equity.only|unpaid|volunteer|no (?:cash )?salary)\b', re.I)
LONG_TERM = re.compile(r'\b(?:long[ -]term|ongoing|extendable|renewable|(?:[6-9]|[1-9]\d)\+?[ -]months?|(?:one|two|1|2)[ -]years?)\b', re.I)
CONTRACT = re.compile(r'\b(?:contract(?:or|ual)?|freelance|b2b|1099|fixed[ -]term)\b', re.I)
EMPLOYEE = re.compile(r'\b(?:employment|employee|permanent|payroll|employer of record)\b', re.I)
PAID = re.compile(r'\b(?:paid|salary|stipend|hourly|compensation|remuneration|\$\d)\b|\$\d', re.I)
SEED = re.compile(r'\b(?:pre[ -]?seed|seed(?: funding| round| investment))\b', re.I)
HIRING = re.compile(r'\b(?:hiring|recruiting|we.re looking for|we are looking for|join (?:us|our team)|open (?:roles?|position)|apply)\b', re.I)
TIMEZONE = re.compile(r'\b(?:time[ -]?zones?|UTC(?:\s*[+-]\s*\d{1,2})?|GMT(?:\s*[+-]\s*\d{1,2})?|overlap|'
                      r'working hours|core hours|CET|CEST|EST|PST|Pacific Time|Eastern Time)\b', re.I)


def timestamp(value):
    try:
        dt = datetime.fromisoformat((value or '').replace('Z', '+00:00'))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, AttributeError):
        return None


def recent(value, *, days):
    stamp = timestamp(value)
    return stamp is not None and timedelta() <= datetime.now(timezone.utc) - stamp < timedelta(days=days)


def lines(text):
    return [s.strip() for s in re.split(r'\n|(?<=[.!?])\s+(?=[A-Z])', text or '') if s.strip()]


def job_markets(location):
    markets = [market for market, pattern in MARKETS.items() if pattern.search(location or '')]
    if ('austria' in markets or 'poland' in markets) and 'europe' not in markets:
        markets.append('europe')
    return markets


def location_evidence(item):
    location = (item.get('location') or '').strip()
    title = item.get('title') or ''
    if not location and (REMOTE.search(title) or GLOBAL.search(title)):
        location = title
    body = lines(item.get('body'))
    policy = lines(item.get('hiring_policy'))
    snippets = ([location] if location else []) + policy + body
    remote = any(REMOTE.search(s) or GLOBAL.search(s) for s in snippets)
    egypt = bool(EGYPT.search(location))
    for s in snippets:
        if re.search(r'\b(?:excluding|except|outside|cannot hire in|(?:do not|don.t|unable to|can.t) hire (?:in|from)|not available in)\b[^.!?]{0,95}\bEgypt\b', s, re.I):
            return EXCLUDED, s
        restricted = ALLOWLIST.search(s)
        if restricted:
            scope = s[restricted.end():]
            if not EGYPT.search(scope) and not GLOBAL.search(scope) and not TIMEZONE.search(scope):
                if re.search(r'\b(?:EMEA|MENA|Africa|Middle East)\b',scope,re.I):
                    return CONFIRM,s
                if (re.search(rf'\b{FOREIGN}\b',scope,re.I) or
                        re.search(r'countries|locations|(?:based|located|reside|live) (?:in|within|from)', restricted[0], re.I)
                        and re.match(r'\s*[A-Z]',scope)):
                    return EXCLUDED,s
            if EGYPT.search(scope):
                egypt = True
        if ONLY_FOREIGN.search(s) and not EGYPT.search(s) and not TIMEZONE.search(s):
            return EXCLUDED, s
        if re.search(r'\b(?:remote (?:within|from|in)|open to candidates (?:within|from|in))\b',s,re.I) and not TIMEZONE.search(s):
            scope = re.split(r'\b(?:within|from|in)\b',s,maxsplit=1,flags=re.I)[-1]
            if re.search(rf'\b{FOREIGN}\b',scope,re.I) and not (EGYPT.search(scope) or GLOBAL.search(scope) or re.search(r'\b(?:EMEA|MENA|Africa|Middle East)\b',scope,re.I)):
                return EXCLUDED,s
    # ATS location is role-specific. Office addresses in a globally remote listing can be headquarters.
    global_text = next((s for s in snippets
                        if (GLOBAL.search(s) or s.casefold() == 'anywhere')
                        and (s == location or s in policy or re.search(r'\b(?:remote(?:ly)?|work|hire|candidates?|applicants?|based|eligible|open to)\b',s,re.I))
                        and not re.search(r'\b(?:help|enable|let|allows?) (?:our )?(?:customers?|clients?|users?)\b|\b(?:customers?|clients?|users?|travel|team members|used|sold|deployed)\s+(?:from|around|across|worldwide)|\b(?:not|no)\s+(?:fully\s+)?remote\b', s, re.I)), '')
    if location and not egypt and (re.search(rf'\b{FOREIGN}\b', location, re.I) or job_markets(location)):
        inclusive_region = re.search(r'\b(?:EMEA|MENA|Africa|Middle East)\b',location,re.I)
        if REMOTE.search(location) and not inclusive_region and not TIMEZONE.search(location) and not GLOBAL.search(location):
            restricted_remote = re.search(
                rf'\bremote[ :(-]+{FOREIGN}\b|\b{FOREIGN}\s*[(–-]\s*remote\b', location, re.I
            )
            offices_or_teams = global_text and any(re.search(
                r'\b(?:if you prefer|optional offices|main teams|offices are optional)\b',s,re.I
            ) for s in body)
            if restricted_remote or not offices_or_teams:
                return EXCLUDED, location
        if not REMOTE.search(location) and not inclusive_region:
            exact_country = re.fullmatch(rf'{FOREIGN}',location,re.I)
            if not global_text or exact_country or location.casefold() in (item.get('title') or '').casefold():
                return EXCLUDED, location
    if not egypt and (ONSITE.search(location) or not remote and next(
        (s for s in body if re.search(r'\b(?:role|position|job)\b.{0,35}\b(?:on[ -]?site|hybrid|in[ -]office)\b', s, re.I)), ''
    )):
        return EXCLUDED, location or next(s for s in body if ONSITE.search(s))
    if egypt and location and EGYPT.search(location):
        return ELIGIBLE, location
    for s in policy + body:
        if EGYPT.search(s) and (s in policy or ALLOWLIST.search(s) or re.search(
            r'\b(?:remote|work|based|hire|hiring|eligible|applicants?|candidates?)\b.{0,50}\bEgypt\b|\bEgypt[ -]based\b', s, re.I
        )):
            return ELIGIBLE, s
    if global_text:
        return ELIGIBLE, global_text
    return CONFIRM, location or next((s for s in snippets if REMOTE.search(s) or REGION.search(s)), '')


def engagement(item):
    title = item.get('title') or ''
    body = item.get('body') or ''
    terms = ' '.join(filter(None, (item.get('employment_type'), title)))
    contract = CONTRACT.search(terms) or any(CONTRACT.search(s) and re.search(r'\b(?:this|position|role|engagement|month)\b', s, re.I) for s in lines(body))
    time = next((s for s in lines((item.get('location') or '')+'\n'+body) if TIMEZONE.search(s)), '')
    paid = not UNPAID.search(title+' '+body) and bool(PAID.search(terms+' '+body))
    if contract:
        duration_text = title+'\n'+'\n'.join(s for s in lines(body) if not re.search(r'\b(?:experience|previously)\b', s, re.I))
        track = 'contract' if LONG_TERM.search(duration_text) else 'other_contract'
        return track, 'Contractor stated', time
    if re.search(r'\bresearch assistant\b', title+' '+body[:280], re.I):
        return 'research_assistant' if paid else 'other_research', 'Employment status unconfirmed', time
    status = 'Employee stated' if EMPLOYEE.search(terms) else 'Employment status unconfirmed'
    track = 'part_time' if re.search(r'\bpart[ -]?time\b',terms,re.I) else 'job'
    return track, status, time


def role_relevant(item):
    title = item.get('title') or ''
    body = item.get('body') or ''
    location = item.get('location') or ''
    if item.get('queue') == WATCH:
        return bool(item.get('company') and recent(item.get('published'), days=30)
                    and (SEED.search(title+' '+body) or item.get('stage') in ('seed', 'pre-seed')))
    if UNPAID.search(title+' '+body) or re.search(r'\b(?:intern(?:ship)?|sales|account executive|product manager|designer|security engineer)\b', title, re.I):
        return False
    work = any(CORE.search(s) and WORK.search(s) for s in lines(body))
    direct = CORE.search(title) and TECH.search(title)
    research = re.search(r'\bresearch (?:engineer|scientist|assistant)\b',title,re.I) and re.search(
        r'\b(?:machine learning|deep learning|LLMs?|language models?|fine.tuning|post.training|pre.training|reinforcement learning)\b',body,re.I
    )
    adjacent = TECH.search(title) and ADJACENT.search(title) and (work or research) and not re.search(r'\b(?:frontend|mobile|iOS|Android)\b',title,re.I)
    social = item.get('queue') == FRESH and HIRING.search(title+' '+body) and TECH.search(body) and CORE.search(body)
    if not (direct or adjacent or social):
        return False
    if item.get('queue') == FRESH and item.get('published') and not recent(item['published'], days=7):
        return False
    track, _, _ = engagement(item)
    if track in ('other_contract', 'other_research'):
        return False
    if track in ('contract', 'research_assistant') and not (EGYPT.search(location) or REMOTE.search(location+' '+body) or GLOBAL.search(location+' '+body)):
        return False
    # A location field often defaults to HQ. Retain remote positions and clear Egypt-based roles.
    if item.get('verification') in ('listed', 'page_checked') and location and not (
        job_markets(location) or REMOTE.search(location+' '+body) or GLOBAL.search(location+' '+body) or REGION.search(location)
    ):
        return False
    return True
