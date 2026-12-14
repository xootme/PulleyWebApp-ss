"""
mcp_oauth.py — OAuth 2.1 for the hosted MCP gateway (docs/AGENT_API.md,
"Hosting"). An AI app (Claude, ChatGPT, Cursor …) adds
https://cheapcadtools.com/mcp as a connector; it registers itself, sends the
person here to sign in and approve, and gets back a token it then sends
with every tool call.

Built on the add-ins' device sign-in (cct_common.accounts), not beside it:

  1. The app registers (RFC 7591) and starts authorization; the `mcp` SDK
     checks the request (PKCE, redirect URI) and calls authorize() below.
  2. authorize() opens a device sign-in for "<app> (AI connector)" and sends
     the person to the ordinary approval page, /account/device, with
     then=/mcp/oauth/callback?request=… — they sign in, pick the daily
     token limit, approve.
  3. The approval page returns them to callback(), which turns the approved
     request into a one-time authorization code for the app's redirect URI.
  4. The app exchanges the code (the SDK checks PKCE); exchange collects the
     device token through poll_device — the same one-time hand-out an
     add-in gets — and that token is the access token.

So an AI connection is a device session like any add-in's: charged the same
way, under its daily limit, listed and revocable at /account/devices. No
refresh tokens: a device session lasts a year; after that the app signs in
again. The gateway checks a token with AccountStore.session_lookup() and
remembers the answer, found or not, for TOKEN_CACHE_S per process (0.92.0,
the owner's "neon fixes rec, ttl 5 min"): within it a tool call reads no
database, and a token's last_used_at is written at most every TOUCH_EVERY_S.
A token revoked here (/revoke, a refresh) is forgotten at once by the
instance that served it; another instance may still take it until its own
entry runs out, at most TOKEN_CACHE_S (the owner accepted that).

Connection upkeep needs no database (0.92.1, the owner's "neon r1 go"): an
AI app's initialize, server/discover, ping, tools/list, resources/list,
prompts/list and notifications, sent with a bearer, are answered from that
cache or, on a miss, with no lookup at all (upkeep_asgi marks the request;
UPKEEP). They show only the public tool list, so a revoked token may still
list it until its app stops asking (the owner accepted that). A tools/call
is checked as above, and the app it reaches checks the session again, live.
A request with no bearer still gets the 401 that starts sign-in. A token
revoked on this instance is remembered as refused for TOKEN_CACHE_S, so its
upkeep is refused here too.

Both this and the accounts store must use the same database (DATABASE_URL):
the gateway runs as its own service, the approval page in the apps.
"""
from __future__ import annotations

import base64
import binascii
import contextvars
import json
import logging
import secrets
import time
from typing import Optional
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

from .account_routes import MCP_CALLBACK_PATH
from .accounts import SESSION_TTL_S, AccountStore, _hash
from .sqlite_db import SqliteDB

TOKEN_CACHE_S = 300             # 0.92.0: the owner's "ttl 5 min"
TOUCH_EVERY_S = 3600            # a cached token's last_used_at, at most hourly
TOKEN_CACHE_MAX = 10000         # entries per process; past it the expired go, then all
# 0.92.1, the owner's "neon r1 go": an AI app's connection upkeep (and every
# notifications/...) reads no database; see the module docstring.
UPKEEP = frozenset({"initialize", "server/discover", "ping", "tools/list", "resources/list", "prompts/list"})
UPKEEP_PEEK = 64 * 1024         # a body bigger than this is never upkeep: it's checked
_UPKEEP = contextvars.ContextVar("cct_mcp_upkeep", default=False)

SCOPE = "cct"
CODE_TTL_S = 5 * 60          # an authorization code must be exchanged within this
REQUEST_TTL_S = 15 * 60      # an authorization started must be approved within this
# 0.85.0, the owner's "ok" (2026-12-02): the callback loaded again after a sign-in that worked.
CONNECTED_TITLE = "You're connected"
CONNECTED_TEXT = "CheapCADTools is connected to your AI app. You can close this page and go back to it."
REFRESH_TTL_S = 365 * 24 * 3600   # a refresh token lives this long past its last use (0.73.0)
SECRET_METHODS = ("client_secret_post", "client_secret_basic")   # both advertised in the metadata

log = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS mcp_clients (
    client_id   TEXT PRIMARY KEY,
    info        TEXT NOT NULL,
    created_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS mcp_auth_requests (
    request_id  TEXT PRIMARY KEY,
    client_id   TEXT NOT NULL,
    params      TEXT NOT NULL,
    device_code TEXT NOT NULL,
    user_code   TEXT NOT NULL,
    created_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS mcp_auth_codes (
    code_hash   TEXT PRIMARY KEY,
    client_id   TEXT NOT NULL,
    params      TEXT NOT NULL,
    device_code TEXT NOT NULL,
    expires_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS mcp_refresh_tokens (
    token_hash  TEXT PRIMARY KEY,
    client_id   TEXT NOT NULL,
    account_id  TEXT NOT NULL,
    session_id  INTEGER NOT NULL,
    scopes      TEXT NOT NULL,
    created_at  REAL NOT NULL,
    expires_at  REAL NOT NULL,
    revoked_at  REAL
);
CREATE INDEX IF NOT EXISTS mcp_refresh_session ON mcp_refresh_tokens (session_id);
"""


def with_query(url: str, **params) -> str:
    """url with params added to its query (keeping any it already has)."""
    parts = urlsplit(url)
    q = parse_qsl(parts.query, keep_blank_values=True) + [(k, v) for k, v in params.items() if v is not None]
    return urlunsplit(parts._replace(query=urlencode(q)))


class OAuthStore(SqliteDB):
    """Registered AI apps, authorizations awaiting approval, issued codes."""

    def __init__(self, path: str, clock=time.time):
        super().__init__(path, _SCHEMA)
        self.clock = clock
        # 0.85.0: a finished sign-in stays (until REQUEST_TTL_S) so a second load of its
        # callback says "You're connected", not "expired".
        self._ensure_columns("mcp_auth_requests", {"done_at": "REAL"})

    def save_client(self, client_id: str, info_json: str) -> None:
        with self._write() as db:
            db.execute("DELETE FROM mcp_clients WHERE client_id = ?", (client_id,))
            db.execute("INSERT INTO mcp_clients (client_id, info, created_at) VALUES (?, ?, ?)",
                       (client_id, info_json, self.clock()))

    def client(self, client_id: str):
        with self._read() as db:
            row = db.execute("SELECT info FROM mcp_clients WHERE client_id = ?", (client_id,)).fetchone()
        return row["info"] if row else None

    def add_request(self, client_id: str, params: dict, device_code: str, user_code: str) -> str:
        rid = secrets.token_urlsafe(24)
        with self._write() as db:
            db.execute("DELETE FROM mcp_auth_requests WHERE created_at < ?", (self.clock() - REQUEST_TTL_S,))
            db.execute("INSERT INTO mcp_auth_requests (request_id, client_id, params, device_code, user_code, "
                       "created_at) VALUES (?, ?, ?, ?, ?, ?)",
                       (rid, client_id, json.dumps(params), device_code, user_code, self.clock()))
        return rid

    def request(self, request_id: str):
        with self._read() as db:
            row = db.execute("SELECT * FROM mcp_auth_requests WHERE request_id = ? AND created_at >= ?",
                             (request_id, self.clock() - REQUEST_TTL_S)).fetchone()
        return dict(row) if row else None

    def finish_request(self, request_id: str) -> None:
        with self._write() as db:
            db.execute("UPDATE mcp_auth_requests SET done_at = ? WHERE request_id = ?", (self.clock(), request_id))

    def drop_request(self, request_id: str) -> None:
        with self._write() as db:
            db.execute("DELETE FROM mcp_auth_requests WHERE request_id = ?", (request_id,))

    def add_code(self, client_id: str, params: dict, device_code: str) -> str:
        code = secrets.token_urlsafe(32)
        with self._write() as db:
            db.execute("DELETE FROM mcp_auth_codes WHERE expires_at < ?", (self.clock(),))
            db.execute("INSERT INTO mcp_auth_codes (code_hash, client_id, params, device_code, expires_at) "
                       "VALUES (?, ?, ?, ?, ?)",
                       (_hash(code), client_id, json.dumps(params), device_code, self.clock() + CODE_TTL_S))
        return code

    def code(self, code: str, client_id: str):
        with self._read() as db:
            row = db.execute("SELECT * FROM mcp_auth_codes WHERE code_hash = ? AND client_id = ? "
                             "AND expires_at >= ?", (_hash(code), client_id, self.clock())).fetchone()
        return dict(row) if row else None

    def take_code(self, code: str, client_id: str):
        """Spend a code (one caller wins): its device_code, or None."""
        with self._write() as db:
            row = db.execute("DELETE FROM mcp_auth_codes WHERE code_hash = ? AND client_id = ? "
                             "AND expires_at >= ? RETURNING device_code",
                             (_hash(code), client_id, self.clock())).fetchone()
        return row["device_code"] if row else None


class _Refresh:
    """mcp_refresh_tokens (0.73.0): one per authorization, never rotated. A
    refresh hands out a new device session for the same account (its label
    and daily limit), revokes the old one and points the row at the new one,
    the same refresh token extended by REFRESH_TTL_S. It works only while its
    session hasn't been revoked: disconnecting the AI app on the account
    page, signing out everywhere or closing the account ends it too."""

    def __init__(self, store: "OAuthStore", accounts: AccountStore, forget=None):
        self.store, self.accounts = store, accounts
        self.forget = forget or (lambda session_id: None)    # the gateway's cache (0.92.0)

    def issue(self, client_id: str, access_token: str, scopes: list) -> str:
        info = self.accounts.session_info(access_token)
        token, now = secrets.token_urlsafe(32), self.store.clock()
        with self.store._write() as db:
            db.execute("DELETE FROM mcp_refresh_tokens WHERE expires_at < ? OR revoked_at < ?",
                       (now, now - REFRESH_TTL_S))
            db.execute("INSERT INTO mcp_refresh_tokens (token_hash, client_id, account_id, session_id, scopes, "
                       "created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (_hash(token), client_id, info["account_id"], int(info["id"]), " ".join(scopes), now,
                        now + REFRESH_TTL_S))
        return token

    def row(self, token: str, client_id: str):
        """The live row: this client's, not revoked or past its time, its session not revoked."""
        now = self.store.clock()
        with self.store._read() as db:
            r = db.execute("SELECT * FROM mcp_refresh_tokens WHERE token_hash = ?", (_hash(token),)).fetchone()
        if r is None or r["client_id"] != client_id or r["revoked_at"] is not None or r["expires_at"] < now:
            return None
        with self.accounts._read() as db:
            s = db.execute("SELECT revoked_at FROM sessions WHERE id = ?", (r["session_id"],)).fetchone()
        if s is None or s["revoked_at"] is not None:
            return None
        return r

    def renew(self, token: str, client_id: str) -> Optional[str]:
        """A new access token for the row's account, the old session revoked; None if the row is gone."""
        r = self.row(token, client_id)
        if r is None:
            return None
        with self.accounts._read() as db:
            old = db.execute("SELECT label, daily_budget, surface, client FROM sessions WHERE id = ?",
                             (r["session_id"],)).fetchone()
        new = self.accounts.create_session(r["account_id"], kind="device", label=old["label"],
                                           daily_budget=old["daily_budget"], surface=old["surface"],
                                           client=old["client"])
        new_id, now = self.accounts.session_id(new), self.store.clock()
        with self.accounts._write() as db:
            db.execute("UPDATE sessions SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL", (now, r["session_id"]))
        self.forget(r["session_id"])
        with self.store._write() as db:
            db.execute("UPDATE mcp_refresh_tokens SET session_id = ?, expires_at = ? WHERE token_hash = ?",
                       (new_id, now + REFRESH_TTL_S, _hash(token)))
        return new

    def revoke(self, token: str) -> None:
        """A refresh token revoked: it and its session go."""
        with self.store._read() as db:
            r = db.execute("SELECT session_id FROM mcp_refresh_tokens WHERE token_hash = ?", (_hash(token),)).fetchone()
        now = self.store.clock()
        with self.store._write() as db:
            db.execute("UPDATE mcp_refresh_tokens SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
                       (now, _hash(token)))
        if r is not None:
            with self.accounts._write() as db:
                db.execute("UPDATE sessions SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                           (now, r["session_id"]))
            self.forget(r["session_id"])

    def revoke_for_session(self, access_token: str) -> None:
        sid = self.accounts.session_id(access_token)
        if sid is None:
            return
        with self.store._write() as db:
            db.execute("UPDATE mcp_refresh_tokens SET revoked_at = ? WHERE session_id = ? AND revoked_at IS NULL",
                       (self.store.clock(), sid))


class CCTOAuthProvider:
    """The `mcp` SDK's OAuthAuthorizationServerProvider, on CCT accounts."""

    def __init__(self, accounts: AccountStore, store: OAuthStore, site_url: str,
                 approval_url: Optional[str] = None):
        self.accounts = accounts
        self.store = store
        self.site = site_url.rstrip("/")
        # Where the approval page is: the site, unless a test gateway names its
        # -test app (0.89.0, CCT_APPROVAL_URL; the callback stays the gateway's own).
        self.approval = (approval_url or site_url).rstrip("/")
        # token hash -> (until, AccessToken or None, session id): see TOKEN_CACHE_S.
        self._tokens: dict = {}

    def _refresh(self) -> "_Refresh":
        return _Refresh(self.store, self.accounts, forget=self._forget_session)

    def _remember(self, key: str, until: float, value, session_id) -> None:
        if len(self._tokens) >= TOKEN_CACHE_MAX:
            now = self.accounts._clock()
            for k, v in list(self._tokens.items()):
                if v[0] <= now:
                    self._tokens.pop(k, None)
            if len(self._tokens) >= TOKEN_CACHE_MAX:
                self._tokens.clear()
        self._tokens[key] = (until, value, session_id)

    def cached_account(self, token: Optional[str]) -> Optional[str]:
        """The account a token is for, if this instance remembers it; never
        reads the database (the meter's _Who, 0.92.1)."""
        hit = self._tokens.get(_hash(token)) if token else None
        if hit is None or hit[1] is None or hit[0] <= self.accounts._clock():
            return None
        return hit[1].subject

    def _forget_session(self, session_id) -> None:
        """Its tokens remembered as refused for TOKEN_CACHE_S (0.92.1), so this
        instance's upkeep refuses them too, with no lookup."""
        until = self.accounts._clock() + TOKEN_CACHE_S
        for k, v in list(self._tokens.items()):
            if v[2] == session_id:
                self._tokens[k] = (until, None, session_id)

    def _refuse(self, token: str, session_id=None) -> None:
        self._remember(_hash(token), self.accounts._clock() + TOKEN_CACHE_S, None, session_id)

    # ── clients (RFC 7591 dynamic registration) ──────────────────────────
    async def get_client(self, client_id: str):
        from mcp.shared.auth import OAuthClientInformationFull
        info = self.store.client(client_id)
        return OAuthClientInformationFull.model_validate_json(info) if info else None

    async def register_client(self, client_info) -> None:
        self.store.save_client(client_info.client_id, client_info.model_dump_json())

    # ── authorization: the approval page, then back via callback() ───────
    async def authorize(self, client, params) -> str:
        label = f"{(client.client_name or 'AI app').strip()[:40]} (AI connector)"
        from .measure import client_of             # its surface and AI app (0.62.0)
        d = self.accounts.start_device_login(label=label, surface="mcp",
                                             client=client_of(client.client_name, "mcp"))
        rid = self.store.add_request(client.client_id, {
            "state": params.state, "scopes": params.scopes or [SCOPE],
            "code_challenge": params.code_challenge, "redirect_uri": str(params.redirect_uri),
            "redirect_uri_provided_explicitly": params.redirect_uri_provided_explicitly,
            "resource": params.resource}, d["device_code"], d["user_code"])
        then = f"{MCP_CALLBACK_PATH}?request={rid}"
        return f"{self.approval}/account/device?code={d['user_code']}&then={quote(then, safe='')}"

    async def callback(self, request):
        """GET /mcp/oauth/callback?request=… — where the approval page sends
        the person back. Approved: a one-time code to the app's redirect URI.
        Denied: access_denied to it. Otherwise a page saying what to do."""
        from starlette.responses import HTMLResponse, RedirectResponse
        rid = request.query_params.get("request", "")
        req = self.store.request(rid)
        if not req:
            return HTMLResponse(_page("This sign-in has expired",
                                      "Start connecting CheapCADTools again from your AI app."), 400)
        if req.get("done_at"):                     # 0.85.0: loaded again after it worked; no second code
            return HTMLResponse(_page(CONNECTED_TITLE, CONNECTED_TEXT), 200)
        params = json.loads(req["params"])
        state = (self.accounts.device_request(req["user_code"]) or {}).get("state")
        if state == "approved":
            code = self.store.add_code(req["client_id"], params, req["device_code"])
            self.store.finish_request(rid)
            return RedirectResponse(with_query(params["redirect_uri"], code=code, state=params["state"]), 302)
        if state in ("denied", "expired", None):
            self.store.drop_request(rid)
            return RedirectResponse(with_query(params["redirect_uri"], error="access_denied",
                                               error_description="The request was not approved.",
                                               state=params["state"]), 302)
        approve = f"{self.approval}/account/device?code={req['user_code']}&then=" + \
            quote(f"{MCP_CALLBACK_PATH}?request={rid}", safe="")
        return HTMLResponse(_page("Approve the connection first",
                                  f"<a href='{approve}'>Open the approval page</a> to finish."), 200)

    async def revoke(self, request):
        """POST /revoke (RFC 7009), in place of the SDK's: an AI app's public
        client sends the token and no secret, which the SDK's form model
        refuses, and it only revokes a token whose client_id is the caller's
        while ours carry the connection's label. Whoever holds a token can
        already use it, so holding it is enough to end it. Only AI-app
        (device) sessions; an unknown token is a 200 too, as the RFC says."""
        from starlette.responses import JSONResponse, Response
        token = (await request.form()).get("token", "")
        if not token:
            return JSONResponse({"error": "invalid_request", "error_description": "token is required"},
                                400, headers={"Cache-Control": "no-store"})
        info = self.accounts.session_info(token)
        refresh = self._refresh()
        if info and info["kind"] == "device":
            refresh.revoke_for_session(token)            # 0.73.0: its refresh token goes too
            self.accounts.revoke_session(token)
            self._refuse(token, info["id"])              # 0.92.0: not taken here again (refused, 0.92.1)
            self._forget_session(info["id"])
        else:
            refresh.revoke(token)                        # a refresh token: it and its session (0.73.0)
        return Response(status_code=200, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})

    async def load_authorization_code(self, client, authorization_code: str):
        from mcp.server.auth.provider import AuthorizationCode
        row = self.store.code(authorization_code, client.client_id)
        if not row:
            return None
        p = json.loads(row["params"])
        return AuthorizationCode(code=authorization_code, scopes=p["scopes"], expires_at=row["expires_at"],
                                 client_id=row["client_id"], code_challenge=p["code_challenge"],
                                 redirect_uri=p["redirect_uri"],
                                 redirect_uri_provided_explicitly=p["redirect_uri_provided_explicitly"],
                                 resource=p.get("resource"))

    async def exchange_authorization_code(self, client, authorization_code):
        from mcp.server.auth.provider import TokenError
        from mcp.shared.auth import OAuthToken
        device_code = self.store.take_code(authorization_code.code, client.client_id)
        status, token = self.accounts.poll_device(device_code) if device_code else ("invalid", None)
        if status != "approved" or not token:
            raise TokenError(error="invalid_grant", error_description="This authorization code is no longer valid.")
        refresh = (self._refresh().issue(client.client_id, token, authorization_code.scopes)
                   if "refresh_token" in (client.grant_types or []) else None)   # only a client that asked
        return OAuthToken(access_token=token, expires_in=SESSION_TTL_S["device"],
                          scope=" ".join(authorization_code.scopes), refresh_token=refresh)

    # ── refresh tokens (0.73.0): never rotated, as Google's Connected Apps ask ──
    async def load_refresh_token(self, client, refresh_token: str):
        from mcp.server.auth.provider import RefreshToken
        r = self._refresh().row(refresh_token, client.client_id)
        if r is None:
            return None
        return RefreshToken(token=refresh_token, client_id=r["client_id"], scopes=r["scopes"].split(),
                            expires_at=int(r["expires_at"]), subject=r["account_id"])

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        from mcp.server.auth.provider import TokenError
        from mcp.shared.auth import OAuthToken
        token = self._refresh().renew(refresh_token.token, client.client_id)
        if token is None:
            raise TokenError(error="invalid_grant", error_description="This refresh token is no longer valid.")
        return OAuthToken(access_token=token, expires_in=SESSION_TTL_S["device"], scope=" ".join(scopes),
                          refresh_token=refresh_token.token)          # the same one: never rotated

    # ── the gateway checks every call's token here ───────────────────────
    async def load_access_token(self, token: str):
        """Remembered for TOKEN_CACHE_S, found or not (0.92.0; see the module
        docstring). Connection upkeep takes the cache's answer or, on a miss,
        none from the database (0.92.1): let through, and not remembered."""
        from mcp.server.auth.provider import AccessToken
        key, now = _hash(token), self.accounts._clock()
        hit = self._tokens.get(key)
        if hit is not None and hit[0] > now:
            return hit[1]
        if not (token or "").strip():
            return None                                  # a blank bearer is no token: the 401, no lookup
        if _UPKEEP.get():                                # 0.92.1: no lookup for upkeep
            return AccessToken(token=token, client_id="cct", scopes=[SCOPE])
        info = self.accounts.session_lookup(token, touch_every=TOUCH_EVERY_S)
        if not info or info["kind"] != "device":
            self._remember(key, now + TOKEN_CACHE_S, None, None)
            return None
        value = AccessToken(token=token, client_id=info.get("label") or "cct", scopes=[SCOPE],
                            subject=info["account_id"])
        self._remember(key, min(now + TOKEN_CACHE_S, info["expires_at"]), value, info["id"])
        return value

    async def revoke_token(self, token) -> None:
        from mcp.server.auth.provider import RefreshToken
        refresh = self._refresh()
        if isinstance(token, RefreshToken):
            refresh.revoke(token.token)                  # and the session it stands for
            return
        refresh.revoke_for_session(token.token)          # an access token: its refresh token goes too
        self.accounts.revoke_session(token.token)
        self._refuse(token.token)                        # 0.92.0; refused, not just forgotten (0.92.1)


# ── connection upkeep needs no database (0.92.1) ─────────────────────────

def is_upkeep(body: bytes) -> bool:
    """Whether a JSON-RPC body is one message of connection upkeep (UPKEEP or
    a notification). A batch, a response or anything unreadable isn't."""
    try:
        msg = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return False
    m = msg.get("method") if isinstance(msg, dict) else None
    return isinstance(m, str) and (m in UPKEEP or m.startswith("notifications/"))


def upkeep_asgi(app, paths):
    """Around the gateway's ASGI app: a POST to one of `paths` that carries a
    bearer has its body read first (up to UPKEEP_PEEK) and, when it is
    upkeep, load_access_token is told so (_UPKEEP) for that request. The body
    is handed on unchanged."""
    paths = {p.rstrip("/") for p in paths}

    async def wrapped(scope, receive, send):
        if (scope["type"] != "http" or scope.get("method") != "POST"
                or scope.get("path", "").rstrip("/") not in paths):
            return await app(scope, receive, send)
        auth = next((v for k, v in scope.get("headers", ()) if k.lower() == b"authorization"), b"")
        if not auth[:7].lower() == b"bearer " or not auth[7:].strip():
            return await app(scope, receive, send)       # no bearer: the 401, as before
        held, size = [], 0
        while True:
            m = await receive()
            held.append(m)
            if m.get("type") != "http.request":
                break
            size += len(m.get("body", b""))
            if not m.get("more_body") or size > UPKEEP_PEEK:
                break
        last = held[-1]
        upkeep = (last.get("type") == "http.request" and not last.get("more_body") and size <= UPKEEP_PEEK
                  and is_upkeep(b"".join(x.get("body", b"") for x in held)))

        async def replay():
            return held.pop(0) if held else await receive()

        mark = _UPKEEP.set(upkeep)
        try:
            await app(scope, replay, send)
        finally:
            _UPKEEP.reset(mark)
    return wrapped


# ── /token: either way of sending the secret (0.56.7) ────────────────────
# Glama's health checker (node) registered, was approved, then got 401 at
# /token, twice; Claude's connector, on the same flow, works. The SDK's
# ClientAuthenticator takes the secret only the way the client registered
# (no method given: client_secret_post), while the metadata advertises both,
# and a client that forgets which one it registered (the TypeScript SDK then
# picks Basic) is refused. With Basic, RFC 6749 §2.3.1 also lets it leave
# client_id out of the body, which the SDK refuses too ("Missing client_id").
# So /token takes a client's secret by either method, and the client_id from
# a Basic header when the body has none. The secret is still required and
# still checked by the SDK; a client registered with none stays public. Each
# refusal is logged with why, the method registered and the one used (never
# the secret): Cloud Run's logs don't keep the 401's body.

def _basic(header: str):
    """(client_id, secret) from an HTTP Basic Authorization header, else None."""
    if not header.startswith("Basic "):
        return None
    try:
        raw = base64.b64decode(header[6:]).decode("utf-8")
    except (ValueError, UnicodeDecodeError, binascii.Error):
        return None
    if ":" not in raw:
        return None
    client_id, secret = raw.split(":", 1)
    return unquote(client_id), unquote(secret)


def _sent_method(request, form) -> str:
    if request.headers.get("Authorization", "").startswith("Basic "):
        return "client_secret_basic"
    return "client_secret_post" if form.get("client_secret") else "none"


def token_authenticator(provider):
    """The SDK's ClientAuthenticator, taking a secret-holding client's secret
    by whichever of the two methods it used, and logging every refusal."""
    from mcp.server.auth.middleware.client_auth import AuthenticationError, ClientAuthenticator

    class AsSent:
        """A provider that answers with this one client (its method as sent)."""

        def __init__(self, client):
            self.client = client

        async def get_client(self, client_id: str):
            return self.client

    class EitherSecretMethod(ClientAuthenticator):
        async def authenticate_request(self, request):
            form = await request.form()
            client_id = str(form.get("client_id") or "")
            client = await provider.get_client(client_id) if client_id else None
            registered = getattr(client, "token_endpoint_auth_method", None)
            sent = _sent_method(request, form)
            try:
                if registered in SECRET_METHODS and sent in SECRET_METHODS and sent != registered:
                    as_sent = client.model_copy(update={"token_endpoint_auth_method": sent})
                    await ClientAuthenticator(AsSent(as_sent)).authenticate_request(request)
                    return client
                return await super().authenticate_request(request)
            except AuthenticationError as e:
                log.warning("mcp /token refused (invalid_client): %s; client %s %r, registered %s, sent %s",
                            e.message, client_id or "-", getattr(client, "client_name", None),
                            registered or "-", sent)
                raise

    return EitherSecretMethod(provider)


def basic_client_id(app):
    """ASGI, around /token: a form sent with HTTP Basic and no client_id gets
    the Basic header's (the SDK's form model needs it). Anything else passes
    as it came."""
    async def wrapped(scope, receive, send):
        headers = dict(scope.get("headers") or []) if scope["type"] == "http" else {}
        basic = _basic(headers.get(b"authorization", b"").decode("latin-1"))
        form = headers.get(b"content-type", b"").startswith(b"application/x-www-form-urlencoded")
        if scope["type"] != "http" or scope["method"] != "POST" or not basic or not form:
            await app(scope, receive, send)
            return
        body, more = b"", True
        while more:
            message = await receive()
            if message["type"] != "http.request":
                break
            body += message.get("body", b"")
            more = message.get("more_body", False)
        if not any(k == "client_id" for k, _ in parse_qsl(body.decode("utf-8", "replace"), keep_blank_values=True)):
            body += (b"&" if body else b"") + urlencode({"client_id": basic[0]}).encode()
        replayed = False

        async def replay():
            nonlocal replayed
            if replayed:
                return await receive()
            replayed = True
            return {"type": "http.request", "body": body, "more_body": False}

        scope = dict(scope, headers=[(k, v) for k, v in scope["headers"] if k != b"content-length"]
                     + [(b"content-length", str(len(body)).encode())])
        await app(scope, replay, send)

    return wrapped


def token_route(provider):
    """POST /token, as the SDK builds it (CORS, the body limit), on
    token_authenticator and basic_client_id."""
    from mcp.server.auth.handlers.token import TokenHandler
    from mcp.server.auth.routes import TOKEN_PATH, _body_limited, _cors
    from starlette.routing import Route, request_response
    handler = TokenHandler(provider, token_authenticator(provider))
    return Route(TOKEN_PATH, endpoint=_cors(_body_limited(basic_client_id(request_response(handler.handle))),
                                            ["POST", "OPTIONS"]), methods=["POST", "OPTIONS"])


def _page(title: str, body: str) -> str:
    return ("<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
            f"<title>{title} — CheapCADTools</title>"
            "<body style='font-family:system-ui,sans-serif;max-width:34rem;margin:3rem auto;padding:0 1rem'>"
            f"<h1 style='font-size:1.4rem'>{title}</h1><p>{body}</p></body>")
