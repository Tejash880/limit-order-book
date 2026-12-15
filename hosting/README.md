# Institutional Trader on Vercel

The public terminal is a manual deployment from this directory and sim/. It serves a static frontend and a Python API. It does not use the local SQLite database. Accounts start fresh. Do not publish the whole checkout.

## Storage and configuration

The initial migration is a template for an empty dedicated Supabase database. Replace SERVICE_HASH with the lower-case SHA-256 hex digest of a random 32-byte token encoded as hex (hash the UTF-8 text of the token). Store the token itself only in Vercel as TRADER_SERVICE_TOKEN. Set DB_URL to the project's HTTPS URL and DB_PUBLISHABLE to its publishable key. Never commit values. Do not reapply the initial migration to an existing project.

The trader schema is private and denies direct client table access. PostgREST exposes one RPC, trader_api. It runs with a fixed empty search path, requires the service token on every invocation, and has execute granted to anon for the server's publishable-key requests. This is flagged by Supabase's security advisor. Review grants and the RPC before changing it. Keep the service token server-side.

## Build and verification

Run python hosting/package_site.py from the checkout root. Submit the resulting JSON array as the files property of the Vercel deployment for institutional-trader-demo. Use the Other framework preset and the production environment. Test /health, /ready, /api/session, signup, recovery and save persistence. Changes to GitHub do not automatically deploy. Roll back by promoting a previously tested Vercel deployment with the same schema and environment settings.

## Account recovery

The hosted UI uses a one-time backup code shown at registration and after each password change. Save it privately. Lost codes cannot be retrieved. The hosted demo has no configured mail provider. The local SMTP and test mailbox instructions in sim/DEMO_ACCOUNTS.md apply to the standalone server. Never use a test mailbox on a public deployment.

All trading is simulated. The browser computes trades and balances. No funds, real trading, prizes or rankings are supported.
