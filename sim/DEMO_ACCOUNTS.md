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
Search Market Watch by ticker, name or country and filter by asset class.
Use Enter to select a match or the arrow keys to browse visible results.
The chart and New Order also have grouped selectors. All 417 instruments
use synthetic data. The catalog includes a selection of global stocks, ETFs,
currency pairs, commodities, indices and crypto. These are practice symbols,
not a list of all exchange listings or a source of current prices.

Playback starts paused. Start simulated market advances the selected book and
every book with positions or pending orders on each tick. Other books rotate
in batches. Switching clears the order form's limit and protective prices.

Snapshots store the selected symbol, price checkpoints and trade symbols.
Legacy single-market and eight-market accounts load without a database migration.
Reload restores resting orders before seeding fresh liquidity and chart history.
The embedded market-catalog defines tick scales, lot sizes and illustrative
conversion rates. USD-base forex uses the exit price for USD conversion.
Other non-USD quotes use fixed demo rates. One lot is 100,000 units for FX,
100 for the original five non-FX symbols, and one for other instruments.
Margin remains a simplified demo calculation. Never use these balances
for prizes, rankings, payments or live execution.

## Password recovery

Select **Forgot password?**, enter your account email, and copy the code from the
recovery message. Enter it with a new password of 10 to 200 characters. Resetting
signs out all sessions. Codes expire in 15 minutes and can only be used once.
A replacement code can be requested after one minute. Each recovery endpoint
accepts six requests per client IP per minute. A delivery failure invalidates the
code and logs a request ID. When delivery is disabled, the form explains that
the operator needs to configure it.

### Private local testing

Only use this mode with synthetic accounts on your own machine. Everyone who
can read the mailbox can reset those accounts. The terminal never serves the
mail directory. Use a private folder outside the repository and remove the test
messages after the session. PowerShell example from a checkout with demo
dependencies installed

~~~powershell
$demoFolder = Join-Path $env:LOCALAPPDATA "InstitutionalTraderDemo"
$env:TRADER_TEST_OUTBOX = Join-Path $demoFolder "TestMail"
New-Item -ItemType Directory -Force -Path $env:TRADER_TEST_OUTBOX
$env:TRADER_DB = Join-Path $demoFolder "practice.sqlite3"
python sim/demo_server.py
~~~

With the installed wheel use institutional-trader in place of the final line.
Read the newest .eml in TestMail with a text editor. No messages are sent
externally in this mode. Unset TRADER_TEST_OUTBOX before configuring SMTP.
Never share a test mailbox between untrusted users.

### Email delivery

For actual email, set TRADER_SMTP_HOST, TRADER_SMTP_USER, TRADER_SMTP_PASSWORD
and TRADER_SMTP_FROM in the service secret manager. Use an authenticated SMTP
provider supporting implicit TLS on port 465 with a verified sender address.
TRADER_ORIGIN requires these settings and rejects test mailbox mode. Requests
are acknowledged before delivery. Monitor error events for provider failures.
There is no persistent delivery queue. A restart during delivery can require
a fresh request. Validate delivery to a controlled mailbox before public use.

### Accessibility regression tests

Install axe-core 4.14.1 with npm in a separate QA directory and run
python qa/accessibility.py with the path to axe.min.js as the argument.
The CI workflow repeats this test across ten screen states at three widths.
Automated tests cover selected WCAG A and AA rules. Manually review flagged
items and test with assistive technologies before a public release.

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
