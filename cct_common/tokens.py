"""
tokens.py — pay-per-export token ledger shared by CCT apps (PulleyWebApp-ss
ADR-008). The apps are free; exporting a file costs tokens.

    from cct_common.tokens import TokenStore, design_key, InsufficientTokens

    store = TokenStore(os.path.join(LOG_DIR, "tokens.sqlite3"))
    acct = store.get_or_create_account("a@b.com", signup_grant=10)
    key = design_key(request.args)
    with store.charge(acct, key, "step", detail="/download/step"):
        data = generate_step(...)      # an exception here refunds the charge

Pricing is by tier, and one payment unlocks the whole design at that tier
and every tier below it for UNLOCK_WINDOW_S (24 h):

    2d    SVG, DXF   1 token
    stl   STL        2 tokens   (also unlocks 2d)
    step  STEP       3 tokens   (also unlocks stl + 2d)

Re-downloading an unlocked format is free; moving up a tier inside the
window costs only the difference (STL -> STEP = 1).

The balance is never stored: it is the sum of the append-only ledger, so
every signup grant, purchase, spend and refund stays auditable. The
check-then-spend runs inside one write transaction (BEGIN IMMEDIATE), so
two workers or processes can't both spend the last token.

SQLite for now (local runs, tests, single-instance deploy). The SQL is
kept plain so a Postgres backend can sit behind the same class once
hosting moves off the Render disk.
"""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Callable, Iterator, Optional

from .sqlite_db import INTEGRITY_ERRORS, SqliteDB

TOKEN_PRICE_CENTS = 5   # every pack in payments.DEFAULT_PACKS sells at this rate
UNLOCK_WINDOW_S = 24 * 60 * 60
# The redownload_window business setting at "forever" (0.34.0): an unlock
# that never ends while the account is open.
FOREVER_S = 200 * 365 * 24 * 60 * 60

# 1 token = 5 cents. 2D 10c, STL 15c, STEP 20c: each tier adds one token.
# The built-in prices; the live ones are the tier_prices setting (settings.py,
# 0.28.0), which TokenStore.tier_prices() reads.
TIER_PRICE = {"2d": 2, "stl": 3, "step": 4}
FORMAT_TIER = {"svg": "2d", "dxf": "2d", "stl": "stl", "step": "step"}

# Query/body keys that change how a file is delivered, not what the design
# is. Two downloads that differ only in these are the same design.
TRANSIENT_KEYS = frozenset({
    "_ts", "_fpt", "session_id", "machine_id", "pulley", "include_data",
    "which", "format", "fmt", "account_token",
    "cct_ref",      # referrals (0.49.0): a share code carried once through a reload
})

CREDIT_KINDS = frozenset({"signup", "purchase", "referral", "promo", "adjust", "bonus"})

# Tokens given away rather than bought. Only these can ever expire (see
# free_remaining / expire_free); all tokens, free or bought, end together
# when an idle account is closed (expire_all). The split still matters:
# free tokens are never refunded (see purchased_remaining). "bonus" is the
# rewards' bonus tokens (0.37.0, cct_common.rewards), ref'd by the purchase.
FREE_KINDS = frozenset({"signup", "referral", "promo", "bonus"})
# Ledger rows that use tokens up. Free tokens are counted as used first,
# except spends from the rewards' switch date: paid tokens first (_split).
_CONSUMING_KINDS = ("spend", "refund", "expire")
# Refs of the adjusts that take back a refunded payment's tokens:
# "<provider>-refund:<refund id>" (payments.py). Taking back a refunded
# purchase's bonus is "bonusback:<provider>:<refund id>": free tokens.
PAYMENT_REFUND_REF = "-refund:"


BUDGET_WINDOW_S = 24 * 60 * 60     # a device token's daily limit is over a rolling 24 h


class BudgetReached(Exception):
    """Raised by TokenStore.charge when a device token's daily limit would be
    passed. The customer sets the limit; it stops that token only."""

    def __init__(self, budget: int, spent: int, needed: int):
        super().__init__(f"daily limit {budget} reached ({spent} spent, {needed} more needed)")
        self.budget, self.spent, self.needed = budget, spent, needed


