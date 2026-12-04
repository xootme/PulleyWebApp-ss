"""
author_questions.py — "Ask the author" on a shared design (D-37 b; the
owner's decisions of 2026-11-26 in CCT_WebSite's tab: signed-in senders,
1,000 characters, 5 a day, on by default with a per-design off switch,
replies through us, no Reply-To, no auto-answer, the text not stored, a
30-day record). Behind the author_questions business setting, off until the
owner turns it on; needs share_links. The words are the owner's ("approve
a1-a7", 2026-11-27); no report link and no account-wide switch for now
(Q-A1, Q-A2: "ok questions").

- A live share link whose author hasn't switched questions off (the share
  box's tick, shared_designs.ask_off) says "ask": true in /api/shared/<code>;
  the app (E-Box first) shows its button, which opens
  /account/ask/<code> on any app's server.
- A signed-in browser writes 1 to MAX_CHARS characters; the author gets them
  by email from our address, with a Reply button to /account/messages/<id>,
  never the asker's address (nor theirs to the asker). Replies go the same
  way, either side, until KEEP_S after the conversation's last message.
- PER_DAY messages a day per sender, questions and replies together.
- Kept: the conversation (its id, the link, both accounts, when it began,
  its last message, how many), until KEEP_S after the last message; and
  each send's time for the limit, for a day. Never the text. Closing either
  account deletes its conversations (accounts.delete_account).
"""
from __future__ import annotations

import html
import secrets
import time
from typing import Callable, Optional

from .sqlite_db import SqliteDB

MAX_CHARS = 1000
PER_DAY = 5
KEEP_S = 30 * 86400

# The owner's words (A-1 to A-7, "approve a1-a7", 2026-11-27).
SWITCH = "Let people who open this link ask me a question"
COMPOSE_TITLE = "Ask about this design"
COMPOSE_INTRO = ("Send a question to the person who shared {name}. They get it by email without seeing your "
                 "email address and can answer through us; their answer comes to you the same way. We don't "
                 "keep what you write.")
QUESTION_LABEL = "Your question"
REPLY_TITLE = "Reply about {name}"
REPLY_LABEL = "Your reply"
SEND = "Send"
SENT_QUESTION = "Sent. If they answer, you'll get an email."
SENT_REPLY = "Sent."
GONE = "This design isn't shared any more."
CLOSED = "The person who shared this design isn't taking questions."
LIMIT = "You've sent 5 messages today. Please try again tomorrow."
LENGTH = "Write a question of up to 1,000 characters."
OWN = "This is your own design."
ENDED = "This conversation has ended: it closes 30 days after its last message."
QUESTION_SUBJECT = "A question about your design {name}"
QUESTION_BODY = ("Someone who opened your shared design {name} on CheapCADTools asked:\n\n{text}\n\n"
                 "Your email address isn't shown to them, and theirs isn't shown to you. To answer, press "
                 "Reply: {link}\n\nReplies to this email aren't read: use the Reply button. To stop questions "
                 "about this design, untick \"" + SWITCH + "\" under it in My designs: {designs}\n")
REPLY_SUBJECT = "A reply about the design {name}"
REPLY_BODY = ("{who} replied about {name}:\n\n{text}\n\nTo answer, press Reply: {link}\n\n"
              "Replies to this email aren't read: use the Reply button.\n")
FROM_AUTHOR, FROM_ASKER = "The person who shared it", "The person who asked"
EXPORT_LINE = ("messages.json           the conversations about shared designs you took part in during the "
               "last 30 days: when, and how many messages (we don't keep their text)\n")

SCHEMA = """
CREATE TABLE IF NOT EXISTS author_conversations (
    id          TEXT PRIMARY KEY,
    code        TEXT NOT NULL,
    author_id   TEXT NOT NULL,
    asker_id    TEXT NOT NULL,
    created_at  REAL NOT NULL,
    last_at     REAL NOT NULL,
    messages    INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS author_conversations_author ON author_conversations (author_id);
CREATE INDEX IF NOT EXISTS author_conversations_asker ON author_conversations (asker_id);
CREATE TABLE IF NOT EXISTS author_sends (
    account_id  TEXT NOT NULL,
    at          REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS author_sends_account ON author_sends (account_id, at);
"""


class Refused(Exception):
    """A message we won't send; .words says why, for the person."""

    def __init__(self, words: str):
        super().__init__(words)
        self.words = words


def clean_text(value) -> Optional[str]:
    text = str(value or "").replace("\r\n", "\n").strip()
    return text if 0 < len(text) <= MAX_CHARS else None


def forget_account(db, account_id: str) -> None:
    """Inside delete_account's write: its conversations, either side, and its sends."""
    db.execute("DELETE FROM author_conversations WHERE author_id = ? OR asker_id = ?", (account_id, account_id))
    db.execute("DELETE FROM author_sends WHERE account_id = ?", (account_id,))


