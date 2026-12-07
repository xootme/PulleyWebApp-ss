"""
import_gate.py — Import only for paying accounts (D-45, 0.79.0; the owner's
"d45 recs", 2026-12-02: Q1-Q9 as recommended). Behind the business setting
import_requires_purchase, off: while it's off every import goes through as
before and is only counted ("would have blocked", Q6).

An app's /api/import calls check() once, on the final settings it read
(after import_meta and any fallback reader):

    from cct_common import import_gate
    import_gate.register(app, accounts.tokens.path, "pulleys", description=DESC)   # at start
    # (or defaults={"family": "GT2", "teeth": 20, ...}: the app's defaults, as data)
    ...
    blocked = import_gate.check(path, params, app="pulleys", account=acct, found=result)
    if blocked:
        return jsonify(blocked), 403

The order of the check (it allows on the first that holds):
- the setting is off (counted as what it would have done);
- found["saved"]: the file is the account's own saved design (Q2);
- the settings are one of the site's samples for this app, after
  normalising (below);
- the account has paid: a purchase ledger row (only payments writes kind
  'purchase') whose order wasn't refunded in full (Q1), or it's a member of
  a team whose pool has (team accounts Q9);
- no sample list at all (none fetched yet, no vendored copy): allowed and
  flagged on the admin page (Q5); while the setting is off it's counted as
  "off_no_list", not as allowed (0.91.0);
otherwise it's refused: "sign_in" signed out, "buy" signed in (the texts
are drafts awaiting the owner's wording).

Samples: CCT_WebSite's sample-settings.v1.json ({version, built, apps: {app:
[{id, params}]}}) from SAMPLES_URL, kept in the shared database (so every
instance agrees), else the copy vendored in cct_common/data/ when there is
one. An import never fetches it (0.91.0): the daily housekeeping does, in a
process where an app registered the gate, and so does the admin's "Refresh
list" (ImportGate.refresh()); a failed fetch keeps the last list.

One rule for every app (0.91.0, the owner's "normaliser B", 2026-12-04): the
app gives only its defaults, as data: register(defaults={...}) or its agent
API Description (each param's default, per-part ones under every prefix;
the dict wins where both name a key). A sample's params and the imported
settings go through the same fingerprint: nested dicts flattened, a missing
key filled from the defaults, only the keys the defaults name kept (anything
else, view or delivery, is ignored), view-only and delivery keys dropped,
values compared as charging._norm does ("1" = true, 8 = 8.0, ""/0/false =
off), then sha256. Only an exact match is a sample. An app with no defaults
registered is compared on the keys it has. Every fingerprint an app ever
computed for a sample stays in sample_hashes (never removed), so a file made
before an app changed a default still matches.

self_check(app, roundtrip): for an app's own tests, before it wires check()
in: every listed sample, exported by the app and read back by its Import
(roundtrip), must come out of the gate as "sample".

Counts: import_events (ts, app, outcome, enforced, account_id). The account
is kept only on a refused signed-in import while the setting is on (for
"bought within 24 h / 7 days of the first refusal"), for 90 days, and
cleared when the account is deleted (Q8). Signed-out refusals are counts
only, with no cookie (Q7). /admin/api/import reads them.

While the Google tag is on (cct_common.measure), the answer queues the GA
event import_allowed {kind} or import_blocked {reason}.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Callable, Optional

from .sqlite_db import SqliteDB

log = logging.getLogger(__name__)

SAMPLES_URL = "https://cheapcadtools.com/data/sample-settings.v1.json"
VENDORED = Path(__file__).with_name("data") / "sample-settings.v1.json"
FETCH_TIMEOUT_S = 10            # the housekeeping's or the admin's fetch, never an import's (0.91.0)
CACHE_S = 300
KEEP_ACCOUNT_S = 90 * 24 * 3600
OUTCOMES = ("off_allowed", "off_would_block", "off_no_list", "own_design", "sample", "paid", "no_list",
            "blocked_signed_in", "blocked_signed_out")

# The owner's "d45 text ok" (2026-12-02), as written.
BLOCKED_SIGN_IN = ("Sign in to import this file's settings. Importing is for accounts that have bought tokens; "
                   "the sample designs on cheapcadtools.com import for everyone.")
BLOCKED_BUY = ("Importing a file's settings is for accounts that have bought tokens. Buy any token pack to "
               "unlock it; the sample designs on cheapcadtools.com import for everyone.")

# Keys that say how a design is shown or delivered, not what it is.
VIEW_KEYS = frozenset({"mode3d", "ui", "part", "v", "sv", "view", "theme"})

SCHEMA = """
CREATE TABLE IF NOT EXISTS import_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          REAL NOT NULL,
    app         TEXT NOT NULL,
    outcome     TEXT NOT NULL,
    enforced    INTEGER NOT NULL,
    account_id  TEXT
);
CREATE INDEX IF NOT EXISTS import_events_ts ON import_events (ts);
CREATE INDEX IF NOT EXISTS import_events_account ON import_events (account_id);
CREATE TABLE IF NOT EXISTS sample_hashes (
    app         TEXT NOT NULL,
    hash        TEXT NOT NULL,
    first_seen  REAL NOT NULL,
    PRIMARY KEY (app, hash)
);
CREATE TABLE IF NOT EXISTS sample_lists (
    id          INTEGER PRIMARY KEY,
    body        TEXT,
    fetched_at  REAL,
    tried_at    REAL NOT NULL,
    error       TEXT
);
"""

_DEFAULTS: dict = {}         # app -> {key: default}, flattened (normaliser B, 0.91.0)
_REGISTERED: set = set()     # apps that registered the gate in this process: the housekeeping fetches the list
_cache: dict = {}            # path -> (loaded_at, {"apps", "source", "built"})
_hashed: set = set()         # (path, app, this list's hashes) already kept in sample_hashes


_TRUE = frozenset({"true", "on", "yes"})


def _norm(v) -> str:
    """charging._norm, and a ticked box written as true, on or yes is 1."""
    from .charging import _norm as norm
    s = norm(v)
    return norm(1) if s in _TRUE else s


def _flat(params: dict) -> dict:
    out = {}
    for k, v in (params or {}).items():
        if isinstance(v, dict):
            out.update(_flat(v))             # Worm's "design" and the like
        else:
            out[str(k)] = v
    return out


def defaults_of(description) -> dict:
    """{key: default} from an agent API Description: every param, and each
    per-part one again under every prefix (a None default is "off")."""
    out = {}
    for p in description.params:
        out[p.name] = p.default
        if p.per_part:
            for prefix in description.prefixes:
                out[prefix + p.name] = p.default
    return out


def fingerprint(app: str, params: dict) -> str:
    """The sample-comparison hash of a design's settings for this app (normaliser B)."""
    from .charging import ROUTE_ONLY_KEYS
    from .tokens import TRANSIENT_KEYS
    got = _flat(dict(params or {}))
    defaults = _DEFAULTS.get(app)
    if defaults is not None:                 # the app's keys only, a missing one at its default
        got = {k: got.get(k, d) for k, d in defaults.items()}
    drop = TRANSIENT_KEYS | ROUTE_ONLY_KEYS | VIEW_KEYS
    flat = {k: _norm(v) for k, v in got.items()
            if k not in drop and not k.endswith("show_shaft") and not isinstance(v, (list, tuple))}
    flat = {k: v for k, v in flat.items() if v != ""}        # off and missing are the same
    return hashlib.sha256(json.dumps(sorted(flat.items()), separators=(",", ":")).encode()).hexdigest()


