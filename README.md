# Job Scout

A personal scout for AI engineering opportunities Ahmad can do from Egypt. It uses Python 3.10+, SQLite and a local browser dashboard.

## Run it

```sh
python3 scout.py run
```

Open [Job Scout](http://127.0.0.1:8765). Collection starts immediately and repeats every four hours while the process runs. `Start-Mac.command` also opens the dashboard. Leads, source history, application events and notes live in `data/jobs.sqlite`.

On macOS, run `python3 scripts/install-mac-schedule.py --desktop` to install **Job Scout.app** on your Desktop and start its background service. The app opens the dashboard in a Mac window. The service starts at login, refreshes on wake, and collects every four hours while the Mac is awake. It keeps running if you close the app. To rebuild the bundle, run `scripts/build-mac-app.sh` before reinstalling. The service uses the data and code in this project folder. Remove the service with `python3 scripts/install-mac-schedule.py --uninstall`.

On a Linux machine with Docker Compose and Python 3, `sh scripts/setup-cloud.sh` starts the same collector and dashboard with a persistent volume. Connect with `ssh -L 8765:127.0.0.1:8765 USER@SERVER`, then use the dashboard with username `scout` and the password generated in the server’s `.env`.

## Queues

- **Fresh hiring posts** searches the public index for LinkedIn and X. When an X API token is configured, X uses direct recent search. It prioritizes dated posts from the past 24 hours and strong matches from the past seven days. Both platforms also have direct search links in the dashboard, plus manual link intake and user-supplied alert feeds. The public index can return no results or omit dates.
- **Search & import** runs a separate query for each title on LinkedIn jobs, LinkedIn posts, and X. Scheduled refreshes rotate through smaller batches. After a successful manual search, previously seen social posts move to **Old posts** and newly discovered posts go into **Fresh hiring posts**. Repeat hits stay with their existing cards. The browser search table lets you open any title and market individually.
- **Verified openings** uses public employer feeds from Ashby, Greenhouse and Lever plus configured employer pages. A full board response is required before marking a role absent. New ATS boards can be discovered from employer links in a saved lead. For a company page, a readable role page is shown as checked. ATS postings are labeled open on the employer source.
- **Startup watchlist** tracks seed and pre-seed announcements dated within 30 days. Official feeds and manually added announcements are supported. Add the company’s product, team and careers URL when available. Active leads recheck their careers URLs for linked supported ATS boards or structured job postings. A discovered job gets its own card and links back to the funding lead. Source health shows inaccessible career pages.

The default `search.provider` of `auto` uses Brave Search when `BRAVE_API_KEY` is available and otherwise uses Bing’s public RSS index. On Mac, run `python3 scripts/install-mac-schedule.py --configure-x` or `python3 scripts/install-mac-schedule.py --configure-brave` to enter credentials at a hidden Terminal prompt. The installer saves them in the user-readable launch agent configuration. X and Brave access can incur provider charges. Add a LinkedIn alert feed under `rss_feeds` as `{"kind":"linkedin","url":"https://…"}` when one is available.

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
