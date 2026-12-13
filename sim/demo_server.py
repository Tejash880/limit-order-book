"""Local multi-user demo server for Institutional Trader.

Run: python sim/demo_server.py. Data lives in sim/demo_accounts.sqlite3.
This is a paper trading demo, not a brokerage or live execution service.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "demo_accounts.sqlite3"
COOKIE = "institutional_trader_session"
SESSION_SECONDS = 60 * 60 * 24 * 7
MAX_BODY = 1_000_000


@contextmanager
def connect():
    db = sqlite3.connect(DB_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        with db:
            yield db
    finally:
        db.close()


def init_db():
    with connect() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                first_name TEXT NOT NULL,
                last_name TEXT NOT NULL,
                phone TEXT NOT NULL DEFAULT '',
                account_type TEXT NOT NULL,
                hedge INTEGER NOT NULL DEFAULT 0,
                deposit INTEGER NOT NULL,
                leverage INTEGER NOT NULL,
                state TEXT,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires_at INTEGER NOT NULL
            );
        """)


def password_hash(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310_000)
    return f"{salt.hex()}:{digest.hex()}"


def verify_password(password, stored):
    try:
        salt_hex, expected = stored.split(":", 1)
        actual = password_hash(password, bytes.fromhex(salt_hex)).split(":", 1)[1]
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


class Handler(BaseHTTPRequestHandler):
    def send_json(self, status, payload, cookie=None):
        body = json.dumps(payload, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        size = int(self.headers.get("Content-Length", "0"))
        if size < 1 or size > MAX_BODY:
            raise ValueError("Invalid request size")
        data = json.loads(self.rfile.read(size))
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object")
        return data

    def user(self, db):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
            token = cookie[COOKIE].value
        except (KeyError, Exception):
            return None
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        return db.execute("""
            SELECT users.* FROM users JOIN sessions ON users.id=sessions.user_id
            WHERE sessions.token_hash=? AND sessions.expires_at>?
        """, (token_hash, int(time.time()))).fetchone()

    def session_cookie(self, db, user_id):
        token = secrets.token_urlsafe(32)
        db.execute("INSERT INTO sessions VALUES (?,?,?)", (
            hashlib.sha256(token.encode()).hexdigest(), user_id,
            int(time.time()) + SESSION_SECONDS))
        return f"{COOKIE}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESSION_SECONDS}"

    @staticmethod
    def profile(user):
        return {key: user[key] for key in (
            "id", "email", "first_name", "last_name", "phone",
            "account_type", "hedge", "deposit", "leverage")}

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/" or path == "/sim/orderbook_ui.html":
            body = (ROOT / "orderbook_ui.html").read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/api/me":
            with connect() as db:
                user = self.user(db)
                if user is None:
                    self.send_json(401, {"error": "Sign in to continue"})
                else:
                    self.send_json(200, {"user": self.profile(user),
                                         "state": json.loads(user["state"]) if user["state"] else None})
            return
        self.send_json(404, {"error": "Not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        if origin and urlparse(origin).netloc != host:
            self.send_json(403, {"error": "Invalid origin"})
            return
        try:
            data = self.read_json()
            if path == "/api/register":
                self.register(data)
            elif path == "/api/login":
                self.login(data)
            elif path == "/api/state":
                self.save_state(data)
            elif path == "/api/logout":
                self.logout()
            else:
                self.send_json(404, {"error": "Not found"})
        except (ValueError, json.JSONDecodeError) as exc:
            self.send_json(400, {"error": str(exc)})

    def register(self, data):
        email = str(data.get("email", "")).strip().lower()
        password = str(data.get("password", ""))
        first = str(data.get("first_name", "")).strip()
        last = str(data.get("last_name", "")).strip()
        phone = str(data.get("phone", "")).strip()
        account_type = str(data.get("account_type", "Forex Hedged USD"))
        deposit = int(data.get("deposit", 10000))
        leverage = int(data.get("leverage", 100))
        if not first or not last or len(first) > 80 or len(last) > 80:
            raise ValueError("Enter your first and last name")
        if "@" not in email or len(email) > 254:
            raise ValueError("Enter a valid email address")
        if len(password) < 10 or len(password) > 200:
            raise ValueError("Password must be 10–200 characters")
        if len(phone) > 40 or account_type not in ("Forex Hedged USD", "Forex Netting USD"):
            raise ValueError("Invalid account details")
        if not 1000 <= deposit <= 1_000_000 or leverage not in (10, 25, 50, 100):
            raise ValueError("Choose a valid demo deposit and leverage")
        if data.get("agree") is not True:
            raise ValueError("Accept the demo terms to continue")
        with connect() as db:
            try:
                cur = db.execute("""
                    INSERT INTO users (email,password_hash,first_name,last_name,phone,
                      account_type,hedge,deposit,leverage,created_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?)
                """, (email, password_hash(password), first, last, phone,
                      account_type, int(bool(data.get("hedge"))), deposit, leverage, int(time.time())))
            except sqlite3.IntegrityError:
                self.send_json(409, {"error": "An account already uses this email"})
                return
            cookie = self.session_cookie(db, cur.lastrowid)
            user = db.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()
            self.send_json(201, {"user": self.profile(user), "state": None}, cookie)

    def login(self, data):
        email = str(data.get("email", "")).strip().lower()
        password = str(data.get("password", ""))
        with connect() as db:
            user = db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
            if user is None or not verify_password(password, user["password_hash"]):
                self.send_json(401, {"error": "Incorrect email or password"})
                return
            cookie = self.session_cookie(db, user["id"])
            self.send_json(200, {"user": self.profile(user),
                                 "state": json.loads(user["state"]) if user["state"] else None}, cookie)

    def save_state(self, data):
        state = data.get("state")
        if not isinstance(state, dict) or not isinstance(state.get("account"), dict):
            raise ValueError("Invalid demo state")
        encoded = json.dumps(state, separators=(",", ":"))
        if len(encoded) > MAX_BODY:
            raise ValueError("Demo state is too large")
        with connect() as db:
            user = self.user(db)
            if user is None:
                self.send_json(401, {"error": "Session expired"})
                return
            db.execute("UPDATE users SET state=? WHERE id=?", (encoded, user["id"]))
            self.send_json(200, {"ok": True})

    def logout(self):
        with connect() as db:
            cookie = SimpleCookie()
            cookie.load(self.headers.get("Cookie", ""))
            if COOKIE in cookie:
                db.execute("DELETE FROM sessions WHERE token_hash=?", (
                    hashlib.sha256(cookie[COOKIE].value.encode()).hexdigest(),))
        self.send_json(200, {"ok": True}, f"{COOKIE}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0")


if __name__ == "__main__":
    init_db()
    server = ThreadingHTTPServer(("127.0.0.1", 8765), Handler)
    print("Institutional Trader demo: http://127.0.0.1:8765")
    server.serve_forever()

