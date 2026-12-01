"""Visible-browser job scan, run only when the user clicks "Refresh leads".

Opens a real (non-headless) Chrome or Brave window with a dedicated profile, loads public search pages
and reads job cards with CSS selectors from config.json. It never tries to get past a login wall
or CAPTCHA: the window stays open so the person can solve it for `pause_seconds` (0 skips at once), and a site that is
still blocked is skipped and reported.
"""
import random
import urllib.parse as U
from contextlib import contextmanager
from pathlib import Path

INSTALL_HINT = ('Playwright is not installed. Run: pip install playwright '
                '(it uses your installed Google Chrome, so no browser download is needed)')

BLOCK_MARKERS = ('authwall', 'login', 'checkpoint', 'captcha', 'challenge', 'verify')
BLOCK_TEXT = ('verify you are human', 'just a moment', 'are you a robot', 'captcha', 'sign in to view')


class ScanResult(list):
    """A list of jobs plus a short note for the source-health panel."""
    note = ''


@contextmanager
def real_browser(profile_dir, channel='chrome', executable_path=None):
    """Yield a visible Playwright page backed by a persistent profile.

    `executable_path` runs any Chromium-based browser (for example Brave); otherwise `channel` picks Chrome.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise ValueError(INSTALL_HINT) from None
    Path(profile_dir).mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        try:
            if executable_path and not Path(executable_path).is_file():
                raise ValueError(f'Browser not found at {executable_path}')
            context = p.chromium.launch_persistent_context(
                str(profile_dir), headless=False, viewport={'width': 1280, 'height': 900},
                **({'executable_path': executable_path} if executable_path else {'channel': channel or None}))
        except Exception as e:  # Chrome not installed or profile already open in another window
            raise ValueError(f'Could not open the browser window: {str(e).splitlines()[0][:120]}') from None
        try:
            yield context.pages[0] if context.pages else context.new_page()
        finally:
            context.close()


def _cards(page, selector):
    return page.query_selector_all(selector)


def looks_blocked(page, card_selector):
    if _cards(page, card_selector):
        return False
    url = (page.url or '').casefold()
    if any(m in url for m in BLOCK_MARKERS):
        return True
    try:
        text = page.inner_text('body').casefold()[:4000]
    except Exception:
        return True
    return any(m in text for m in BLOCK_TEXT)


def wait_for_person(page, card_selector, seconds):
    """Leave the window up so the person can sign in or solve a check; True once cards appear."""
    if seconds <= 0:
        return False  # Waiting for a person is switched off: a blocked site is skipped at once.
    try:
        page.bring_to_front()
    except Exception:
        pass
    waited = 0
    while waited < seconds:
        page.wait_for_timeout(2000)
        waited += 2
        if _cards(page, card_selector):
            return True
    return False


def _text(card, selector):
    if not selector:
        return ''
    node = card.query_selector(selector)
    return (node.inner_text() or '').strip() if node else ''


def _attr(card, selector, name):
    node = card.query_selector(selector) if selector else card
    return (node.get_attribute(name) or '').strip() if node else ''


def parse_cards(page, site, base_url):
    """Turn job cards into items using the site's CSS selectors."""
    fields = site['fields']
    items = []
    for card in _cards(page, site['card']):
        title = _text(card, fields['title'])
        href = _attr(card, fields.get('link', ''), 'href')
        if not title or not href:
            continue
        url = U.urljoin(base_url, href).split('?')[0] if site.get('strip_query', True) else U.urljoin(base_url, href)
        company = _text(card, fields.get('company'))
        location = _text(card, fields.get('location'))
        posted = _attr(card, fields.get('date', ''), 'datetime') if fields.get('date') else ''
        items.append(dict(url=url, title=title, company=company, location=location,
                          body=' · '.join(filter(None, [title, company, location])), published=posted or None))
    return items


def scan(settings, profile_dir, opener=real_browser):
    """Scan every enabled site for every query. Returns a ScanResult; raises only if nothing could run."""
    sites = [s for s in settings.get('sites', []) if s.get('enabled', True)]
    queries = settings.get('queries', [])
    if not sites or not queries:
        raise ValueError('browser_scan needs at least one site and one query in config.json')
    pause = settings.get('pause_seconds', 120)
    gap = settings.get('seconds_between_pages', [3, 6])
    results, skipped, scanned = ScanResult(), [], 0
    with opener(profile_dir, settings.get('channel', 'chrome'), settings.get('executable_path')) as page:
        for site in sites:
            for query in queries[:settings.get('max_queries_per_site', 4)]:
                url = site['url'].replace('{q}', U.quote_plus(query))
                try:
                    page.goto(url, wait_until='domcontentloaded', timeout=30000)
                    page.wait_for_timeout(1500)
                except Exception as e:
                    skipped.append(f"{site['name']} (page failed: {type(e).__name__})")
                    break
                if looks_blocked(page, site['card']) and not wait_for_person(page, site['card'], pause):
                    skipped.append(f"{site['name']} (needs you: sign-in or check not completed)")
                    break
                results.extend(parse_cards(page, site, url))
                scanned += 1
                page.wait_for_timeout(int(random.uniform(*gap) * 1000))
    if not scanned:
        raise ValueError('Browser scan found nothing: ' + '; '.join(skipped or ['no pages loaded']))
    seen, unique = set(), ScanResult()
    for item in results:
        if item['url'] not in seen:
            seen.add(item['url'])
            unique.append(item)
    unique.note = ('Skipped: ' + '; '.join(skipped)) if skipped else ''
    return unique
