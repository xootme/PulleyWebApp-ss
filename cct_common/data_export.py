"""
data_export.py — "Download all my data" (0.45.0; account plan step 6).
Behind the data_download business setting, off until the owner turns it on.

The account page's button POSTs to /account/data (its own form: the session
cookie isn't sent on another site's POST) and the zip comes straight back,
made in the request: an account holds at most 500 designs with pictures of
40 KB at most, so even the largest is about 20 MB. Nothing is kept on the
server afterwards. A browser session only, never an add-in's or AI app's
token. LIMIT_PER_HOUR per account, counted in the database (data_exports).

The large export (0.70.0; the PCB Importer cloud move, Q-C4, Q-C5, Q-D3):
when the server names the exports' storage (CCT_EXPORT_STORAGE, gs://<bucket>
or a folder) and the account has records in an app that keeps files (an
app_data storage), the button starts a job instead (cct_common.jobs, app
JOB_APP, launched as CCT_EXPORT_LAUNCH says: thread by default, or
cloud-run-job:<project>/<region>/<job>, or off). The job writes the same zip
plus each app's files (apps/<app>/files/, the account's folder as stored) to
accounts/<id>/exports/<job>.zip in that storage and emails the person; the
account page then offers it for LINK_S (24 hours) through
/account/data/<job>, streamed from storage, signed in (no signed URLs).
expire() deletes zips past that (each export job runs it first; `python -m
cct_common.data_export expire` too); the bucket's 1-day lifecycle is the
backstop, and closing the account purges its folder there like any app's.
The exports' storage itself is never exported. Without CCT_EXPORT_STORAGE
nothing changes: the zip is made at once, with no files.

In the zip: everything the account keeps, whichever features are on (see
README_TEXT). Out of it: CAD files (they cost tokens; the settings rebuild
them), anything an admin wrote (a grant's reason, the GitHub link),
internal values (the payer key, session and link hashes), and anyone
else's data. Projects (step 7) and referrals get their files when they're
built. What the apps keep (cct_common.app_data, 0.66.0) is under apps/; an
app's files in its storage come with the large export (0.70.0).
"""
from __future__ import annotations

import csv
import io
import json
import logging
import os
import shutil
import sys
import tempfile
import time
import zipfile
from typing import Callable, Optional

from .app_data import prefix_for
from .storage import NotFound, storage_for

LIMIT_PER_HOUR = 5
LIMITED = "You've downloaded your data 5 times in the last hour. Please try again later."

SCHEMA = """
CREATE TABLE IF NOT EXISTS data_exports (
    account_id  TEXT NOT NULL,
    at          REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS data_exports_account ON data_exports (account_id, at);
"""

README_TEXT = """Your CheapCADTools data, made on {date} for {email}.

account.json            your account: email, sign-in methods, balance, when unused tokens expire
designs/                each saved design: <id>.json (tool, name, settings, bookmark, note) and its picture
share_links.json        the links you made to share a design, and how often each was opened
referrals.json          the accounts made from your links: when, and the tokens each earned you
printer_settings.json   your units and 3D Printer Compensation, and where your designs are saved
token_history.csv/json  every change to your tokens, in plain words
orders.json             each purchase of tokens
receipts/               each receipt and credit note as issued; billing.json, your company name and tax ID
reports.json            the bug and feature reports you sent, their status, and the design you sent with each
newsletter.json         every newsletter choice you made, with the words you were shown
sessions.json           the browsers, add-ins and AI apps signed in to your account
projects/               your projects: each one's name, note and designs (by their designs/ id)

CAD files aren't included: open a design in its tool to download those.
"""
# Only when the account has app records (Q-D4, the owner's "a"), after projects/.
APPS_LINE = ("apps/                   what each CheapCADTools app keeps for you, such as "
             "PCB Importer's boards: one .json file per item\n")
# The large export's (0.70.0), only when there are files. The owner's words (W-6, "approve W1-6").
FILES_LINE = ("apps/<app>/files/       the files each app keeps for you, such as PCB Importer's "
              "boards, as they are stored\n")
_APPS_AFTER = "projects/               "


def _iso(ts) -> Optional[str]:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts)) if ts else None


def _rows(db, sql: str, args: tuple) -> list:
    return [dict(r) for r in db.execute(sql, args).fetchall()]


