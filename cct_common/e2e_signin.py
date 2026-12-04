"""e2e_signin.py — the end-to-end test's own approval, on -test services only
(0.89.0, the owner's "e2e A", 2026-12-03).

The MCP gateway's end-to-end test (CCT_MCP_Gateway/tools/e2e_oauth.py) acts
as an AI app. Its approval step needs a signed-in person; on a -test service
it can instead call

    POST /account/device/e2e-approve   {"code": "<user code>"}
    header X-CCT-E2E-Key: <the key>

which approves that AI-connector code for one test account, and nobody else.
Guards (each has a test and a negative control):
- The route exists only while CCT_E2E_KEY is set (at least KEY_MIN
  characters) and, on Cloud Run, only in a service whose name (K_SERVICE)
  ends "-test". Production never has the key, so production has no route,
  and its sign-in is unchanged.
- A request for cheapcadtools.com or any of its subdomains (Host or
  X-Forwarded-Host) gets a 404 whatever the environment says.
- At most E2E_PER_HOUR tries an hour, refused ones included, so the key
  can't be guessed.
- The key is compared in constant time (hmac.compare_digest).
- It approves only for CCT_E2E_ACCOUNT: an email whose account is a test
  account (e2e_test_accounts). The first use makes it, with no tokens. An
  account that already has that email and isn't a test account (anyone's
  real account) is refused.
- Only an AI connector's code (surface "mcp") still waiting for approval.
  Its token gets the smallest daily limit, E2E_BUDGET.
- Every try writes an audit row (e2e_approvals: when, IP, result, why, the
  account), never the key or the code. Rows go after AUDIT_KEEP_S.
- A test account can't buy tokens: payments refuse it (is_test_account).

The services share production's database, so the test account and its
tokens are rows there. It holds no tokens and can't buy any.
"""
from __future__ import annotations

import hmac
import os
import threading
import time
import uuid
from typing import Optional

from .sqlite_db import SqliteDB

KEY_ENV = "CCT_E2E_KEY"
ACCOUNT_ENV = "CCT_E2E_ACCOUNT"
KEY_HEADER = "X-CCT-E2E-Key"
KEY_MIN = 32
E2E_PER_HOUR = 20
E2E_BUDGET = 25
AUDIT_KEEP_S = 90 * 24 * 3600
PROD_DOMAIN = "cheapcadtools.com"
ROUTE = "/account/device/e2e-approve"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS e2e_test_accounts (
    account_id  TEXT PRIMARY KEY,
    created_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS e2e_approvals (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          REAL NOT NULL,
    ip          TEXT,
    ok          INTEGER NOT NULL,
    why         TEXT NOT NULL,
    account_id  TEXT
);
CREATE INDEX IF NOT EXISTS e2e_approvals_ts ON e2e_approvals (ts);
"""


class E2EStore(SqliteDB):
    """Test accounts and the approval route's audit rows."""

    def __init__(self, path: str, clock=time.time):
        super().__init__(path, _SCHEMA)
        self.clock = clock

    def is_test(self, account_id: Optional[str]) -> bool:
        if not account_id:
            return False
        with self._read() as db:
            return db.execute("SELECT 1 FROM e2e_test_accounts WHERE account_id = ?",
                              (account_id,)).fetchone() is not None

    def test_account(self, email: str) -> Optional[str]:
        """The test account with this email, made (no tokens) if no account
        has it. None when a real account has it, or it isn't an email."""
        email = (email or "").strip().lower()
        if "@" not in email:
            return None
        now = self.clock()
        with self._write() as db:
            row = db.execute("SELECT id FROM accounts WHERE email = ?", (email,)).fetchone()
            if row:
                mine = db.execute("SELECT 1 FROM e2e_test_accounts WHERE account_id = ?", (row["id"],)).fetchone()
                return row["id"] if mine else None
            aid = uuid.uuid4().hex
            db.execute("INSERT INTO accounts (id, email, created_at) VALUES (?, ?, ?)", (aid, email, now))
            db.execute("INSERT INTO e2e_test_accounts (account_id, created_at) VALUES (?, ?)", (aid, now))
            return aid

    def tries_this_hour(self) -> int:
        with self._read() as db:
            return int(db.execute("SELECT COUNT(*) FROM e2e_approvals WHERE ts > ?",
                                  (self.clock() - 3600,)).fetchone()[0])

    def audit(self, ip: Optional[str], ok: bool, why: str, account_id: Optional[str] = None) -> None:
        now = self.clock()
        with self._write() as db:
            db.execute("INSERT INTO e2e_approvals (ts, ip, ok, why, account_id) VALUES (?, ?, ?, ?, ?)",
                       (now, ip, 1 if ok else 0, why, account_id))
            db.execute("DELETE FROM e2e_approvals WHERE ts < ?", (now - AUDIT_KEEP_S,))


_stores: dict = {}
_lock = threading.Lock()


def store_for(path: str, clock=None) -> E2EStore:
    """One store per database (clock: tests)."""
    with _lock:
        s = _stores.get(path)
        if s is None or (clock is not None and s.clock is not clock):
            s = _stores[path] = E2EStore(path, clock=clock or time.time)
        return s


def is_test_account(path: str, account_id: Optional[str]) -> bool:
    """Payments refuse a test account (0.89.0)."""
    return store_for(path).is_test(account_id)


def enabled(environ=None) -> bool:
    """The route is on: a long enough key, and not on a Cloud Run service
    other than a -test one."""
    env = os.environ if environ is None else environ
    service = env.get("K_SERVICE")
    return len(env.get(KEY_ENV, "")) >= KEY_MIN and (service is None or service.endswith("-test"))


def prod_host(host: Optional[str]) -> bool:
    h = (host or "").strip().lower().split(":")[0].rstrip(".")
    return h == PROD_DOMAIN or h.endswith("." + PROD_DOMAIN)


def register_e2e_route(app, accounts, client_ip, environ=None) -> bool:
    """Add ROUTE to a Flask app while enabled(); True if it was added."""
    env = os.environ if environ is None else environ
    if not enabled(env):
        return False
    from flask import jsonify, request
    key = env[KEY_ENV].encode()
    email = env.get(ACCOUNT_ENV, "")
    path = accounts.tokens.path

    def approve():
        hosts = [request.host] + request.headers.get("X-Forwarded-Host", "").split(",")
        if any(prod_host(h) for h in hosts):
            return jsonify(error="Not found."), 404
        store = store_for(path, accounts._clock)
        ip = client_ip()

        def no(why: str, status: int, msg: str):
            store.audit(ip, False, why)
            return jsonify(error=msg), status

        if store.tries_this_hour() >= E2E_PER_HOUR:
            return no("rate", 429, "Too many tries this hour.")
        if not hmac.compare_digest(request.headers.get(KEY_HEADER, "").encode(), key):
            return no("key", 403, "Not allowed.")
        acct = store.test_account(email)
        if acct is None:
            return no("account", 403, "CCT_E2E_ACCOUNT isn't a test account.")
        data = request.get_json(silent=True) or {}
        code = str(data.get("code") or request.form.get("code") or "")
        src = accounts.device_source(code)
        if not src or src[0] != "mcp":
            return no("code", 400, "That isn't an AI connector's code.")
        if not accounts.decide_device(code, acct, approve=True, daily_budget=E2E_BUDGET):
            return no("code", 400, "That code isn't waiting for approval.")
        store.audit(ip, True, "approved", acct)
        return jsonify(ok=True)

    app.add_url_rule(ROUTE, endpoint="account_device_e2e_approve", view_func=approve, methods=["POST"])
    return True
