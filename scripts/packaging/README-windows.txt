JOB SCOUT  (Windows)
====================

Finds AI / machine-learning jobs from LinkedIn, Google and X, and tracks the ones you apply to.
It searches ONLY when you click the Refresh button. It never searches by itself.


START
-----
1. Unzip this folder somewhere you own, such as Documents. Do not run it from inside the zip file,
   and do not put it in "Program Files".
2. Double-click  Start-Windows.bat
   - If Windows says "Windows protected your PC", click "More info", then "Run anyway".
3. Your browser opens the dashboard. Click Refresh to search.

{PYTHON_NOTE}

Keep the black window open while you use Job Scout. Close it to quit.
Tip: right-click Start-Windows.bat > Send to > Desktop (create shortcut).


TABS
----
New      jobs found since your last Refresh
Old      jobs from earlier refreshes
Applied  jobs you marked as applied


OPTIONAL: GOOGLE AND X SEARCH
-----------------------------
LinkedIn works with no setup. For Google and X results you need a free key from https://serper.dev
Open keys.env in Notepad, paste the key after SERPER_API_KEY=, save, and restart Job Scout.


MAKE IT FIT YOU
---------------
config.json is tuned for AI / ML roles that accept candidates in Egypt. Open it in Notepad to change
"roles" (job titles to search), "linkedin" > "locations", and "profile" > "skills" (what counts as a good fit).
Keep the quotes and commas exactly as they are.


YOUR DATA
---------
Everything you save is in the "data" folder next to Start-Windows.bat (jobs.sqlite).
To upgrade, unzip the new version and copy your old "data" folder and keys.env into it.
To uninstall, delete the folder.


Job Scout reads public job pages. LinkedIn's terms restrict automated access, so use it for your own
job search and do not hammer it with constant refreshes.