class ImportGate(SqliteDB):
    """The counts, the kept sample hashes and the fetched list, in the accounts database."""

    def __init__(self, path: str, *, clock: Callable[[], float] = time.time, fetch: Optional[Callable] = None):
        super().__init__(path, SCHEMA)
        self._clock = clock
        self._fetch = fetch

    # ── the list ──

    def _fetch_list(self) -> dict:
        if self._fetch is not None:
            return self._fetch()
        req = urllib.request.Request(SAMPLES_URL, headers={"User-Agent": "cct-common import gate"})
        with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT_S) as r:
            return json.loads(r.read().decode())

    def samples(self) -> dict:
        """{"apps": {app: [params, ...]}, "source": "fetched" | "vendored" | None,
        "fetched_at", "tried_at", "error"}: the kept list, else the vendored
        copy. Never fetches (0.91.0): refresh() does."""
        now = self._clock()
        hit = _cache.get(self.path)
        if hit and now - hit[0] < CACHE_S:
            return hit[1]
        with self._read() as db:
            row = db.execute("SELECT body, fetched_at, tried_at, error FROM sample_lists WHERE id = 1").fetchone()
        out = {"apps": None, "source": None, "fetched_at": row["fetched_at"] if row else None,
               "tried_at": row["tried_at"] if row else None, "error": row["error"] if row else None}
        if row and row["body"]:
            out.update(apps=json.loads(row["body"])["apps"], source="fetched")
        elif VENDORED.exists():
            try:
                out.update(apps=json.loads(VENDORED.read_text(encoding="utf-8"))["apps"], source="vendored")
            except Exception as e:
                out["error"] = f"vendored copy unreadable: {e}"[:300]
        _cache[self.path] = (now, out)
        return out

    def refresh(self) -> dict:
        """Fetch the list now and keep it (the daily housekeeping, the admin's
        Refresh list; never an import). A failure keeps the last list and
        records why. Returns samples()."""
        now = self._clock()
        body, err = None, None
        try:
            got = self._fetch_list()
            if not isinstance(got, dict) or not isinstance(got.get("apps"), dict):
                raise ValueError("not a sample-settings.v1 list")
            body = json.dumps(got)
        except Exception as e:
            err = f"{type(e).__name__}: {e}"[:300]
        with self._write() as db:
            if db.execute("SELECT 1 FROM sample_lists WHERE id = 1").fetchone():
                if body is not None:
                    db.execute("UPDATE sample_lists SET body = ?, fetched_at = ?, tried_at = ?, error = NULL "
                               "WHERE id = 1", (body, now, now))
                else:
                    db.execute("UPDATE sample_lists SET tried_at = ?, error = ? WHERE id = 1", (now, err))
            else:
                db.execute("INSERT INTO sample_lists (id, body, fetched_at, tried_at, error) VALUES (1, ?, ?, ?, ?)",
                           (body, now if body is not None else None, now, err))
        _cache.pop(self.path, None)
        return self.samples()

    def _sample_hashes(self, app: str, listed: dict) -> set:
        """This app's sample hashes: every one ever kept, plus the list's
        now (kept from now on)."""
        now = self._clock()
        mine = [s.get("params") for s in (listed.get(app) or []) if isinstance(s, dict)]
        fresh = {fingerprint(app, p) for p in mine if isinstance(p, dict)}
        key = (self.path, app, frozenset(fresh))
        if key in _hashed:                          # this list's hashes are kept already: read only
            with self._read() as db:
                kept = {r["hash"] for r in db.execute("SELECT hash FROM sample_hashes WHERE app = ?", (app,)).fetchall()}
            return kept | fresh
        with self._write() as db:
            for h in fresh:
                db.execute("INSERT OR IGNORE INTO sample_hashes (app, hash, first_seen) VALUES (?, ?, ?)", (app, h, now))
            kept = {r["hash"] for r in db.execute("SELECT hash FROM sample_hashes WHERE app = ?", (app,)).fetchall()}
        _hashed.add(key)
        return kept | fresh

    # ── who has paid ──

    def has_paid(self, account_id: Optional[str]) -> bool:
        """A completed purchase not refunded in full (Q1), on the account or
        on the pool of the team it's in (team accounts Q9)."""
        if not account_id:
            return False
        with self._read() as db:
            accounts = [account_id] + [r["pool_account"] for r in db.execute(
                "SELECT g.pool_account FROM team_members m JOIN team_groups g ON g.id = m.group_id "
                "WHERE m.account_id = ? AND m.left_at IS NULL AND g.status = 'approved' "
                "AND g.pool_account IS NOT NULL", (account_id,)).fetchall()] if self._has(db, "team_members") else [account_id]
            for acct in accounts:
                if self._paid(db, acct):
                    return True
        return False

    def _has(self, db, table: str) -> bool:
        """The table exists (payments only where an app sells). Asked of the
        catalogue, so a missing table never aborts a Postgres transaction."""
        if self.is_postgres:
            return db.execute("SELECT to_regclass(?) IS NOT NULL AS t", (table,)).fetchone()["t"]
        return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone())

    def _paid(self, db, acct: str) -> bool:
        if self._has(db, "payments"):
            return bool(db.execute(
                "SELECT 1 FROM ledger l WHERE l.account_id = ? AND l.kind = 'purchase' AND l.amount > 0 "
                "AND NOT EXISTS (SELECT 1 FROM payments p WHERE l.ref = p.provider || ':' || p.order_id "
                "AND p.refunded_cents >= p.cents) LIMIT 1", (acct,)).fetchone())
        return bool(db.execute("SELECT 1 FROM ledger WHERE account_id = ? AND kind = 'purchase' AND amount > 0 "
                               "LIMIT 1", (acct,)).fetchone())

    # ── the check ──

    def decide(self, params: dict, *, app: str, account: Optional[str], found: Optional[dict]) -> str:
        """The outcome, as if the setting were on (one of OUTCOMES' last six).
        Reads the kept list only: never fetches (0.91.0)."""
        if found and found.get("saved"):
            return "own_design"
        listed = self.samples()
        if listed["apps"] is not None and fingerprint(app, params) in self._sample_hashes(app, listed["apps"]):
            return "sample"
        if self.has_paid(account):
            return "paid"
        if listed["apps"] is None:
            return "no_list"
        return "blocked_signed_in" if account else "blocked_signed_out"

    def record(self, app: str, outcome: str, enforced: bool, account: Optional[str]) -> None:
        keep = account if (enforced and outcome == "blocked_signed_in") else None
        with self._write() as db:
            db.execute("INSERT INTO import_events (ts, app, outcome, enforced, account_id) VALUES (?, ?, ?, ?, ?)",
                       (self._clock(), app, outcome, 1 if enforced else 0, keep))

    def refusals(self, account_id: str) -> list:
        """The account's refused imports still kept (for its data export, Q8)."""
        with self._read() as db:
            return [dict(r) for r in db.execute("SELECT ts, app FROM import_events WHERE account_id = ? ORDER BY ts",
                                                (account_id,)).fetchall()]

    # ── the admin's counts ──

    def report(self, since: float, until: float) -> dict:
        """Per app and in all: each outcome's count (enforced or not), and
        how many accounts refused while signed in then bought within 24 h
        and within 7 days of their first refusal in the range."""
        with self._read() as db:
            rows = db.execute("SELECT app, outcome, enforced, COUNT(*) AS n FROM import_events WHERE ts >= ? AND ts < ? "
                              "GROUP BY app, outcome, enforced", (since, until)).fetchall()
            firsts = db.execute("SELECT account_id, MIN(ts) AS first FROM import_events WHERE ts >= ? AND ts < ? "
                                "AND account_id IS NOT NULL GROUP BY account_id", (since, until)).fetchall()
            bought = {"24h": 0, "7d": 0}
            if firsts and self._has(db, "payments"):
                for f in firsts:
                    for k, span in (("24h", 24 * 3600), ("7d", 7 * 24 * 3600)):
                        if db.execute("SELECT 1 FROM payments WHERE account_id = ? AND completed_at IS NOT NULL "
                                      "AND completed_at >= ? AND completed_at <= ? LIMIT 1",
                                      (f["account_id"], f["first"], f["first"] + span)).fetchone():
                            bought[k] += 1
        apps: dict = {}
        total: dict = {}
        for r in rows:
            key = r["outcome"] if r["enforced"] else f"off:{r['outcome']}"
            apps.setdefault(r["app"], {})[key] = apps.get(r["app"], {}).get(key, 0) + r["n"]
            total[key] = total.get(key, 0) + r["n"]
        listed = self.samples()
        return {"apps": apps, "all": total, "refused_then_bought": {**bought, "accounts": len(firsts)},
                "samples": {"source": listed["source"], "fetched_at": listed["fetched_at"], "error": listed["error"],
                            "apps": {a: len(v or []) for a, v in (listed["apps"] or {}).items()}}}


