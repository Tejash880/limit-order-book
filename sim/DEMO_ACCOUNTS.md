# Institutional Trader demo accounts

Run `python sim/demo_server.py` from the repository root, then open
`http://127.0.0.1:8765`. Use **Open Demo account** to register or **Connect to
account** to sign in. Python's standard library is enough for this server.

Each email address has its own demo balance, positions, pending orders, trade
history, and account settings in `sim/demo_accounts.sqlite3`. Passwords use
salted PBKDF2 hashes; sessions use random HttpOnly cookies. The server listens
on localhost by default. The trading interface and market data remain a browser
simulation. Orders do not route to a real exchange, and account balances are
simulated funds.

Run the account isolation test with `python -m unittest sim/test_demo_server.py`.

