import json
import tempfile
import threading
import unittest
from http.cookiejar import CookieJar
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, OpenerDirector, Request, build_opener

from sim import demo_server as demo


class DemoAccountTests(unittest.TestCase):
    temp: tempfile.TemporaryDirectory[str]
    server: ThreadingHTTPServer
    base: str
    thread: threading.Thread
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        demo.DB_PATH = Path(cls.temp.name) / "test.sqlite3"
        demo.init_db()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), demo.Handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.temp.cleanup()

    def client(self) -> OpenerDirector:
        return build_opener(HTTPCookieProcessor(CookieJar()))

    def request(self, client: OpenerDirector, path: str, data: dict[str, Any] | None = None) -> tuple[int, Any]:
        request = Request(self.base + path, data=None if data is None else json.dumps(data).encode(),
                          headers={} if data is None else {"Content-Type": "application/json"})
        try:
            response = client.open(request)
        except HTTPError as error:
            response = error
        with response:
            if response.headers.get_content_type() == "application/json":
                return response.status, json.load(response)
            return response.status, response.read().decode()

    def register(self, client: OpenerDirector, email: str) -> tuple[int, Any]:
        return self.request(client, "/api/register", {
            "email": email, "password": "securepassword123", "first_name": "Demo",
            "last_name": "Trader", "deposit": 25000, "leverage": 50,
            "account_type": "Forex Hedged USD", "agree": True})

    def test_accounts_are_isolated_and_persistent(self) -> None:
        alice, bob = self.client(), self.client()
        status, response = self.request(alice, "/")
        self.assertEqual(status, 200)
        self.assertIn("Institutional Trader", response if isinstance(response, str) else str(response))
        status, created = self.register(alice, "alice@example.com")
        self.assertEqual(status, 201)
        self.assertEqual(created["user"]["deposit"], 25000)
        self.assertEqual(self.register(bob, "bob@example.com")[0], 201)
        state = {"account": {"balance": 24650, "positions": [{"ticket": 10001, "time":"12:30:01","sym":"BTCUSD","type":"BUY","qty":10,"volume":1,"openPrice":100,"sl":None,"tp":None}],
                             "pendingOrders": [], "closedHistory": []}, "ticketCounter": 10002, "marketPrice": 69005}
        self.assertEqual(self.request(alice, "/api/state", {"owner": created["user"]["id"], "revision": 0, "state": state})[0], 200)
        self.assertEqual(self.request(alice, "/api/me")[1]["state"], state)
        self.assertIsNone(self.request(bob, "/api/me")[1]["state"])
        self.assertEqual(self.request(self.client(), "/api/me")[0], 401)
        self.assertEqual(self.request(self.client(), "/api/state", {"owner": created["user"]["id"], "revision": 0, "state": state})[0], 401)
        self.assertEqual(self.request(alice, "/api/logout", {})[0], 200)
        self.assertEqual(self.request(alice, "/api/me")[0], 401)
        self.assertEqual(self.request(alice, "/api/login", {"email": "alice@example.com", "password": "wrong"})[0], 401)
        status, logged_in = self.request(alice, "/api/login", {"email": "alice@example.com", "password": "securepassword123"})
        self.assertEqual(status, 200)
        self.assertEqual(logged_in["state"], state)

    def test_boundaries(self) -> None:
        client = self.client()
        value: object
        for value in (None, [], {}, 0, -1, 1.2, "10000", True, 2**63, float("inf"), float("nan")):
            with self.subTest(value=value):
                data = {"email":"demo@example.test","first_name":"Jane","last_name":"Doe",
                        "password":"example-only", "agree":True, "deposit":value}
                self.assertEqual(self.request(client,"/api/register",data)[0],400)
        self.assertEqual(self.request(client,"/api/login",{"email":None})[0],400)
        self.assertEqual(self.request(client,"/api/me?x=1")[0],404)

    def test_password_upgrade_and_cookie(self) -> None:
        self.assertTrue(demo.password_hash("sample").startswith("$argon2id$"))
        legacy = demo.password_hash("sample", b"0123456789abcdef")
        self.assertTrue(demo.verify_password("sample",legacy))
        client = self.client()
        self.register(client,"private@example.test")
        with client.open(self.base+"/api/me") as response:
            self.assertEqual(response.headers["X-Frame-Options"],"DENY")
            self.assertIsNotNone(response.headers["Content-Security-Policy"])
        self.assertEqual(self.request(client,"/api/session")[0],200)
        self.assertEqual(self.request(client,"/api/logout",{})[0],200)
        self.assertIsNone(self.request(client,"/api/session")[1]["user"])

    def test_market_price_checkpoint(self) -> None:
        state: dict[str, Any] = {"account":{"balance":100,"positions":[],"pendingOrders":[],"closedHistory":[]},"ticketCounter":10001}
        demo.check_state(state)
        for invalid in [0, -1, False, 1.5, None, "69005", 10**15]:
            with self.subTest(price=invalid), self.assertRaises(ValueError):
                demo.check_state({**state, "marketPrice":invalid})

    def test_multi_market_snapshots(self) -> None:
        prices = dict.fromkeys(demo.SYMBOLS, 10000)
        order = {"ticket":10001, "type":"BUY LIMIT", "id":"lmt_10001", "price":10844, "volume":0.1, "sym":"EURUSD"}
        state: dict[str, Any] = {"account":{"balance":100,"positions":[],"pendingOrders":[order],"closedHistory":[]},
                                 "ticketCounter":10002, "marketPrices":prices, "activeSymbol":"ETHUSD"}
        demo.check_state(state)
        legacy = dict.fromkeys(demo.LEGACY_SYMBOLS, 10000)
        demo.check_state({**state, "marketPrices":legacy})
        with self.assertRaises(ValueError):
            demo.check_state({**state, "marketPrices":legacy, "activeSymbol":"AAPL"})
        for ticker in demo.SYMBOLS:
            with self.subTest(instrument=ticker):
                order["sym"] = ticker
                demo.check_state({**state, "activeSymbol":ticker})
        order["sym"] = "EURUSD"
        changes: dict[str, Any]
        for changes in ({"activeSymbol":"UNKNOWN"}, {"activeSymbol":[]}, {"marketPrices":{}},
                        {"marketPrices":{**prices,"EURUSD":False}}, {"marketPrice":123}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                demo.check_state({**state, **changes})
        for invalid in ("UNKNOWN", None, 123):
            with self.assertRaises(ValueError):
                demo.check_state({**state, "account":{**state["account"], "pendingOrders":[{**order, "sym":invalid}]}})

    def test_bad_snapshots(self) -> None:
        import random
        rng = random.Random(42)
        for _ in range(100):
            state: dict[str, Any] = {"account":{"balance":100,"positions":[],"pendingOrders":[],"closedHistory":[]},"ticketCounter":10001}
            state["account"][rng.choice(["positions","closedHistory","pendingOrders"])] = [{"ticket":rng.randrange(10001)}]
            with self.assertRaises(ValueError):
                demo.check_state(state)

    def test_mail_delivery_failure(self) -> None:
        from unittest.mock import patch
        email = "delivery@example.test"
        with patch.object(demo,"attempts",{}), patch.object(demo,"OUTBOX",""), patch.object(
                demo,"SMTP_HOST","smtp.example.test"), patch.object(demo,"SENDER","sender@example.test"):
            self.assertEqual(self.register(self.client(),email)[0],201)
            with patch("smtplib.SMTP_SSL",side_effect=TimeoutError), patch.object(
                    demo.logger,"exception") as report:
                self.assertTrue(demo.mail_slots.acquire(timeout=1))
                demo.issue_code(email,"test-request")
                report.assert_called_once_with("test-request")
            with demo.connect() as db:
                self.assertIsNone(db.execute("SELECT digest FROM recovery JOIN users ON users.id=user_id "
                                             "WHERE email=?",(email,)).fetchone())
            with patch("smtplib.SMTP_SSL") as smtp:
                demo.deliver(email,"fixture")
                sender = smtp.return_value.__enter__.return_value
                sender.login.assert_called_once()
                sender.send_message.assert_called_once()
                self.assertEqual(sender.send_message.call_args.kwargs["to_addrs"],[email])

    def test_password_recovery(self) -> None:
        import hashlib
        import re
        import time
        from concurrent.futures import ThreadPoolExecutor
        from unittest.mock import patch

        def inbox(folder: str) -> str:
            for _ in range(200):
                for message in Path(folder).glob("*.eml"):
                    code = re.search(r"code is ([0-9a-f]{32})",message.read_text("utf8"))
                    if code:
                        return code[1]
                time.sleep(0.02)
            self.fail("No recovery email")

        with tempfile.TemporaryDirectory() as folder, patch.object(demo,"OUTBOX",folder), patch.object(
                demo,"attempts",{}):
            first, second, guest = self.client(),self.client(),self.client()
            email = "recover@example.test"
            profile = {"email":email,"password":"securepassword123"}
            self.assertEqual(self.register(first,email)[0],201)
            self.assertEqual(self.request(second,"/api/login",profile)[0],200)
            for address in ("absent@example.test",email):
                self.assertEqual(self.request(guest,"/api/forgot",{"email":address}),(202,{"ok":True}))
            code = inbox(folder)
            reset = {"code":code,"password":"updated-secret-123"}
            with demo.connect() as db:
                row = db.execute("SELECT digest FROM recovery").fetchone()
                self.assertEqual(row[0],hashlib.sha256(code.encode()).hexdigest())
                db.execute("UPDATE recovery SET expires_at=1")
            self.assertEqual(self.request(guest,"/api/reset",reset)[0],400)
            with tempfile.TemporaryDirectory() as next_folder, patch.object(demo,"OUTBOX",next_folder):
                self.assertEqual(self.request(guest,"/api/forgot",{"email":email})[0],202)
                reset["code"] = inbox(next_folder)
            self.assertEqual(self.request(guest,"/api/reset",{**reset,"password":"short"})[0],400)
            with ThreadPoolExecutor(2) as pool:
                results = [pool.submit(self.request,self.client(),"/api/reset",reset) for _ in range(2)]
                self.assertEqual(sorted(f.result()[0] for f in results),[200,400])
            for client in (first,second):
                self.assertEqual(self.request(client,"/api/me")[0],401)
            self.assertEqual(self.request(guest,"/api/login",profile)[0],401)
            profile["password"] = reset["password"]
            self.assertEqual(self.request(guest,"/api/login",profile)[0],200)
            self.assertEqual(self.request(guest,"/api/reset",reset)[0],400)

    def test_request_record_is_one_write(self) -> None:
        import time
        from unittest.mock import patch
        handler = object.__new__(demo.Handler)
        handler.started = time.monotonic()
        handler.request_id = "sample"
        with patch("sys.stderr") as output:
            handler.record("info","request")
            output.write.assert_called_once()
            line = output.write.call_args.args[0]
            self.assertTrue(line.endswith("\n"))
            self.assertEqual(json.loads(line)["request_id"],"sample")

    def test_redaction(self) -> None:
        import logging
        import sys
        try:
            raise ValueError("private-sentinel")
        except ValueError:
            record = logging.LogRecord("demo",40,"",1,"request-id",(),sys.exc_info())
        line = demo.ErrorFormatter().format(record)
        self.assertNotIn("private-sentinel",line)
        self.assertTrue(json.loads(line)["frames"])

    def test_schema(self) -> None:
        import sqlite3
        demo.migrate(False)
        demo.migrate(False)
        demo.init_db()
        demo.init_db()
        with demo.connect() as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0],"wal")
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertIn("session_owner", db.execute("EXPLAIN QUERY PLAN SELECT * FROM sessions WHERE user_id=1").fetchone()[3])
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO sessions VALUES ('invalid',-1,1)")

    def test_limit_and_pause(self) -> None:
        import time
        from collections import deque
        from unittest.mock import patch
        with patch.object(demo,"attempts",{"127.0.0.1":deque([time.monotonic()]*30)}):
            self.assertEqual(self.request(self.client(),"/api/login",{})[0],429)
        flag = demo.DB_PATH.parent/"registration.disabled"
        flag.touch()
        try:
            self.assertEqual(self.request(self.client(),"/api/register",{})[0],503)
        finally:
            flag.unlink()

    def test_missing_storage(self) -> None:
        from unittest.mock import patch
        missing = Path(self.temp.name)/"offline.db"
        with patch.object(demo,"DB_PATH",missing):
            for route in ("/health","/ready"):
                self.assertEqual(self.request(self.client(),route),(503,{"ready":False}))
            self.assertFalse(missing.exists())
        self.assertEqual(self.request(self.client(),"/ready"),(200,{"ready":True}))

    def test_save_replay(self) -> None:
        client = self.client()
        owner = self.register(client, "retry@example.test")[1]["user"]["id"]
        payload = {"owner":owner, "revision":0, "state":{"account":{
            "balance":25000,"positions":[],"pendingOrders":[],"closedHistory":[]},"ticketCounter":10001}}
        for _ in range(3):
            self.assertEqual(self.request(client,"/api/state",payload),(200,{"revision":1}))
        self.assertEqual(self.request(client,"/api/me")[1]["user"]["revision"],1)

    def test_public_proxy(self) -> None:
        from unittest.mock import patch
        origin = "https://demo.example.test"
        with patch.object(demo,"ORIGIN",origin):
            headers = {"Origin":origin,"Host":"demo.example.test","X-Real-IP":"192.0.2.10",
                       "Content-Type":"application/json"}
            body = {"email":"proxy@example.test","password":"securepassword123",
                    "first_name":"Demo","last_name":"Trader","deposit":25000,"leverage":50,"agree":True}
            with self.client().open(Request(self.base+"/api/register",json.dumps(body).encode(),headers)) as response:
                self.assertEqual(response.status,201)
                for attr in ("Secure","SameSite=Strict","HttpOnly"):
                    self.assertIn(attr,response.headers["Set-Cookie"])
                self.assertIn("sha256-",response.headers["Content-Security-Policy"])
                self.assertIn("max-age=",response.headers["Strict-Transport-Security"])
            self.assertEqual(self.request(self.client(),"/api/logout",{})[0],403)

    def test_concurrent_save(self) -> None:
        from concurrent.futures import ThreadPoolExecutor
        client = self.client()
        owner = self.register(client, "race@example.test")[1]["user"]["id"]
        payload = {"owner": owner, "revision": 0, "state": {"account": {
            "balance": 25000, "positions": [], "pendingOrders": [], "closedHistory": []}, "ticketCounter": 10001}}
        with ThreadPoolExecutor(2) as pool:
            results = [pool.submit(self.request, client, "/api/state",
                       {**payload, "state":{**payload["state"],"ticketCounter":counter}})
                       for counter in (10001,10002)]
            self.assertEqual(sorted(r.result()[0] for r in results), [200, 409])

    def test_invalid_registration_and_duplicate_email(self) -> None:
        client = self.client()
        self.assertEqual(self.register(client, "taken@example.com")[0], 201)
        status, response = self.register(self.client(), "taken@example.com")
        self.assertEqual(status, 409)
        self.assertIn("already uses", response["error"])
        status, response = self.request(self.client(), "/api/register", {
            "email": "bad@example.com", "password": "short", "first_name": "Bad",
            "last_name": "Password", "deposit": 10000, "leverage": 100,
            "account_type": "Forex Hedged USD", "agree": True})
        self.assertEqual(status, 400)
        self.assertIn("fields", response["error"])


if __name__ == "__main__":
    unittest.main()