class MemberLimitReached(Exception):
    """Raised by TokenStore.charge when a team member's daily limit would be
    passed (cct_common.teams, 0.76.0): their admin sets it; it resets at the
    team's midnight (resets_at)."""

    def __init__(self, limit: int, bumps: int, used: int, needed: int, resets_at: float):
        super().__init__(f"team daily limit {limit}+{bumps} reached ({used} used, {needed} more needed)")
        self.limit, self.bumps, self.used, self.needed, self.resets_at = limit, bumps, used, needed, resets_at


class InsufficientTokens(Exception):
    """Raised by TokenStore.charge when the balance can't cover the cost."""

    def __init__(self, needed: int, balance: int):
        super().__init__(f"needs {needed} tokens, balance is {balance}")
        self.needed = needed
        self.balance = balance


@dataclass(frozen=True)
class Quote:
    fmt: str
    tier: str             # tier the format needs
    cost: int             # tokens this download would take now
    held_tier: Optional[str]    # highest tier already unlocked, if any
    unlocked_until: Optional[float]  # when held_tier's unlock expires
    # The ledger row a charge() took (None: nothing taken — free, or a
    # quote). Lets the caller give it back if the file never reaches the
    # customer (refund(spend_id)); see cct_common.charging, "delivery".
    spend_id: Optional[int] = None
    # Whose and which design a charge() was for (0.34.0: saved designs keep it
    # once it's delivered); None on a quote.
    account_id: Optional[str] = None
    key: Optional[str] = None
    # 0.60.1: the rides this charge took (spend_rides ids), one for each
    # unrefunded spend its price leaned on (a download of a design those
    # spends unlocked). Settle them with settle_rides once it's known
    # whether this download was sent in full.
    rides: tuple = ()
    # 0.76.0 (cct_common.teams): the member a team pool paid for (account_id
    # is then the pool); None otherwise. Their saved designs keep it.
    member_id: Optional[str] = None


def format_tier(fmt: str) -> str:
    try:
        return FORMAT_TIER[fmt.lower()]
    except KeyError:
        raise ValueError(f"unknown export format: {fmt!r}") from None