class DataExport:
    """One account's export; build() returns the zip's bytes."""

    def __init__(self, accounts, *, host_url: str = "https://cheapcadtools.com/"):
        self.accounts, self.tokens = accounts, accounts.tokens
        self.host_url = host_url

    # ── the rate limit ────────────────────────────────────────────────────

    def allowed(self, account_id: str) -> bool:
        """Count this one if it's within LIMIT_PER_HOUR; False if it isn't."""
        now = self.accounts._clock()
        with self.accounts._write() as db:
            db.execute("DELETE FROM data_exports WHERE at < ?", (now - 3600,))
            n = db.execute("SELECT COUNT(*) FROM data_exports WHERE account_id = ? AND at >= ?",
                           (account_id, now - 3600)).fetchone()[0]
            if n >= LIMIT_PER_HOUR:
                return False
            db.execute("INSERT INTO data_exports (account_id, at) VALUES (?, ?)", (account_id, now))
        return True

    # ── what goes in ──────────────────────────────────────────────────────

    def _table(self, sql: str, args: tuple) -> list:
        """Rows of a table that may not exist in this database (payments)."""
        try:
            with self.tokens._read() as db:
                return _rows(db, sql, args)
        except Exception:
            return []

    def build(self, account_id: str, *, out=None, files=(), progress: Optional[Callable] = None):
        """The zip's bytes; or, given a file to write it into (out), None.
        files: (app, storage) pairs whose account folder goes in, under
        apps/<app>/files/ (the large export); progress() after each file."""
        from .account_page import history_line
        from .printer_settings import PrinterSettings
        from .receipts import Receipts
        from .saved_designs import SavedDesigns, parse_thumb

        acct, tokens, accounts = account_id, self.tokens, self.accounts
        email = tokens.account_email(acct) or ""
        sink = out if out is not None else io.BytesIO()
        with zipfile.ZipFile(sink, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
            put = lambda name, data: z.writestr(name, json.dumps(data, indent=2, ensure_ascii=False))  # noqa: E731
            now = accounts._clock()
            t = time.gmtime(now)
            with tokens._read() as db:            # 0.66.0: what the apps keep (cct_common.app_data)
                app_records = _rows(db, "SELECT app, kind, name, body, created_at, modified_at FROM app_records "
                                        "WHERE account_id = ? ORDER BY app, kind, name", (acct,))
            prefix = prefix_for(acct)
            file_sets = [(app, st, names) for app, st in files for names in [st.list(prefix)] if names]
            from .author_questions import EXPORT_LINE, AuthorQuestions
            conversations = AuthorQuestions(tokens.path, clock=accounts._clock).for_account(acct)   # 0.72.0
            from .import_gate import EXPORT_LINE as IMPORTS_LINE, ImportGate
            from .teams import EXPORT_ADMIN_LINE, EXPORT_MEMBER_LINE, export_for     # 0.83.0
            gate = ImportGate(tokens.path, clock=accounts._clock)
            with tokens._read() as db:
                membership, team = export_for(db, acct, has_payments=gate._has(db, "payments"))
            refusals = gate.refusals(acct)                                     # 0.79.0 (D-45 Q8)
            readme = README_TEXT
            lines = ((EXPORT_LINE if conversations else "") + (IMPORTS_LINE if refusals else "")
                     + (EXPORT_MEMBER_LINE if membership else "") + (EXPORT_ADMIN_LINE if team else "")
                     + (APPS_LINE if app_records else "") + (FILES_LINE if file_sets else ""))
            if lines:
                at = readme.index("\n", readme.index(_APPS_AFTER)) + 1
                readme = readme[:at] + lines + readme[at:]
            z.writestr("README.txt", readme.format(date=f"{time.strftime('%b', t)} {t.tm_mday}, {t.tm_year}",
                                                   email=email))

            from .accounts import DEAD_ACCOUNT_IDLE_S
            last = accounts.last_sign_in(acct)
            balance, free = tokens.balance(acct), tokens.free_remaining(acct)
            put("account.json", {
                "email": email, "created": _iso(tokens.account_created_at(acct)), "last_sign_in": _iso(last),
                "unused_tokens_expire": _iso(last + DEAD_ACCOUNT_IDLE_S) if last else None,
                "balance": balance, "bought": balance - free, "free": free,
                "sign_in_methods": [{"provider": i["provider"], "email": i["email"], "added": _iso(i["created_at"]),
                                     "last_used": _iso(i["last_used_at"])} for i in accounts.identities(acct)]})

            designs = SavedDesigns(tokens.path)
            with tokens._read() as db:
                saved = _rows(db, "SELECT * FROM saved_designs WHERE account_id = ? ORDER BY created_at", (acct,))
                shares = _rows(db, "SELECT code, saved_id, app, created_at, revoked_at, opens, note FROM shared_designs "
                                   "WHERE account_id = ? ORDER BY created_at", (acct,))
                consents = _rows(db, "SELECT at, subscribed, app, source, label FROM newsletter_consents "
                                     "WHERE account_id = ? ORDER BY id", (acct,))
                reports = _rows(db, "SELECT created_at, app, report_type, seeing, should_see, error_msg, user_comment, "
                                    "app_version, status, status_note, fixed_in, state FROM bug_reports "
                                    "WHERE account_id = ? ORDER BY created_at", (acct,))
            for d in saved:
                put(f"designs/{d['id']}.json", {
                    "tool": d["app"], "name": d["name"], "settings": json.loads(d["params"]),
                    "created": _iso(d["created_at"]), "updated": _iso(d["updated_at"]), "came_from": d["source"],
                    "last_downloaded": _iso(d["last_download_at"]), "bookmarked": bool(d.get("bookmarked")),
                    "note": d.get("note"), "note_edited": _iso(d.get("note_edited_at"))})
                pic = parse_thumb(d["thumb"])
                if pic:
                    ext = {"image/webp": "webp", "image/jpeg": "jpg", "image/png": "png"}[pic[0]]
                    z.writestr(f"designs/{d['id']}.{ext}", pic[1])
            apps = designs.apps()
            put("share_links.json", [{
                "link": f"{self.host_url.rstrip('/')}{(apps.get(s['app']) or {}).get('page') or '/tools/' + s['app'] + '/'}"
                        f"?shared={s['code']}",
                "design": s["saved_id"], "tool": s["app"], "made": _iso(s["created_at"]), "opens": s["opens"],
                "live": s["revoked_at"] is None, "stopped": _iso(s["revoked_at"]), "note_included": bool(s["note"])}
                for s in shares])

            with tokens._read() as db:            # referrals (0.49.0): never who the other account is
                mine = _rows(db, "SELECT app, created_at, outcome, decided_at FROM referrals WHERE sharer_id = ? "
                                 "ORDER BY created_at", (acct,))
                came = _rows(db, "SELECT app, created_at FROM referrals WHERE referred_id = ?", (acct,))
            from .referrals import REWARD, referrals_on
            paid = ("rewarded", "over_cap")       # the sharer sees only what their link earned, nothing about the other person
            if mine or came or referrals_on(tokens.path):
                put("referrals.json", {
                    "accounts_from_your_links": [{
                        "tool": r["app"], "made": _iso(r["created_at"]),
                        "first_purchase": _iso(r["decided_at"]) if r["outcome"] in paid else None,
                        "tokens": REWARD if r["outcome"] == "rewarded" else 0} for r in mine],
                    "this_account_came_from_a_share_link":
                        {"tool": came[0]["app"], "made": _iso(came[0]["created_at"])} if came else None})

            prefs = PrinterSettings(tokens.path).get(acct)
            from .save_to import SaveTo                          # 0.94.0: once chosen, setting on or off
            chosen = SaveTo(tokens.path).get(acct)
            if chosen:
                prefs["save_designs_to"] = chosen
            put("printer_settings.json", prefs)

            history = list(reversed(tokens.history(acct, limit=1_000_000)))
            from .account_page import _orders
            orders = _orders(tokens, history)
            lines = [{"date": _iso(r["ts"]), "what": history_line(r, orders), "tokens": int(r["amount"]),
                      "tool": r.get("app"), "format": r.get("fmt")} for r in history]
            put("token_history.json", lines)
            buf = io.StringIO()
            w = csv.writer(buf, lineterminator="\r\n")
            w.writerow(["date", "what", "tokens", "tool", "format"])
            for x in lines:
                w.writerow([x["date"], x["what"], x["tokens"], x["tool"] or "", x["format"] or ""])
            z.writestr("token_history.csv", buf.getvalue())

            put("orders.json", [{
                "provider": o["provider"], "order": o["order_id"], "pack": o["pack_id"], "tokens": o["tokens"],
                "price_cents": o["cents"], "currency": "USD", "status": o["status"],
                "refunded_cents": o["refunded_cents"], "bonus_tokens": o.get("bonus_tokens") or 0,
                "ordered": _iso(o["created_at"]), "paid": _iso(o["completed_at"])}
                for o in self._table("SELECT * FROM payments WHERE account_id = ? ORDER BY created_at", (acct,))])

            rec = Receipts(tokens.path)
            for r in self._table("SELECT number, kind, issued_at, data FROM receipts WHERE account_id = ? "
                                 "ORDER BY issued_at", (acct,)):
                put(f"receipts/{r['number']}.json", {"number": r["number"], "kind": r["kind"],
                                                     "issued": _iso(r["issued_at"]), **json.loads(r["data"])})
            put("receipts/billing.json", rec.billing(acct))

            from .account_page import tool_title
            from .reports import status_line
            put("reports.json", [{
                "date": _iso(r["created_at"]), "tool": tool_title(r["app"]), "type": r["report_type"],
                "you_saw": r["seeing"], "you_expected": r["should_see"], "error": r["error_msg"] or None,
                "comment": r["user_comment"] or None, "version": r["app_version"],
                "status": status_line(r, tool_title(r["app"])), "design_you_sent": json.loads(r["state"] or "null")}
                for r in reports])

            put("newsletter.json", [{"date": _iso(c["at"]), "subscribed": bool(c["subscribed"]), "tool": c["app"],
                                     "where": c["source"], "words_shown": c["label"]} for c in consents])

            put("sessions.json", [{"kind": "browser" if s["kind"] == "web" else "add-in or AI app",
                                   "name": s["label"], "added": _iso(s["created_at"]), "last_used": _iso(s["last_used_at"]),
                                   "daily_limit": s["daily_budget"] if s["kind"] != "web" else None}
                                  for s in accounts.list_sessions(acct)])
            from .projects import Projects
            groups = Projects(tokens.path)
            for p in groups.list(acct):                     # 0.46.0
                full = groups.get(acct, p["id"])
                put(f"projects/{p['id']}.json", {"name": full["name"], "note": full["note"],
                                                 "created": _iso(full["created_at"]), "updated": _iso(full["updated_at"]),
                                                 "designs": [d["id"] for d in full["designs"]],
                                                 "shared": bool(full["shared"])})
            for r in app_records:                           # 0.66.0, one layout for every app (Q-D2)
                put(f"apps/{r['app']}/{r['kind']}/{r['name']}.json", {
                    "created": _iso(r["created_at"]), "updated": _iso(r["modified_at"]),
                    "data": json.loads(r["body"])})
            if membership:                                  # 0.83.0: the account's team
                when = lambda v: _iso(v) if v else None     # noqa: E731
                put("membership.json", {**membership, "joined": when(membership["joined"]),
                                        "left": when(membership["left"]),
                                        "said_13_or_older": when(membership["said_13_or_older"]),
                                        "pool_downloads": [{"date": when(r["ts"]), "what": r["kind"], "tool": r["app"],
                                                            "format": r["fmt"], "tokens": -int(r["amount"])}
                                                           for r in membership["pool_downloads"]]})
            if team:
                put("team.json", {**team, "members": [{**r, "joined_at": _iso(r["joined_at"]), "left_at": _iso(r["left_at"])}
                                                      for r in team["members"]],
                                  "pool": [{**r, "ts": _iso(r["ts"])} for r in team["pool"]],
                                  "orders": [{**r, "completed_at": _iso(r["completed_at"])} for r in team["orders"]]})
            if refusals:                                    # 0.79.0 (D-45 Q8): tool and time, nothing else
                put("import_refusals.json", [{"date": _iso(r["ts"]), "tool": r["app"]} for r in refusals])
            if conversations:                               # 0.72.0: "Ask the author", never the text
                put("messages.json", [{**c, "began": _iso(c["began"]), "last_message": _iso(c["last_message"])}
                                      for c in conversations])
            for app, st, names in file_sets:                # 0.70.0: the account's folder, as stored
                for name in names:
                    with st.open(name) as src, z.open(f"apps/{app}/files/{name[len(prefix):]}", "w",
                                                      force_zip64=True) as dst:
                        shutil.copyfileobj(src, dst, 1 << 20)
                    if progress is not None:
                        progress()
        return None if out is not None else sink.getvalue()


# ── the large export (0.70.0) ─────────────────────────────────────────────

JOB_APP = "cct-export"                  # its jobs' app, and its storage's name in app_storages
LINK_S = 24 * 3600                      # Q-C4: downloadable for 24 hours
STORAGE_ENV, LAUNCH_ENV = "CCT_EXPORT_STORAGE", "CCT_EXPORT_LAUNCH"

# The owner's words (W-1 to W-5, "approve W1-6", 2026-11-27).
PREPARING = ("Your download is being prepared, with the files your apps keep. We'll email you when it's ready; "
             "you can then download it here for 24 hours.")
READY = "Your download is ready ({size}). You can download it until {until}."
READY_LINK = "Download (.zip)"
FAILED = "We couldn't prepare your download. Please try again."
EXPIRED = "That download has expired. You can make a new one on your account page."
EMAIL_SUBJECT = "Your CheapCADTools data is ready"
EMAIL_BODY = ("The copy of your CheapCADTools data you asked for is ready. Sign in and download it from your "
              "account page by {until}:\n\n{link}\n\nIf you didn't ask for it, you can ignore this email: only "
              "someone signed in to your account can download it.\n\nCheapCADTools\n")


def size_words(n: int) -> str:
    return f"{n / 1e6:,.1f} MB" if n >= 100_000 else f"{max(1, round(n / 1000)):,} KB"


def when_words(ts: float) -> str:
    t = time.gmtime(ts)
    return f"{time.strftime('%b', t)} {t.tm_mday}, {t.tm_year}, {time.strftime('%H:%M', t)} UTC"


class LargeExports:
    """The exports' storage and jobs, for one server: needed(), start(),
    status() and open() for the account page; run() is the job."""

    def __init__(self, accounts, storage: str, *, launcher=None, email_sender=None,
                 open_storage: Callable = storage_for):
        from .app_data import AppData
        from .jobs import Jobs
        self.accounts, self.tokens, self.spec = accounts, accounts.tokens, storage
        self._open, self.email_sender = open_storage, email_sender
        self.storage = open_storage(storage)
        AppData(self.tokens.path, JOB_APP, storage=storage, clock=accounts._clock)   # closing an account purges it
        self.jobs = Jobs(self.tokens.path, clock=accounts._clock, launcher=launcher)

    def launch(self, spec: str) -> "LargeExports":
        from .jobs import launcher_from
        self.jobs.launcher = launcher_from(spec, jobs=self.jobs, app=JOB_APP, handlers={"export": self.run})
        return self

    def sources(self) -> list:
        """(app, storage) for every app storage but the exports' own."""
        with self.tokens._read() as db:
            rows = db.execute("SELECT app, storage FROM app_storages WHERE app <> ? AND storage <> ? "
                              "ORDER BY app, storage", (JOB_APP, self.spec)).fetchall()
        return [(r["app"], self._open(r["storage"])) for r in rows]

    def needed(self, account_id: str) -> bool:
        """The account has records in an app that keeps files: its export is a job."""
        with self.tokens._read() as db:
            return db.execute("SELECT 1 FROM app_storages s JOIN app_records r ON r.app = s.app "
                              "WHERE r.account_id = ? AND s.app <> ? AND s.storage <> ? LIMIT 1",
                              (account_id, JOB_APP, self.spec)).fetchone() is not None

    def start(self, account_id: str, host_url: str) -> str:
        self.expire()
        return self.jobs.submit(JOB_APP, "export", {"host_url": host_url}, account_id=account_id)

    def status(self, account_id: str) -> Optional[dict]:
        """The latest export: preparing, ready (with its size and until) or
        failed, for LINK_S after it ended; else None."""
        rows = self.jobs.for_account(account_id, app=JOB_APP, limit=1)
        if not rows:
            return None
        j, now = rows[0], self.accounts._clock()
        if j["state"] in ("queued", "running"):
            return {"state": "preparing", "id": j["id"]}
        if j["finished_at"] is None or now >= j["finished_at"] + LINK_S:
            return None
        if j["state"] == "done" and j["result"]:
            return {"state": "ready", "id": j["id"], "bytes": j["result"]["bytes"], "until": j["finished_at"] + LINK_S}
        if j["state"] == "failed":
            return {"state": "failed", "id": j["id"]}
        return None

    def open(self, account_id: str, job_id: str):
        """(the zip, opened, its size) if it's this account's, ready and not past LINK_S; else None."""
        j = self.jobs.get(job_id, account_id=account_id)
        if (j is None or j["app"] != JOB_APP or j["state"] != "done" or not j["result"]
                or self.accounts._clock() >= j["finished_at"] + LINK_S
                or not str(j["result"].get("name", "")).startswith(prefix_for(account_id))):
            return None
        try:
            return self.storage.open(j["result"]["name"]), int(j["result"]["bytes"])
        except NotFound:
            return None

    def run(self, job) -> dict:
        """The job: the zip with the apps' files, into storage; the email."""
        from .jobs import Cancelled
        self.expire()
        acct = job.account_id
        host = (job.params or {}).get("host_url") or "https://cheapcadtools.com/"
        name = f"{prefix_for(acct)}exports/{job.id}.zip"
        with tempfile.TemporaryFile() as f:
            DataExport(self.accounts, host_url=host).build(acct, out=f, files=self.sources(), progress=job.progress)
            f.seek(0, 2)
            size = f.tell()
            f.seek(0)
            job.progress()
            self.storage.put(name, f, "application/zip")
        try:
            job.progress()
        except Cancelled:                          # the account closed, or the job was cancelled, meanwhile
            self.storage.delete(name)
            raise
        self._tell(acct, host)
        return {"name": name, "bytes": size}

    def _tell(self, account_id: str, host: str) -> None:
        email = self.tokens.account_email(account_id)
        if not email or self.email_sender is None:
            return
        body = EMAIL_BODY.format(until=when_words(self.accounts._clock() + LINK_S),
                                 link=host.rstrip("/") + "/account/#data")
        try:
            ok, err = self.email_sender(email, EMAIL_SUBJECT, body)
        except Exception as e:                     # the download is still there
            ok, err = False, str(e)
        if not ok:
            logging.getLogger(__name__).error("data export: the ready email failed: %s", " ".join(str(err).split())[:200])

    def expire(self) -> int:
        """Delete the zips past LINK_S; how many."""
        cut = self.accounts._clock() - LINK_S
        with self.jobs._read() as db:
            rows = db.execute("SELECT id, result FROM jobs WHERE app = ? AND state = 'done' AND finished_at <= ? "
                              "AND result IS NOT NULL", (JOB_APP, cut)).fetchall()
        n = 0
        for r in rows:
            name = (json.loads(r["result"]) or {}).get("name")
            if name:
                n += bool(self.storage.delete(name))
            with self.jobs._write() as db:
                db.execute("UPDATE jobs SET result = NULL WHERE id = ?", (r["id"],))
        return n


def large_exports_from_env(accounts, *, email_sender=None) -> Optional[LargeExports]:
    """This server's large exports, from CCT_EXPORT_STORAGE and CCT_EXPORT_LAUNCH; None without a storage."""
    spec = os.environ.get(STORAGE_ENV, "").strip()
    if not spec:
        return None
    return LargeExports(accounts, spec, email_sender=email_sender).launch(
        os.environ.get(LAUNCH_ENV, "").strip() or "thread")


def _export_job(job):
    """The Cloud Run Job's handler: DATABASE_URL and CCT_EXPORT_STORAGE from its environment."""
    from .accounts import AccountStore
    from .jobs import Permanent
    from .resend_email import send
    from .tokens import TokenStore
    database, spec = os.environ.get("DATABASE_URL"), os.environ.get(STORAGE_ENV, "").strip()
    if not database or not spec:
        raise Permanent("the export job needs DATABASE_URL and CCT_EXPORT_STORAGE")
    return LargeExports(AccountStore(TokenStore(database)), spec, email_sender=send).run(job)


# python -m cct_common.jobs run --app cct-export --handlers cct_common.data_export:HANDLERS
HANDLERS = {"export": _export_job}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m cct_common.data_export",
                                 description="Delete the large exports' zips past their 24 hours.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("expire", help="delete the zips past LINK_S")
    e.add_argument("--database", help="default: DATABASE_URL")
    e.add_argument("--storage", help="default: CCT_EXPORT_STORAGE")
    a = ap.parse_args(argv)
    database = a.database or os.environ.get("DATABASE_URL")
    spec = a.storage or os.environ.get(STORAGE_ENV, "").strip()
    if not database or not spec:
        ap.error("needs a database (--database or DATABASE_URL) and a storage (--storage or CCT_EXPORT_STORAGE)")
    from .accounts import AccountStore
    from .tokens import TokenStore
    n = LargeExports(AccountStore(TokenStore(database)), spec).expire()
    print(f"data export expire: {n} deleted", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
