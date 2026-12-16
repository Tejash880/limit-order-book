"""Vercel entry point for the practice terminal. No local database writes."""

import hashlib
import json
import os
import re
import secrets
from http.cookies import CookieError, SimpleCookie
from typing import Any
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

from sim import demo_server as demo

ENDPOINT = os.environ["DB_URL"] + "/rest/v1/rpc/trader_api"
TOKEN = os.environ["TRADER_SERVICE_TOKEN"]
KEY = os.environ["DB_PUBLISHABLE"]
COOKIE = "__Host-demo"
ROUTES = {
    "register": {
        "first_name",
        "last_name",
        "phone",
        "deposit",
        "leverage",
        "email",
        "password",
        "account_type",
        "hedge",
        "agree",
    },
    "login": {"email", "password"},
    "logout": set(),
    "state": {"state", "revision", "owner"},
    "forgot": {"email"},
    "reset": {"code", "password"},
}


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def rpc(op: str, **payload: Any) -> dict[str, Any]:
    body = json.dumps({"secret": TOKEN, "op": op, "payload": payload}).encode()
    req = Request(ENDPOINT, body, {"apikey": KEY, "Content-Type": "application/json"})
    with urlopen(req, timeout=6) as r:
        value = json.load(r)
    if not isinstance(value, dict):
        raise OSError("Unavailable")
    return value


class handler(demo.Handler):
    def route(self) -> str:
        parsed = urlsplit(self.path)
        return parse_qs(parsed.query).get("method", [parsed.path.rsplit("/", 1)[-1]])[0]

    def session(self) -> str:
        jar: SimpleCookie = SimpleCookie()
        jar.load(self.headers.get("Cookie", ""))
        return digest(jar[COOKIE].value) if COOKIE in jar else ""

    def unavailable(self) -> None:
        self.send_json(
            503, {"error": "Account service unavailable. Try again shortly."}
        )

    def do_GET(self) -> None:
        try:
            path = self.route()
            if path in ("ready", "health"):
                self.send_json(200, rpc("ready"))
            elif path in ("session", "me"):
                token = self.session()
                result = rpc("session", session=token) if token else {"user": None}
                if not result["user"] and path == "me":
                    self.send_json(401, {"error": "Sign in first."})
                else:
                    self.send_json(200, result)
            else:
                self.send_json(404, {"error": "Not found"})
        except (OSError, URLError, ValueError, CookieError):
            self.unavailable()

    def do_POST(self) -> None:
        path = self.route()
        if path not in ROUTES:
            self.send_json(404, {"error": "Not found"})
            return
        if self.headers.get("Origin") != "https://" + self.headers.get("Host", ""):
            self.send_json(403, {"error": "Invalid origin"})
            return
        try:
            data = self.read_json()
            if set(data) != ROUTES[path]:
                raise ValueError
            if path not in ("state", "logout"):
                ip = self.headers.get(
                    "x-vercel-forwarded-for", self.headers.get("x-real-ip", "unknown")
                )
                if rpc("limit", key=digest(TOKEN + ip + path))["count"] > (
                    6 if path in ("reset", "forgot") else 30
                ):
                    self.send_json(429, {"error": "Wait a minute before trying again."})
                    return
            self.dispatch(path, data)
        except (OSError, URLError, json.JSONDecodeError) as exc:
            if isinstance(exc, json.JSONDecodeError):
                self.send_json(400, {"error": "Invalid JSON"})
            else:
                self.unavailable()
        except (
            ValueError,
            TypeError,
            OverflowError,
            RecursionError,
            KeyError,
            CookieError,
        ):
            self.send_json(400, {"error": "Check your entries and try again."})

    def dispatch(self, path: str, data: dict[str, Any]) -> None:
        if path == "logout":
            self.send_json(
                200,
                rpc("logout", session=self.session()),
                COOKIE + "=; Secure; HttpOnly; Path=/; SameSite=Strict; Max-Age=0",
            )
            return
        if path == "state":
            if any(
                type(data[k]) is not int or not 0 <= data[k] < 2**53
                for k in ("owner", "revision")
            ):
                raise ValueError
            if not isinstance(data["state"], dict) or not isinstance(
                data["state"].get("account"), dict
            ):
                raise ValueError
            demo.check_state(data["state"])
            result = rpc("state", session=self.session(), **data)
            if "user" in result:
                self.send_json(401, {"error": "Session expired"})
            else:
                self.send_json(409 if "error" in result else 200, result)
            return
        for k, v in data.items():
            if k not in ("hedge", "agree", "deposit", "leverage") and (
                not isinstance(v, str) or len(v) > 254 or any(ord(c) < 32 for c in v)
            ):
                raise ValueError
        email = data.get("email", "").strip().lower()
        if path != "reset" and not re.fullmatch(
            r"[a-z0-9._+%-]+@[a-z0-9.-]+\.[a-z]{2,}", email
        ):
            raise ValueError
        if path == "forgot":
            if not demo.SMTP_HOST:
                self.send_json(
                    503,
                    {
                        "error": "Use the backup code saved at signup. Email delivery is not enabled."
                    },
                )
                return
            code = secrets.token_hex(16)
            if rpc("forgot", email=email, hash=digest(code))["send"]:
                demo.deliver(email, code)
            self.send_json(202, {"ok": True})
            return
        password = data["password"]
        if not password.strip() or not 10 <= len(password) <= 200:
            raise ValueError
        backup = secrets.token_hex(16)
        if path == "reset":
            if not re.fullmatch("[0-9a-f]{32}", data["code"]):
                raise ValueError
            result = rpc(
                "reset",
                code=digest(data["code"]),
                hash=demo.password_hash(password),
                backup=digest(backup),
            )
            if "error" in result:
                self.send_json(400, result)
            else:
                self.send_json(200, {"backup": backup})
            return
        token = secrets.token_urlsafe(32)
        if path == "register":
            if (
                data["agree"] is not True
                or data["hedge"] is not True
                or data["account_type"] != "Forex Hedged USD"
                or type(data["deposit"]) is not int
                or not 1000 <= data["deposit"] <= 1000000
                or type(data["leverage"]) is not int
                or data["leverage"] not in (10, 25, 50, 100)
                or any(
                    not 1 <= len(data[k].strip()) <= 80
                    for k in ("first_name", "last_name")
                )
                or len(data["phone"]) > 40
            ):
                raise ValueError
            profile = {
                k: data[k]
                for k in (
                    "first_name",
                    "last_name",
                    "deposit",
                    "leverage",
                    "account_type",
                    "hedge",
                )
            }
            result = rpc(
                path,
                email=email,
                profile=profile,
                session=digest(token),
                hash=demo.password_hash(password),
                backup=digest(backup),
            )
        else:
            stored = rpc("lookup", email=email)["hash"]
            if not stored or not demo.verify_password(password, stored):
                self.send_json(401, {"error": "Incorrect email or password"})
                return
            result = rpc("login", email=email, session=digest(token), hash=stored)
        if "error" in result:
            self.send_json(409, result)
            return
        if path == "register":
            result["backup"] = backup
        self.send_json(
            201 if path == "register" else 200,
            result,
            f"{COOKIE}={token}; Secure; HttpOnly; Path=/; SameSite=Strict; Max-Age=604800",
        )