class AuthorQuestions(SqliteDB):
    """The conversations and sends, in the accounts database (beside shared_designs)."""

    def __init__(self, path: str, *, clock: Callable[[], float] = time.time):
        from .share_links import SCHEMA as SHARE_SCHEMA
        super().__init__(path, SHARE_SCHEMA + SCHEMA)
        self._clock = clock
        self._ensure_columns("shared_designs", {"ask_off": "INTEGER"})

    # ── the author's switch ──
    def set_open(self, account_id: str, saved_id: str, on: bool) -> bool:
        """Questions on or off for the design's live link; False if it has none."""
        with self._write() as db:
            n = db.execute("UPDATE shared_designs SET ask_off = ? WHERE account_id = ? AND saved_id = ? "
                           "AND revoked_at IS NULL", (0 if on else 1, account_id, saved_id)).rowcount
        return bool(n)

    def is_open(self, code: str) -> Optional[dict]:
        """{author_id, name} of a live link that takes questions, else None."""
        with self._read() as db:
            r = db.execute("SELECT account_id, name, ask_off FROM shared_designs WHERE code = ? "
                           "AND revoked_at IS NULL", (code,)).fetchone()
        if r is None or r["ask_off"]:
            return None
        return {"author_id": r["account_id"], "name": r["name"]}

    def link_state(self, code: str) -> str:
        """"open", "closed" (questions off) or "gone" (not a live link)."""
        with self._read() as db:
            r = db.execute("SELECT ask_off FROM shared_designs WHERE code = ? AND revoked_at IS NULL",
                           (code,)).fetchone()
        return "gone" if r is None else ("closed" if r["ask_off"] else "open")

    # ── sending ──
    def _count_send(self, db, account_id: str, now: float) -> None:
        db.execute("DELETE FROM author_sends WHERE at < ?", (now - 86400,))
        db.execute("DELETE FROM author_conversations WHERE last_at < ?", (now - KEEP_S,))
        n = db.execute("SELECT COUNT(*) AS n FROM author_sends WHERE account_id = ? AND at >= ?",
                       (account_id, now - 86400)).fetchone()["n"]
        if n >= PER_DAY:
            raise Refused(LIMIT)
        db.execute("INSERT INTO author_sends (account_id, at) VALUES (?, ?)", (account_id, now))

    def ask(self, asker_id: str, code: str, text) -> dict:
        """A new conversation: {id, author_id, name}. Refused with the person's words."""
        state = self.link_state(code)
        if state == "gone":
            raise Refused(GONE)
        if state == "closed":
            raise Refused(CLOSED)
        found = self.is_open(code)
        if found is None:
            raise Refused(GONE)
        if found["author_id"] == asker_id:
            raise Refused(OWN)
        if clean_text(text) is None:
            raise Refused(LENGTH)
        now, cid = self._clock(), secrets.token_urlsafe(16)
        with self._write() as db:
            self._count_send(db, asker_id, now)
            db.execute("INSERT INTO author_conversations (id, code, author_id, asker_id, created_at, last_at, "
                       "messages) VALUES (?, ?, ?, ?, ?, ?, 1)", (cid, code, found["author_id"], asker_id, now, now))
        return {"id": cid, "author_id": found["author_id"], "name": found["name"]}

    def conversation(self, account_id: str, cid: str) -> Optional[dict]:
        """The conversation if the account is in it and it hasn't ended, with
        the other side and the design's name; else None."""
        with self._read() as db:
            r = db.execute("SELECT c.*, s.name FROM author_conversations c LEFT JOIN shared_designs s "
                           "ON s.code = c.code WHERE c.id = ?", (cid,)).fetchone()
        if r is None or account_id not in (r["author_id"], r["asker_id"]):
            return None
        if r["last_at"] < self._clock() - KEEP_S:
            return None
        author = account_id == r["author_id"]
        return {"id": r["id"], "name": r["name"], "role": "author" if author else "asker",
                "other_id": r["asker_id"] if author else r["author_id"]}

    def reply(self, account_id: str, cid: str, text) -> dict:
        """A reply in a conversation the account is in: the conversation as conversation() gives it."""
        conv = self.conversation(account_id, cid)
        if conv is None:
            raise Refused(ENDED)
        if clean_text(text) is None:
            raise Refused(LENGTH)
        now = self._clock()
        with self._write() as db:
            self._count_send(db, account_id, now)
            db.execute("UPDATE author_conversations SET last_at = ?, messages = messages + 1 WHERE id = ?",
                       (now, cid))
        return conv

    def for_account(self, account_id: str) -> list:
        """The account's conversations still kept: for "Download all my data"."""
        cut = self._clock() - KEEP_S
        with self._read() as db:
            rows = db.execute("SELECT c.author_id, c.created_at, c.last_at, c.messages, s.name, s.app "
                              "FROM author_conversations c LEFT JOIN shared_designs s ON s.code = c.code "
                              "WHERE (c.author_id = ? OR c.asker_id = ?) AND c.last_at >= ? ORDER BY c.created_at",
                              (account_id, account_id, cut)).fetchall()
        return [{"design": r["name"], "tool": r["app"], "you_were": "the author" if r["author_id"] == account_id
                 else "the person who asked", "began": r["created_at"], "last_message": r["last_at"],
                 "messages": r["messages"]} for r in rows]


