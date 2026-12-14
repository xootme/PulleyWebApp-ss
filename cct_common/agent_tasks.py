"""
agent_tasks.py — tasks a page queues for the person's own AI assistant,
taken through the hosted gateway (0.95.0; the PCB Importer cloud move, the
owner's "pcb cloud build go", 2026-12-09; PCBImporter's CLOUD_MOVE_PLAN.md
§6 and §9 item 3; Q-C8: next_task answers at once).

Locally, AI Assist's assistant waits on the page (wait_for_task, a long
poll). The gateway is stateless and POST-only, so the task lives in the
shared database instead: the page queues it, the assistant asks for the
next one and gets an answer at once, and every later call names the task.

    from cct_common.agent_tasks import AgentTasks
    tasks = AgentTasks(DATABASE_URL, "pcbimporter")
    tid = tasks.queue(acct, "board", {"spec": {...}})          # the page's AI Assist button
    t = tasks.next(acct, session, label="Claude")             # next_task: a task, or None at once
    tasks.take(tid, acct, session)                            # each call of the task: it, if it's this session's
    tasks.log(tid, acct, session, "Read the outline drawing") # report: shown on the page
    tasks.wait(tid, acct, session, "Step 1 done")             # step_done: over to the person
    tasks.resume(tid, acct, {"step": 2})                      # the page's Continue: queued again
    tasks.finish(tid, acct, session, "Board saved")           # finish_task
    tasks.get(tid, acct); tasks.open(acct); tasks.cancel(tid, acct)   # the page

- A task is a row: the app, the account, its kind, its context (JSON, at
  most MAX_CONTEXT bytes: files go in cct_common.storage), its state
  (queued, taken, waiting, done, cancelled), its step, its log (the
  assistant's reports, the last MAX_LOG of LOG_CHARS each) and summary.
- next() gives the session the oldest queued task of the account and app,
  one it had before first; that session is its taker (and its label, the
  assistant's name for the page). Only the taker's calls are taken
  (AgentTaskError "not_yours"); every one renews its hold.
- A task its taker hasn't touched for IDLE_S (30 minutes) is queued again,
  for any of the account's sessions: an assistant that went away doesn't
  hold it.
- wait() hands it to the person ("waiting": nobody can take it); the
  page's resume() queues it again, a step further, for the same taker first.
- At most MAX_OPEN (5) open tasks per account and app: one more is refused
  ("too_many").
- Kept KEEP_S (7 days): a task that ended, or that nothing has changed for
  that long, is removed (each queue() and next() removes them, and purge()).
  Closing an account removes its tasks (app_data.forget_account, on any
  server). Not in "Download all my data": a task holds no more than the
  boards it works on, which are, and lives a week at most (the owner,
  2026-12-11: "q1 q2 as recommended").
- TEXTS are the words for each refusal, the owner's ("approve", 2026-12-09);
  an app may show its own.
"""
from __future__ import annotations

import json
import secrets
import time
from typing import Callable, Optional

from .sqlite_db import SqliteDB
from .storage import StorageError, check_name

IDLE_S = 30 * 60
KEEP_S = 7 * 86400
MAX_OPEN = 5
MAX_CONTEXT = 64 * 1024
MAX_LOG = 100
LOG_CHARS = 500
SUMMARY_CHARS = 2000
LABEL_CHARS = 80
STATES = ("queued", "taken", "waiting", "done", "cancelled")
OPEN = ("queued", "taken", "waiting")
ENDED = ("done", "cancelled")