def design_key(params, ignore=TRANSIENT_KEYS) -> str:
    """Stable id for a design: a hash of its parameters, minus the keys
    that only affect delivery. Accepts a dict or a Flask MultiDict (first
    value per key). Key order and surrounding whitespace don't matter."""
    items = params.items()
    canon = {str(k): str(v).strip() for k, v in items if k not in ignore}
    blob = json.dumps(canon, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()[:32]


_SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id          TEXT PRIMARY KEY,
    email       TEXT NOT NULL UNIQUE,
    created_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS ledger (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id  TEXT NOT NULL REFERENCES accounts(id),
    ts          REAL NOT NULL,
    kind        TEXT NOT NULL,
    amount      INTEGER NOT NULL,
    ref         TEXT,
    design_key  TEXT,
    tier        TEXT,
    fmt         TEXT,
    detail      TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ledger_kind_ref
    ON ledger(kind, ref) WHERE ref IS NOT NULL;
CREATE INDEX IF NOT EXISTS ledger_unlock
    ON ledger(account_id, design_key, ts);
CREATE TABLE IF NOT EXISTS spend_rides (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    spend_id    INTEGER NOT NULL,
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS spend_rides_spend ON spend_rides(spend_id);
CREATE TABLE IF NOT EXISTS spend_settled (
    spend_id    INTEGER PRIMARY KEY,
    state       TEXT NOT NULL,
    detail      TEXT,
    ts          REAL NOT NULL
);
"""


class TokenStore(SqliteDB):
    """Accounts plus the append-only token ledger.

    Ledger kinds: ``signup``/``purchase``/``referral`` (credits),
    ``adjust`` (admin, either sign), ``spend`` (a paid download, negative),
    ``refund`` (reverses one spend; ``ref`` is ``spend:<id>``),
    ``download`` (a free download of an already-unlocked design, amount 0,
    kept only for history) and ``expire`` (free tokens removed after long
    inactivity — see expire_free).

    Free tokens (FREE_KINDS: signup, referral, promo) are spent before
    purchased ones, so what's left of them is simply what was given minus
    everything used, never below 0. Purchased tokens don't expire on their
    own; they end only when the account is closed (expire_all)."""

    def __init__(self, path: str, *, clock: Callable[[], float] = time.time,
                 unlock_window_s: Optional[int] = None, app: Optional[str] = None,
                 tier_prices: Optional[dict] = None):
        """tier_prices: fixed prices for this store; by default they're the
        tier_prices business setting (cct_common.settings), read when used.
        unlock_window_s likewise: by default the redownload_window setting."""
        self._clock = clock
        self._tier_prices = dict(tier_prices) if tier_prices else None
        self._unlock_window_s = unlock_window_s
        # Which CCT tool this store charges for ("pulleys", "ebox", ...): the
        # accounts and ledger are shared across tools, so every spend,
        # download and refund row records it (the admin dashboard shows it).
        self.app = app
        super().__init__(path, _SCHEMA)
        # Which session (browser or add-in/agent token) made a spend — for
        # per-token spending and daily limits — and which tool. Older
        # databases lack them; rows from before have NULL.
        self._ensure_columns("ledger", {"session_id": "INTEGER", "app": "TEXT"})
        # 0.62.0 (cct_common.measure, while source_capture is on): where a
        # spend, download or refund came from (page, mcp, device, ... and the
        # AI app), and where an account signed up. Rows from before have NULL.
        self._ensure_columns("ledger", {"surface": "TEXT", "client": "TEXT"})
        self._ensure_columns("accounts", {"signup_ref": "TEXT", "signup_surface": "TEXT",
                                          "signup_client": "TEXT"})
        # 0.75.0: the outside site it came from (the website's cct_land).
        self._ensure_columns("accounts", {"signup_src": "TEXT"})
        # 0.76.0 (cct_common.teams): on a team pool's rows, the member who spent.
        self._ensure_columns("ledger", {"member_id": "TEXT"})
        # The business settings live in the same database: open them now,
        # outside any transaction (settings.py says why). Prices, the grant
        # and the rest are then read where used, without writing.
        from .settings import settings_for
        try:
            settings_for(path)
        except Exception as e:   # the built-ins apply; settings.setting logs each read
            import logging
            logging.getLogger("cct_common.settings").error("can't open the settings store: %s", e)

    @property
    def unlock_window_s(self) -> int:
        """How long a purchase unlocks its design: the store's own if given,
        else the redownload_window setting, 24 h (UNLOCK_WINDOW_S) or
        forever (FOREVER_S)."""
        if self._unlock_window_s is not None:
            return self._unlock_window_s
        from .settings import setting
        return FOREVER_S if setting(self.path, "redownload_window") == "forever" else UNLOCK_WINDOW_S

    def tier_prices(self) -> dict:
        """Tokens per tier: the store's own if given, else the business setting."""
        if self._tier_prices is not None:
            return dict(self._tier_prices)
        from .settings import setting
        return setting(self.path, "tier_prices")

    @staticmethod
    def _balance(db, account_id: str) -> int:
        row = db.execute("SELECT COALESCE(SUM(amount), 0) FROM ledger WHERE account_id = ?",
                         (account_id,)).fetchone()
        return int(row[0])

    def _held(self, db, account_id: str, key: str, now: float, prices: Optional[dict] = None,
              window: Optional[int] = None):
        """Highest tier this account has paid for on this design inside the
        unlock window, ignoring refunded spends. Returns (tier, expires)."""
        prices = prices or self.tier_prices()
        window = self.unlock_window_s if window is None else window
        rows = db.execute(
            """SELECT s.tier, s.ts FROM ledger s
               WHERE s.account_id = ? AND s.design_key = ? AND s.kind = 'spend'
                 AND s.ts > ?
                 AND NOT EXISTS (SELECT 1 FROM ledger r
                                 WHERE r.kind = 'refund' AND r.ref = 'spend:' || s.id)""",
            (account_id, key, now - window)).fetchall()
        best, until = None, None
        for r in rows:
            if best is None or prices[r["tier"]] > prices[best]:
                best, until = r["tier"], r["ts"] + window
            elif r["tier"] == best:
                until = max(until, r["ts"] + window)
        return best, until

    def _quote(self, db, account_id: str, key: str, fmt: str, now: float, prices: Optional[dict] = None,
               window: Optional[int] = None) -> Quote:
        tier = format_tier(fmt)
        prices = prices or self.tier_prices()
        held, until = self._held(db, account_id, key, now, prices, window)
        paid = prices[held] if held else 0
        cost = max(0, prices[tier] - paid)
        return Quote(fmt=fmt.lower(), tier=tier, cost=cost,
                     held_tier=held, unlocked_until=until)

    # ── accounts ──────────────────────────────────────────────────────────

    def get_or_create_account(self, email: str, *, signup_grant: int = 0) -> str:
        """Account id for this email, creating it (and granting the signup
        tokens once) if it doesn't exist."""
        email = email.strip().lower()
        if not email:
            raise ValueError("email required")
        with self._write() as db:
            row = db.execute("SELECT id FROM accounts WHERE email = ?", (email,)).fetchone()
            if row:
                return row["id"]
            account_id = uuid.uuid4().hex
            now = self._clock()
            db.execute("INSERT INTO accounts (id, email, created_at) VALUES (?, ?, ?)",
                       (account_id, email, now))
            if signup_grant > 0:
                db.execute(
                    "INSERT INTO ledger (account_id, ts, kind, amount, ref) VALUES (?, ?, 'signup', ?, ?)",
                    (account_id, now, signup_grant, f"signup:{account_id}"))
            return account_id

    def record_signup_source(self, account_id: str, source: dict) -> None:
        """A new account's signup_ref, signup_surface and signup_client (0.62.0)
        and signup_src (0.75.0)."""
        with self._write() as db:
            db.execute("UPDATE accounts SET signup_ref = ?, signup_src = ?, signup_surface = ?, signup_client = ? "
                       "WHERE id = ?",
                       (source.get("ref"), source.get("src"), source.get("surface"), source.get("client"),
                        account_id))

    def account_by_email(self, email: str) -> Optional[str]:
        with self._read() as db:
            row = db.execute("SELECT id FROM accounts WHERE email = ?",
                             (email.strip().lower(),)).fetchone()
        return row["id"] if row else None

    def account_email(self, account_id: str) -> Optional[str]:
        with self._read() as db:
            row = db.execute("SELECT email FROM accounts WHERE id = ?", (account_id,)).fetchone()
        return row["email"] if row else None

    def account_created_at(self, account_id: str) -> Optional[float]:
        with self._read() as db:
            row = db.execute("SELECT created_at FROM accounts WHERE id = ?", (account_id,)).fetchone()
        return row["created_at"] if row else None

    # ── balance and credits ───────────────────────────────────────────────

    def balance(self, account_id: str) -> int:
        with self._read() as db:
            return self._balance(db, account_id)

    def credit(self, account_id: str, amount: int, *, kind: str = "purchase",
               ref: Optional[str] = None, detail: Optional[str] = None) -> bool:
        """Add tokens. ``ref`` makes it idempotent (e.g. the order id, so a
        retried webhook can't credit twice): returns False if a credit of
        this kind with this ref already exists. ``adjust`` may be negative."""
        if kind not in CREDIT_KINDS:
            raise ValueError(f"not a credit kind: {kind!r}")
        if amount == 0 or (amount < 0 and kind != "adjust"):
            raise ValueError("credit amount must be positive (only 'adjust' may be negative)")
        with self._write() as db:
            if not db.execute("SELECT 1 FROM accounts WHERE id = ?", (account_id,)).fetchone():
                raise KeyError(account_id)
            try:
                db.execute(
                    "INSERT INTO ledger (account_id, ts, kind, amount, ref, detail) VALUES (?, ?, ?, ?, ?, ?)",
                    (account_id, self._clock(), kind, amount, ref, detail))
            except INTEGRITY_ERRORS:
                return False
        return True

    # ── free vs purchased ─────────────────────────────────────────────────

    _UNREAD = object()

    def paid_first_since(self) -> Optional[float]:
        """The rewards' switch date (0.37.0): spends from then use paid tokens
        first. None until the rewards setting is first turned on."""
        from .settings import setting_since
        return setting_since(self.path, "rewards")

    def _free_first(self, db, account_id: str, before: Optional[float] = None) -> int:
        """Free tokens left with free tokens used first (the rule before the
        switch date), over every row, or only the rows before `before`."""
        when, args = ("", ()) if before is None else (" AND ts < ?", (before,))
        given = db.execute(
            f"SELECT COALESCE(SUM(amount), 0) FROM ledger WHERE account_id = ? "
            f"AND kind IN ({','.join('?' * len(FREE_KINDS))}){when}",
            (account_id, *sorted(FREE_KINDS), *args)).fetchone()[0]
        # Everything that used tokens up, net of refunds; negative admin
        # adjustments count too (the customer-friendly side: less expires).
        # A payment refund or chargeback (an adjust ref'd "<provider>-refund:...")
        # takes back *purchased* tokens, so it doesn't use up free ones.
        used = -db.execute(
            f"SELECT COALESCE(SUM(amount), 0) FROM ledger WHERE account_id = ? "
            f"AND (kind IN ({','.join('?' * len(_CONSUMING_KINDS))}) OR (kind = 'adjust' AND amount < 0 "
            f"AND (ref IS NULL OR ref NOT LIKE ?))){when}",
            (account_id, *_CONSUMING_KINDS, f"%{PAYMENT_REFUND_REF}%", *args)).fetchone()[0]
        bal = db.execute(f"SELECT COALESCE(SUM(amount), 0) FROM ledger WHERE account_id = ?{when}",
                         (account_id, *args)).fetchone()[0]
        return max(0, min(int(bal), int(given) - int(used)))

    def _split(self, db, account_id: str, since: Optional[float]) -> dict:
        """{"free", "paid", "paid_spent", "spends"} from the switch date on.

        Up to `since` the split is today's (free first, _free_first), so at
        the switch nobody's refundable tokens change. From then, row by row:
        a spend takes paid tokens first; a failed download's refund puts its
        tokens back where they came from; credits, a payment refund's
        take-back, an admin removal and an expiry go where they always went
        (removals and expiries free first). paid_spent: the paid tokens
        spends took from then, refunded ones left out (the milestones);
        spends: [(ledger id, ts, paid tokens)] of those, in order."""
        free = self._free_first(db, account_id, since)
        total = db.execute("SELECT COALESCE(SUM(amount), 0) FROM ledger WHERE account_id = ? AND ts < ?",
                           (account_id, since)).fetchone()[0]
        paid = int(total) - free
        rows = db.execute("SELECT id, ts, kind, amount, ref FROM ledger WHERE account_id = ? AND ts >= ? "
                          "ORDER BY id", (account_id, since)).fetchall()
        refunded = {int(r["ref"][6:]) for r in rows if r["kind"] == "refund" and (r["ref"] or "").startswith("spend:")}
        took, spends = {}, []
        for r in rows:
            kind, amount, ref = r["kind"], int(r["amount"]), r["ref"] or ""
            if kind == "spend":
                from_paid = min(max(paid, 0), -amount)
                paid -= from_paid
                free += amount + from_paid
                took[r["id"]] = from_paid
                if r["id"] not in refunded and from_paid:
                    spends.append((r["id"], r["ts"], from_paid))
            elif kind == "refund":
                spend = int(ref[6:]) if ref.startswith("spend:") else None
                back = min(took.get(spend, 0), amount)
                paid += back
                free += amount - back
            elif kind in FREE_KINDS:
                free += amount
            elif amount < 0 and not (kind == "adjust" and PAYMENT_REFUND_REF in ref):
                from_free = min(max(free, 0), -amount)       # removals and expiries: free first
                free -= from_free
                paid += amount + from_free
            else:                                             # purchases; a payment refund's take-back
                paid += amount
        bal = free + paid
        free = max(0, min(bal, free))
        return {"free": free, "paid": bal - free, "paid_spent": sum(n for _, _, n in spends), "spends": spends}

    def _free_remaining(self, db, account_id: str, since=_UNREAD) -> int:
        """`since`: the switch date, read before a write's lock (0.61.4)."""
        since = self.paid_first_since() if since is self._UNREAD else since
        if since is None:
            return self._free_first(db, account_id)
        return self._split(db, account_id, since)["free"]

    def paid_spent(self, account_id: str) -> int:
        """Paid tokens this account's downloads used from the switch date,
        refunded ones left out (the rewards' milestones); 0 before it."""
        since = self.paid_first_since()
        if since is None:
            return 0
        with self._read() as db:
            return self._split(db, account_id, since)["paid_spent"]

    def free_remaining(self, account_id: str) -> int:
        """Free (given, not bought) tokens still unspent."""
        with self._read() as db:
            return self._free_remaining(db, account_id)

    def purchased_remaining(self, account_id: str) -> int:
        """Bought tokens still unspent — these don't expire on their own."""
        with self._read() as db:
            return self._balance(db, account_id) - self._free_remaining(db, account_id)

    def expire_free(self, account_id: str, *, detail: str = "free tokens expired") -> int:
        """Remove the account's unspent free tokens as one ``expire`` row,
        leaving purchased tokens untouched. Returns how many were removed;
        0, with nothing written, if none were left."""
        since = self.paid_first_since()                    # before the lock (charge says why)
        with self._write() as db:
            n = self._free_remaining(db, account_id, since)
            if n <= 0:
                return 0
            db.execute(
                "INSERT INTO ledger (account_id, ts, kind, amount, detail) VALUES (?, ?, 'expire', ?, ?)",
                (account_id, self._clock(), -n, detail))
        return n

    def expire_all(self, account_id: str, *, detail: str = "account closed") -> int:
        """Remove the account's whole remaining balance — free and purchased —
        as one ``expire`` row, when the account is closed. Returns how many
        were removed; 0, with nothing written, if the balance isn't positive
        (a balance below zero after a chargeback is left as it is)."""
        with self._write() as db:
            n = self._balance(db, account_id)
            if n <= 0:
                return 0
            db.execute(
                "INSERT INTO ledger (account_id, ts, kind, amount, detail) VALUES (?, ?, 'expire', ?, ?)",
                (account_id, self._clock(), -n, detail))
        return n

    # ── charging ──────────────────────────────────────────────────────────

    def quote(self, account_id: str, key: str, fmt: str) -> Quote:
        """What downloading ``fmt`` of this design would cost right now."""
        with self._read() as db:
            return self._quote(db, account_id, key, fmt, self._clock())

    @staticmethod
    def _session_spent(db, session_id: int, now: float) -> int:
        row = db.execute(
            """SELECT COALESCE(SUM(amount), 0) FROM ledger
               WHERE session_id = ? AND kind IN ('spend', 'refund') AND ts > ?""",
            (session_id, now - BUDGET_WINDOW_S)).fetchone()
        return -int(row[0])

    def spent_by_session(self, session_id: int) -> int:
        """Tokens a session spent in the last 24 hours, net of refunds."""
        with self._read() as db:
            return self._session_spent(db, session_id, self._clock())

    @contextmanager
    def charge(self, account_id: str, key: str, fmt: str, *,
               detail: Optional[str] = None, session_id: Optional[int] = None,
               daily_budget: Optional[int] = None, surface: Optional[str] = None,
               client: Optional[str] = None, member_id: Optional[str] = None,
               group_id: Optional[str] = None) -> Iterator[Quote]:
        """Charge for one download around the code that generates it.

        Takes the tokens up front (raising InsufficientTokens, with nothing
        recorded, if the balance can't cover it), then refunds them if the
        body raises — so a failed export is free and doesn't unlock the
        design. A download that's already unlocked costs 0 and is logged
        only once it succeeds.

        session_id records which session spent; with daily_budget (a device
        token's limit) the charge raises BudgetReached instead of taking the
        session past that many tokens in 24 hours. Checked inside the same
        write lock as the spend, so parallel requests can't slip past it.
        surface and client say where it came from (cct_common.measure; None
        while source_capture is off); a refund carries its spend's.

        member_id and group_id (0.76.0): account_id is that team's pool,
        paying for this member. Their daily limit (teams.limit_in) is checked
        in the same lock and raises MemberLimitReached; with the device
        limit too, the one with less room left is the one raised.

        The prices and the unlock window are read before the lock (0.61.4):
        a setting not in the cache is read on a second connection, and on
        Postgres the requests waiting for the lock can hold every one the
        pool has, so the charge waited 30 s and used the built-in prices."""
        prices, window = self.tier_prices(), self.unlock_window_s
        with self._write() as db:
            now = self._clock()
            q = self._quote(db, account_id, key, fmt, now, prices, window)
            spend_id = None
            rides = self._ride(db, account_id, key, q.held_tier, now, window)
            if q.cost:
                refusals = []
                if daily_budget is not None and session_id is not None:
                    spent = self._session_spent(db, session_id, now)
                    if spent + q.cost > daily_budget:
                        refusals.append((daily_budget - spent, BudgetReached(daily_budget, spent, q.cost)))
                if member_id is not None and group_id is not None:
                    from .teams import limit_in
                    st = limit_in(db, group_id, member_id, account_id, now)
                    if st is not None and st["used"] + q.cost > st["limit"] + st["bumps"]:
                        refusals.append((st["limit"] + st["bumps"] - st["used"],
                                         MemberLimitReached(st["limit"], st["bumps"], st["used"], q.cost,
                                                            st["resets_at"])))
                if refusals:
                    raise min(refusals, key=lambda r: r[0])[1]
                bal = self._balance(db, account_id)
                if bal < q.cost:
                    raise InsufficientTokens(q.cost, bal)
                spend_id = db.execute(
                    """INSERT INTO ledger (account_id, ts, kind, amount, design_key, tier, fmt, detail, session_id, app,
                                           surface, client, member_id)
                       VALUES (?, ?, 'spend', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id""",
                    (account_id, now, -q.cost, key, q.tier, q.fmt, detail, session_id,
                     self.app, surface, client, member_id)).fetchone()[0]
        try:
            yield replace(q, spend_id=spend_id, account_id=account_id, key=key, rides=rides, member_id=member_id)
        except BaseException:
            if spend_id is not None:
                self.refund_undelivered(spend_id, detail="export failed")
            self.settle_rides(rides, delivered=False)
            raise
        if spend_id is None:
            with self._write() as db:
                db.execute(
                    """INSERT INTO ledger (account_id, ts, kind, amount, design_key, tier, fmt, detail, session_id, app,
                                           surface, client, member_id)
                       VALUES (?, ?, 'download', 0, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (account_id, self._clock(), key, q.tier, q.fmt, detail, session_id, self.app,
                     surface, client, member_id))

    # ── rides: a download that leans on a spend not settled yet (0.60.1) ──
    #
    # A spend unlocks its design as soon as it's taken, so a second download
    # of that design while the first is still being sent costs 0, or only
    # the difference to a higher tier: it rides on the first spend. If the
    # first send was then cut and refunded, the ride's file was free (two
    # tabs, or a retry). So each charge records a ride on every unrefunded
    # spend it leaned on. A ride sent in full settles those spends as
    # delivered: the person has the file they unlocked, and a later "not
    # delivered" refund of them is skipped. A cut ride changes nothing. A
    # "not delivered" refund that comes while a ride is still going waits
    # for it (refund_wanted) and happens if the ride is cut too.

    def _ride(self, db, account_id: str, key: str, held_tier, now: float, window: int) -> tuple:
        if not held_tier:
            return ()
        spends = db.execute(
            """SELECT s.id FROM ledger s
               WHERE s.account_id = ? AND s.design_key = ? AND s.kind = 'spend' AND s.tier = ?
                 AND s.ts > ?
                 AND NOT EXISTS (SELECT 1 FROM ledger r
                                 WHERE r.kind = 'refund' AND r.ref = 'spend:' || s.id)
                 AND NOT EXISTS (SELECT 1 FROM spend_settled d
                                 WHERE d.spend_id = s.id AND d.state = 'delivered')""",
            (account_id, key, held_tier, now - window)).fetchall()
        return tuple(db.execute("INSERT INTO spend_rides (spend_id, created_at) VALUES (?, ?) RETURNING id",
                                (r["id"], now)).fetchone()[0] for r in spends)

    def settle_rides(self, rides, *, delivered: bool) -> None:
        """A ride's download ended: sent in full (delivered) or not. Never raises."""
        if not rides:
            return
        try:
            self._settle_rides(tuple(rides), delivered)
        except Exception:
            import logging
            logging.getLogger(__name__).exception("could not settle a ride")

    def _settle_rides(self, rides: tuple, delivered: bool) -> None:
        marks = ",".join("?" * len(rides))
        wanted = []
        with self._write() as db:
            now = self._clock()
            spends = [r["spend_id"] for r in db.execute(
                f"DELETE FROM spend_rides WHERE id IN ({marks}) RETURNING spend_id", rides).fetchall()]
            for sid in spends:
                if delivered:
                    db.execute("DELETE FROM spend_settled WHERE spend_id = ?", (sid,))
                    db.execute("INSERT INTO spend_settled (spend_id, state, ts) VALUES (?, 'delivered', ?)",
                               (sid, now))
                    continue
                busy = db.execute("SELECT 1 FROM spend_rides WHERE spend_id = ? LIMIT 1", (sid,)).fetchone()
                row = db.execute("DELETE FROM spend_settled WHERE spend_id = ? AND state = 'refund_wanted' "
                                 "RETURNING detail", (sid,)).fetchone() if not busy else None
                if row:
                    wanted.append((sid, row["detail"]))
        for sid, detail in wanted:
            self.refund(sid, detail=detail)

    def refund_undelivered(self, spend_id: int, *, detail: Optional[str] = None) -> bool:
        """Refund a spend whose file wasn't delivered, unless a ride on it was
        (the person has the file it unlocked). While a ride on it is still
        going, the refund waits for that ride. True if refunded now."""
        with self._write() as db:
            done = db.execute("SELECT 1 FROM spend_settled WHERE spend_id = ? AND state = 'delivered'",
                              (spend_id,)).fetchone()
            if done:
                return False
            if db.execute("SELECT 1 FROM spend_rides WHERE spend_id = ? LIMIT 1", (spend_id,)).fetchone():
                db.execute("INSERT OR IGNORE INTO spend_settled (spend_id, state, detail, ts) "
                           "VALUES (?, 'refund_wanted', ?, ?)", (spend_id, detail, self._clock()))
                return False
        return self.refund(spend_id, detail=detail)

    def expire_rides(self, older_than: float) -> int:
        """Settle rides that never ended (a server gone mid-send) as cut, so a
        refund waiting on them happens. Returns how many."""
        with self._read() as db:
            old = tuple(r["id"] for r in db.execute("SELECT id FROM spend_rides WHERE created_at < ?",
                                                     (older_than,)).fetchall())
        self.settle_rides(old, delivered=False)
        return len(old)

    def design_of_spend(self, spend_id: int) -> Optional[tuple]:
        """(account_id, design_key) a spend was for (None if there's no such spend)."""
        with self._read() as db:
            row = db.execute("SELECT account_id, design_key FROM ledger WHERE id = ? AND kind = 'spend'",
                             (spend_id,)).fetchone()
        return (row["account_id"], row["design_key"]) if row else None

    def bought(self, account_id: str, key: str) -> Optional[tuple]:
        """The highest tier this account ever bought of this design, and when
        (its latest spend at that tier), refunded spends left out; None if
        never. For My designs (saved_designs.py), whatever the window."""
        prices = self.tier_prices()
        with self._read() as db:
            rows = db.execute(
                """SELECT s.tier, s.ts FROM ledger s
                   WHERE s.account_id = ? AND s.design_key = ? AND s.kind = 'spend'
                     AND NOT EXISTS (SELECT 1 FROM ledger r
                                     WHERE r.kind = 'refund' AND r.ref = 'spend:' || s.id)""",
                (account_id, key)).fetchall()
        best = None
        for r in rows:
            if best is None or prices[r["tier"]] > prices[best[0]] or (r["tier"] == best[0] and r["ts"] > best[1]):
                best = (r["tier"], r["ts"])
        return best

    def account_of_spend(self, spend_id: int) -> Optional[str]:
        """The account a spend was taken from (None if there's no such spend)."""
        with self._read() as db:
            row = db.execute("SELECT account_id FROM ledger WHERE id = ? AND kind = 'spend'",
                             (spend_id,)).fetchone()
        return row["account_id"] if row else None

    def refund(self, spend_id: int, *, detail: Optional[str] = None) -> bool:
        """Reverse one spend: returns its tokens and removes the unlock it
        gave. Returns False if it was already refunded."""
        with self._write() as db:
            row = db.execute("SELECT * FROM ledger WHERE id = ? AND kind = 'spend'",
                             (spend_id,)).fetchone()
            if not row:
                raise KeyError(spend_id)
            try:
                db.execute(
                    """INSERT INTO ledger (account_id, ts, kind, amount, ref, design_key, tier, fmt, detail, session_id, app,
                                           surface, client, member_id)
                       VALUES (?, ?, 'refund', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (row["account_id"], self._clock(), -row["amount"], f"spend:{spend_id}",
                     row["design_key"], row["tier"], row["fmt"], detail, row["session_id"],
                     row["app"], row["surface"], row["client"], row["member_id"]))
            except INTEGRITY_ERRORS:
                return False
        return True

    # ── history ───────────────────────────────────────────────────────────

    def history(self, account_id: str, limit: int = 50) -> list[dict]:
        """Most recent ledger rows first."""
        with self._read() as db:
            rows = db.execute(
                "SELECT * FROM ledger WHERE account_id = ? ORDER BY id DESC LIMIT ?",
                (account_id, limit)).fetchall()
        return [dict(r) for r in rows]