# ── for accounts.py and data_export.py ──

# The export's README line (0.79.0; words mine, awaiting the owner's review with the Q8 privacy line).
EXPORT_LINE = ("import_refusals.json    when a tool's Import was refused for you, and which tool "
               "(kept 90 days)\n")

def forget_account(db, account_id: str) -> None:
    """Inside delete_account's write (Q8)."""
    db.execute("UPDATE import_events SET account_id = NULL WHERE account_id = ?", (account_id,))


def purge(db, now: float) -> None:
    """Inside purge_expired's write: refused imports keep the account 90 days (Q8)."""
    db.execute("UPDATE import_events SET account_id = NULL WHERE account_id IS NOT NULL AND ts < ?",
               (now - KEEP_ACCOUNT_S,))


# ── for the apps ──

_GATES: dict = {}


def _gate(path: str, clock=None) -> ImportGate:
    g = _GATES.get(path)
    if g is None:
        g = _GATES[path] = ImportGate(path, clock=clock or time.time)
    return g


def register(app, path: str, app_name: str, *, defaults: Optional[dict] = None, description=None) -> None:
    """At the app's start: its defaults, as data (normaliser B: a dict, or its
    agent API Description; the dict wins where both name a key), and the hook
    that queues the GA event for an import's answer. From then on this
    process's daily housekeeping fetches the sample list."""
    if defaults is not None or description is not None:
        d = defaults_of(description) if description is not None else {}
        d.update(_flat(dict(defaults or {})))
        _DEFAULTS[app_name] = d
    _REGISTERED.add(app_name)
    from flask import g as flask_g

    @app.after_request
    def _import_event(response):
        ev = getattr(flask_g, "cct_import", None)
        if ev:
            from .measure import queue_event
            name, params = ev
            response = queue_event(path, response, name, params)
        return response


