JOB SCOUT  (Linux)
==================

Finds AI / machine-learning jobs from LinkedIn, Google and X, and tracks the ones you apply to.
It searches ONLY when you click the Refresh button. It never searches by itself.


START
-----
    tar xzf JobScout-linux.tar.gz
    cd JobScout
    ./start-linux.sh

Your browser opens the dashboard (if it does not, open the http://127.0.0.1:8765 address printed in the terminal).
Click Refresh to search. Keep the terminal open while you use it; Ctrl+C quits.
Needs Python 3.10 or newer (the script tells you the install command if it is missing). No pip packages.

To get an app-menu entry, create ~/.local/share/applications/job-scout.desktop with:

    [Desktop Entry]
    Type=Application
    Name=Job Scout
    Exec=/full/path/to/JobScout/start-linux.sh
    Terminal=true


TABS
----
New      jobs found since your last Refresh
Old      jobs from earlier refreshes
Applied  jobs you marked as applied


OPTIONAL: GOOGLE AND X SEARCH
-----------------------------
LinkedIn works with no setup. For Google and X results you need a free key from https://serper.dev
Put it in keys.env after SERPER_API_KEY= and restart Job Scout.


MAKE IT FIT YOU
---------------
config.json is tuned for AI / ML roles that accept candidates in Egypt. Edit "roles" (job titles to search),
"linkedin" > "locations", and "profile" > "skills" (what counts as a good fit). It is plain JSON.


YOUR DATA
---------
Everything you save is in the "data" folder (jobs.sqlite). To upgrade, extract the new version and copy
your old "data" folder and keys.env into it. To uninstall, delete the folder.


Job Scout reads public job pages. LinkedIn's terms restrict automated access, so use it for your own
job search and do not hammer it with constant refreshes.
