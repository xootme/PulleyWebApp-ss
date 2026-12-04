"""
agent_links.py — short links for an agent's long downloads (0.71.0; the
owner's "3 a", 2026-11-27).

The agent API lists each file as a GET link with the design's parameters in
its query. A big design (E-Box's) makes that line longer than our servers
take (gunicorn refuses a request line over 4,094 bytes), so a link longer
than SHORTEN_OVER is kept here and listed as <path>?cct_link=<key>. The
app's WSGI layer (ShortLinks, put in by agent_api) turns cct_link back into
the query it stands for before any route reads it, so the download, its
charge and the Download window's zip see exactly the long link; the zip's
plan expands it too (expand). A key is the link's own hash, so listing the
same design again gives the same key; a link lives LINK_TTL_S (7 days) from
its last listing. An unknown or older key answers 404 LINK_EXPIRED. Short
links are unchanged, and an app without the accounts database keeps long
ones.
"""
from __future__ import annotations

import base64
import hashlib
import json
import time
from typing import Callable, Optional
from urllib.parse import parse_qsl, urlencode

from .sqlite_db import SqliteDB

SHORTEN_OVER = 2000                 # characters of path and query
LINK_TTL_S = 7 * 86400
PARAM = "cct_link"
EXPIRED = "This download link has expired: ask for the design's files again."

SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_links (
    link_key    TEXT PRIMARY KEY,
    query       TEXT NOT NULL,
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS agent_links_created ON agent_links (created_at);
"""


class AgentLinks(SqliteDB):
    def __init__(self, path: str, *, clock: Callable[[], float] = time.time):
        super().__init__(path, SCHEMA)
        self.clock = clock

    def shorten(self, url: str) -> str:
        """<path>?cct_link=<key> for a long link (kept); a short one as it is."""
        if len(url) <= SHORTEN_OVER:
            return url
        path, _, query = url.partition("?")
        key = base64.urlsafe_b64encode(hashlib.sha256(url.encode()).digest()[:16]).decode().rstrip("=")
        now = self.clock()
        with self._write() as db:
            db.execute("DELETE FROM agent_links WHERE created_at < ?", (now - LINK_TTL_S,))
            db.execute("INSERT INTO agent_links (link_key, query, created_at) VALUES (?, ?, ?) "
                       "ON CONFLICT (link_key) DO UPDATE SET created_at = excluded.created_at", (key, query, now))
        return f"{path}?{urlencode({PARAM: key})}"

    def query(self, key: str) -> Optional[str]:
        """The query a key stands for, or None (unknown, or past LINK_TTL_S)."""
        with self._read() as db:
            r = db.execute("SELECT query, created_at FROM agent_links WHERE link_key = ?", (key,)).fetchone()
        if r is None or r["created_at"] < self.clock() - LINK_TTL_S:
            return None
        return r["query"]

    def expand(self, params: dict) -> Optional[dict]:
        """A file's params with cct_link replaced by what it stands for (the
        other params kept over it); None if the key is unknown or old."""
        if PARAM not in params:
            return params
        stored = self.query(str(params[PARAM]))
        if stored is None:
            return None
        return {**dict(parse_qsl(stored, keep_blank_values=True)), **{k: v for k, v in params.items() if k != PARAM}}


def links_for(app) -> Optional[AgentLinks]:
    """The app's links, in its accounts database; None without one."""
    got = app.extensions.get("cct_agent_links")
    if got is not None:
        return got
    accounts = (app.extensions.get("cct_accounts") or {}).get("accounts")
    if accounts is None:
        return None
    got = app.extensions["cct_agent_links"] = AgentLinks(accounts.tokens.path)
    return got


class ShortLinks:
    """WSGI: a request whose query carries cct_link gets the query it stands for."""

    def __init__(self, wsgi_app, links: Callable[[], Optional[AgentLinks]]):
        self.app, self.links = wsgi_app, links

    def __call__(self, environ, start_response):
        qs = environ.get("QUERY_STRING", "")
        if PARAM + "=" in qs:
            pairs = parse_qsl(qs, keep_blank_values=True)
            keys = [v for k, v in pairs if k == PARAM]
            store = self.links() if keys else None
            if store is not None:
                stored = store.query(keys[0]) if len(keys) == 1 else None
                if stored is None:
                    body = json.dumps({"error": EXPIRED, "code": "LINK_EXPIRED"}).encode()
                    start_response("404 NOT FOUND", [("Content-Type", "application/json"),
                                                     ("Content-Length", str(len(body))),
                                                     ("X-Content-Type-Options", "nosniff")])
                    return [body]
                rest = urlencode([(k, v) for k, v in pairs if k != PARAM])
                environ["QUERY_STRING"] = stored + ("&" + rest if rest else "")
        return self.app(environ, start_response)


def install(app) -> None:
    """Once per app (agent_api does it), where Flask's own wsgi_app is
    called: inside the app's edge proxy and server_use, which stay
    outermost (server_use._wrap_inside; "cct_short_links_placement")."""
    if app.extensions.get("cct_short_links"):
        return
    from .server_use import _wrap_inside
    _wrap_inside(app, lambda inner: ShortLinks(inner, lambda: links_for(app)), "cct_short_links_placement")
    app.extensions["cct_short_links"] = True
