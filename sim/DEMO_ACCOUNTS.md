# Institutional Trader · local paper trading

Use Python 3.11+ with SQLite 3.35+ and JSON support. In an isolated environment run
`python -m pip install ".[demo,dev]"` then `python sim/demo_server.py`.
Open http://127.0.0.1:8765. For a wheel install, set TRADER_DB to an absolute
writable database filename and launch `institutional-trader`. The source default
is sim/demo_accounts.sqlite3. No external account or market key is needed.
The database contains contact data and virtual balances. Keep it outside source control.
New accounts use Argon2id. Existing PBKDF2 hashes upgrade on successful login.
A second tab with an old revision receives 409. Reload discards its unsaved changes.

Run `python -m pytest --hypothesis-seed=42` and `python qa/browser_test.py`.
Chrome and a matching driver are required for the browser suite.
The browser owns simulated matching and balances. Hedge mode is a preference only.
The server binds to loopback HTTP. Public hosting is outside the tested scope.

## Recovery

Create an empty registration.disabled file beside the database to pause new signups.
Remove that file to resume. Monitor stderr JSON by status and duration_ms.
Check /ready for a 200 response and investigate 503 before accepting traffic.

Before upgrading stop the process with Ctrl+C, back up the database and any
SQLite sidecars together, and retain the old checkout and virtual environment.
To roll back to 787d8ef2707ee02d6bcb667c5707ce10a966e893, stop the new server,
archive the current database separately, restore the pre-upgrade backup in the
old checkout at sim/demo_accounts.sqlite3, then run python sim/demo_server.py
there. Check login and balances. This restores the backup point. Reconcile newer
changes before reopening access. Dropping revision alone cannot downgrade Argon2id
passwords. Never run the old and new writers together.
