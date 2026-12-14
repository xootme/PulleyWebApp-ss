"""
accounts.py — sign-in for the token model (PulleyWebApp-ss ADR-008):
linked sign-in identities, one-time email sign-in links, and revocable
sessions for browsers and CAD add-ins. Shares one SQLite file with
cct_common.tokens, whose `accounts` table and signup grant it reuses.

    from cct_common.tokens import TokenStore
    from cct_common.accounts import AccountStore

    tokens = TokenStore(path)
    accounts = AccountStore(tokens, signup_grant=10)
    link = accounts.create_login_link("a@b.com", ip=request.remote_addr)
    ...  # email the link; when it's confirmed:
    account_id = accounts.redeem_login_link(link)
    session = accounts.create_session(account_id, kind="web")

Security choices:
- Nothing that grants access is stored in the clear: sign-in links,
  browser sessions and add-in device tokens are random 256-bit secrets
  kept only as SHA-256 hashes, so a copy of the database can't be used
  to sign in.
- Sign-in links expire after 15 minutes, work once, and are rate-limited
  per email address and per IP.
- The signup grant can be limited per IP per day (signups_per_ip_per_day),
  so free tokens can't be farmed with throwaway addresses. Past the limit
  the account is still created — colleagues behind one office IP can all
  sign up and buy — it just starts with no free tokens, and the sign-in
  says why (take_signup_notice). Only creating an account counts; signing
  in to an existing one never does. IPv6 counts per /64 (one household or
  office gets a whole /64, so single addresses are free to rotate). The
  IP is kept as a hash, for a day.
- An account is found by its linked identity (provider + the provider's
  user id), not by email alone, so one person can sign in by email link,
  Microsoft, Google or GitHub and reach the same tokens. A new identity
  joins an existing account only when its email is verified and matches.
- Deleting an account strips its email, identities and sessions; ledger
  rows stay as financial records with no personal data left on them.
  Only a hash of the closed email is kept, so re-registering the same
  address doesn't earn the signup tokens a second time.

CAD add-ins sign in with a device code (start_device_login and friends):
the add-in shows a short code, the person approves it in a signed-in
browser, and the add-in's polling then receives a device session token,
once. Codes last 10 minutes; the add-in's polling secret is stored only
as a hash; user codes use consonants only (no 0/O or 1/I mix-ups, no
accidental words).

Inactivity (housekeeping(), run daily) — so no account, or balance, has
to be kept forever. One rule for every token, free or bought (2026-09-26):
- After 5 years without a sign-in, the account is closed: whatever tokens
  are left expire (a ledger "expire" row, so the record stays), and its
  personal data is deleted (delete_account; the ledger stays). The
  reminder says how many tokens will be lost, so a customer can sign in to
  keep them or ask for a refund of the unused bought ones first.
- The ledger still knows which tokens were free: they are spent first and
  are never refunded (TokenStore.free_remaining / purchased_remaining).
- Each is preceded by a reminder email at least 30 days ahead, and happens
  only once that reminder has gone out. Every sign-in resets both clocks:
  it stamps the identity's last_used_at, which idle time is measured from,
  and a new idle period needs a new reminder.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import secrets
from typing import Callable, Optional

from .newsletter import SCHEMA as _NEWSLETTER_SCHEMA, take_site as _news_take_site
from .newsletter_site import SCHEMA as _SITE_SIGNUPS_SCHEMA, purge as _site_signups_purge
from .printer_settings import SCHEMA as _PRINTER_SCHEMA
from .receipts import SCHEMA as _RECEIPTS_SCHEMA, forget_email as _receipts_forget_email
from .reports import SCHEMA as _REPORTS_SCHEMA, ensure_columns as _reports_columns, forget_account as _reports_forget
from .data_export import SCHEMA as _EXPORTS_SCHEMA
from .app_data import SCHEMA as _APP_DATA_SCHEMA, forget_account as _app_data_forget
from .jobs import SCHEMA as _JOBS_SCHEMA
from .agent_tasks import SCHEMA as _AGENT_TASKS_SCHEMA
from .projects import forget_account as _projects_forget
from .author_questions import SCHEMA as _AUTHOR_SCHEMA, forget_account as _author_forget
from .teams import POOL_LIKE, SCHEMA as _TEAMS_SCHEMA, forget_account as _teams_forget
from .import_gate import SCHEMA as _IMPORT_SCHEMA, forget_account as _import_forget, purge as _import_purge
from .referrals import forget_account as _referrals_forget
from .saved_designs import SCHEMA as _SAVED_DESIGNS_SCHEMA
from .sqlite_db import SqliteDB
from .tokens import TokenStore

LOGIN_LINK_TTL_S = 15 * 60
# 0.80.0 (team accounts Q11, Q16): sign-in emails started from a team invite
# are counted per invite (a school's one network), and the code's tries.
LINKS_PER_INVITE_PER_HOUR = 60
CODE_TRIES = 5
LINKS_PER_EMAIL_PER_HOUR = 5
LINKS_PER_IP_PER_HOUR = 20
SESSION_TTL_S = {"web": 30 * 24 * 60 * 60, "device": 365 * 24 * 60 * 60}
_YEAR_S = int(365.25 * 24 * 60 * 60)
DEAD_ACCOUNT_IDLE_S = 5 * _YEAR_S     # any account is closed after this, its tokens expiring
REMINDER_LEAD_S = 30 * 24 * 60 * 60   # reminder email this long before either
DEFAULT_DEVICE_DAILY_BUDGET = 100   # tokens per rolling 24 h per add-in/agent token (the built-in)
SETTING = object()                  # "not given": read the business setting (settings.py)
DEVICE_CODE_TTL_S = 10 * 60
DEVICE_POLL_INTERVAL_S = 5
DEVICE_STARTS_PER_IP_PER_HOUR = 20
SIGNUP_WINDOW_S = 24 * 60 * 60        # signups_per_ip_per_day counts over this
_USER_CODE_ALPHABET = "BCDFGHJKLMNPQRSTVWXZ"
PROVIDERS = frozenset({"email", "microsoft", "google", "github"})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS identities (
    provider     TEXT NOT NULL,
    subject      TEXT NOT NULL,
    account_id   TEXT NOT NULL REFERENCES accounts(id),
    email        TEXT,
    created_at   REAL NOT NULL,
    last_used_at REAL,
    PRIMARY KEY (provider, subject)
);
CREATE INDEX IF NOT EXISTS identities_account ON identities(account_id);
CREATE TABLE IF NOT EXISTS login_links (
    token_hash  TEXT PRIMARY KEY,
    email       TEXT NOT NULL,
    ip          TEXT,
    created_at  REAL NOT NULL,
    expires_at  REAL NOT NULL,
    used_at     REAL
);
CREATE INDEX IF NOT EXISTS login_links_email ON login_links(email, created_at);
CREATE INDEX IF NOT EXISTS login_links_ip ON login_links(ip, created_at);
CREATE TABLE IF NOT EXISTS sessions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    token_hash   TEXT NOT NULL UNIQUE,
    account_id   TEXT NOT NULL REFERENCES accounts(id),
    kind         TEXT NOT NULL,
    label        TEXT,
    created_at   REAL NOT NULL,
    last_used_at REAL,
    expires_at   REAL NOT NULL,
    revoked_at   REAL
);
CREATE INDEX IF NOT EXISTS sessions_account ON sessions(account_id);
CREATE TABLE IF NOT EXISTS closed_emails (
    email_hash  TEXT PRIMARY KEY,
    closed_at   REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS device_codes (
    device_hash   TEXT PRIMARY KEY,
    user_code     TEXT NOT NULL UNIQUE,
    label         TEXT,
    ip            TEXT,
    created_at    REAL NOT NULL,
    expires_at    REAL NOT NULL,
    last_poll_at  REAL,
    account_id    TEXT REFERENCES accounts(id),
    approved_at   REAL,
    denied_at     REAL,
    issued_at     REAL
);
CREATE INDEX IF NOT EXISTS device_codes_ip ON device_codes(ip, created_at);
CREATE TABLE IF NOT EXISTS signups (
    ip_hash     TEXT NOT NULL,
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS signups_ip ON signups(ip_hash, created_at);
CREATE TABLE IF NOT EXISTS signup_notices (
    account_id  TEXT PRIMARY KEY,
    created_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS welcomes (
    account_id  TEXT PRIMARY KEY,
    created_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS reminders (
    account_id  TEXT NOT NULL,
    kind        TEXT NOT NULL,
    idle_since  REAL NOT NULL,
    sent_at     REAL NOT NULL,
    PRIMARY KEY (account_id, kind, idle_since)
);
"""