# The words for each refusal, by AgentTaskError.code: the owner's
# ("approve", 2026-12-09).
TEXTS = {
    "too_many": "You have {max} AI Assist tasks waiting. Finish or cancel one first.",
    "not_yours": "Another assistant is working on this task.",
    "gone": "This task has ended or was cancelled.",
    "waiting": "This task is waiting for the person. Call next_task when they continue.",
    "too_large": "This task's details are too large.",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_tasks (
    id           TEXT PRIMARY KEY,
    app          TEXT NOT NULL,
    account_id   TEXT NOT NULL,
    kind         TEXT NOT NULL,
    context      TEXT NOT NULL,
    state        TEXT NOT NULL,
    step         INTEGER NOT NULL DEFAULT 1,
    created_at   REAL NOT NULL,
    changed_at   REAL NOT NULL,
    seen_at      REAL,
    taker        TEXT,
    taker_label  TEXT,
    log          TEXT NOT NULL,
    summary      TEXT,
    ended_at     REAL
);
CREATE INDEX IF NOT EXISTS agent_tasks_open ON agent_tasks (app, account_id, state, created_at);
CREATE INDEX IF NOT EXISTS agent_tasks_changed ON agent_tasks (changed_at);
"""


class AgentTaskError(ValueError):
    """A call the queue refuses; code is a TEXTS key."""

    def __init__(self, code: str, **fill):
        super().__init__(TEXTS[code].format(**fill))
        self.code = code


def _segment(what: str, value) -> str:
    if not isinstance(value, str) or "/" in value:
        raise ValueError(f"a task's {what} is one segment: {value!r}")
    try:
        return check_name(value)
    except StorageError:
        raise ValueError(f"not a task {what}: {value!r}") from None


def _context(value) -> str:
    text = json.dumps(value if value is not None else {}, separators=(",", ":"), sort_keys=True, ensure_ascii=False)
    if len(text.encode()) > MAX_CONTEXT:
        raise AgentTaskError("too_large")
    return text


def _line(text, n: int) -> str:
    return " ".join(str(text or "").split())[:n]


def forget_account(db, account_id: str) -> None:
    """Inside delete_account's write (through app_data.forget_account)."""
    db.execute("DELETE FROM agent_tasks WHERE account_id = ?", (account_id,))


class AgentTasks(SqliteDB):
    def __init__(self, path: str, app: str, *, clock: Callable[[], float] = time.time):
        super().__init__(path, SCHEMA)
        self.app, self.clock = _segment("app", app), clock

    @staticmethod
    def _row(r) -> dict:
        d = dict(zip(r.keys(), tuple(r)))
        d["context"] = json.loads(d["context"])
        d["log"] = json.loads(d["log"])
        return d

    def _tidy(self, db, now: float) -> None:
        """Old tasks go (KEEP_S), and tasks idle past IDLE_S are queued again."""
        db.execute("DELETE FROM agent_tasks WHERE changed_at < ? OR (ended_at IS NOT NULL AND ended_at < ?)",
                   (now - KEEP_S, now - KEEP_S))
        db.execute("UPDATE agent_tasks SET state = 'queued', changed_at = ? "
                   "WHERE app = ? AND state = 'taken' AND seen_at < ?", (now, self.app, now - IDLE_S))

    # ── the page's side ──
    def queue(self, account_id: str, kind: str, context=None) -> str:
        acct, kind, text = _segment("account", account_id), _segment("kind", kind), _context(context)
        now, tid = self.clock(), secrets.token_urlsafe(12)
        with self._write() as db:
            self._tidy(db, now)
            n = db.execute("SELECT COUNT(*) AS n FROM agent_tasks WHERE app = ? AND account_id = ? "
                           "AND state IN ('queued', 'taken', 'waiting')", (self.app, acct)).fetchone()["n"]
            if int(n) >= MAX_OPEN:
                raise AgentTaskError("too_many", max=MAX_OPEN)
            db.execute("INSERT INTO agent_tasks (id, app, account_id, kind, context, state, step, created_at, "
                       "changed_at, log) VALUES (?, ?, ?, ?, ?, 'queued', 1, ?, ?, '[]')",
                       (tid, self.app, acct, kind, text, now, now))
        return tid

    def get(self, task_id: str, account_id: str) -> Optional[dict]:
        """The task, if it's this account's (and this app's); else None."""
        with self._read() as db:
            r = db.execute("SELECT * FROM agent_tasks WHERE id = ? AND app = ? AND account_id = ?",
                           (str(task_id), self.app, str(account_id))).fetchone()
        return None if r is None else self._row(r)

    def open(self, account_id: str) -> list[dict]:
        """The account's open tasks in this app, oldest first."""
        with self._read() as db:
            rows = db.execute("SELECT * FROM agent_tasks WHERE app = ? AND account_id = ? "
                              "AND state IN ('queued', 'taken', 'waiting') ORDER BY created_at, id",
                              (self.app, str(account_id))).fetchall()
        return [self._row(r) for r in rows]

    def resume(self, task_id: str, account_id: str, context=None) -> bool:
        """The person continues a waiting task: queued again, a step further
        (with new context, if given). False if it isn't waiting."""
        text = None if context is None else _context(context)
        now = self.clock()
        with self._write() as db:
            r = db.execute("SELECT state FROM agent_tasks WHERE id = ? AND app = ? AND account_id = ?",
                           (str(task_id), self.app, str(account_id))).fetchone()
            if r is None or r["state"] != "waiting":
                return False
            if text is None:
                db.execute("UPDATE agent_tasks SET state = 'queued', step = step + 1, changed_at = ? WHERE id = ?",
                           (now, task_id))
            else:
                db.execute("UPDATE agent_tasks SET state = 'queued', step = step + 1, context = ?, changed_at = ? "
                           "WHERE id = ?", (text, now, task_id))
        return True

    def cancel(self, task_id: str, account_id: str) -> bool:
        now = self.clock()
        with self._write() as db:
            r = db.execute("SELECT state FROM agent_tasks WHERE id = ? AND app = ? AND account_id = ?",
                           (str(task_id), self.app, str(account_id))).fetchone()
            if r is None or r["state"] in ENDED:
                return False
            db.execute("UPDATE agent_tasks SET state = 'cancelled', ended_at = ?, changed_at = ? WHERE id = ?",
                       (now, now, task_id))
        return True

    # ── the assistant's side (through the gateway) ──
    def next(self, account_id: str, session: str, *, label: str = "") -> Optional[dict]:
        """next_task: the oldest queued task, one this session had before
        first, now this session's; or None, at once."""
        acct, sess, now = str(account_id), str(session), self.clock()
        if not sess:
            raise ValueError("next() needs the assistant's session")
        with self._write() as db:
            self._tidy(db, now)
            r = db.execute("SELECT id FROM agent_tasks WHERE app = ? AND account_id = ? AND state = 'queued' "
                           "AND taker = ? ORDER BY created_at, id LIMIT 1", (self.app, acct, sess)).fetchone()
            if r is None:
                r = db.execute("SELECT id FROM agent_tasks WHERE app = ? AND account_id = ? AND state = 'queued' "
                               "ORDER BY created_at, id LIMIT 1", (self.app, acct)).fetchone()
            if r is None:
                return None
            db.execute("UPDATE agent_tasks SET state = 'taken', taker = ?, taker_label = ?, seen_at = ?, "
                       "changed_at = ? WHERE id = ?", (sess, _line(label, LABEL_CHARS) or None, now, now, r["id"]))
            row = db.execute("SELECT * FROM agent_tasks WHERE id = ?", (r["id"],)).fetchone()
        return self._row(row)

    def _held(self, db, task_id: str, account_id: str, session: str, now: float):
        r = db.execute("SELECT * FROM agent_tasks WHERE id = ? AND app = ? AND account_id = ?",
                       (str(task_id), self.app, str(account_id))).fetchone()
        if r is None or r["state"] in ENDED:
            raise AgentTaskError("gone")
        if r["state"] == "waiting":
            raise AgentTaskError("waiting")
        if r["state"] != "taken" or r["taker"] != str(session) or r["seen_at"] < now - IDLE_S:
            raise AgentTaskError("not_yours")
        return r

    def take(self, task_id: str, account_id: str, session: str) -> dict:
        """A call of the task: it, with its hold renewed, if it's this session's."""
        now = self.clock()
        with self._write() as db:
            self._held(db, task_id, account_id, session, now)
            db.execute("UPDATE agent_tasks SET seen_at = ? WHERE id = ?", (now, task_id))
            row = db.execute("SELECT * FROM agent_tasks WHERE id = ?", (task_id,)).fetchone()
        return self._row(row)

    def log(self, task_id: str, account_id: str, session: str, message: str) -> None:
        """report: a line the page shows (the last MAX_LOG are kept)."""
        now = self.clock()
        with self._write() as db:
            r = self._held(db, task_id, account_id, session, now)
            lines = json.loads(r["log"]) + [{"at": now, "text": _line(message, LOG_CHARS)}]
            db.execute("UPDATE agent_tasks SET log = ?, seen_at = ?, changed_at = ? WHERE id = ?",
                       (json.dumps(lines[-MAX_LOG:], ensure_ascii=False), now, now, task_id))

    def wait(self, task_id: str, account_id: str, session: str, summary: str = "") -> None:
        """step_done: the step is the person's to review; nobody can take it until resume()."""
        now = self.clock()
        with self._write() as db:
            self._held(db, task_id, account_id, session, now)
            db.execute("UPDATE agent_tasks SET state = 'waiting', summary = ?, seen_at = ?, changed_at = ? "
                       "WHERE id = ?", (_line(summary, SUMMARY_CHARS) or None, now, now, task_id))

    def finish(self, task_id: str, account_id: str, session: str, summary: str = "") -> None:
        """finish_task: done."""
        now = self.clock()
        with self._write() as db:
            self._held(db, task_id, account_id, session, now)
            db.execute("UPDATE agent_tasks SET state = 'done', summary = ?, ended_at = ?, changed_at = ? "
                       "WHERE id = ?", (_line(summary, SUMMARY_CHARS) or None, now, now, task_id))

    # ── upkeep ──
    def purge(self) -> int:
        """Remove what KEEP_S has passed for (every app's); how many."""
        now = self.clock()
        with self._write() as db:
            n = db.execute("SELECT COUNT(*) AS n FROM agent_tasks WHERE changed_at < ? OR "
                           "(ended_at IS NOT NULL AND ended_at < ?)", (now - KEEP_S, now - KEEP_S)).fetchone()["n"]
            self._tidy(db, now)
        return int(n)


__all__ = ["AgentTasks", "AgentTaskError", "TEXTS", "IDLE_S", "KEEP_S", "MAX_OPEN", "forget_account"]
