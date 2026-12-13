import importlib.util
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener
from http.cookiejar import CookieJar


spec = importlib.util.spec_from_file_location("demo_server", Path(__file__).with_name("demo_server.py"))
demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(demo)


class DemoAccountTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        demo.DB_PATH = Path(cls.temp.name) / "test.sqlite3"
        demo.init_db()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), demo.Handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.temp.cleanup()

    def client(self):
        return build_opener(HTTPCookieProcessor(CookieJar()))

    def request(self, client, path, data=None):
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

    def register(self, client, email):
        return self.request(client, "/api/register", {
            "email": email, "password": "securepassword123", "first_name": "Demo",
            "last_name": "Trader", "deposit": 25000, "leverage": 50,
            "account_type": "Forex Hedged USD", "agree": True})

    def test_accounts_are_isolated_and_persistent(self):
        alice, bob = self.client(), self.client()
        status, response = self.request(alice, "/")
        self.assertEqual(status, 200)
        self.assertIn("Institutional Trader", response if isinstance(response, str) else str(response))
        status, created = self.register(alice, "alice@example.com")
        self.assertEqual(status, 201)
        self.assertEqual(created["user"]["deposit"], 25000)
        self.assertEqual(self.register(bob, "bob@example.com")[0], 201)
        state = {"account": {"balance": 24650, "positions": [{"ticket": 10001}],
                             "pendingOrders": [], "closedHistory": []}, "ticketCounter": 10002}
        self.assertEqual(self.request(alice, "/api/state", {"state": state})[0], 200)
        self.assertEqual(self.request(alice, "/api/me")[1]["state"], state)
        self.assertIsNone(self.request(bob, "/api/me")[1]["state"])
        self.assertEqual(self.request(self.client(), "/api/me")[0], 401)
        self.assertEqual(self.request(self.client(), "/api/state", {"state": state})[0], 401)
        self.assertEqual(self.request(alice, "/api/logout", {})[0], 200)
        self.assertEqual(self.request(alice, "/api/me")[0], 401)
        self.assertEqual(self.request(alice, "/api/login", {"email": "alice@example.com", "password": "wrong"})[0], 401)
        status, logged_in = self.request(alice, "/api/login", {"email": "alice@example.com", "password": "securepassword123"})
        self.assertEqual(status, 200)
        self.assertEqual(logged_in["state"], state)

    def test_invalid_registration_and_duplicate_email(self):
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
        self.assertIn("Password", response["error"])


if __name__ == "__main__":
    unittest.main()