def check(path: str, params: dict, *, app: str, account: Optional[str] = None,
          found: Optional[dict] = None, gate: Optional[ImportGate] = None) -> Optional[dict]:
    """None: let the import go ahead. Else the 403 body: {"error", "code",
    "blocked": "sign_in" | "buy"}. Counts every call; never raises for the
    gate's own sake (an error lets the import through, logged)."""
    from .settings import setting
    try:
        gate = gate or _gate(path)
        on = setting(path, "import_requires_purchase") is True
        outcome = gate.decide(params, app=app, account=account, found=found)
        blocked = outcome in ("blocked_signed_in", "blocked_signed_out")
        if not on:
            gate.record(app, "off_would_block" if blocked else "off_no_list" if outcome == "no_list"
                        else "off_allowed", False, None)
            return None
        gate.record(app, outcome, True, account)
    except Exception:
        log.exception("import gate failed; the import goes ahead")
        return None
    _tag(("import_blocked", {"reason": "sign_in" if outcome == "blocked_signed_out" else "buy"}) if blocked
         else ("import_allowed", {"kind": outcome}))
    if not blocked:
        return None
    if outcome == "blocked_signed_out":
        return {"error": BLOCKED_SIGN_IN, "code": "IMPORT_NEEDS_PURCHASE", "blocked": "sign_in"}
    return {"error": BLOCKED_BUY, "code": "IMPORT_NEEDS_PURCHASE", "blocked": "buy"}


