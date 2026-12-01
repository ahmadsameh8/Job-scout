# Job Scout

A personal scout for AI engineering opportunities you can do from Egypt. It searches LinkedIn, Google and X for the roles you list, scores each job against your skills, and tracks the ones you apply to in a local browser dashboard.

It uses only the Python standard library (3.10+) and SQLite. It searches **only when you click Refresh**, never on its own, and all your data stays on your machine in `data/jobs.sqlite`.

## Quick start (any OS)

1. Install **Python 3.10 or newer** ([python.org](https://www.python.org/downloads/); on Linux use your package manager).
2. Get the code:

   ```sh
   git clone https://github.com/ahmadsameh8/Job-scout.git
   cd Job-scout
   ```

3. Start it:

   | System | Command |
   | --- | --- |
   | macOS / Linux | `python3 scout.py app` |
   | Windows | `py scout.py app` |

4. Your browser opens the dashboard at <http://127.0.0.1:8765>. Click **Refresh** to search. Press `Ctrl+C` in the terminal to quit.

LinkedIn works with no setup. No `pip install` is needed.

## Setup by platform

### macOS

```sh
python3 scout.py app                              # run in a terminal
python3 scripts/install-mac-schedule.py --desktop # optional: Job Scout.app on the Desktop + background service
```

`Start-Mac.command` is a double-click alternative. Remove the background service with `python3 scripts/install-mac-schedule.py --uninstall`.

### Windows

Either run `py scout.py app` from the cloned folder, or build a ready-to-share zip that needs no Python install (see [Share it](#share-it-windows-and-linux)): unzip it, double-click `Start-Windows.bat`, and if Windows says "Windows protected your PC" click **More info → Run anyway**. Do not put the folder in `Program Files`.

### Linux

```sh
python3 scout.py app
```

or use the packaged `start-linux.sh` (see below). If Python is missing: `sudo apt install python3` (Debian/Ubuntu), `sudo dnf install python3` (Fedora), `sudo pacman -S python` (Arch).

### Docker / a server

On a Linux server with Docker Compose and Python 3, `sh scripts/setup-cloud.sh` starts the dashboard with a persistent volume. Connect with `ssh -L 8765:127.0.0.1:8765 USER@SERVER`, then sign in with username `scout` and the password generated in the server's `.env`.

## Optional configuration

**API keys** (all optional). Copy `.env.example` to `keys.env` (or `.env`) next to `scout.py`, fill in what you have, and restart:

| Key | Enables | Get it |
| --- | --- | --- |
| `SERPER_API_KEY` | Google and X searches (free tier) | [serper.dev](https://serper.dev) |
| `X_BEARER_TOKEN` | X search through the X API | X developer portal |
| `BRAVE_API_KEY` | Hiring-post search in legacy mode | [brave.com/search/api](https://brave.com/search/api/) |

**Make it fit you.** Edit `config.json` (plain JSON): `roles` are the job titles to search, `linkedin.locations` the places to search, and `profile.skills` what counts as a good fit.

**Browser scan** (optional, on click only). `pip install playwright`, then see [Browser scan](#browser-scan-on-click-only). `config.json` ships with a macOS Brave path in `browser_scan.executable_path`; on Windows or Linux delete that line to use Google Chrome, or point it at your own Chromium browser.

**Check your setup:** `python3 scout.py doctor`.

## Tests

```sh
python3 -m unittest discover -s tests -v
```

## Run it (details)

```sh
python3 scout.py app      # starts the dashboard and opens your browser
```

Job Scout never searches on its own. Open the dashboard and click **Refresh** when you want new jobs; that is the only thing that starts a search (apart from running `python3 scout.py collect` yourself). Leads, source history, application events and notes live in `data/jobs.sqlite`. API keys can go in `keys.env` or `.env` next to `scout.py` (see `.env.example`). `serve` starts the dashboard without opening a browser, and `run` is an old alias for `serve`.

On macOS, run `python3 scripts/install-mac-schedule.py --desktop` to install **Job Scout.app** on your Desktop and keep the dashboard service running in the background. The service starts at login and only waits for you; it does not refresh on a timer or on wake. To rebuild the bundle, run `scripts/build-mac-app.sh` before reinstalling. The service uses the data and code in this project folder. Remove it with `python3 scripts/install-mac-schedule.py --uninstall`. `Start-Mac.command` is a double-click alternative.

On a Linux server with Docker Compose and Python 3, `sh scripts/setup-cloud.sh` starts the dashboard with a persistent volume. Connect with `ssh -L 8765:127.0.0.1:8765 USER@SERVER`, then use the dashboard with username `scout` and the password generated in the server’s `.env`.

## Share it (Windows and Linux)

```sh
python3 scripts/package.py
```

This writes `dist/JobScout-windows.zip` (about 11 MB) and `dist/JobScout-linux.tar.gz`. Send a friend the file for their system; each has its own `README.txt` with the steps. Windows: unzip and double-click `Start-Windows.bat`. Linux: extract and run `./start-linux.sh`, which needs Python 3.10+ and no other packages.

The Windows zip bundles python.org's official 64-bit embeddable Python 3.12.10, so friends install nothing. The first build downloads it once into `dist/.cache` and checks it against the SHA-256 pinned in `scripts/package.py`; a mismatch aborts the build. Use `--no-python` for a 56 KB zip that relies on the friend's own Python (the launcher then offers to install it with winget). Windows on ARM and 32-bit Windows are not covered by the bundle.

Only an explicit list of files is packaged, so your `data/`, `.env`, notes and database are never included. The shared `config.json` has your name and Mac browser path removed. It keeps your roles, locations and skill weights as a starting point; friends can edit it. `python3 -m unittest tests.test_packaging` checks that nothing personal ships.

## Focused mode (default)

With `"focused": true` in `config.json`, Job Scout searches only LinkedIn, Google and X for the titles in `roles` (see `focus_sources.py`):

- **LinkedIn** uses LinkedIn's public job search (no key), once per role and per entry in `linkedin.locations`. Links are clean `linkedin.com/jobs/view/<id>` pages.
- **Google** needs a free `SERPER_API_KEY` from serper.dev (Google blocks scripted searches). It finds employer application pages (Lever, Greenhouse, Ashby, Workable) and LinkedIn hiring posts.
- **X** uses `X_BEARER_TOKEN` when set, otherwise the same Serper key restricted to x.com.

The dashboard has three tabs. **New** shows jobs first found since you last clicked **Refresh**. Clicking Refresh moves everything else to **Old**. **Mark applied** moves a job to **Applied**. Jobs whose location rules exclude Egypt are hidden. Set `"focused": false` to go back to every source described below.

## Queues (legacy mode)

- **Fresh hiring posts** searches LinkedIn and X posts through Brave Search (`BRAVE_API_KEY`) or the X API (`X_BEARER_TOKEN`). Without either key this search is off: Bing’s free RSS index no longer honours `site:` filters or quoted phrases, so it only returned unrelated pages (0 leads in every run). The dashboard’s direct LinkedIn/X search links, manual link intake and alert feeds still work without keys.
- **Search & import** runs a separate query for each title on LinkedIn jobs, LinkedIn posts, and X. Scheduled refreshes rotate through smaller batches. After a successful manual search, previously seen social posts move to **Old posts** and newly discovered posts go into **Fresh hiring posts**. Repeat hits stay with their existing cards. The browser search table lets you open any title and market individually.
- **Himalayas remote board** searches [Himalayas](https://himalayas.app) for remote roles whose structured location rules admit Egypt (configure `himalayas.queries` and `himalayas.country`). An empty restriction list is treated as worldwide. Cards are labelled “Listed on Himalayas”; apply through the linked employer route.
- **Remote job boards** reads free public feeds from Remotive, RemoteOK, Jobicy and We Work Remotely (many startups), configured under `job_boards` (`remotive_queries`, `remoteok_tags`, `jobicy_tags`, `wwr_categories`). Their listed hiring regions feed the same Egypt-eligibility check; a role with no region stays “Needs confirmation”.
- **Hacker News hiring** searches the latest monthly “Ask HN: Who is hiring?” thread (`job_boards.hn_queries`). Comments are free text, so they land in fresh hiring posts and stay current for 35 days instead of one.
- **Verified openings** uses public employer feeds from Ashby, Greenhouse and Lever plus configured employer pages. A full board response is required before marking a role absent. New ATS boards can be discovered from employer links in a saved lead. For a company page, a readable role page is shown as checked. ATS postings are labeled open on the employer source.
- **Startup watchlist** tracks seed and pre-seed announcements dated within 30 days. Official feeds and manually added announcements are supported. Add the company’s product, team and careers URL when available. Active leads recheck their careers URLs for linked supported ATS boards or structured job postings. A discovered job gets its own card and links back to the funding lead. Source health shows inaccessible career pages.

The default `search.provider` of `auto` uses the first key it finds among `BRAVE_API_KEY`, `SERPER_API_KEY` (Serper.dev, Google results) and `SERPAPI_API_KEY` (SerpApi, Google results), and otherwise skips the post search. Brave requires a card even for its free credit; check each provider’s current free allowance before relying on it. On Mac, `--configure-serper` and `--configure-serpapi` work like `--configure-brave`. Set `"provider": "bing_rss"` to force the old Bing index. On Mac, run `python3 scripts/install-mac-schedule.py --configure-x` or `python3 scripts/install-mac-schedule.py --configure-brave` to enter credentials at a hidden Terminal prompt. The installer saves them in the user-readable launch agent configuration. X and Brave access can incur provider charges. Add a LinkedIn alert feed under `rss_feeds` as `{"kind":"linkedin","url":"https://…"}` when one is available.

## Browser scan (on click only)

**Refresh leads** in the dashboard also opens a visible Chrome or Brave window and reads public job-search pages listed under `browser_scan` in `config.json` (selectors are per site, so adding a site is a config change). `scout.py collect` never opens a browser.

One-time setup: `pip install playwright`. It drives a browser you already have installed (Brave by default; set `executable_path` to another Chromium browser, or remove it to use Google Chrome) with a dedicated profile under `data/browser-profile-*`, so no browser download is needed. The scan runs logged out. If a site shows a sign-in wall or a check, it is skipped at once and shown in source health (set `pause_seconds` above 0 to keep the window open for you to complete it). It never tries to get past a block. LinkedIn’s terms prohibit automated access, so keep `max_queries_per_site` low. `python3 scout.py doctor` shows whether Playwright is installed. The scan needs a visible desktop browser, so it is not available in the Docker setup.

## Review and track

Use **Digest** to review **Apply today**, **Confirm location** and **Watch**. Clear worldwide, work-from-anywhere, or global-remote hiring language can qualify for **Egypt eligible** without an Egypt mention. A hiring-country restriction takes precedence. Unqualified remote or EMEA stays **Needs confirmation**. **Excluded** is available through the location filter, and the **Canada filter** shows Canada-tagged roles. Time-zone wording and employment terms are separate fields.

Each results view shows up to three roles per company after applying the selected filters. Egypt-eligible roles have priority, followed by technical fit within each group. The fresh alert list also shows up to three roles per company.

Check **Applied** on a lead card to move it to the **Applications** tab. The job and its application date are saved there along with later statuses and notes.

Cards retain original posts and official listings. A shared listing URL or a unique exact company, title and location match can merge the two. If you find the official listing after saving a post, re-add the original post URL with the listing URL. Cards include dates, evidence, fit, an application route, and a public contact when the source gives one. Review details for two optional outreach talking points. Applications and messages are manual.

Strong, eligible matches with a verified date less than 24 hours old appear in the dashboard’s **Fresh matches** alert panel on its next refresh. An alert can be dismissed and is removed when the eligible opening closes or ages out. The digest updates after each collection.

**Last 14 days by discovery source** counts unique Egypt-eligible leads and recorded applications, replies and interviews. Change the status to **Applied**, **Replied** or **Interview** when each happens. Counts are attributed to the first discovery source for the merged card. Openings first found by checking a funding lead are attributed to the startup watchlist. The first full measurement window takes 14 days.

## Commands

```sh
python3 scout.py doctor
python3 scout.py collect
python3 scout.py collect --source ashby
python3 scout.py metrics
python3 scout.py import jobs.json
python3 scout.py export --format csv --output jobs.csv
python3 scout.py backup --output backup.sqlite
python3 -m unittest discover -s tests -v
```

Pass `--config PATH` and `--db PATH` before the command. JSON import accepts a list or `{"jobs":[…]}`. Provide `url` and `title`, plus the public excerpt in `body` and any available `company`, `location`, `published`, `official_url`, `apply_url` and `contact_url`. Funding uses `queue: "startup_watchlist"`, `stage` of `seed` or `pre-seed`, and a dated announcement with `company`. The dashboard’s **Add a link** form supports both.

To add a public ATS board, set `type`, `board` and `company` in `config.json`. A Lever EU board can also specify `"region":"eu"`. An employer-specific `hiring_policy` should quote current role-applicable wording. Put approved role URLs under `pages` and official publisher feeds under `funding_feeds`. CSV export includes the eligibility label and supporting wording.

SQLite backups preserve the full tracker. For a Mac-to-server migration, stop the destination collector before replacing its database with a backup.

## Performance notes

Eligibility and relevance rules are cached per job in the `derived` table, keyed on the job’s text and a hash of the rule code, so editing `matching.py` re-evaluates everything once on the next load. The dashboard loads one `/api/dashboard` payload and reuses it until the database changes. Collection failures (for example “Another collector is active”) appear as a banner on the dashboard.
