"""
teams.py — team accounts (EDU): a shared token pool for an FRC team or a
company (0.76.0; the owner's "team build", 2026-12-02, campaign
2026-12-02-team-accounts; plan Q1-Q30 as the owner answered). Behind the
teams business setting, off until launch: while it's off nobody pays from
a pool and the pages (later releases) are 404.

This release is the core, with no pages: the tables, applying, the site
admin's approve/reject/close, invites and joining, members and admins, the
pool as the payer, and each member's daily limit.

- A group is a team (kind 'frc', with its FRC team number) or a company
  (kind 'company'). Someone applies; the owner approves each one by hand.
- The pool is an account: on approval the group gets an accounts row whose
  email is "pool:<group id>" (never an address, so never mailed: every
  sweep over accounts skips POOL_LIKE). So the ledger, charging, refunds,
  rides, payments and the re-download unlock all work on it unchanged; a
  pool's ledger rows say which member spent (ledger.member_id).
- payer(account): while teams is on and the account is a member of an
  approved group, the group's pool pays for that member's downloads, and
  only the pool (Q1: no fallback to personal tokens, which wait until they
  leave). A design the pool bought re-downloads free for every member (Q2).
- One open group per account (an index on the open memberships). Several
  admins; the last one can't leave or step down (close the group instead).
  MAX_MEMBERS each (Q8).
- Joining: an invite link (a 128-bit token) or a join code (8 characters,
  CODE_ALPHABET), stored hashed, INVITE_TTL_S, a new one replacing the
  old. A nickname (Q4: the admin sees it, never the email) and, for an FRC
  team, the "I'm 13 or older" tick (recorded as age_ok_at).
- Daily limit per member (addendum 2, Q18-Q21): team_members.daily_limit
  (None: no limit), a new member starting at team_groups.default_daily_limit;
  admins aren't limited. The day is the team's own (team_groups.tz), reset at
  its midnight. Checked in TokenStore.charge inside the spend's write lock
  (limit_in): today's unrefunded pool spends by that member plus this
  download's cost, against the limit plus today's approved bumps
  (limit_bumps; the asking and answering pages come in a later release).
- Starter pool: an FRC team's approval credits the setting
  team_starter_pool (50) as promo tokens, ref "starter:frc<number>": once
  per team number, ever (the ledger's unique (kind, ref)); a second team
  with that number gets none, and the approval says when it was given.
- Closing a group ends every membership and its invites; the pool's
  tokens end as a closed account's do (expire_all; Q7).
- Deleting a member's account (accounts.delete_account) ends their
  membership, deletes it and their requests, and clears member_id on the
  pool's rows ("a former member").
"""
from __future__ import annotations

import hashlib
import logging
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Callable, NamedTuple, Optional

from .sqlite_db import INTEGRITY_ERRORS, SqliteDB

log = logging.getLogger(__name__)

KINDS = ("frc", "company")
MAX_MEMBERS = 60
POOL_PREFIX = "pool:"
POOL_LIKE = POOL_PREFIX + "%"          # SQL: accounts.email NOT LIKE POOL_LIKE skips pools
INVITE_TTL_S = 14 * 24 * 3600
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # no I, O, 0 or 1
CODE_LEN = 8
NAME_MAX = 80
NICK_MAX = 40
ROLE_MAX = 40
WEBSITE_MAX = 200
NOTE_MAX = 500
LIMIT_MAX = 100000
TEAM_NUMBER_MAX = 99999
DEFAULT_TZ = "America/New_York"

# The texts a member sees: the owner's "messages ok" (2026-12-02), as written.
POOL_EMPTY = "Your team's pool is empty. Ask your team admin to add tokens."
LIMIT_REACHED = ("You've used your {limit} team tokens for today. They reset at midnight (in {hours}). "
                 "Files you've already downloaded still download again free. Ask for more today.")
# 0.78.0: the owner's decision, to the applicant (the owner's "team emails ok", 2026-12-02, as written).
DECIDED_APPROVED = {
    "subject": "Your team account for {name} is ready",
    "body": ("Your application for {name} is approved. Add tokens to the team's pool and invite your members "
             "from your team page:\n\n{url}{note}\n\nCheapCADTools"),
}
DECIDED_REJECTED = {
    "subject": "About your team account application for {name}",
    "body": ("We couldn't approve the team account for {name}.{note}\n\nReply to this email if you think we got it "
             "wrong.\n\nCheapCADTools"),
}
# 0.77.0 (mine, awaiting the owner's review before launch): the only admin deleting their account.
LAST_ADMIN_DELETE = ("You're your team's only admin. Make another member an admin, or close the team, "
                     "before you delete your account.")