def registered() -> bool:
    """An app in this process registered the gate (the housekeeping fetches the list)."""
    return bool(_REGISTERED)


def self_check(app_name: str, roundtrip: Callable[[dict], dict], *, samples: Optional[dict] = None) -> dict:
    """For an app's own tests (normaliser B, 0.91.0), before it wires check()
    in: every sample listed for app_name, exported by the app and read back by
    its Import (roundtrip(params) -> the settings Import read), must come out
    of the gate as "sample". It runs the real gate, on a throwaway SQLite file,
    with the app's registered defaults. samples: a sample-settings.v1 list
    (default: the copy vendored in cct_common/data/). Returns {"source",
    "checked", "failed": [{"id", "outcome" or "error"}]}; with no list,
    checked is 0 and source None (nothing to check yet)."""
    source = "given"
    if samples is None:
        if not VENDORED.exists():
            return {"source": None, "checked": 0, "failed": []}
        samples, source = json.loads(VENDORED.read_text(encoding="utf-8")), "vendored"
    listed = [s for s in ((samples.get("apps") or {}).get(app_name) or []) if isinstance(s, dict)]
    tmp = tempfile.mkdtemp(prefix="cct-import-check-")
    path = os.path.join(tmp, "gate.sqlite3")
    failed = []
    try:
        gate = ImportGate(path, fetch=lambda: samples)
        gate.refresh()
        for s in listed:
            try:
                got = roundtrip(dict(s.get("params") or {}))
            except Exception as e:
                failed.append({"id": s.get("id"), "error": f"{type(e).__name__}: {e}"[:300]})
                continue
            outcome = gate.decide(got, app=app_name, account=None, found=None)
            if outcome != "sample":
                failed.append({"id": s.get("id"), "outcome": outcome})
    finally:
        _cache.pop(path, None)
        for k in [k for k in _hashed if k[0] == path]:
            _hashed.discard(k)
        shutil.rmtree(tmp, ignore_errors=True)           # SQLite closes each connection after use
    return {"source": source, "checked": len(listed), "failed": failed}


def _tag(event) -> None:
    try:
        from flask import g as flask_g, has_request_context
        if has_request_context():
            flask_g.cct_import = event
    except Exception:
        pass