_DEFAULT = object()   # "use the store's default" (None means no limit)


class RateLimited(Exception):
    """Too many sign-in links requested; try again later."""


class IdentityInUse(Exception):
    """That sign-in identity already belongs to a different account."""


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _network_key(ip: str) -> str:
    """What the per-IP signup limit counts: the address for IPv4, its /64
    for IPv6 (a connection gets a whole /64 and can pick any address in
    it). Unparseable input is counted as given."""
    try:
        addr = ipaddress.ip_address(ip.strip())
    except ValueError:
        return ip
    if addr.version == 6:
        if addr.ipv4_mapped is not None:          # an IPv4 address written as IPv6
            return str(addr.ipv4_mapped)
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return str(addr)


def normalize_email(email: str) -> str:
    email = (email or "").strip().lower()
    local, at, domain = email.partition("@")
    if not (local and at and "." in domain) or len(email) > 254 or " " in email:
        raise ValueError("invalid email address")
    return email


class AccountStore(SqliteDB):
    def __init__(self, tokens: TokenStore, *, signup_grant=SETTING,
                 clock: Optional[Callable[[], float]] = None,
                 device_daily_budget=SETTING, signups_per_ip_per_day=SETTING):
        """signup_grant: free tokens a new account gets.
        device_daily_budget: the daily token limit a new add-in/agent
        token gets unless the person picks another (None: no limit).
        signups_per_ip_per_day: new accounts per IP (IPv6: per /64) per 24
        hours that get the signup grant; later ones start with none (None:
        every one does). Needs the IP passed to sign_in/redeem_login_link.

        Each not given is the business setting of that name (settings.py,
        0.28.0), read when used; one given is fixed for this store."""
        self.tokens = tokens
        self._given = {k: v for k, v in (("signup_grant", signup_grant),
                                         ("device_daily_budget", device_daily_budget),
                                         ("signups_per_ip_per_day", signups_per_ip_per_day)) if v is not SETTING}
        self._clock = clock or tokens._clock
        # Closing an account deletes its saved designs and newsletter choices.
        # Receipts (0.40.0) lose the email with it. The apps' records and
        # jobs (0.66.0), and AI Assist's tasks (0.95.0), are here too, so any
        # app's server can close it.
        super().__init__(tokens.path, _SCHEMA + _SAVED_DESIGNS_SCHEMA + _NEWSLETTER_SCHEMA + _RECEIPTS_SCHEMA
                         + _PRINTER_SCHEMA + _REPORTS_SCHEMA + _EXPORTS_SCHEMA + _APP_DATA_SCHEMA
                         + _JOBS_SCHEMA + _SITE_SIGNUPS_SCHEMA + _AUTHOR_SCHEMA + _TEAMS_SCHEMA
                         + _IMPORT_SCHEMA + _AGENT_TASKS_SCHEMA)
        _reports_columns(self)               # 0.44.0: deleting an account forgets it on its reports
        # Daily limits on add-in/agent tokens. Older databases lack these.
        self._ensure_columns("sessions", {"daily_budget": "INTEGER",
                                          "budget_notified_at": "REAL"})
        self._ensure_columns("device_codes", {"daily_budget": "INTEGER",
                                              "budget_chosen": "INTEGER NOT NULL DEFAULT 0"})
        # Referrals (0.49.0): the share code an emailed sign-in link carries.
        self._ensure_columns("login_links", {"ref_code": "TEXT"})
        # 0.62.0 (cct_common.measure): where a sign-up came from, kept with the
        # sign-in link while source_capture is on; a device sign-in's surface
        # and AI app, kept with it and its session (the label's reading).
        self._ensure_columns("login_links", {"source": "TEXT"})
        self._ensure_columns("login_links", {"invite_hash": "TEXT", "code_hash": "TEXT",      # 0.80.0
                                             "code_tries": "INTEGER NOT NULL DEFAULT 0"})
        self._ensure_columns("device_codes", {"surface": "TEXT", "client": "TEXT"})
        self._ensure_columns("sessions", {"surface": "TEXT", "client": "TEXT"})
        # 0.78.0 (cct_common.team_check): a team application's FRC check, for a 0.76/0.77 database.
        self._ensure_columns("team_groups", {"check_state": "TEXT", "check_data": "TEXT", "checked_at": "REAL"})
        # 0.94.0 (cct_common.save_to): "Save my designs to", beside the printer settings.
        from .save_to import COLUMNS as _SAVE_TO_COLUMNS
        self._ensure_columns("account_prefs", _SAVE_TO_COLUMNS)

    # ── identities ────────────────────────────────────────────────────────

    def _setting(self, key: str):
        if key in self._given:
            return self._given[key]
        from .settings import setting
        return setting(self.tokens.path, key)

    @property
    def signup_grant(self) -> int:
        return self._setting("signup_grant")

    @signup_grant.setter
    def signup_grant(self, value) -> None:
        self._given["signup_grant"] = value

    @property
    def device_daily_budget(self) -> Optional[int]:
        return self._setting("device_daily_budget")

    @device_daily_budget.setter
    def device_daily_budget(self, value) -> None:
        self._given["device_daily_budget"] = value

    @property
    def signups_per_ip_per_day(self) -> Optional[int]:
        return self._setting("signups_per_ip_per_day")

    @signups_per_ip_per_day.setter
    def signups_per_ip_per_day(self, value) -> None:
        self._given["signups_per_ip_per_day"] = value

    def sign_in(self, provider: str, subject: str, email: Optional[str], *,
                email_verified: bool, ip: Optional[str] = None, ref: Optional[str] = None,
                source: Optional[dict] = None, outcome: Optional[dict] = None) -> str:
        """Account id for this sign-in identity, linking or creating as
        needed. A never-seen identity joins the account that already owns
        its email only if the provider verified that email; with no
        verified email at all, sign-in is refused (ValueError), since the
        account's email is how it gets receipts and sign-in links.
        A new account from an IP past signups_per_ip_per_day starts without
        the signup grant; take_signup_notice() then reports that once.
        A new account gets its welcome page once (take_welcome).
        ref: the share code this sign-up came from (0.49.0): a new account
        is recorded as referred by its sharer, while referrals are on.
        source: {ref, src, surface, client} a new account records as its
        signup_ref, signup_src (0.75.0), signup_surface and signup_client
        (0.62.0, cct_common.measure; None while source_capture is off).
        outcome: a dict to fill with "new": whether this made the account."""
        if provider not in PROVIDERS:
            raise ValueError(f"unknown provider: {provider!r}")
        subject = str(subject)
        now = self._clock()
        with self._write() as db:
            row = db.execute("SELECT account_id FROM identities WHERE provider = ? AND subject = ?",
                             (provider, subject)).fetchone()
            if row:
                db.execute("UPDATE identities SET last_used_at = ? WHERE provider = ? AND subject = ?",
                           (now, provider, subject))
                if outcome is not None:
                    outcome["new"] = False
                return row["account_id"]
        if not email or not email_verified:
            raise ValueError("a verified email address is required to create an account")
        email = normalize_email(email)
        with self._read() as db:
            closed = db.execute("SELECT 1 FROM closed_emails WHERE email_hash = ?",
                                (_hash(email),)).fetchone()
        grant = 0 if closed else self.signup_grant
        withheld = False
        new = self.tokens.account_by_email(email) is None
        from .referrals import carried
        ref = carried(self.tokens.path, ref) if new else None
        if new and grant:
            # A new account, not a sign-in to one: count it against the IP.
            withheld = not self._claim_signup(ip)
            if withheld:
                grant = 0
        account_id = self.tokens.get_or_create_account(email, signup_grant=grant)
        if outcome is not None:
            outcome["new"] = new
        if new and source:
            self.tokens.record_signup_source(account_id, source)
        if new:
            with self._write() as db:
                db.execute("INSERT OR IGNORE INTO welcomes (account_id, created_at) "
                           "VALUES (?, ?)", (account_id, now))
                _news_take_site(db, account_id, email)   # 0.67.0: subscribed in the website's box
                if withheld:
                    db.execute("INSERT OR IGNORE INTO signup_notices (account_id, created_at) "
                               "VALUES (?, ?)", (account_id, now))
                if ref:
                    from .referrals import record
                    record(db, ref, account_id, now, returning=bool(closed))
        with self._write() as db:
            db.execute(
                """INSERT OR IGNORE INTO identities
                   (provider, subject, account_id, email, created_at, last_used_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (provider, subject, account_id, email, now, now))
            # A concurrent first sign-in may have linked it first; theirs wins.
            row = db.execute("SELECT account_id FROM identities WHERE provider = ? AND subject = ?",
                             (provider, subject)).fetchone()
            return row["account_id"]

    def link_identity(self, account_id: str, provider: str, subject: str,
                      email: Optional[str] = None) -> None:
        """Attach another sign-in method to a signed-in account."""
        if provider not in PROVIDERS:
            raise ValueError(f"unknown provider: {provider!r}")
        now = self._clock()
        with self._write() as db:
            row = db.execute("SELECT account_id FROM identities WHERE provider = ? AND subject = ?",
                             (provider, str(subject))).fetchone()
            if row:
                if row["account_id"] != account_id:
                    raise IdentityInUse(provider)
                return
            db.execute(
                """INSERT INTO identities (provider, subject, account_id, email, created_at, last_used_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (provider, str(subject), account_id, email, now, now))

    def identities(self, account_id: str) -> list[dict]:
        with self._read() as db:
            rows = db.execute(
                """SELECT provider, email, created_at, last_used_at FROM identities
                   WHERE account_id = ? ORDER BY created_at""", (account_id,)).fetchall()
        return [dict(r) for r in rows]

    # ── email sign-in links ───────────────────────────────────────────────

    def create_login_link(self, email: str, *, ip: Optional[str] = None, ref: Optional[str] = None,
                          source: Optional[dict] = None, invite: Optional[str] = None,
                          code_out: Optional[dict] = None) -> str:
        """A one-time sign-in secret for this email (put it in the emailed
        link). Raises RateLimited past the per-email / per-IP limits.
        ref: the share code the sign-up came from, kept with the link while
        referrals are on (0.49.0).

        0.80.0, while teams is on (team accounts Q11, Q16): invite, the
        team invite link's token or join code the sign-in started from; a
        live one counts this email against the invite (LINKS_PER_INVITE_PER_HOUR)
        instead of the IP, so a team on one school network can all sign in.
        code_out: a dict that gets "code", a 6-digit code for the email, to
        type where the link was asked for (link filters, another device)."""
        email = normalize_email(email)
        from .referrals import carried
        from .teams import TeamStore, _hash as invite_hash, normalize_code
        ref = carried(self.tokens.path, ref)
        teams_on = self._setting("teams") is True
        inv = None
        if teams_on and invite and TeamStore(self.tokens.path, clock=self._clock).invite_group(invite) is not None:
            inv = invite_hash(normalize_code(invite) or str(invite).strip())
        code = f"{secrets.randbelow(10 ** 6):06d}" if (teams_on and code_out is not None) else None
        now = self._clock()
        with self._write() as db:
            since = now - 3600
            n_email = db.execute("SELECT COUNT(*) FROM login_links WHERE email = ? AND created_at > ?",
                                 (email, since)).fetchone()[0]
            if inv is not None:
                n_inv = db.execute("SELECT COUNT(*) FROM login_links WHERE invite_hash = ? AND created_at > ?",
                                   (inv, since)).fetchone()[0]
                over = n_inv >= LINKS_PER_INVITE_PER_HOUR
            else:
                n_ip = db.execute("SELECT COUNT(*) FROM login_links WHERE ip = ? AND created_at > ? "
                                  "AND invite_hash IS NULL", (ip, since)).fetchone()[0] if ip else 0
                over = n_ip >= LINKS_PER_IP_PER_HOUR
            if n_email >= LINKS_PER_EMAIL_PER_HOUR or over:
                raise RateLimited()
            token = secrets.token_urlsafe(32)
            db.execute(
                "INSERT INTO login_links (token_hash, email, ip, created_at, expires_at, ref_code, source, "
                "invite_hash, code_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (_hash(token), email, ip, now, now + LOGIN_LINK_TTL_S, ref,
                 json.dumps(source) if source else None, inv, _hash(f"{email}:{code}") if code else None))
        if code:
            code_out["code"] = code
        return token

    def redeem_login_code(self, email: str, code: str, *, ip: Optional[str] = None,
                          outcome: Optional[dict] = None) -> Optional[str]:
        """0.80.0: the 6-digit code from the newest live sign-in email to
        this address, typed instead of opening its link. Account id, or None;
        CODE_TRIES wrong codes use the email's live links up."""
        try:
            email = normalize_email(email)
        except ValueError:
            return None
        code = "".join(c for c in str(code or "") if c.isdigit())
        now = self._clock()
        with self._write() as db:
            live = db.execute("SELECT * FROM login_links WHERE email = ? AND used_at IS NULL AND expires_at >= ? "
                              "AND code_hash IS NOT NULL ORDER BY created_at DESC", (email, now)).fetchall()
            if not live:
                return None
            row = next((r for r in live if len(code) == 6 and secrets.compare_digest(
                r["code_hash"], _hash(f"{email}:{code}"))), None)
            if row is None or row["code_tries"] >= CODE_TRIES:
                for r in live:
                    db.execute("UPDATE login_links SET code_tries = code_tries + 1, "
                               "used_at = CASE WHEN code_tries + 1 >= ? THEN ? ELSE used_at END "
                               "WHERE token_hash = ?", (CODE_TRIES, now, r["token_hash"]))
                return None
            db.execute("UPDATE login_links SET used_at = ? WHERE token_hash = ?", (now, row["token_hash"]))
            ref = row["ref_code"]
            source = json.loads(row["source"]) if row["source"] else None
        return self.sign_in("email", email, email, email_verified=True, ip=ip, ref=ref,
                            source=source, outcome=outcome)

    def _claim_signup(self, ip: Optional[str]) -> bool:
        """True (and counted) if this IP may give one more new account its
        signup grant today. Check and count in one write, so two signups
        racing from one IP can't both slip under the limit."""
        limit = self.signups_per_ip_per_day
        if limit is None or not ip:
            return True
        key = _hash(_network_key(ip))
        now = self._clock()
        with self._write() as db:
            used = db.execute("SELECT COUNT(*) FROM signups WHERE ip_hash = ? AND created_at > ?",
                              (key, now - SIGNUP_WINDOW_S)).fetchone()[0]
            if used >= limit:
                return False
            db.execute("INSERT INTO signups (ip_hash, created_at) VALUES (?, ?)", (key, now))
        return True

    def take_signup_notice(self, account_id: str) -> bool:
        """True once if this account was created without its signup grant
        (the per-IP limit), so the sign-in can say why it has no tokens."""
        with self._write() as db:
            row = db.execute("SELECT 1 FROM signup_notices WHERE account_id = ?",
                             (account_id,)).fetchone()
            if row:
                db.execute("DELETE FROM signup_notices WHERE account_id = ?", (account_id,))
        return bool(row)

    def take_welcome(self, account_id: str) -> bool:
        """True once for an account this sign-in has just made: its welcome
        page (the newsletter checkbox, 0.36.0). A day at most, like the notice."""
        with self._write() as db:
            row = db.execute("SELECT 1 FROM welcomes WHERE account_id = ?", (account_id,)).fetchone()
            if row:
                db.execute("DELETE FROM welcomes WHERE account_id = ?", (account_id,))
        return bool(row)

    def redeem_login_link(self, token: str, *, ip: Optional[str] = None,
                          outcome: Optional[dict] = None) -> Optional[str]:
        """Account id if the link is valid (unused, unexpired), else None.
        Uses the link up. Creates the account on first sign-in (without
        the signup grant past the per-IP limit — see sign_in)."""
        if not token:
            return None
        now = self._clock()
        with self._write() as db:
            row = db.execute("SELECT * FROM login_links WHERE token_hash = ?",
                             (_hash(token),)).fetchone()
            if not row or row["used_at"] is not None or row["expires_at"] < now:
                return None
            db.execute("UPDATE login_links SET used_at = ? WHERE token_hash = ?",
                       (now, row["token_hash"]))
            email, ref = row["email"], row["ref_code"]
            source = json.loads(row["source"]) if row["source"] else None
        return self.sign_in("email", email, email, email_verified=True, ip=ip, ref=ref,
                            source=source, outcome=outcome)

    # ── sessions (browser cookies and add-in device tokens) ───────────────

    def create_session(self, account_id: str, *, kind: str = "web",
                       label: Optional[str] = None, daily_budget=_DEFAULT,
                       surface: Optional[str] = None, client: Optional[str] = None) -> str:
        """daily_budget applies to device sessions only (add-ins, agents):
        the store's default unless given; None means no limit. Browser
        sessions never have one."""
        if kind not in SESSION_TTL_S:
            raise ValueError(f"unknown session kind: {kind!r}")
        budget = None
        if kind == "device":
            budget = self.device_daily_budget if daily_budget is _DEFAULT else daily_budget
        token = secrets.token_urlsafe(32)
        now = self._clock()
        with self._write() as db:
            db.execute(
                """INSERT INTO sessions (token_hash, account_id, kind, label, created_at, last_used_at,
                                         expires_at, daily_budget, surface, client)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (_hash(token), account_id, kind, (label or "")[:80], now, now,
                 now + SESSION_TTL_S[kind], budget, surface, client))
        return token

    def session_info(self, token: Optional[str]) -> Optional[dict]:
        """The live session for a token — id, account_id, kind, label,
        daily_budget — else None. Marks it used."""
        if not token:
            return None
        now = self._clock()
        with self._write() as db:
            row = db.execute(
                """SELECT id, account_id, kind, label, daily_budget, expires_at, revoked_at, surface, client
                   FROM sessions WHERE token_hash = ?""", (_hash(token),)).fetchone()
            if not row or row["revoked_at"] is not None or row["expires_at"] < now:
                return None
            db.execute("UPDATE sessions SET last_used_at = ? WHERE id = ?", (now, row["id"]))
        return {k: row[k] for k in ("id", "account_id", "kind", "label", "daily_budget", "surface", "client")}

    def session_lookup(self, token: Optional[str], *, touch_every: float) -> Optional[dict]:
        """session_info for a caller that remembers the answer (the MCP
        gateway, 0.92.0): one read, plus expires_at; last_used_at is written
        only once it is touch_every seconds old, so a busy token writes at
        most that often."""
        if not token:
            return None
        now = self._clock()
        with self._read() as db:
            row = db.execute(
                """SELECT id, account_id, kind, label, daily_budget, expires_at, revoked_at, surface, client,
                          last_used_at FROM sessions WHERE token_hash = ?""", (_hash(token),)).fetchone()
        if not row or row["revoked_at"] is not None or row["expires_at"] < now:
            return None
        if row["last_used_at"] is None or row["last_used_at"] < now - touch_every:
            with self._write() as db:
                db.execute("UPDATE sessions SET last_used_at = ? WHERE id = ? "
                           "AND (last_used_at IS NULL OR last_used_at < ?)", (now, row["id"], now - touch_every))
        return {k: row[k] for k in ("id", "account_id", "kind", "label", "daily_budget", "surface", "client",
                                    "expires_at")}

    def session_account(self, token: Optional[str]) -> Optional[str]:
        """Account id for a live session token, else None."""
        info = self.session_info(token)
        return info["account_id"] if info else None

    def set_session_budget(self, account_id: str, session_id: int, budget: Optional[int]) -> bool:
        """Change (or, with None, remove) the daily limit of one of this
        account's add-in/agent tokens. False if it isn't theirs or is gone."""
        if budget is not None and budget < 0:
            raise ValueError("a daily limit can't be negative")
        with self._write() as db:
            cur = db.execute(
                """UPDATE sessions SET daily_budget = ?, budget_notified_at = NULL
                   WHERE id = ? AND account_id = ? AND kind = 'device' AND revoked_at IS NULL""",
                (budget, session_id, account_id))
            return cur.rowcount == 1

    def claim_budget_notice(self, session_id: int) -> bool:
        """True once per 24 hours per token: whether to email the owner that
        the token hit its daily limit (so a busy agent sends one email, not
        one per refused request)."""
        now = self._clock()
        with self._write() as db:
            cur = db.execute(
                """UPDATE sessions SET budget_notified_at = ?
                   WHERE id = ? AND (budget_notified_at IS NULL OR budget_notified_at < ?)""",
                (now, session_id, now - 24 * 3600))
            return cur.rowcount == 1

    def session_id(self, token: str) -> Optional[int]:
        with self._read() as db:
            row = db.execute("SELECT id FROM sessions WHERE token_hash = ?", (_hash(token),)).fetchone()
        return row["id"] if row else None

    def revoke_session(self, token: str) -> None:
        with self._write() as db:
            db.execute("UPDATE sessions SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
                       (self._clock(), _hash(token)))

    def revoke_session_id(self, account_id: str, session_id: int) -> bool:
        """Revoke one of this account's sessions by its listed id (e.g. a
        lost laptop's add-in). False if it isn't theirs or already revoked."""
        with self._write() as db:
            cur = db.execute(
                "UPDATE sessions SET revoked_at = ? WHERE id = ? AND account_id = ? AND revoked_at IS NULL",
                (self._clock(), session_id, account_id))
            return cur.rowcount == 1

    def list_sessions(self, account_id: str) -> list[dict]:
        now = self._clock()
        with self._read() as db:
            rows = db.execute(
                """SELECT id, kind, label, created_at, last_used_at, expires_at, daily_budget FROM sessions
                   WHERE account_id = ? AND revoked_at IS NULL AND expires_at > ?
                   ORDER BY last_used_at DESC""", (account_id, now)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["spent_24h"] = self.tokens.spent_by_session(d["id"])
            out.append(d)
        return out

    # ── inactivity ────────────────────────────────────────────────────────

    _LAST_SIGN_IN_SQL = """COALESCE(
        (SELECT MAX(COALESCE(i.last_used_at, i.created_at))
         FROM identities i WHERE i.account_id = a.id),
        a.created_at)"""

    def last_sign_in(self, account_id: str) -> Optional[float]:
        """When this account last signed in by any method (its creation if
        it never has); None for an unknown account."""
        with self._read() as db:
            row = db.execute(f"SELECT {self._LAST_SIGN_IN_SQL} AS t FROM accounts a WHERE a.id = ?",
                             (account_id,)).fetchone()
        return row["t"] if row else None

    def housekeeping(self, notify=None) -> dict:
        """The daily inactivity run (see the module docstring). notify(email,
        kind, deadline, tokens) -> bool sends a reminder: kind "account"
        (tokens = the whole balance, which expires when the account closes).
        Nothing expires or is deleted without a reminder sent at least
        REMINDER_LEAD_S earlier in the same idle period, so with no notify
        this only tidies up. Returns counts of what it did."""
        now = self._clock()
        done = {"reminded": 0, "accounts_deleted": 0, "tokens_expired": 0}
        with self._read() as db:
            accounts = [dict(r) for r in db.execute(
                f"SELECT a.id, a.email, {self._LAST_SIGN_IN_SQL} AS last FROM accounts a "
                f"WHERE a.email NOT LIKE 'deleted:%' AND a.email NOT LIKE ? AND {self._LAST_SIGN_IN_SQL} < ?",
                (POOL_LIKE, now - DEAD_ACCOUNT_IDLE_S + REMINDER_LEAD_S)).fetchall()]   # a team pool never signs in

        for a in accounts:
            idle = now - a["last"]
            if idle >= DEAD_ACCOUNT_IDLE_S - REMINDER_LEAD_S:
                deadline = a["last"] + DEAD_ACCOUNT_IDLE_S
                left = max(0, self.tokens.balance(a["id"]))
                if self._remind(a, "account", deadline, left, notify, now):
                    done["reminded"] += 1
                if idle >= DEAD_ACCOUNT_IDLE_S and self._reminded_early(a, "account", deadline):
                    if self.tokens.expire_all(a["id"], detail="account closed after 5 years without a sign-in"):
                        done["tokens_expired"] += 1
                    self.delete_account(a["id"])
                    done["accounts_deleted"] += 1
        self.purge_expired()
        try:                                     # 0.82.0: team bump requests, 30 days; a waiting one past its day
            from .teams import TeamStore
            TeamStore(self.tokens.path, clock=self._clock).purge_bumps()
        except Exception:
            pass                                 # tomorrow's run tries again
        # The newsletter list in Brevo against who's subscribed here (0.39.0),
        # once it's set up (until then the counts are as they always were).
        from .newsletter_sync import NewsletterSync
        try:
            synced = NewsletterSync(self.tokens.path, clock=self._clock).reconcile()
            if synced is not None:
                done["newsletter"] = synced
        except Exception as e:
            done["newsletter"] = f"failed: {e}"[:200]          # tomorrow's run tries again
        # The same database keeps the servers' use (server_use): roll old rows up.
        from .server_use import ServerUseStore
        try:
            ServerUseStore(self.tokens.path, clock=self._clock).compact()
        except Exception:
            pass                        # tomorrow's run rolls them up instead
        # D-45's sample list (0.91.0): fetched here, where an app uses the gate, never in an import.
        from . import import_gate
        if import_gate.registered():
            try:
                s = import_gate.ImportGate(self.tokens.path, clock=self._clock).refresh()
                done["sample_list"] = s["source"] or f"none: {s['error']}"[:200]
            except Exception as e:
                done["sample_list"] = f"failed: {e}"[:200]          # tomorrow's run tries again
        return done

    def _remind(self, a, kind, deadline, tokens, notify, now) -> bool:
        """Send this idle period's reminder once, when inside the lead time."""
        if notify is None or now < deadline - REMINDER_LEAD_S:
            return False
        with self._read() as db:
            if db.execute("SELECT 1 FROM reminders WHERE account_id = ? AND kind = ? AND idle_since = ?",
                          (a["id"], kind, a["last"])).fetchone():
                return False
        try:
            sent = notify(a["email"], kind, deadline, tokens)
        except Exception:
            sent = False
        if not sent:
            return False                 # try again tomorrow; nothing happens without it
        with self._write() as db:
            db.execute("INSERT OR IGNORE INTO reminders (account_id, kind, idle_since, sent_at) "
                       "VALUES (?, ?, ?, ?)", (a["id"], kind, a["last"], now))
        return True

    def _reminded_early(self, a, kind, deadline) -> bool:
        """A reminder for this idle period went out at least the lead time
        before the deadline (or, if sent late, that long ago)."""
        with self._read() as db:
            row = db.execute("SELECT sent_at FROM reminders WHERE account_id = ? AND kind = ? AND idle_since = ?",
                             (a["id"], kind, a["last"])).fetchone()
        return bool(row) and self._clock() - row["sent_at"] >= REMINDER_LEAD_S

    # ── add-in sign-in (device code) ──────────────────────────────────────

    @staticmethod
    def normalize_user_code(code: str) -> str:
        """'bcdf ghjk', 'BCDF-GHJK' -> 'BCDF-GHJK' (as shown to the person)."""
        c = "".join(ch for ch in (code or "").upper() if ch in _USER_CODE_ALPHABET)
        return f"{c[:4]}-{c[4:]}" if len(c) == 8 else ""

    def start_device_login(self, *, label: str = "", ip: Optional[str] = None,
                           surface: Optional[str] = None, client: Optional[str] = None) -> dict:
        """Begin an add-in sign-in. Returns the add-in's secret device_code
        (poll with it) and the user_code to show the person. Raises
        RateLimited past DEVICE_STARTS_PER_IP_PER_HOUR.
        surface, client (0.62.0, cct_common.measure): what the starter is,
        one of measure.SURFACES / CLIENTS; else read from the label."""
        from .measure import device_source
        surface, client = device_source(label or "CAD add-in", surface, client)
        now = self._clock()
        device_code = secrets.token_urlsafe(32)
        with self._write() as db:
            if ip and db.execute("SELECT COUNT(*) FROM device_codes WHERE ip = ? AND created_at > ?",
                                 (ip, now - 3600)).fetchone()[0] >= DEVICE_STARTS_PER_IP_PER_HOUR:
                raise RateLimited()
            while True:
                raw = "".join(secrets.choice(_USER_CODE_ALPHABET) for _ in range(8))
                user_code = f"{raw[:4]}-{raw[4:]}"
                if not db.execute("SELECT 1 FROM device_codes WHERE user_code = ?", (user_code,)).fetchone():
                    break
            db.execute(
                """INSERT INTO device_codes (device_hash, user_code, label, ip, created_at, expires_at,
                                            surface, client)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (_hash(device_code), user_code, (label or "CAD add-in")[:80], ip, now,
                 now + DEVICE_CODE_TTL_S, surface, client))
        return {"device_code": device_code, "user_code": user_code,
                "expires_in": DEVICE_CODE_TTL_S, "interval": DEVICE_POLL_INTERVAL_S}

    def device_request(self, user_code: str) -> Optional[dict]:
        """What the approval page shows for a code: its label and state
        ("pending", "approved", "denied", "expired"). None if unknown."""
        code = self.normalize_user_code(user_code)
        if not code:
            return None
        with self._read() as db:
            row = db.execute("SELECT * FROM device_codes WHERE user_code = ?", (code,)).fetchone()
        if not row:
            return None
        return {"user_code": code, "label": row["label"], "state": self._device_state(row)}

    def device_source(self, user_code: str) -> Optional[tuple]:
        """(surface, client) of a device sign-in, by its user code (a sign-up
        made to approve it records them, 0.62.0); None if unknown."""
        code = self.normalize_user_code(user_code)
        if not code:
            return None
        with self._read() as db:
            row = db.execute("SELECT label, surface, client FROM device_codes WHERE user_code = ?",
                             (code,)).fetchone()
        if not row:
            return None
        from .measure import device_source
        return device_source(row["label"], row["surface"], row["client"])

    def _device_state(self, row) -> str:
        if row["denied_at"] is not None:
            return "denied"
        if row["approved_at"] is not None:
            return "approved"
        if row["expires_at"] < self._clock():
            return "expired"
        return "pending"

    def decide_device(self, user_code: str, account_id: str, *, approve: bool,
                      daily_budget=_DEFAULT) -> bool:
        """The signed-in person approves (or denies) a pending code, and may
        pick the token's daily limit (None: no limit; default: the store's).
        False if the code is unknown, expired or already decided."""
        code = self.normalize_user_code(user_code)
        now = self._clock()
        with self._write() as db:
            row = db.execute("SELECT * FROM device_codes WHERE user_code = ?", (code,)).fetchone()
            if not row or self._device_state(row) != "pending":
                return False
            if approve:
                chosen = daily_budget is not _DEFAULT
                db.execute(
                    """UPDATE device_codes SET account_id = ?, approved_at = ?, daily_budget = ?,
                                               budget_chosen = ? WHERE user_code = ?""",
                    (account_id, now, daily_budget if chosen else None, 1 if chosen else 0, code))
            else:
                db.execute("UPDATE device_codes SET denied_at = ? WHERE user_code = ?", (now, code))
        return True

    def poll_device(self, device_code: str) -> tuple[str, Optional[str]]:
        """The add-in's poll. Returns (status, token): "pending", "slow_down"
        (polled faster than the interval), "denied", "expired", "invalid",
        or "approved" with the device session token — handed out once; the
        code is spent after that."""
        now = self._clock()
        with self._write() as db:
            row = db.execute("SELECT * FROM device_codes WHERE device_hash = ?",
                             (_hash(device_code or ""),)).fetchone()
            if not row or row["issued_at"] is not None:
                return "invalid", None
            state = self._device_state(row)
            if state == "pending":
                too_fast = (row["last_poll_at"] is not None
                            and now - row["last_poll_at"] < DEVICE_POLL_INTERVAL_S - 0.5)
                db.execute("UPDATE device_codes SET last_poll_at = ? WHERE device_hash = ?",
                           (now, row["device_hash"]))
                return ("slow_down" if too_fast else "pending"), None
            if state != "approved":
                return state, None
            db.execute("UPDATE device_codes SET issued_at = ? WHERE device_hash = ?",
                       (now, row["device_hash"]))
            account_id, label = row["account_id"], row["label"]
            budget = row["daily_budget"] if row["budget_chosen"] else _DEFAULT
            from .measure import device_source
            surface, client = device_source(label, row["surface"], row["client"])
        return "approved", self.create_session(account_id, kind="device", label=label,
                                               daily_budget=budget, surface=surface, client=client)

    # ── deletion and housekeeping ─────────────────────────────────────────

    def delete_account(self, account_id: str) -> None:
        """Remove the personal data: email, identities, sessions, pending
        sign-in links, saved designs (0.34.0), newsletter choices (0.36.0) and
        printer settings (0.41.0), referral records (0.49.1), where the
        account came from (signup_ref, signup_surface, signup_client; 0.62.3;
        signup_src, 0.75.0),
        what the apps keep for it (cct_common.app_data, 0.66.0: its records
        and jobs now, and its AI Assist tasks (0.95.0), its files in each
        app's storage queued for the purge).
        Ledger rows and receipts (0.40.0) stay (financial records) but point
        at an account with no email left on it; orders keep where the
        purchase started (the privacy policy's purchase records)."""
        now = self._clock()
        with self._write() as db:
            row = db.execute("SELECT email FROM accounts WHERE id = ?", (account_id,)).fetchone()
            if not row:
                raise KeyError(account_id)
            db.execute("DELETE FROM login_links WHERE email = ?", (row["email"],))
            db.execute("DELETE FROM identities WHERE account_id = ?", (account_id,))
            db.execute("DELETE FROM saved_designs WHERE account_id = ?", (account_id,))
            db.execute("DELETE FROM shared_designs WHERE account_id = ?", (account_id,))   # 0.42.0
            # A subscribed account's contact is deleted from Brevo too (0.39.0).
            last = db.execute("SELECT subscribed FROM newsletter_consents WHERE account_id = ? "
                              "ORDER BY id DESC LIMIT 1", (account_id,)).fetchone()
            if last and last["subscribed"]:
                from .newsletter_sync import enqueue
                enqueue(db, account_id, row["email"], "delete", now)
            db.execute("DELETE FROM newsletter_consents WHERE account_id = ?", (account_id,))
            db.execute("DELETE FROM welcomes WHERE account_id = ?", (account_id,))
            db.execute("DELETE FROM account_prefs WHERE account_id = ?", (account_id,))   # 0.41.0
            _receipts_forget_email(db, account_id)
            _reports_forget(db, account_id, row["email"])    # the words stay; account, address and design go
            db.execute("DELETE FROM data_exports WHERE account_id = ?", (account_id,))
            _projects_forget(db, account_id)    # 0.46.0
            _author_forget(db, account_id)      # 0.72.0: its conversations, either side
            _teams_forget(db, account_id)       # 0.76.0: its team membership; the pool's rows lose who spent
            _import_forget(db, account_id)      # 0.79.0 (D-45 Q8): its refused imports keep no account
            _referrals_forget(db, account_id)   # 0.49.1: kept only while both accounts are open
            _app_data_forget(db, account_id, now)   # 0.66.0: every app's, from any app's server
            db.execute("UPDATE sessions SET revoked_at = ? WHERE account_id = ? AND revoked_at IS NULL",
                       (now, account_id))
            # Where the account came from goes with the email (0.62.3; privacy
            # policy section 8: removed within 30 days of a deletion).
            db.execute("UPDATE accounts SET email = ?, signup_ref = NULL, signup_surface = NULL, "
                       "signup_client = NULL, signup_src = NULL WHERE id = ?", (f"deleted:{account_id}", account_id))
            db.execute("INSERT OR IGNORE INTO closed_emails (email_hash, closed_at) VALUES (?, ?)",
                       (_hash(row["email"]), now))
        from .newsletter_sync import kick
        kick(self.tokens.path, clock=self._clock)

    def purge_expired(self) -> None:
        """Drop sign-in links older than a day and sessions dead for 30 days;
        clear where a deleted account came from (0.62.3: one deleted before
        delete_account cleared it, or a row restored from a backup)."""
        now = self._clock()
        with self._write() as db:
            db.execute("UPDATE accounts SET signup_ref = NULL, signup_surface = NULL, signup_client = NULL, "
                       "signup_src = NULL WHERE email LIKE 'deleted:%' AND (signup_ref IS NOT NULL "
                       "OR signup_surface IS NOT NULL OR signup_client IS NOT NULL OR signup_src IS NOT NULL)")
            db.execute("DELETE FROM login_links WHERE created_at < ?", (now - 24 * 3600,))
            _site_signups_purge(db, now)          # 0.67.0: the website box's unconfirmed sign-ups, at 7 days
            _import_purge(db, now)                # 0.79.0 (D-45 Q8): a refused import's account, at 90 days
            # ... and its subscribers who since made an account on a server
            # still on an older cct_common: the account takes the rows over.
            for r in db.execute("SELECT DISTINCT account_id FROM newsletter_consents "
                                "WHERE account_id LIKE 'site:%'").fetchall():
                site_email = r["account_id"][len("site:"):]
                acct = db.execute("SELECT id FROM accounts WHERE email = ?", (site_email,)).fetchone()
                if acct:
                    _news_take_site(db, acct["id"], site_email)
            db.execute("DELETE FROM device_codes WHERE created_at < ?", (now - 24 * 3600,))
            db.execute("DELETE FROM signups WHERE created_at < ?", (now - SIGNUP_WINDOW_S,))
            db.execute("DELETE FROM signup_notices WHERE created_at < ?", (now - SIGNUP_WINDOW_S,))
            db.execute("DELETE FROM welcomes WHERE created_at < ?", (now - SIGNUP_WINDOW_S,))
            db.execute("DELETE FROM sessions WHERE expires_at < ? OR revoked_at < ?",
                       (now - 30 * 24 * 3600, now - 30 * 24 * 3600))