SCHEMA = """
CREATE TABLE IF NOT EXISTS team_groups (
    id                  TEXT PRIMARY KEY,
    kind                TEXT NOT NULL,
    team_number         INTEGER,
    name                TEXT NOT NULL,
    website             TEXT,
    pool_account        TEXT,
    status              TEXT NOT NULL,
    applied_by          TEXT NOT NULL,
    applied_role        TEXT,
    applied_at          REAL NOT NULL,
    age_ok_at           REAL,
    decided_at          REAL,
    decided_by          TEXT,
    decision_note       TEXT,
    closed_at           REAL,
    tz                  TEXT NOT NULL,
    default_daily_limit INTEGER,
    max_members         INTEGER NOT NULL,
    check_state         TEXT,
    check_data          TEXT,
    checked_at          REAL
);
CREATE INDEX IF NOT EXISTS team_groups_status ON team_groups (status, applied_at);
CREATE TABLE IF NOT EXISTS team_members (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id        TEXT NOT NULL,
    account_id      TEXT NOT NULL,
    role            TEXT NOT NULL,
    display_name    TEXT NOT NULL,
    joined_at       REAL NOT NULL,
    left_at         REAL,
    age_ok_at       REAL,
    daily_limit     INTEGER,
    notify_bumps    INTEGER NOT NULL DEFAULT 1,
    removed_by      TEXT,
    removed_invite  INTEGER
);
CREATE UNIQUE INDEX IF NOT EXISTS team_members_open ON team_members (account_id) WHERE left_at IS NULL;
CREATE INDEX IF NOT EXISTS team_members_group ON team_members (group_id, left_at);
CREATE TABLE IF NOT EXISTS team_invites (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id    TEXT NOT NULL,
    kind        TEXT NOT NULL,
    code_hash   TEXT NOT NULL UNIQUE,
    created_by  TEXT NOT NULL,
    created_at  REAL NOT NULL,
    expires_at  REAL NOT NULL,
    uses        INTEGER NOT NULL DEFAULT 0,
    max_uses    INTEGER NOT NULL,
    revoked_at  REAL
);
CREATE INDEX IF NOT EXISTS team_invites_group ON team_invites (group_id, kind);
CREATE TABLE IF NOT EXISTS limit_bumps (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id    TEXT NOT NULL,
    member_id   TEXT NOT NULL,
    day         TEXT NOT NULL,
    asked       INTEGER NOT NULL,
    note        TEXT,
    status      TEXT NOT NULL,
    granted     INTEGER,
    asked_at    REAL NOT NULL,
    decided_at  REAL,
    decided_by  TEXT
);
CREATE INDEX IF NOT EXISTS limit_bumps_member ON limit_bumps (group_id, member_id, day);
CREATE TABLE IF NOT EXISTS bump_mail (
    admin_id    TEXT PRIMARY KEY,
    last_sent   REAL NOT NULL,
    pending     INTEGER NOT NULL DEFAULT 0
);
"""


class TeamError(ValueError):
    """Something the person asked for that can't be done, in a sentence that
    says why, with a code for the pages and the API."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class Payer(NamedTuple):
    account_id: str      # the pool
    group_id: str
    role: str


# ── small helpers ─────────────────────────────────────────────────────────

def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _text(value, n: int) -> Optional[str]:
    return " ".join(str(value or "").split())[:n] or None


def normalize_code(value: str) -> Optional[str]:
    """A typed join code, upper-cased without spaces or dashes; None if it
    isn't one."""
    code = re.sub(r"[\s-]", "", str(value or "")).upper()
    return code if len(code) == CODE_LEN and all(c in CODE_ALPHABET for c in code) else None


def _zone(tz: str):
    from zoneinfo import ZoneInfo
    try:
        return ZoneInfo(tz)
    except Exception:            # no tzdata on this machine, or a name it doesn't know
        log.error("time zone %r unavailable; the team's day is UTC", tz)
        return timezone.utc


def valid_tz(tz) -> Optional[str]:
    from zoneinfo import ZoneInfo, available_timezones
    tz = str(tz or "").strip()
    if not tz or tz not in available_timezones():
        return None
    try:
        ZoneInfo(tz)
    except Exception:
        return None
    return tz


def day_bounds(tz: str, now: float) -> tuple:
    """(the team's date "YYYY-MM-DD", its midnight, the next midnight) at now."""
    z = _zone(tz)
    local = datetime.fromtimestamp(now, z)
    start = datetime(local.year, local.month, local.day, tzinfo=z)
    nxt = local.date() + timedelta(days=1)
    end = datetime(nxt.year, nxt.month, nxt.day, tzinfo=z)
    return local.date().isoformat(), start.timestamp(), end.timestamp()


def _limit(value) -> Optional[int]:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise TeamError("BAD_LIMIT", "A daily limit is a whole number of tokens, or no limit.")
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise TeamError("BAD_LIMIT", "A daily limit is a whole number of tokens, or no limit.") from None
    if float(value) != n or not 0 <= n <= LIMIT_MAX:
        raise TeamError("BAD_LIMIT", f"A daily limit is 0 to {LIMIT_MAX} tokens, or no limit.")
    return n


