"""Local multi-user demo server for Institutional Trader.

Run: python sim/demo_server.py. Data lives in sim/demo_accounts.sqlite3.
This is a paper trading demo, not a brokerage or live execution service.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import signal
import smtplib
import sqlite3
import ssl
import sys
import threading
import time
import traceback
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from email.message import EmailMessage
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

hasher = PasswordHasher()
attempts: dict[str, deque[float]] = {}
lock = threading.Lock()
ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("TRADER_DB", str(ROOT / "demo_accounts.sqlite3")))
COOKIE = "institutional_trader_session"
SESSION_SECONDS = 60 * 60 * 24 * 7
MAX_BODY = 1_000_000
TERMINAL = (ROOT / "orderbook_ui.html").read_text("utf-8")
SCRIPT = TERMINAL.split("<script>",1)[1].split("</script>",1)[0]
SCRIPT_HASH = base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode()


def public_origin() -> str:
    origin = os.environ.get("TRADER_ORIGIN","")
    if origin and (not re.fullmatch(r"https://[a-z0-9-]+(?:\.[a-z0-9-]+)+",origin)
                   or not os.environ.get("TRADER_DB") or not DB_PATH.is_absolute()):
        raise ValueError("Set TRADER_ORIGIN to an HTTPS hostname and TRADER_DB to an absolute persistent path")
    return origin


ORIGIN = public_origin()
SMTP_HOST = os.environ.get("TRADER_SMTP_HOST", "")
SMTP_USER = os.environ.get("TRADER_SMTP_USER", "")
SMTP_PASSWORD = os.environ.get("TRADER_SMTP_PASSWORD", "")
SENDER = os.environ.get("TRADER_SMTP_FROM", "")
OUTBOX = os.environ.get("TRADER_TEST_OUTBOX", "")
if (ORIGIN or any((SMTP_HOST, SMTP_USER, SMTP_PASSWORD, SENDER))) and (
        OUTBOX or not all((SMTP_HOST, SMTP_USER, SMTP_PASSWORD, SENDER)) or not re.fullmatch(
            r"[^@\s<>]+@[^@\s<>]+", SENDER)):
    raise ValueError("Configure all TRADER_SMTP settings and disable the test mailbox")
if OUTBOX and (not Path(OUTBOX).is_absolute() or not Path(OUTBOX).is_dir()):
    raise ValueError("TRADER_TEST_OUTBOX requires an existing private absolute directory")
mail_slots = threading.BoundedSemaphore(3)
RECOVERY = ("/api/forgot", "/api/reset")
AUTH_ROUTES = ("/api/login","/api/register",*RECOVERY)


def deliver(email: str, code: str) -> None:
    message = EmailMessage()
    message["From"] = SENDER or "demo@example.test"
    message["To"] = email
    message["Subject"] = "Institutional Trader password recovery"
    message.set_content(f"Your one-time recovery code is {code}\nIt expires in 15 minutes. "
                        "If you did not request this, ignore this email.")
    if OUTBOX:
        path = Path(OUTBOX) / (secrets.token_hex(16) + ".eml")
        with path.open("xb") as mailbox:
            mailbox.write(message.as_bytes())
        return
    with smtplib.SMTP_SSL(SMTP_HOST, 465, timeout=6, context=ssl.create_default_context()) as smtp:
        smtp.login(SMTP_USER, SMTP_PASSWORD)
        smtp.send_message(message, to_addrs=[email])


def issue_code(email: str, request_id: str) -> None:
    try:
        code = secrets.token_hex(16)
        digest = hashlib.sha256(code.encode()).hexdigest()
        now = int(time.time())
        with connect() as db:
            db.execute("DELETE FROM recovery WHERE expires_at<=?", (now,))
            issued = db.execute("""INSERT INTO recovery(user_id,digest,expires_at)
                SELECT id,?,? FROM users WHERE email=?
                ON CONFLICT(user_id) DO UPDATE SET digest=excluded.digest,expires_at=excluded.expires_at
                WHERE recovery.expires_at<=?""",(digest,now+900,email,now+840))
            if not issued.rowcount:
                return
        try:
            deliver(email,code)
        except Exception:
            with connect() as db:
                db.execute("DELETE FROM recovery WHERE digest=?", (digest,))
            raise
    except Exception:
        logger.exception(request_id)
    finally:
        mail_slots.release()



auth_slots = threading.BoundedSemaphore(3)



@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    db = sqlite3.connect(DB_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        with db:
            yield db
    finally:
        db.close()


def init_db() -> None:
    with connect() as db:
        db.execute("PRAGMA journal_mode=WAL")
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


    migrate()


def migrate(up: bool = True) -> None:
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0, 1):
            raise RuntimeError("Unsupported schema")
        if up:
            db.execute("""CREATE TABLE IF NOT EXISTS recovery (
                user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                digest TEXT NOT NULL UNIQUE CHECK(length(digest)=64),
                expires_at INTEGER NOT NULL CHECK(expires_at>0))""")
            db.execute("CREATE INDEX IF NOT EXISTS recovery_expiry ON recovery(expires_at)")
        else:
            db.execute("DROP TABLE IF EXISTS recovery")
        if version == int(up):
            return
        if up:
            db.execute("ALTER TABLE users ADD COLUMN revision INTEGER NOT NULL DEFAULT 0 CHECK(revision>=0)")
            db.execute("CREATE INDEX session_owner ON sessions(user_id)")
            db.execute("CREATE INDEX expiry ON sessions(expires_at)")
            db.execute("CREATE UNIQUE INDEX email_ci ON users(email COLLATE NOCASE)")
            for operation in ("INSERT", "UPDATE"):
                db.execute(f"""CREATE TRIGGER check_{operation} BEFORE {operation} ON users
                    WHEN NEW.deposit NOT BETWEEN 1000 AND 1000000 OR NEW.leverage NOT IN (10,25,50,100)
                    OR NEW.hedge NOT IN (0,1) OR NEW.account_type NOT IN ('Forex Hedged USD','Forex Netting USD')
                    OR (NEW.state IS NOT NULL AND NOT json_valid(NEW.state))
                    BEGIN SELECT RAISE(ABORT,'Invalid demo account'); END""")
            db.execute("PRAGMA user_version=1")
        else:
            db.execute("DROP TRIGGER check_INSERT")
            db.execute("DROP TRIGGER check_UPDATE")
            db.execute("DROP INDEX session_owner")
            db.execute("DROP INDEX expiry")
            db.execute("DROP INDEX email_ci")
            db.execute("ALTER TABLE users DROP COLUMN revision")
            db.execute("PRAGMA user_version=0")


def password_hash(password: str, salt: bytes | None = None) -> str:
    if salt is None:
        return hasher.hash(password)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310_000)
    return f"{salt.hex()}:{digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    if stored.startswith("$argon2id$"):
        try:
            return hasher.verify(stored,password)
        except (VerificationError, InvalidHashError):
            return False
    try:
        salt_hex, expected = stored.split(":", 1)
        actual = password_hash(password, bytes.fromhex(salt_hex)).split(":", 1)[1]
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


LEGACY_SYMBOLS = frozenset({"BTCUSD", "ETHUSD", "XAUUSD", "EURUSD", "GBPUSD", "USDJPY", "US500", "NAS100"})


# The embedded catalog is shared by the standalone terminal and hosted API.
CATALOG = json.loads(TERMINAL.split('id="market-catalog">', 1)[1].split("</script>", 1)[0])
SYMBOLS = frozenset(row[0] for row in CATALOG["instruments"])
if not LEGACY_SYMBOLS <= SYMBOLS or len(SYMBOLS) != len(CATALOG["instruments"]):
    raise ValueError("Duplicate or missing instrument")
for ticker, _, _, _, currency, seed, scale, digits, units in CATALOG["instruments"]:
    if (not re.fullmatch(r"[A-Z0-9.&-]{1,16}", ticker) or CATALOG["rates"][currency] <= 0
            or scale not in (1, 10**digits) or seed * scale <= 6 or units <= 0):
        raise ValueError("Invalid instrument definition")


def check_state(state: dict[str, Any]) -> None:
    account = state["account"]
    counter = state.get("ticketCounter")
    if "marketPrice" in state:
        price = state["marketPrice"]
        if type(price) is not int or not 0 < price < 10**15:
            raise ValueError("Invalid market price")
    multi = "marketPrices" in state or "activeSymbol" in state
    if multi:
        prices = state.get("marketPrices")
        active = state.get("activeSymbol")
        if (not isinstance(prices, dict) or frozenset(prices) not in (LEGACY_SYMBOLS, SYMBOLS)
                or not isinstance(active, str) or active not in prices):
            raise ValueError("Invalid instrument selection")
        if "marketPrice" in state or any(type(v) is not int or not 0 < v < 10**15 for v in prices.values()):
            raise ValueError("Invalid instrument prices")
    if set(state) - {"marketPrice","marketPrices","activeSymbol"} != {"account","ticketCounter"} or type(counter) is not int or not 10001 <= counter <= 2**53-1:
        raise ValueError("Invalid ticket counter")
    if set(account) != {"positions","pendingOrders","closedHistory","balance"}:
        raise ValueError("Invalid account fields")

    def number(value: object) -> bool:
        return isinstance(value, (float,int)) and not isinstance(value,bool) and abs(value)<1e15 and math.isfinite(value)

    if not number(account["balance"]):
        raise ValueError("Invalid balance")
    seen = set()
    for group, fields in (
        ("positions", "time sym qty openPrice sl tp"),
        ("pendingOrders", "id price"),
        ("closedHistory", "closeTime openPrice closePrice profit"),
    ):
        rows = account[group]
        if not isinstance(rows,list) or len(rows)>5000:
            raise ValueError("Invalid rows")
        for row in rows:
            if group=="pendingOrders" and isinstance(row,dict) and "sl" in row:
                expected = "id price sl tp"
            else:
                expected = fields
            if multi and group != "positions":
                expected += " sym"
            if not isinstance(row,dict) or set(row)!=set(expected.split()) | {"ticket","type","volume"}:
                raise ValueError("Invalid trade fields")
            ticket = row["ticket"]
            if type(ticket) is not int or not 10001 <= ticket < counter or ticket in seen:
                raise ValueError("Invalid trade ticket")
            seen.add(ticket)
            pending = group=="pendingOrders"
            if row["type"] not in (("BUY LIMIT","SELL LIMIT") if pending else ("BUY","SELL")):
                raise ValueError("Invalid side")
            if pending and row["id"] != f"lmt_{ticket}":
                raise ValueError("Invalid order")
            symbol = row.get("sym", "BTCUSD")
            if not isinstance(symbol, str) or symbol not in state.get("marketPrices", {"BTCUSD"}):
                raise ValueError("Invalid symbol")
            for key in ("time","closeTime"):
                if key in row and not re.fullmatch(r"[\w\s:.,\u200e\u200f]+",row[key]) :
                    raise ValueError("Invalid time")
            for key in ("volume","qty","price","openPrice","closePrice","profit","sl","tp"):
                if key in row and not (key in ("sl","tp") and row[key] is None) and (not number(row[key]) or (key!="profit" and row[key]<=0)):
                        raise ValueError("Invalid trade value")
            if row["volume"]>1000 or not float(row["volume"]*10).is_integer():
                raise ValueError("Invalid lot size")
            if group=="positions" and (type(row["qty"]) is not int or row["qty"] != round(row["volume"]*10)):
                raise ValueError("Inconsistent fill quantity")


class ErrorFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        frames = traceback.extract_tb(record.exc_info[2]) if record.exc_info else []
        return json.dumps({"timestamp":record.created,"level":"error","request_id":record.getMessage(),
                           "frames":[[Path(f.filename).name, f.name, f.lineno] for f in frames]})

logger = logging.getLogger("demo.errors")
logger.propagate = False
stream = logging.StreamHandler()
stream.setFormatter(ErrorFormatter())
logger.addHandler(stream)


class Handler(BaseHTTPRequestHandler):
    timeout = 10
    owner_id: int | None = None
    db_seconds = 0.0

    @contextmanager
    def measure_sql(self) -> Iterator[None]:
        started = time.monotonic()
        try:
            yield
        finally:
            self.db_seconds += time.monotonic() - started

    def log_message(self, format: str, *args: object) -> None:
        # The default access log contains raw request targets.
        self.access_logged = True

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        self.status = code

    def record(self, level: str, event: str) -> None:
        line = json.dumps({"timestamp":time.time(), "request_id":self.request_id, "level":level,
            "event":event, "user_id":self.owner_id, "status":getattr(self,"status",None),
            "db_ms":round(self.db_seconds*1000,2), "duration_ms":round((time.monotonic()-self.started)*1000,2)})
        # Serialize with exception records emitted by the same stream handler.
        stream.acquire()
        try:
            sys.stderr.write(line + "\n")
            sys.stderr.flush()
        finally:
            stream.release()

    def end_headers(self) -> None:
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("X-Content-Type-Options","nosniff")
        if ORIGIN:
            self.send_header("Strict-Transport-Security","max-age=31536000")
        self.send_header("Content-Security-Policy",f"default-src 'none'; img-src data:; script-src 'sha256-{SCRIPT_HASH}'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'")
        super().end_headers()

    def handle(self) -> None:
        self.started = time.monotonic()
        self.request_id = secrets.token_hex(12)
        try:
            super().handle()
        except (ConnectionError, TimeoutError):
            self.record("info","disconnect")
        except sqlite3.OperationalError:
            logger.exception(self.request_id)
            self.send_json(503,{"error":"Account storage temporarily unavailable"})
        except Exception:
            logger.exception(self.request_id)
            self.send_json(500,{"error":"Request failed"})
        finally:
            if hasattr(self,"status"):
                self.record("error" if str(self.status).startswith("5") else "info","request")


    def send_json(self, status: int, payload: dict[str, Any], cookie: str | None = None) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if cookie is not None:
            self.send_header("Set-Cookie", cookie + ("; Secure" if ORIGIN or isinstance(self.connection, ssl.SSLSocket) else ""))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self) -> dict[str, Any]:
        if self.headers.get_content_type() != "application/json":
            raise ValueError("Expected JSON")
        size = int(self.headers.get("Content-Length", "0"))
        if size < 1 or size > MAX_BODY:
            raise ValueError("Invalid request size")
        raw = self.rfile.read(size)
        if len(raw)!=size:
            raise ValueError("Incomplete body")
        data = json.loads(raw.decode("utf8"))
        json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf8")
        if not isinstance(data, dict):
            raise TypeError("Expected a JSON object")
        return data

    def user(self, db: sqlite3.Connection) -> sqlite3.Row | None:
        cookie: SimpleCookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
            token = cookie[COOKIE].value
        except (KeyError, CookieError):
            return None
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        with self.measure_sql():
            row: sqlite3.Row | None = db.execute("""
            SELECT users.* FROM users JOIN sessions ON users.id=sessions.user_id
            WHERE sessions.token_hash=? AND sessions.expires_at>?
        """, (token_hash, int(time.time()))).fetchone()
        if row is not None:
            self.owner_id = row["id"]
        return row

    def session_cookie(self, db: sqlite3.Connection, user_id: int | None) -> str:
        db.execute("DELETE FROM sessions WHERE expires_at<=?",(int(time.time()),))
        token = secrets.token_urlsafe(32)
        db.execute("INSERT INTO sessions VALUES (?,?,?)", (
            hashlib.sha256(token.encode()).hexdigest(), user_id,
            int(time.time()) + SESSION_SECONDS))
        return f"{COOKIE}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESSION_SECONDS}"

    @staticmethod
    def profile(user: sqlite3.Row) -> dict[str, Any]:
        return {key: user[key] for key in (
            "id", "revision", "email", "first_name", "last_name", "phone",
            "account_type", "hedge", "deposit", "leverage")}

    def do_GET(self) -> None:
        path = self.path
        if path in ("/health", "/ready"):
            try:
                if not DB_PATH.is_file():
                    self.send_json(503,{"ready":False})
                    return
                with self.measure_sql(), connect() as db:
                    db.execute("SELECT revision FROM users LIMIT 1").fetchone()
                    db.execute("SELECT user_id FROM sessions LIMIT 1").fetchone()
                self.send_json(200,{"ready":True})
            except sqlite3.Error:
                self.send_json(503,{"ready":False})
            return
        if path == "/" or path == "/sim/orderbook_ui.html":
            body = TERMINAL.encode()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path in ("/api/me","/api/session"):
            with connect() as db:
                user = self.user(db)
                if user is None:
                    if path == "/api/session":
                        self.send_json(200, {"user": None})
                    else:
                        self.send_json(401, {"error": "Sign in to continue"})
                else:
                    self.send_json(200, {"user": self.profile(user),
                                         "state": json.loads(user["state"]) if user["state"] else None})
            return
        self.send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        path = self.path
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        if (ORIGIN and (origin != ORIGIN or "https://" + host != ORIGIN)) or (
                not ORIGIN and origin and origin != "http://" + host):
            self.send_json(403, {"error": "Invalid origin"})
            return
        try:
            if path == "/api/register" and (DB_PATH.parent / "registration.disabled").is_file():
                self.send_json(503,{"error":"Registration temporarily paused."})
                return
            if path in AUTH_ROUTES:
                address = self.client_address[0]
                if ORIGIN:
                    address = str(ipaddress.ip_address(self.headers.get("X-Real-IP","")))
                if path in RECOVERY:
                    address = path + ":" + address
                with lock:
                    if len(attempts) >= 4096:
                        for key in list(attempts):
                            if not attempts[key] or attempts[key][-1] <= time.monotonic()-60:
                                del attempts[key]
                        if len(attempts)>=4096 and address not in attempts:
                            self.send_json(429,{"error":"Busy. Try again shortly."})
                            return
                    queue = attempts.setdefault(address,deque())
                    now = time.monotonic()
                    while queue and queue[0] <= now-60:
                        queue.popleft()
                    if len(queue)>=(6 if path in RECOVERY else 30):
                        self.send_json(429,{"error":"Please wait a minute before trying again."})
                        return
                    queue.append(now)
            data = self.read_json()
            allowed = {"/api/forgot":{"email"}, "/api/reset":{"code","password"}, "/api/register":{"first_name","last_name","phone","account_type","hedge","email","password","agree","deposit","leverage"},
                       "/api/login":{"email","password"}, "/api/state":{"state","revision","owner"}, "/api/logout":set()}
            if path in allowed and set(data)-allowed[path]:
                raise ValueError("Unexpected fields")
            for key in ("email","password","first_name","last_name","phone","account_type"):
                if key in data and (not isinstance(data[key],str) or len(data[key])>254 or "\x00" in data[key]):
                    raise ValueError("Invalid text")
            for key in ("deposit","leverage","owner","revision"):
                if key in data and type(data[key]) is not int:
                    raise ValueError("Expected integer")
            if type(data.get("hedge",False)) is not bool:
                raise ValueError("Invalid hedge mode")
            if path in AUTH_ROUTES:
                if not auth_slots.acquire(timeout=2):
                    self.send_json(503,{"error":"Busy. Try again shortly."})
                    return
                try:
                    if path == "/api/register":
                        self.register(data)
                    elif path == "/api/forgot":
                        self.forgot(data)
                    elif path == "/api/reset":
                        self.reset_password(data)
                    else:
                        self.login(data)
                finally:
                    auth_slots.release()
            elif path == "/api/state":
                self.save_state(data)
            elif path == "/api/logout":
                self.logout()
            else:
                self.send_json(404, {"error": "Not found"})
        except (ValueError, TypeError, RecursionError, OverflowError):
            self.send_json(400, {"error": "Check the submitted fields and try again."})

    def forgot(self, data: dict[str, Any]) -> None:
        email = str(data.get("email","")).strip().lower()
        if not re.fullmatch(r"[a-z0-9._+%-]+@[a-z0-9.-]+\.[a-z]{2,}",email):
            raise ValueError("Invalid address")
        if not (OUTBOX or SMTP_HOST):
            self.send_json(503,{"error":"Email delivery is not configured. Contact the demo operator."})
            return
        if not mail_slots.acquire(blocking=False):
            self.send_json(503,{"error":"Please try again shortly."})
            return
        threading.Thread(target=issue_code,args=(email,self.request_id),daemon=False).start()
        self.send_json(202,{"ok":True})

    def reset_password(self, data: dict[str, Any]) -> None:
        code = data.get("code")
        password = str(data.get("password",""))
        if not isinstance(code,str) or not re.fullmatch("[0-9a-f]{32}",code) or not (
                10<=len(password)<=200 and password.strip()):
            raise ValueError("Invalid recovery fields")
        digest = hashlib.sha256(code.encode()).hexdigest()
        with connect() as db:
            match = db.execute("SELECT user_id FROM recovery WHERE digest=? AND expires_at>?",
                               (digest,int(time.time()))).fetchone()
            if match is not None:
                hashed = password_hash(password)
                consumed = db.execute("DELETE FROM recovery WHERE digest=? AND expires_at>?",
                                      (digest,int(time.time())))
                if consumed.rowcount:
                    db.execute("UPDATE users SET password_hash=? WHERE id=?", (hashed,match[0]))
                    db.execute("DELETE FROM sessions WHERE user_id=?", (match[0],))
                    db.commit()
                    self.send_json(200,{"ok":True})
                    return
        self.send_json(400,{"error":"Invalid or expired code. Request a new one."})

    def register(self, data: dict[str, Any]) -> None:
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
        if not re.fullmatch(r"[a-z0-9._+%-]+@[a-z0-9.-]+\.[a-z]{2,}",email) or len(email) > 254:
            raise ValueError("Enter a valid email address")
        if not password.strip() or len(password) < 10 or len(password) > 200:
            raise ValueError("Password must be 10 to 200 characters")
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
            db.commit()
            self.send_json(201, {"user": self.profile(user), "state": None}, cookie)

    def login(self, data: dict[str, Any]) -> None:
        email = str(data.get("email", "")).strip().lower()
        password = str(data.get("password", ""))
        with connect() as db:
            with self.measure_sql():
                user = db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
            if user is None or not verify_password(password, user["password_hash"]):
                self.send_json(401, {"error": "Incorrect email or password"})
                return
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM users WHERE id=? AND password_hash=?",
                          (user["id"],user["password_hash"])).fetchone() is None:
                self.send_json(401,{"error":"Password changed. Sign in again."})
                return
            if not user["password_hash"].startswith("$argon2id$"):
                db.execute("UPDATE users SET password_hash=? WHERE id=?",(password_hash(password),user["id"]))
            cookie = self.session_cookie(db, user["id"])
            db.commit()
            self.send_json(200, {"user": self.profile(user),
                                 "state": json.loads(user["state"]) if user["state"] else None}, cookie)

    def save_state(self, data: dict[str, Any]) -> None:
        state = data.get("state")
        if not isinstance(state, dict) or not isinstance(state.get("account"), dict):
            raise TypeError("Invalid demo state")
        check_state(state)
        encoded = json.dumps(state, separators=(",", ":"))
        if len(encoded) > MAX_BODY:
            raise ValueError("Demo state is too large")
        with connect() as db:
            user = self.user(db)
            if user is None:
                self.send_json(401, {"error": "Session expired"})
                return
            revision = data.get("revision")
            if (type(revision) is int and data.get("owner")==user["id"] and
                    revision >= 0 and revision+1 == user["revision"] and encoded == user["state"]):
                self.send_json(200, {"revision": user["revision"]})
                return
            if type(revision) is not int or data.get("owner") != user["id"] or revision != user["revision"]:
                self.send_json(409, {"error": "Account changed. Reload before continuing."})
                return
            with self.measure_sql():
                changed = db.execute("UPDATE users SET state=?, revision=revision+1 WHERE id=? AND revision=?",
                                     (encoded, user["id"], revision))
                db.commit()
            if not changed.rowcount:
                self.send_json(409, {"error": "Another tab saved first. Reload."})
                return
            self.send_json(200, {"revision": revision + 1})

    def logout(self) -> None:
        with connect() as db:
            cookie: SimpleCookie = SimpleCookie()
            cookie.load(self.headers.get("Cookie", ""))
            if COOKIE in cookie:
                db.execute("DELETE FROM sessions WHERE token_hash=?", (
                    hashlib.sha256(cookie[COOKIE].value.encode()).hexdigest(),))
        self.send_json(200, {"ok": True}, f"{COOKIE}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0")


class DemoServer(ThreadingHTTPServer):
    request_queue_size = 128
    daemon_threads = False


def main() -> None:
    init_db()
    # Keep the WAL open across short requests so SQLite need not recreate it for each save.
    with connect(), DemoServer(("127.0.0.1", 8765), Handler) as server:
        stop = threading.Event()
        def shutdown(signum: int, frame: object) -> None:
            stop.set()
        signal.signal(signal.SIGINT, shutdown)
        signal.signal(signal.SIGTERM, shutdown)
        server.timeout = 0.25
        while not stop.is_set():
            server.handle_request()


if __name__ == "__main__":
    main()