def questions_on(path: str) -> bool:
    from .settings import setting
    return setting(path, "author_questions") is True and setting(path, "share_links") is True


def register_author_questions(app, accounts, *, email_sender) -> AuthorQuestions:
    """/account/ask/<code> and /account/messages/<id> (signed-in browsers), and
    POST /account/designs/<saved id>/questions (the author's switch)."""
    from flask import redirect, request

    from .account_page import _doc
    from .account_routes import current_session

    tokens = accounts.tokens
    store = AuthorQuestions(tokens.path, clock=accounts._clock)

    def browser():
        s = current_session()
        return s["account_id"] if s and s.get("kind") == "web" else None

    def page(title: str, inner: str, status: int = 200):
        return _doc(title, f"<h1>{html.escape(title)}</h1>{inner}", status)

    def form(label: str, text: str = "", note: str = "") -> str:
        return (f"<form method='post'>{note}<p><label>{html.escape(label)}<br><textarea name='text' rows='8' "
                f"maxlength='{MAX_CHARS}' required "
                f"oninput=\"this.nextElementSibling.textContent=this.value.length+' / {MAX_CHARS:,}'\">"
                f"{html.escape(text)}</textarea><span class='sub'>{len(text):,} / {MAX_CHARS:,}</span></label></p>"
                f"<button type='submit'>{html.escape(SEND)}</button></form>")

    def message(words: str) -> str:
        return f"<p class='msg' role='status'>{html.escape(words)}</p>"

    def named(name) -> str:
        return name or "this design"

    def send(to_account: str, subject: str, body: str) -> None:
        email = tokens.account_email(to_account)
        if not email:
            return
        try:
            email_sender(email, subject, body)      # never a Reply-To: our address only
        except Exception:
            app.logger.exception("author questions: the email failed")

    def ask(code):
        if not questions_on(tokens.path):
            return page("Not found", "<p>That page isn't here.</p>", 404)
        acct = browser()
        if not acct:
            return redirect(f"/account/sign-in?next=/account/ask/{code}", code=303)
        found = store.is_open(code)
        state = store.link_state(code)
        if state != "open":
            return page(COMPOSE_TITLE, message(GONE if state == "gone" else CLOSED), 404)
        intro = f"<p>{html.escape(COMPOSE_INTRO.format(name=named(found['name'])))}</p>"
        if request.method == "GET":
            return page(COMPOSE_TITLE, intro + form(QUESTION_LABEL))
        text = request.form.get("text", "")
        try:
            got = store.ask(acct, code, text)
        except Refused as e:
            return page(COMPOSE_TITLE, intro + message(e.words) + form(QUESTION_LABEL, text[:MAX_CHARS]), 400)
        host = request.host_url
        send(got["author_id"], QUESTION_SUBJECT.format(name=named(got["name"])),
             QUESTION_BODY.format(name=named(got["name"]), text=clean_text(text),
                                  link=f"{host}account/messages/{got['id']}", designs=f"{host}account/designs"))
        return page(COMPOSE_TITLE, message(SENT_QUESTION))

    def messages(cid):
        if not questions_on(tokens.path):
            return page("Not found", "<p>That page isn't here.</p>", 404)
        acct = browser()
        if not acct:
            return redirect(f"/account/sign-in?next=/account/messages/{cid}", code=303)
        conv = store.conversation(acct, cid)
        if conv is None:
            return page(REPLY_TITLE.format(name="this design"), message(ENDED), 404)
        title = REPLY_TITLE.format(name=named(conv["name"]))
        if request.method == "GET":
            return page(title, form(REPLY_LABEL))
        text = request.form.get("text", "")
        try:
            conv = store.reply(acct, cid, text)
        except Refused as e:
            words = e.words if e.words != LENGTH else LENGTH.replace("question", "reply")
            return page(title, message(words) + form(REPLY_LABEL, text[:MAX_CHARS]), 400)
        send(conv["other_id"], REPLY_SUBJECT.format(name=named(conv["name"])),
             REPLY_BODY.format(who=FROM_AUTHOR if conv["role"] == "author" else FROM_ASKER,
                               name=named(conv["name"]), text=clean_text(text),
                               link=f"{request.host_url}account/messages/{cid}"))
        return page(title, message(SENT_REPLY))

    def switch(saved_id):
        if not questions_on(tokens.path):
            return page("Not found", "<p>That page isn't here.</p>", 404)
        acct = browser()
        if not acct:
            return redirect("/account/sign-in?next=/account/designs", code=303)
        store.set_open(acct, saved_id, "1" in request.form.getlist("on"))     # the box's hidden "0", then "1" if ticked
        return redirect("/account/designs", code=303)

    app.add_url_rule("/account/ask/<code>", endpoint="cct_author_ask", view_func=ask, methods=["GET", "POST"])
    app.add_url_rule("/account/messages/<cid>", endpoint="cct_author_messages", view_func=messages,
                     methods=["GET", "POST"])
    app.add_url_rule("/account/designs/<saved_id>/questions", endpoint="cct_author_switch", view_func=switch,
                     methods=["POST"])
    return store