def hours_until(resets_at: float, now: float) -> str:
    mins = max(1, int((resets_at - now + 59) // 60))
    return f"{mins} min" if mins < 60 else f"{(mins + 59) // 60} h"


# ── the limit, read inside TokenStore.charge's write lock ─────────────────

def limit_in(db, group_id: str, member_id: str, pool_id: str, now: float) -> Optional[dict]:
    """This member's daily limit today, read on the charge's own connection
    (inside its write lock, so parallel downloads can't pass it together).
    None when they have none: no limit set, an admin (Q21), or no longer a
    member. Else {"limit", "bumps", "used", "left", "day", "resets_at"}:
    used is today's pool spends by them, refunded ones left out."""
    row = db.execute(
        "SELECT m.role, m.daily_limit, g.tz FROM team_members m JOIN team_groups g ON g.id = m.group_id "
        "WHERE m.group_id = ? AND m.account_id = ? AND m.left_at IS NULL", (group_id, member_id)).fetchone()
    if row is None or row["role"] == "admin" or row["daily_limit"] is None:
        return None
    day, start, end = day_bounds(row["tz"], now)
    used = -int(db.execute(
        """SELECT COALESCE(SUM(s.amount), 0) FROM ledger s
           WHERE s.account_id = ? AND s.member_id = ? AND s.kind = 'spend' AND s.ts >= ?
             AND NOT EXISTS (SELECT 1 FROM ledger r WHERE r.kind = 'refund' AND r.ref = 'spend:' || s.id)""",
        (pool_id, member_id, start)).fetchone()[0])
    bumps = int(db.execute(
        "SELECT COALESCE(SUM(granted), 0) FROM limit_bumps WHERE group_id = ? AND member_id = ? AND day = ? "
        "AND status = 'approved'", (group_id, member_id, day)).fetchone()[0])
    limit = int(row["daily_limit"])
    return {"limit": limit, "bumps": bumps, "used": used, "left": max(0, limit + bumps - used),
            "day": day, "resets_at": end}


# Bump requests (addendum 3; the owner's Q23-Q28): a member with a daily limit
# asks for more today; any admin answers; the note goes when it's answered or
# expires at the team's midnight (Q28 a); rows go after BUMP_KEEP_S.
BUMPS_PER_DAY = 3
BUMP_NOTE_MAX = 140
BUMP_KEEP_S = 30 * 24 * 3600
BUMP_MAIL_EVERY_S = 15 * 60
LEFT_KEEP_S = 90 * 24 * 3600         # 0.83.0: a membership after its member left

BONUS_TZ = "Pacific/Honolulu"         # the owner's "bonus hawaii": "until <date>" lasts to that day's end in Hawaii


def bonus_window(path: str, now: float) -> int:
    """The team_pool_bonus percent if now is inside its window (0.81.0; the
    owner's "bonus 25 until jan 23"): to the end of the until date in Hawaii
    (the owner's "bonus hawaii"). 0 otherwise. Read before a write's lock, as settings must be."""
    from .settings import setting
    b = setting(path, "team_pool_bonus") or {}
    pct, until = int(b.get("percent") or 0), b.get("until")
    if pct <= 0 or not until:
        return 0
    end = day_bounds(BONUS_TZ, datetime.strptime(until, "%Y-%m-%d").replace(
        hour=12, tzinfo=_zone(BONUS_TZ)).timestamp())[2]
    return pct if now < end else 0


def frc_pool(db, pool_account: str) -> bool:
    """The pool is an approved FRC team's (companies get no bonus)."""
    g = db.execute("SELECT kind, status FROM team_groups WHERE pool_account = ?", (pool_account,)).fetchone()
    return bool(g and g["kind"] == "frc" and g["status"] == "approved")


# 0.83.0: the data export's README lines (words mine, awaiting the owner's review).
EXPORT_MEMBER_LINE = ("membership.json         your team: its name, your role and name in it, when you joined, your "
                      "daily limit, your downloads paid from its pool and your requests for more\n")
EXPORT_ADMIN_LINE = ("team.json               the team you're an admin of: its members by name (never their email), "
                     "the pool's history, orders and billing details\n")


def export_for(db, account_id: str, *, has_payments: bool = False) -> tuple:
    """(membership, team) for an account's data export: membership while
    it's in a team (or left one less than 90 days ago), team for its
    admins too. Never another member's email."""
    m = db.execute("SELECT m.*, g.name, g.kind, g.team_number, g.pool_account, g.id AS gid FROM team_members m "
                   "JOIN team_groups g ON g.id = m.group_id WHERE m.account_id = ? ORDER BY m.id DESC LIMIT 1",
                   (account_id,)).fetchone()
    if m is None:
        return None, None
    spends = db.execute("SELECT ts, kind, amount, app, fmt FROM ledger WHERE account_id = ? AND member_id = ? "
                        "AND kind IN ('spend', 'refund', 'download') ORDER BY id",
                        (m["pool_account"], account_id)).fetchall() if m["pool_account"] else []
    bumps = db.execute("SELECT day, asked, status, granted, note FROM limit_bumps WHERE group_id = ? AND member_id = ? "
                       "ORDER BY id", (m["gid"], account_id)).fetchall()
    membership = {"team": m["name"], "kind": m["kind"], "team_number": m["team_number"], "role": m["role"],
                  "your_name": m["display_name"], "joined": m["joined_at"], "left": m["left_at"],
                  "daily_limit": m["daily_limit"], "said_13_or_older": m["age_ok_at"],
                  "pool_downloads": [dict(r) for r in spends], "requests_for_more": [dict(r) for r in bumps]}
    team = None
    if m["role"] == "admin" and m["left_at"] is None:
        members = db.execute("SELECT display_name, role, joined_at, left_at, daily_limit FROM team_members "
                             "WHERE group_id = ? ORDER BY id", (m["gid"],)).fetchall()
        ledger = db.execute("SELECT l.ts, l.kind, l.amount, l.app, l.fmt, (SELECT x.display_name FROM team_members x "
                            "WHERE x.group_id = ? AND x.account_id = l.member_id ORDER BY x.id DESC LIMIT 1) AS member "
                            "FROM ledger l WHERE l.account_id = ? ORDER BY l.id",
                            (m["gid"], m["pool_account"])).fetchall() if m["pool_account"] else []
        orders = db.execute("SELECT provider, order_id, tokens, cents, bonus_tokens, refunded_cents, completed_at "
                            "FROM payments WHERE account_id = ? AND completed_at IS NOT NULL ORDER BY completed_at",
                            (m["pool_account"],)).fetchall() if (m["pool_account"] and has_payments) else []
        team = {"team": m["name"], "members": [dict(r) for r in members], "pool": [dict(r) for r in ledger],
                "orders": [dict(r) for r in orders]}
    return membership, team


def forget_account(db, account_id: str) -> None:
    """Inside accounts.delete_account's write: the membership and its
    requests go, and the pool's rows no longer say who spent."""
    db.execute("DELETE FROM bump_mail WHERE admin_id = ?", (account_id,))
    db.execute("UPDATE ledger SET member_id = NULL WHERE member_id = ?", (account_id,))
    db.execute("DELETE FROM limit_bumps WHERE member_id = ?", (account_id,))
    db.execute("DELETE FROM team_members WHERE account_id = ?", (account_id,))


# ── the store ─────────────────────────────────────────────────────────────

class TeamStore(SqliteDB):
    """The team tables, in the accounts database."""

    def __init__(self, path: str, *, clock: Callable[[], float] = time.time):
        super().__init__(path, SCHEMA)
        self._clock = clock

    # ── the owner's checks (0.78.0) ──

    def run_check(self, group_id: str, *, get=None, key=None) -> dict:
        """Check an FRC application against TBA and keep the answer (a
        company has nothing to check). Never raises for TBA's sake."""
        import json
        from .team_check import check_frc
        g = self.group(group_id)
        if g is None:
            raise KeyError(group_id)
        if g["kind"] != "frc" or not g["team_number"]:
            return {"state": "company"}
        result = check_frc(g["team_number"], now=self._clock(), get=get, key=key)
        with self._write() as db:
            db.execute("UPDATE team_groups SET check_state = ?, check_data = ?, checked_at = ? WHERE id = ?",
                       (result["state"], json.dumps(result), result["checked_at"], group_id))
        return result

    def admin_rows(self, status: Optional[str] = None) -> list:
        """The Groups tab: groups() with the applicant's email (the owner
        sees it; team admins never see members' emails), the FRC check, the
        domain hint, the team's public pages, and when that team number's
        starter pool was given before (another group), if it was."""
        import json
        from .team_check import domain_hint, links
        rows = self.groups(status)
        with self._read() as db:
            emails = {r["id"]: r["email"] for r in db.execute(
                "SELECT a.id, a.email FROM accounts a JOIN team_groups g ON g.applied_by = a.id").fetchall()}
            starters = {r["ref"]: (r["ts"], r["account_id"]) for r in db.execute(
                "SELECT ref, ts, account_id FROM ledger WHERE kind = 'promo' AND ref LIKE 'starter:frc%'").fetchall()}
        out = []
        for g in rows:
            check = json.loads(g.pop("check_data") or "null") or {}
            email = emails.get(g["applied_by"])
            site = check.get("website") if g["kind"] == "frc" else g["website"]
            prior = starters.get(f"starter:frc{g['team_number']}") if g["team_number"] else None
            out.append({**g, "applicant_email": email if email and not email.startswith("deleted:") else None,
                        "check": check, "domain": domain_hint(email, site or g["website"]),
                        "links": links(g["team_number"]),
                        "starter_given": ({"at": prior[0], "here": prior[1] == g["pool_account"]} if prior else None)})
        return out

    # ── the setting ──

    def on(self) -> bool:
        from .settings import setting
        return setting(self.path, "teams") is True

    # ── applying ──

    def _open_membership(self, db, account_id: str):
        return db.execute("SELECT m.*, g.status FROM team_members m JOIN team_groups g ON g.id = m.group_id "
                          "WHERE m.account_id = ? AND m.left_at IS NULL", (account_id,)).fetchone()

    def apply(self, account_id: str, *, kind: str, name, nickname, role=None, team_number=None,
              website=None, tz=None, age_ok: bool = False) -> str:
        """A new application, with the applicant as its first admin (an open
        membership, so they can't join or apply elsewhere meanwhile). The
        pool pays nothing until the owner approves it."""
        if kind not in KINDS:
            raise TeamError("BAD_KIND", "A team is an FRC team or a company.")
        name, nickname = _text(name, NAME_MAX), _text(nickname, NICK_MAX)
        if not name:
            raise TeamError("NAME_REQUIRED", "Give the team's name.")
        if not nickname:
            raise TeamError("NICKNAME_REQUIRED", "Give the name your team will see.")
        number = None
        if kind == "frc":
            try:
                number = int(str(team_number).strip())
            except (TypeError, ValueError):
                number = None
            if number is None or not 1 <= number <= TEAM_NUMBER_MAX:
                raise TeamError("TEAM_NUMBER_REQUIRED", "Give the team's FRC number.")
            if age_ok is not True:
                raise TeamError("AGE_REQUIRED", "Every member of an FRC team account must be 13 or older.")
        site = _text(website, WEBSITE_MAX)
        if site and not re.match(r"^https?://[^\s/]+\.[^\s]+$", site):
            raise TeamError("BAD_WEBSITE", "The website must be an http:// or https:// address.")
        zone = valid_tz(tz) or DEFAULT_TZ
        gid, now = secrets.token_hex(8), self._clock()
        with self._write() as db:
            email = db.execute("SELECT email FROM accounts WHERE id = ?", (account_id,)).fetchone()
            if email is None or str(email["email"]).startswith(("deleted:", POOL_PREFIX)):
                raise TeamError("NO_ACCOUNT", "Sign in first.")
            if self._open_membership(db, account_id):
                raise TeamError("ALREADY_IN_TEAM", "You're already in a team, or have applied for one.")
            db.execute("INSERT INTO team_groups (id, kind, team_number, name, website, status, applied_by, applied_role, "
                       "applied_at, age_ok_at, tz, max_members) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?)",
                       (gid, kind, number, name, site, account_id, _text(role, ROLE_MAX), now,
                        now if age_ok is True else None, zone, MAX_MEMBERS))
            try:
                db.execute("INSERT INTO team_members (group_id, account_id, role, display_name, joined_at, age_ok_at) "
                           "VALUES (?, ?, 'admin', ?, ?, ?)", (gid, account_id, nickname, now,
                                                                now if age_ok is True else None))
            except INTEGRITY_ERRORS:
                raise TeamError("ALREADY_IN_TEAM", "You're already in a team, or have applied for one.") from None
        return gid

    def group(self, group_id: str) -> Optional[dict]:
        with self._read() as db:
            row = db.execute("SELECT * FROM team_groups WHERE id = ?", (group_id,)).fetchone()
        return dict(row) if row else None

    def groups(self, status: Optional[str] = None) -> list:
        """For the site admin: every group (or those with this status), the
        newest application first, with its member count and pool balance."""
        where, args = ("WHERE g.status = ?", (status,)) if status else ("", ())
        with self._read() as db:
            rows = db.execute(
                "SELECT g.*, (SELECT COUNT(*) FROM team_members m WHERE m.group_id = g.id AND m.left_at IS NULL) "
                "AS members, COALESCE((SELECT SUM(l.amount) FROM ledger l WHERE l.account_id = g.pool_account), 0) "
                f"AS balance FROM team_groups g {where} ORDER BY g.applied_at DESC", args).fetchall()
        return [dict(r) for r in rows]

    def approve(self, group_id: str, *, by: str, note=None) -> dict:
        """The owner's approval: the pool account is made and, for an FRC
        team, the starter pool given once per team number. Returns
        {"pool": id, "starter": tokens given, "starter_before": when that
        number's starter was given before, or None}."""
        from .settings import setting
        starter = int(setting(self.path, "team_starter_pool") or 0)
        now = self._clock()
        with self._write() as db:
            g = db.execute("SELECT * FROM team_groups WHERE id = ?", (group_id,)).fetchone()
            if g is None:
                raise KeyError(group_id)
            if g["status"] != "pending":
                raise TeamError("NOT_PENDING", "Only a waiting application can be approved.")
            pool = g["pool_account"] or secrets.token_hex(16)
            if not g["pool_account"]:
                db.execute("INSERT INTO accounts (id, email, created_at) VALUES (?, ?, ?)",
                           (pool, f"{POOL_PREFIX}{group_id}", now))
            db.execute("UPDATE team_groups SET status = 'approved', pool_account = ?, decided_at = ?, decided_by = ?, "
                       "decision_note = ? WHERE id = ?", (pool, now, by, _text(note, NOTE_MAX), group_id))
            given, before = 0, None
            if g["kind"] == "frc" and g["team_number"] and starter > 0:
                ref = f"starter:frc{int(g['team_number'])}"
                prior = db.execute("SELECT ts FROM ledger WHERE kind = 'promo' AND ref = ?", (ref,)).fetchone()
                if prior:
                    before = prior["ts"]
                else:
                    try:
                        db.execute("INSERT INTO ledger (account_id, ts, kind, amount, ref, detail) "
                                   "VALUES (?, ?, 'promo', ?, ?, 'team starter pool')", (pool, now, starter, ref))
                        given = starter
                    except INTEGRITY_ERRORS:
                        before = now
        return {"pool": pool, "starter": given, "starter_before": before}

    def reject(self, group_id: str, *, by: str, note=None) -> None:
        now = self._clock()
        with self._write() as db:
            g = db.execute("SELECT status FROM team_groups WHERE id = ?", (group_id,)).fetchone()
            if g is None:
                raise KeyError(group_id)
            if g["status"] != "pending":
                raise TeamError("NOT_PENDING", "Only a waiting application can be rejected.")
            db.execute("UPDATE team_groups SET status = 'rejected', decided_at = ?, decided_by = ?, decision_note = ? "
                       "WHERE id = ?", (now, by, _text(note, NOTE_MAX), group_id))
            db.execute("UPDATE team_members SET left_at = ? WHERE group_id = ? AND left_at IS NULL", (now, group_id))

    def close(self, group_id: str, *, by: str) -> int:
        """End the group: every membership and invite ends, and the pool's
        tokens end as a closed account's (Q7). Returns the tokens ended."""
        from .tokens import TokenStore
        now = self._clock()
        with self._write() as db:
            g = db.execute("SELECT status, pool_account FROM team_groups WHERE id = ?", (group_id,)).fetchone()
            if g is None:
                raise KeyError(group_id)
            if g["status"] == "closed":
                return 0
            db.execute("UPDATE team_groups SET status = 'closed', closed_at = ?, decided_by = COALESCE(decided_by, ?) "
                       "WHERE id = ?", (now, by, group_id))
            db.execute("UPDATE team_members SET left_at = ? WHERE group_id = ? AND left_at IS NULL", (now, group_id))
            db.execute("UPDATE team_invites SET revoked_at = ? WHERE group_id = ? AND revoked_at IS NULL",
                       (now, group_id))
            db.execute("UPDATE limit_bumps SET status = 'expired', note = NULL WHERE group_id = ? "
                       "AND status = 'waiting'", (group_id,))
        if not g["pool_account"]:
            return 0
        return TokenStore(self.path, clock=self._clock).expire_all(g["pool_account"], detail="team closed")

    # ── who pays ──

    def membership(self, account_id: str) -> Optional[dict]:
        """The account's open membership with its group's status, or None."""
        with self._read() as db:
            row = self._open_membership(db, account_id)
        return dict(row) if row else None

    def payer(self, account_id: str) -> Optional[Payer]:
        """The pool that pays for this account's downloads: while teams is on
        and it's a member of an approved group. None: it pays for itself."""
        if not account_id or not self.on():
            return None
        with self._read() as db:
            row = db.execute(
                "SELECT g.id, g.pool_account, m.role FROM team_members m JOIN team_groups g ON g.id = m.group_id "
                "WHERE m.account_id = ? AND m.left_at IS NULL AND g.status = 'approved' "
                "AND g.pool_account IS NOT NULL", (account_id,)).fetchone()
        return Payer(row["pool_account"], row["id"], row["role"]) if row else None

    def limit_status(self, account_id: str) -> Optional[dict]:
        """limit_in for a member now (for quotes): None if not limited."""
        p = self.payer(account_id)
        if p is None:
            return None
        with self._read() as db:
            return limit_in(db, p.group_id, account_id, p.account_id, self._clock())

    # ── admins ──

    def _admin_of(self, db, group_id: str, account_id: str) -> bool:
        return bool(db.execute("SELECT 1 FROM team_members m JOIN team_groups g ON g.id = m.group_id "
                               "WHERE m.group_id = ? AND m.account_id = ? AND m.left_at IS NULL "
                               "AND m.role = 'admin' AND g.status = 'approved'",
                               (group_id, account_id)).fetchone())

    def is_admin(self, group_id: str, account_id: str) -> bool:
        with self._read() as db:
            return self._admin_of(db, group_id, account_id)

    def _need_admin(self, db, group_id: str, by: str) -> None:
        if not self._admin_of(db, group_id, by):
            raise TeamError("NOT_ADMIN", "Only a team admin can do that.")

    def members(self, group_id: str) -> list:
        """What an admin sees of the members (Q4): the nickname, never the
        email; role, joined, limit and today's use. Membership row ids
        (mid) name them in the admin's actions."""
        now = self._clock()
        with self._read() as db:
            g = db.execute("SELECT pool_account FROM team_groups WHERE id = ?", (group_id,)).fetchone()
            rows = db.execute("SELECT id, account_id, role, display_name, joined_at, daily_limit FROM team_members "
                              "WHERE group_id = ? AND left_at IS NULL ORDER BY joined_at, id", (group_id,)).fetchall()
            out = []
            for r in rows:
                st = limit_in(db, group_id, r["account_id"], g["pool_account"], now) if g and g["pool_account"] else None
                out.append({"mid": r["id"], "nickname": r["display_name"], "role": r["role"],
                            "joined_at": r["joined_at"], "daily_limit": r["daily_limit"],
                            "used_today": st["used"] if st else None})
        return out

    def _member_row(self, db, group_id: str, mid) -> Optional[dict]:
        row = db.execute("SELECT * FROM team_members WHERE id = ? AND group_id = ? AND left_at IS NULL",
                         (int(mid), group_id)).fetchone()
        return dict(row) if row else None

    def _admins(self, db, group_id: str) -> int:
        return db.execute("SELECT COUNT(*) FROM team_members WHERE group_id = ? AND left_at IS NULL "
                          "AND role = 'admin'", (group_id,)).fetchone()[0]

    def set_role(self, group_id: str, by: str, mid, role: str) -> None:
        if role not in ("admin", "member"):
            raise TeamError("BAD_ROLE", "A member is an admin or a member.")
        with self._write() as db:
            self._need_admin(db, group_id, by)
            m = self._member_row(db, group_id, mid)
            if m is None:
                raise TeamError("NO_MEMBER", "That person isn't in the team.")
            if m["role"] == "admin" and role == "member" and self._admins(db, group_id) <= 1:
                raise TeamError("LAST_ADMIN", "The team needs another admin first.")
            db.execute("UPDATE team_members SET role = ? WHERE id = ?", (role, m["id"]))

    def remove(self, group_id: str, by: str, mid) -> None:
        now = self._clock()
        with self._write() as db:
            self._need_admin(db, group_id, by)
            m = self._member_row(db, group_id, mid)
            if m is None:
                raise TeamError("NO_MEMBER", "That person isn't in the team.")
            if m["role"] == "admin" and self._admins(db, group_id) <= 1:
                raise TeamError("LAST_ADMIN", "The team needs another admin first.")
            last = db.execute("SELECT COALESCE(MAX(id), 0) FROM team_invites WHERE group_id = ?",
                              (group_id,)).fetchone()[0]
            self._end(db, m, now, removed_by=by, removed_invite=last)

    def leave(self, account_id: str) -> None:
        now = self._clock()
        with self._write() as db:
            m = self._open_membership(db, account_id)
            if m is None:
                return
            if m["role"] == "admin" and m["status"] == "approved" and self._admins(db, m["group_id"]) <= 1:
                raise TeamError("LAST_ADMIN", "Make another member an admin, or close the team, before you leave.")
            self._end(db, dict(m), now)

    @staticmethod
    def _end(db, m: dict, now: float, removed_by: Optional[str] = None, removed_invite: Optional[int] = None) -> None:
        """removed_by/removed_invite: an admin removed them, when the
        group's newest invite was that one (join refuses it and older ones)."""
        db.execute("UPDATE team_members SET left_at = ?, removed_by = ?, removed_invite = ? WHERE id = ?",
                   (now, removed_by, removed_invite, m["id"]))
        db.execute("UPDATE limit_bumps SET status = 'expired', note = NULL WHERE group_id = ? AND member_id = ? "
                   "AND status = 'waiting'", (m["group_id"], m["account_id"]))

    def last_admin(self, account_id: str) -> bool:
        """The account is its approved group's only admin (it can't leave or
        delete its account until it names another or closes the group)."""
        with self._read() as db:
            m = self._open_membership(db, account_id)
            return bool(m and m["role"] == "admin" and m["status"] == "approved"
                        and self._admins(db, m["group_id"]) <= 1)

    def set_limit(self, group_id: str, by: str, mid, limit) -> None:
        limit = _limit(limit)
        with self._write() as db:
            self._need_admin(db, group_id, by)
            m = self._member_row(db, group_id, mid)
            if m is None:
                raise TeamError("NO_MEMBER", "That person isn't in the team.")
            db.execute("UPDATE team_members SET daily_limit = ? WHERE id = ?", (limit, m["id"]))

    def set_default_limit(self, group_id: str, by: str, limit) -> None:
        """What a new member starts with (Q18); members already in keep theirs."""
        limit = _limit(limit)
        with self._write() as db:
            self._need_admin(db, group_id, by)
            db.execute("UPDATE team_groups SET default_daily_limit = ? WHERE id = ?", (limit, group_id))

    def set_tz(self, group_id: str, by: str, tz) -> None:
        zone = valid_tz(tz)
        if zone is None:
            raise TeamError("BAD_TZ", "Pick the team's time zone from the list.")
        with self._write() as db:
            self._need_admin(db, group_id, by)
            db.execute("UPDATE team_groups SET tz = ? WHERE id = ?", (zone, group_id))

    # ── bump requests (0.82.0) ──

    def _expire_bumps(self, db, group_id: str, now: float) -> None:
        """Waiting requests from before the team's today expire, their notes with them (Q28 a)."""
        g = db.execute("SELECT tz FROM team_groups WHERE id = ?", (group_id,)).fetchone()
        if g is None:
            return
        today = day_bounds(g["tz"], now)[0]
        db.execute("UPDATE limit_bumps SET status = 'expired', note = NULL, decided_at = ? "
                   "WHERE group_id = ? AND status = 'waiting' AND day < ?", (now, group_id, today))

    def ask_bump(self, account_id: str, amount, note=None) -> dict:
        """A member asks for more tokens today (Q24-Q26): only with a daily
        limit; at most their own limit; one waiting at a time; BUMPS_PER_DAY
        a day. Returns the request."""
        p = self.payer(account_id)
        if p is None:
            raise TeamError("NO_TEAM", "You're not in a team.")
        try:
            amount = int(str(amount).strip())
        except (TypeError, ValueError):
            amount = 0
        note = _text(note, BUMP_NOTE_MAX)
        now = self._clock()
        with self._write() as db:
            self._expire_bumps(db, p.group_id, now)
            st = limit_in(db, p.group_id, account_id, p.account_id, now)
            if st is None:
                raise TeamError("NO_LIMIT", "You have no daily limit to raise.")
            if not 1 <= amount <= st["limit"]:
                raise TeamError("BAD_AMOUNT", f"Ask for 1 to {st['limit']} tokens.")
            mine = db.execute("SELECT status FROM limit_bumps WHERE group_id = ? AND member_id = ? AND day = ?",
                              (p.group_id, account_id, st["day"])).fetchall()
            if any(r["status"] == "waiting" for r in mine):
                raise TeamError("WAITING", "Your request is waiting for an admin.")
            if len(mine) >= BUMPS_PER_DAY:
                raise TeamError("TOO_MANY", f"You can ask {BUMPS_PER_DAY} times a day.")
            bid = db.execute("INSERT INTO limit_bumps (group_id, member_id, day, asked, note, status, asked_at) "
                             "VALUES (?, ?, ?, ?, ?, 'waiting', ?) RETURNING id",
                             (p.group_id, account_id, st["day"], amount, note, now)).fetchone()[0]
        return {"id": bid, "group_id": p.group_id, "asked": amount}

    def answer_bump(self, group_id: str, by: str, bump_id, *, approve: bool, amount=None) -> dict:
        """Any admin approves (any amount, Q26) or declines; the first answer
        wins. The note goes either way (Q28 a)."""
        now = self._clock()
        with self._write() as db:
            self._need_admin(db, group_id, by)
            self._expire_bumps(db, group_id, now)
            b = db.execute("SELECT * FROM limit_bumps WHERE id = ? AND group_id = ?", (int(bump_id), group_id)).fetchone()
            if b is None:
                raise TeamError("NO_REQUEST", "That request isn't there.")
            if b["status"] != "waiting":
                raise TeamError("ANSWERED", "That request was already answered.")
            if b["member_id"] == by:
                raise TeamError("OWN_REQUEST", "Another admin answers your own request.")
            granted = None
            if approve:
                try:
                    granted = int(str(b["asked"] if amount in (None, "") else amount).strip())
                except (TypeError, ValueError):
                    granted = 0
                if not 1 <= granted <= LIMIT_MAX:
                    raise TeamError("BAD_AMOUNT", "Approve 1 token or more.")
            db.execute("UPDATE limit_bumps SET status = ?, granted = ?, note = NULL, decided_at = ?, decided_by = ? "
                       "WHERE id = ? AND status = 'waiting'",
                       ("approved" if approve else "declined", granted, now, by, b["id"]))
        return {"id": b["id"], "status": "approved" if approve else "declined", "granted": granted}

    def bumps(self, group_id: str) -> list:
        """For the admins: today's waiting requests and the last 30 days',
        newest first, by nickname (never email)."""
        now = self._clock()
        with self._write() as db:
            self._expire_bumps(db, group_id, now)
        with self._read() as db:
            rows = db.execute(
                "SELECT b.*, (SELECT m.display_name FROM team_members m WHERE m.group_id = b.group_id "
                "AND m.account_id = b.member_id ORDER BY m.id DESC LIMIT 1) AS nickname "
                "FROM limit_bumps b WHERE b.group_id = ? AND b.asked_at >= ? ORDER BY b.asked_at DESC",
                (group_id, now - BUMP_KEEP_S)).fetchall()
        return [{k: r[k] for k in ("id", "nickname", "day", "asked", "note", "status", "granted", "asked_at",
                                   "decided_at")} for r in rows]

    def my_bump(self, account_id: str) -> Optional[dict]:
        """The member's latest request today, for their page (Q24)."""
        p = self.payer(account_id)
        if p is None:
            return None
        now = self._clock()
        with self._write() as db:
            self._expire_bumps(db, p.group_id, now)
            g = db.execute("SELECT tz FROM team_groups WHERE id = ?", (p.group_id,)).fetchone()
            row = db.execute("SELECT id, asked, status, granted FROM limit_bumps WHERE group_id = ? AND member_id = ? "
                             "AND day = ? ORDER BY id DESC LIMIT 1",
                             (p.group_id, account_id, day_bounds(g["tz"], now)[0])).fetchone()
        return dict(row) if row else None

    def set_notify(self, group_id: str, by: str, on: bool) -> None:
        """An admin's own switch for the request emails (Q23: on by default)."""
        with self._write() as db:
            self._need_admin(db, group_id, by)
            db.execute("UPDATE team_members SET notify_bumps = ? WHERE group_id = ? AND account_id = ? AND left_at IS NULL",
                       (1 if on else 0, group_id, by))

    def bump_mail_due(self, group_id: Optional[str] = None, *, new: bool = False) -> list:
        """The admins to email now about requests (Q23): each at most once
        per BUMP_MAIL_EVERY_S; one inside that time is counted for the next
        digest. new: a request has just come in (for group_id). Returns
        [(admin_id, email, group name, how many)] and marks them sent."""
        now = self._clock()
        out = []
        with self._write() as db:
            if new and group_id:
                admins = db.execute("SELECT account_id FROM team_members WHERE group_id = ? AND role = 'admin' "
                                    "AND left_at IS NULL AND notify_bumps = 1", (group_id,)).fetchall()
                for a in admins:
                    db.execute("INSERT INTO bump_mail (admin_id, last_sent, pending) VALUES (?, 0, 1) "
                               "ON CONFLICT (admin_id) DO UPDATE SET pending = bump_mail.pending + 1",
                               (a["account_id"],))
            rows = db.execute(
                "SELECT b.admin_id, b.pending, a.email, g.name FROM bump_mail b JOIN accounts a ON a.id = b.admin_id "
                "JOIN team_members m ON m.account_id = b.admin_id AND m.left_at IS NULL AND m.role = 'admin' "
                "AND m.notify_bumps = 1 JOIN team_groups g ON g.id = m.group_id "
                "WHERE b.pending > 0 AND b.last_sent <= ?", (now - BUMP_MAIL_EVERY_S,)).fetchall()
            for r in rows:
                db.execute("UPDATE bump_mail SET last_sent = ?, pending = 0 WHERE admin_id = ?", (now, r["admin_id"]))
                out.append((r["admin_id"], r["email"], r["name"], int(r["pending"])))
        return out

    def purge_bumps(self) -> None:
        """Requests older than BUMP_KEEP_S go; a waiting one past its day expires."""
        now = self._clock()
        with self._write() as db:
            for g in db.execute("SELECT DISTINCT group_id FROM limit_bumps WHERE status = 'waiting'").fetchall():
                self._expire_bumps(db, g["group_id"], now)
            db.execute("DELETE FROM limit_bumps WHERE asked_at < ?", (now - BUMP_KEEP_S,))
            # 0.83.0 (plan, minors): a membership goes 90 days after its member left or the team closed;
            # the pool's rows then show "a former member".
            db.execute("DELETE FROM team_members WHERE left_at IS NOT NULL AND left_at < ?", (now - LEFT_KEEP_S,))

    # ── invites and joining ──

    def new_invite(self, group_id: str, by: str, kind: str = "code") -> str:
        """A new join code ("code") or invite link token ("link"); the old
        one of that kind stops working. Returns it, once: only its hash is kept."""
        if kind not in ("code", "link"):
            raise ValueError(kind)
        now = self._clock()
        with self._write() as db:
            self._need_admin(db, group_id, by)
            g = db.execute("SELECT max_members FROM team_groups WHERE id = ?", (group_id,)).fetchone()
            db.execute("UPDATE team_invites SET revoked_at = ? WHERE group_id = ? AND kind = ? AND revoked_at IS NULL",
                       (now, group_id, kind))
            for _ in range(5):
                secret = ("".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN)) if kind == "code"
                          else secrets.token_urlsafe(16))
                try:
                    db.execute("INSERT INTO team_invites (group_id, kind, code_hash, created_by, created_at, "
                               "expires_at, max_uses) VALUES (?, ?, ?, ?, ?, ?, ?)",
                               (group_id, kind, _hash(secret), by, now, now + INVITE_TTL_S, g["max_members"]))
                    return secret
                except INTEGRITY_ERRORS:
                    continue
        raise RuntimeError("no free invite code")

    def revoke_invite(self, group_id: str, by: str, kind: str) -> None:
        with self._write() as db:
            self._need_admin(db, group_id, by)
            db.execute("UPDATE team_invites SET revoked_at = ? WHERE group_id = ? AND kind = ? AND revoked_at IS NULL",
                       (self._clock(), group_id, kind))

    def invite_group(self, secret: str) -> Optional[dict]:
        """The approved group a live invite or code is for (its id, kind and
        name), or None. Used by the join page and the sign-in exemption."""
        now = self._clock()
        with self._read() as db:
            row = self._live_invite(db, secret, now)
            if row is None:
                return None
            g = db.execute("SELECT id, kind, name FROM team_groups WHERE id = ?", (row["group_id"],)).fetchone()
        return dict(g)

    def _live_invite(self, db, secret: str, now: float):
        code = normalize_code(secret)
        h = _hash(code if code else str(secret or "").strip())
        return db.execute(
            "SELECT i.* FROM team_invites i JOIN team_groups g ON g.id = i.group_id WHERE i.code_hash = ? "
            "AND i.revoked_at IS NULL AND i.expires_at > ? AND i.uses < i.max_uses AND g.status = 'approved'",
            (h, now)).fetchone()

    def join(self, account_id: str, secret: str, *, nickname, age_ok: bool = False) -> str:
        """Join the group a live invite or code is for. Returns its id."""
        nickname = _text(nickname, NICK_MAX)
        if not nickname:
            raise TeamError("NICKNAME_REQUIRED", "Give the name your team will see.")
        now = self._clock()
        with self._write() as db:
            inv = self._live_invite(db, secret, now)
            if inv is None:
                raise TeamError("BAD_INVITE", "That invite has ended. Ask your team admin for a new one.")
            g = db.execute("SELECT * FROM team_groups WHERE id = ?", (inv["group_id"],)).fetchone()
            if g["kind"] == "frc" and age_ok is not True:
                raise TeamError("AGE_REQUIRED", "You must be 13 or older to join an FRC team account.")
            email = db.execute("SELECT email FROM accounts WHERE id = ?", (account_id,)).fetchone()
            if email is None or str(email["email"]).startswith(("deleted:", POOL_PREFIX)):
                raise TeamError("NO_ACCOUNT", "Sign in first.")
            if self._open_membership(db, account_id):
                raise TeamError("ALREADY_IN_TEAM", "You're already in a team. Leave it first.")
            n = db.execute("SELECT COUNT(*) FROM team_members WHERE group_id = ? AND left_at IS NULL",
                           (g["id"],)).fetchone()[0]
            if n >= g["max_members"]:
                raise TeamError("TEAM_FULL", f"The team has {g['max_members']} members, its most.")
            # Removed by an admin: not back in on an invite made before that (the Controller check, 2026-12-02).
            if db.execute("SELECT 1 FROM team_members WHERE group_id = ? AND account_id = ? AND removed_by IS NOT NULL "
                          "AND removed_invite >= ?", (g["id"], account_id, inv["id"])).fetchone():
                raise TeamError("REMOVED", "Ask your team admin for a new invite.")
            try:
                db.execute("INSERT INTO team_members (group_id, account_id, role, display_name, joined_at, "
                           "age_ok_at, daily_limit) VALUES (?, ?, 'member', ?, ?, ?, ?)",
                           (g["id"], account_id, nickname, now, now if age_ok is True else None,
                            g["default_daily_limit"]))
            except INTEGRITY_ERRORS:
                raise TeamError("ALREADY_IN_TEAM", "You're already in a team. Leave it first.") from None
            db.execute("UPDATE team_invites SET uses = uses + 1 WHERE id = ?", (inv["id"],))
            # 0.80.0 (Q12): a member's account keeps no record of where it came from.
            db.execute("UPDATE accounts SET signup_ref = NULL, signup_src = NULL, signup_surface = NULL, "
                       "signup_client = NULL WHERE id = ?", (account_id,))
        return g["id"]
