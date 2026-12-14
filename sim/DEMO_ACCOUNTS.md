# Institutional Trader · paper trading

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
The browser owns simulated matching and balances. Positions are separate.
The market starts paused. Use Start simulated market to move prices. The book is
reseeded after reload and pending orders may match the fresh liquidity. The server
stores a user's practice state, not an authoritative financial ledger. Never use
these balances for prizes, rankings, payments or live execution.

## Public pilot configuration

Use one instance with local persistent storage, an unprivileged service account
and a TLS reverse proxy on the same machine. Do not expose port 8765.
Set TRADER_DB to an absolute filename in a private writable directory on the
persistent volume. Set TRADER_ORIGIN to the exact lowercase HTTPS origin
without a path, port or trailing slash. No .env file is loaded.
For example, set TRADER_ORIGIN=https://practice.example.org and
TRADER_DB=/var/lib/institutional-trader/accounts.sqlite3 in the service manager.
Start the installed institutional-trader command. Configure the proxy to reject
other hostnames and overwrite X-Real-IP with the direct client address.
Example Caddy site block for a directly internet-facing proxy

~~~caddy
practice.example.org {
    request_body {
        max_size 1000000
    }
    reverse_proxy 127.0.0.1:8765 {
        header_up Host practice.example.org
        header_up X-Real-IP {remote_host}
    }
}
~~~

Before opening registration, verify the actual certificate, cookies and hostname,
set request and connection limits at the edge, enable alerts on 5xx rates, p95,
low disk space and backup failures. Test a pair of synthetic accounts through
the public URL, including a restart. Confirm privacy, retention, support and
account recovery arrangements before collecting personal information.
The provider, proxy and public address have not been tested here.

## Recovery

Create an empty registration.disabled file beside the database to pause new signups.
Remove that file to resume. Monitor stderr JSON by status and duration_ms.
Check /ready for a 200 response and investigate 503 before accepting traffic.

Before upgrading, put the proxy into maintenance mode and drain the service.
Retain the installed wheel, virtual environment, proxy configuration and database.
Use SQLite's .backup command to make a consistent snapshot, store it encrypted
off the host and verify PRAGMA integrity_check on a restored copy.
To roll back, drain the new service, archive the current DB separately, restore
the snapshot into a fresh directory and point TRADER_DB at it. Restore the
matching service and proxy configuration and restart the previous environment.
Never run two writers. Compare account revisions and reconcile post-backup changes
before reopening. Test readiness, login and a saved position. The previous
506ffeed build only supports local HTTP, so keep public access disabled when
rolling back to that build. Do not downgrade password hashes.
