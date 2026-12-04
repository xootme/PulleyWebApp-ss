"""
team_pages.py — the team account pages (0.77.0; cct_common.teams has the
rules). Behind the teams setting, off: every page here is 404 while it is.
The words are mine, awaiting the owner's review before launch, except the
two member texts the owner approved ("messages ok", 2026-12-02).

On the shared account pages (the site's Worker sends /account/* to the apps):
    GET  /account/team                 not in a team: apply, or join with a code;
                                       applied: waiting; a member: the team, the
                                       pool, their limit, Leave; an admin also:
                                       members, invites, the team's settings,
                                       the pool's history
    POST /account/team/apply           kind, name, team_number | website, role,
                                       nickname, tz, age_ok
    POST /account/team/join            code, nickname, age_ok
    GET  /account/team/join/<token>    an invite link: the team's name and the form
    POST /account/team/join/<token>    nickname, age_ok
    POST /account/team/leave
    POST /account/team/members/<mid>   action=remove (confirm=1 to do it; without,
                                       the confirm page) | admin | member | limit
    POST /account/team/settings        action=default_limit | tz | code | link |
                                       end_code | end_link | close (confirm=1)
An admin sees a member's nickname, role, joined date, limit and use today,
never their email (Q4), and the pool's history by nickname, app, format and
date, never a design's name (Q13).
"""
from __future__ import annotations

import html
from typing import Optional

from .teams import (
    CODE_LEN, KINDS, MAX_MEMBERS, NAME_MAX, NICK_MAX, ROLE_MAX, TEAM_NUMBER_MAX, WEBSITE_MAX,
    TeamError, TeamStore, day_bounds,
)

HISTORY_SHOWN = 50
NAMES = {"frc": "FRC team", "company": "Company"}

_CSS = (
    "table.members{border-collapse:collapse;width:100%}table.members td,table.members th{padding:.35rem .4rem;"
    "border-bottom:1px solid #eee;text-align:left;vertical-align:middle}"
    "input[type=text],input[type=number],select{font:inherit;padding:.35rem .5rem;border:1px solid #c8c8c8;"
    "border-radius:6px}.row{display:flex;gap:.5rem;flex-wrap:wrap;align-items:center;margin:.4rem 0}"
    ".code{font:600 1.4rem/1.2 ui-monospace,monospace;letter-spacing:.12em}.inline{display:inline}"
    ".field{margin:.6rem 0}.field label{display:block}"
)
TZ_SCRIPT = ("<script>(function(){var s=document.querySelector('select[name=tz][data-guess]');if(!s)return;"
             "try{var z=Intl.DateTimeFormat().resolvedOptions().timeZone;for(var i=0;i<s.options.length;i++)"
             "if(s.options[i].value===z){s.value=z;break}}catch(e){}})();</script>")


def _e(v) -> str:
    return html.escape(str(v if v is not None else ""), quote=True)


def _zones() -> list:
    from zoneinfo import available_timezones
    return sorted(z for z in available_timezones() if "/" in z and not z.startswith(("Etc/", "SystemV/")))


def _tz_select(current: Optional[str], guess: bool = False) -> str:
    opts = "".join(f"<option value='{_e(z)}'{' selected' if z == current else ''}>{_e(z.replace('_', ' '))}</option>"
                   for z in _zones())
    return f"<select name='tz'{' data-guess' if guess else ''} aria-label='Time zone'>{opts}</select>"


# 0.82.0: the admins' email about requests for more (Q23; words mine, awaiting the owner's review).
BUMP_MAIL_SUBJECT = "{name}: {what} for more team tokens"
BUMP_MAIL_BODY = "Open your team page to approve or decline:\n\n{url}\n\nYou can turn these emails off there.\n"


def register_team_pages(app, accounts, *, email_sender=None) -> None:
    """The routes above (register_account_routes). email_sender(to, subject,
    text) -> (ok, error) sends the admins' request emails (0.82.0)."""
    from flask import redirect, request

    from .account_page import _date, _doc, tool_title
    from .account_routes import current_account_id

    tokens = accounts.tokens
    store: dict = {}

    def teams() -> TeamStore:
        if "t" not in store:
            store["t"] = TeamStore(tokens.path, clock=accounts._clock)
        return store["t"]

    def on() -> bool:
        return teams().on()

    def gone():
        return _doc("Not found", "<p>That page isn't here.</p>", 404)

    def doc(title, inner, status=200):
        return _doc(title, inner + "<p><a href='/account/'>Your account</a></p>", status, extra=f"<style>{_CSS}</style>")

    def signed_in(path):
        acct = current_account_id()
        return acct, (None if acct else redirect(f"/account/sign-in?next={path}", code=302))

    def msg(text: str) -> str:
        return f"<p class='msg' role='status'>{html.escape(text)}</p>" if text else ""

    # ── pieces ──

    def apply_form() -> str:
        kinds = "".join(f"<label><input type='radio' name='kind' value='{k}'{' checked' if k == 'frc' else ''}> "
                        f"{NAMES[k]}</label> " for k in KINDS)
        return ("<h2>Start a team account</h2><p>One shared pool of tokens for your team: you add tokens, members "
                "download from it, and you see what each member uses. We approve each team by hand.</p>"
                "<form method='post' action='/account/team/apply'>"
                f"<div class='field'><b>This is</b> {kinds}</div>"
                f"<div class='field'><label>Team or company name<br><input type='text' name='name' maxlength='{NAME_MAX}' "
                "required></label></div>"
                f"<div class='field'><label>FRC team number (FRC teams)<br><input type='number' name='team_number' min='1' "
                f"max='{TEAM_NUMBER_MAX}'></label></div>"
                f"<div class='field'><label>Website (companies)<br><input type='text' name='website' "
                f"maxlength='{WEBSITE_MAX}' placeholder='https://'></label></div>"
                f"<div class='field'><label>Your role (mentor, teacher, manager)<br><input type='text' name='role' "
                f"maxlength='{ROLE_MAX}'></label></div>"
                f"<div class='field'><label>Your name as the team sees it<br><input type='text' name='nickname' "
                f"maxlength='{NICK_MAX}' required></label></div>"
                f"<div class='field'><label>The team's time zone (daily limits reset at its midnight)<br>"
                f"{_tz_select('America/New_York', guess=True)}</label></div>"
                "<div class='field'><label><input type='checkbox' name='age_ok' value='1'> Every member of our FRC "
                "team account is 13 or older (FRC teams)</label></div>"
                "<button type='submit'>Apply</button></form>" + TZ_SCRIPT)

    def join_form(action: str, kind: Optional[str] = None, code: bool = True) -> str:
        age = ("<div class='field'><label><input type='checkbox' name='age_ok' value='1'> I'm 13 or older"
               "</label></div>") if kind in (None, "frc") else ""
        box = (f"<div class='field'><label>Join code<br><input type='text' name='code' maxlength='{CODE_LEN + 2}' "
               "autocomplete='off' required></label></div>") if code else ""
        return (f"<form method='post' action='{_e(action)}'>{box}"
                f"<div class='field'><label>Your name as the team sees it (a first name or nickname)<br>"
                f"<input type='text' name='nickname' maxlength='{NICK_MAX}' required></label></div>{age}"
                "<button type='submit'>Join the team</button></form>")

    def history(g: dict) -> str:
        """The pool's last rows by nickname, app, format and date (no design names, Q13)."""
        with tokens._read() as db:
            rows = db.execute(
                "SELECT l.ts, l.kind, l.amount, l.app, l.fmt, l.member_id, "
                "(SELECT m.display_name FROM team_members m WHERE m.group_id = ? AND m.account_id = l.member_id "
                " ORDER BY m.id DESC LIMIT 1) AS nickname, "
                "(SELECT MIN(CASE WHEN m.left_at IS NULL THEN 0 ELSE 1 END) FROM team_members m "
                " WHERE m.group_id = ? AND m.account_id = l.member_id) AS gone "
                "FROM ledger l WHERE l.account_id = ? AND l.kind != 'download' ORDER BY l.id DESC LIMIT ?",
                (g["id"], g["id"], g["pool_account"], HISTORY_SHOWN)).fetchall()
        if not rows:
            return "<p class='sub'>Nothing yet.</p>"
        out = []
        for r in rows:
            who = (html.escape(r["nickname"]) + (" (left)" if r["gone"] else "") if r["nickname"]
                   else "a former member" if r["kind"] in ("spend", "refund") else "")
            what = {"spend": f"{tool_title(r['app'])} {str(r['fmt'] or '').upper()}",
                    "refund": f"refund: {tool_title(r['app'])} {str(r['fmt'] or '').upper()}",
                    "promo": "starter pool", "purchase": "tokens bought", "expire": "tokens ended"}.get(r["kind"], r["kind"])
            out.append(f"<li><span class='when'>{_date(r['ts'])}</span><span>{html.escape(what)}"
                       f"{' · ' + who if who else ''} · {int(r['amount']):+,}</span></li>")
        return f"<ul class='hist'>{''.join(out)}</ul>"

    def ask_part(acct: str, st: dict) -> str:
        """0.82.0: the member's request for more today, and its state (Q24)."""
        from .teams import BUMP_NOTE_MAX
        b = teams().my_bump(acct)
        state = ""
        if b:
            approved = (f"Asked for {b['asked']} more: approved, {b['granted']} added until midnight."
                        if b["granted"] == b["asked"] else       # the admin changed the amount (0.88.0)
                        f"Asked for {b['asked']} more: approved {b['granted']}, added until midnight.")
            state = {"waiting": f"Asked for {b['asked']} more: waiting for an admin.",
                     "approved": approved,
                     "declined": f"Asked for {b['asked']} more: declined.",
                     "expired": f"Asked for {b['asked']} more: expired at midnight. Ask again."}.get(b["status"], "")
            state = f"<p><strong>{html.escape(state)}</strong></p>"
        if b and b["status"] == "waiting":
            return state
        return state + (f"<form method='post' action='/account/team/bump' class='row'><label>Ask for more today "
                        f"<input type='number' name='amount' min='1' max='{st['limit']}' value='{min(5, st['limit'])}' "
                        f"style='width:5rem'></label><input type='text' name='note' maxlength='{BUMP_NOTE_MAX}' "
                        "placeholder='what for (optional)' aria-label='Note'><button class='secondary' type='submit'>"
                        "Ask</button></form><p class='sub'>Your team's admins see the request and your note; "
                        "the note is deleted once they answer.</p>")

    def requests_part(g: dict, acct: str) -> str:
        """0.82.0: the admins' Requests card: today's waiting requests, then the last 30 days'."""
        rows = teams().bumps(g["id"])
        waiting = [b for b in rows if b["status"] == "waiting"]
        out = [f"<h2>Requests for more today ({len(waiting)})</h2>"]
        for b in waiting:
            out.append(f"<div class='sess'><span>{html.escape(b['nickname'] or 'a former member')} asks for "
                       f"{b['asked']} more" + (f": “{html.escape(b['note'])}”" if b["note"] else "") + "</span>"
                       f"<form class='inline' method='post' action='/account/team/bumps/{int(b['id'])}'>"
                       "<input type='hidden' name='action' value='approve'>"
                       "<label>Tokens to add "                    # a visible label (0.88.0, the owner's "bump A")
                       f"<input type='number' name='amount' min='1' value='{int(b['asked'])}' style='width:5rem'>"
                       "</label> <button type='submit'>Approve</button></form> "
                       f"<form class='inline' method='post' action='/account/team/bumps/{int(b['id'])}'>"
                       "<input type='hidden' name='action' value='decline'>"
                       "<button class='secondary' type='submit'>Decline</button></form></div>")
        if not waiting:
            out.append("<p class='sub'>None waiting.</p>")
        done = [b for b in rows if b["status"] != "waiting"][:10]
        if done:
            out.append("<ul class='hist'>" + "".join(
                f"<li><span class='when'>{html.escape(b['day'])}</span><span>{html.escape(b['nickname'] or 'a former member')}"
                f" · {b['asked']} asked · {html.escape(b['status'])}"
                + (f", {b['granted']} added" if b["granted"] else "") + "</span></li>" for b in done) + "</ul>")
        with tokens._read() as db:
            on_ = db.execute("SELECT notify_bumps FROM team_members WHERE group_id = ? AND account_id = ? AND left_at IS NULL",
                             (g["id"], acct)).fetchone()
        on_ = bool(on_ and on_["notify_bumps"])
        out.append("<form method='post' action='/account/team/settings' class='row'>"
                   f"<input type='hidden' name='action' value='notify'><input type='hidden' name='on' value='{0 if on_ else 1}'>"
                   f"<span class='sub'>Email me about requests: {'on' if on_ else 'off'}</span> "
                   f"<button class='secondary' type='submit'>Turn {'off' if on_ else 'on'}</button></form>")
        return "".join(out)

    def admin_part(g: dict, acct: str, shown: dict) -> str:
        t = teams()
        rows = []
        for m in t.members(g["id"]):
            mid = int(m["mid"])
            limit = "" if m["daily_limit"] is None else str(m["daily_limit"])
            used = "" if m["used_today"] is None else f"{m['used_today']} today"
            role_btn = ("member", "Make a member") if m["role"] == "admin" else ("admin", "Make an admin")
            rows.append(
                f"<tr><td>{html.escape(m['nickname'])}</td><td>{'admin' if m['role'] == 'admin' else 'member'}</td>"
                f"<td>{_date(m['joined_at'])}</td><td>"
                + ("no limit (admin)" if m["role"] == "admin" else
                   f"<form class='inline' method='post' action='/account/team/members/{mid}'>"
                   "<input type='hidden' name='action' value='limit'>"
                   f"<input type='number' name='limit' min='0' value='{_e(limit)}' placeholder='no limit' "
                   f"style='width:6rem' aria-label='Daily limit for {_e(m['nickname'])}'> "
                   f"<button class='secondary' type='submit'>Set</button></form> {used}")
                + "</td><td>"
                f"<form class='inline' method='post' action='/account/team/members/{mid}'>"
                f"<input type='hidden' name='action' value='{role_btn[0]}'>"
                f"<button class='secondary' type='submit'>{role_btn[1]}</button></form> "
                f"<form class='inline' method='post' action='/account/team/members/{mid}'>"
                "<input type='hidden' name='action' value='remove'>"
                "<button class='secondary' type='submit'>Remove</button></form></td></tr>")
        members = ("<h2>Members</h2><table class='members'><tr><th>Name</th><th>Role</th><th>Joined</th>"
                   f"<th>Daily limit</th><th></th></tr>{''.join(rows)}</table>"
                   f"<p class='sub'>Up to {g['max_members']} members. Admins have no daily limit.</p>")
        code = shown.get("code")
        link = shown.get("link")
        invites = ("<h2>Invite members</h2><p>Give members a join code to type on their account page, or an invite "
                   "link. Each works for 14 days; making a new one ends the old one.</p>"
                   + (f"<p>Join code: <span class='code'>{html.escape(code)}</span> (shown once: copy it now)</p>"
                      if code else "")
                   + (f"<p>Invite link: <a href='{_e(link)}'>{html.escape(link)}</a> (shown once: copy it now)</p>"
                      if link else "")
                   + "<div class='row'>"
                   + "".join(f"<form class='inline' method='post' action='/account/team/settings'>"
                             f"<input type='hidden' name='action' value='{a}'><button {cls}type='submit'>{w}</button>"
                             "</form>" for a, w, cls in (("code", "New join code", ""), ("link", "New invite link", ""),
                                                         ("end_code", "End the join code", "class='secondary' "),
                                                         ("end_link", "End the invite link", "class='secondary' ")))
                   + "</div>")
        default = "" if g["default_daily_limit"] is None else str(g["default_daily_limit"])
        settings = ("<h2>Team settings</h2>"
                    "<form method='post' action='/account/team/settings' class='row'>"
                    "<input type='hidden' name='action' value='default_limit'><label>Daily limit a new member starts "
                    f"with <input type='number' name='limit' min='0' value='{_e(default)}' placeholder='no limit' "
                    "style='width:6rem'></label><button class='secondary' type='submit'>Save</button></form>"
                    "<form method='post' action='/account/team/settings' class='row'>"
                    f"<input type='hidden' name='action' value='tz'><label>Time zone {_tz_select(g['tz'])}</label>"
                    "<button class='secondary' type='submit'>Save</button></form>"
                    "<form method='post' action='/account/team/settings' class='row'>"
                    "<input type='hidden' name='action' value='close'>"
                    "<button class='danger' type='submit'>Close the team…</button></form>")
        return requests_part(g, acct) + members + invites + buying(g) + settings + "<h2>Pool history</h2>" + history(g)

    def buying(g: dict) -> str:
        """0.81.0: buy for the pool, its orders and receipts, the receipts' billing details."""
        from .settings import setting
        out = ("<h2>Add tokens to the pool</h2><p><a class='btn' href='/account/buy?for=team'>Buy for the team's pool"
               "</a></p><p class='sub'>The receipt is made out to the team's billing details below, and goes to you.</p>")
        try:
            with tokens._read() as db:
                orders = db.execute("SELECT provider, order_id, tokens, cents, bonus_tokens, refunded_cents, completed_at "
                                    "FROM payments WHERE account_id = ? AND completed_at IS NOT NULL "
                                    "ORDER BY completed_at DESC LIMIT 20", (g["pool_account"],)).fetchall()
        except Exception:                      # no payments table: this app sells nothing
            orders = []
        if setting(tokens.path, "receipts") is True:
            from .receipts import Receipts
            rec = Receipts(tokens.path)
            nums = {(o["provider"], o["order_id"]): rec.receipt_of(o["provider"], o["order_id"]) for o in orders}
            b = rec.billing(g["pool_account"])
            out += ("<form method='post' action='/account/team/billing' class='row'><label>Billed to "
                    f"<input type='text' name='company' value='{_e(b['company'] or '')}' placeholder='team or school name' "
                    "maxlength='200'></label><label>Tax ID <input type='text' name='tax_id' "
                    f"value='{_e(b['tax_id'] or '')}' maxlength='200'></label>"
                    "<button class='secondary' type='submit'>Save</button></form>")
        else:
            nums = {}
        if orders:
            items = "".join(
                f"<li><span class='when'>{_date(o['completed_at'])}</span><span>{int(o['tokens']):,} tokens"
                + (f" + {int(o['bonus_tokens'])} bonus" if o["bonus_tokens"] else "")
                + f" · ${int(o['cents']) / 100:.2f}"
                + (" · refunded" if o["refunded_cents"] else "")
                + (f" · <a href='/account/team/receipts/{_e(nums[(o['provider'], o['order_id'])])}'>receipt</a>"
                   if nums.get((o["provider"], o["order_id"])) else "") + "</span></li>" for o in orders)
            out += f"<ul class='hist'>{items}</ul>"
        return out

    def team_page(notice: str = "", status: int = 200, shown: Optional[dict] = None):
        if not on():
            return gone()
        acct, err = signed_in("/account/team")
        if err:
            return err
        t = teams()
        m = t.membership(acct)
        if m is None:
            return doc("Team account", f"<h1>Team account</h1>{msg(notice)}<h2>Join your team</h2>"
                       "<p>Your team admin gives you a join code.</p>"
                       + join_form("/account/team/join") + apply_form(), status)
        g = t.group(m["group_id"])
        if g["status"] == "pending":
            return doc("Team account", f"<h1>{html.escape(g['name'])}</h1>{msg(notice)}<p>Your application is "
                       "waiting for our approval. We'll email you when it's decided.</p>", status)
        pool = tokens.balance(g["pool_account"])
        st = t.limit_status(acct)
        mine = ""
        if st is not None:
            _, _, end = day_bounds(g["tz"], accounts._clock())
            mine = (f"<p>Your daily limit: {st['limit'] + st['bumps']} tokens, {st['left']} left today "
                    f"(resets at midnight, {html.escape(g['tz'].replace('_', ' '))} time).</p>")
            mine += ask_part(acct, st)
        admin = m["role"] == "admin"
        leave = ("<form method='post' action='/account/team/leave' class='row'><button class='secondary' type='submit'>"
                 "Leave the team</button></form><p class='sub'>Your own tokens, saved designs and projects stay "
                 "yours. Files the team bought would cost your own tokens to download again.</p>")
        head = (f"<h1>{html.escape(g['name'])}</h1>{msg(notice)}<p>{NAMES.get(g['kind'], 'Team')}"
                + (f" {int(g['team_number'])}" if g["team_number"] else "")
                + f" · you're {'an admin' if admin else 'a member'} as {html.escape(m['display_name'])}</p>"
                f"<p><strong>Team pool: {pool:,} tokens.</strong> Your downloads are paid from it, and files the "
                "team has bought download again free for every member.</p>" + mine)
        body = head + (admin_part(g, acct, shown or {}) if admin else "") + leave
        return doc(g["name"], body, status)

    # ── actions ──

    def fail(e: TeamError, status: int = 400):
        return team_page(str(e), {"NOT_ADMIN": 403, "LAST_ADMIN": 409, "ALREADY_IN_TEAM": 409,
                                  "TEAM_FULL": 409}.get(e.code, status))

    def apply():
        if not on():
            return gone()
        acct, err = signed_in("/account/team")
        if err:
            return err
        f = request.form
        try:
            gid = teams().apply(acct, kind=f.get("kind", ""), name=f.get("name"), nickname=f.get("nickname"),
                                role=f.get("role"), team_number=f.get("team_number"), website=f.get("website"),
                                tz=f.get("tz"), age_ok=f.get("age_ok") == "1")
        except TeamError as e:
            return fail(e)
        try:
            teams().run_check(gid)          # 0.78.0: TBA, at most TIMEOUT_S; kept "unchecked" if it can't
        except Exception:
            app.logger.exception("team check failed")
        return redirect("/account/team", code=303)

    def join():
        if not on():
            return gone()
        acct, err = signed_in("/account/team")
        if err:
            return err
        f = request.form
        try:
            teams().join(acct, f.get("code", ""), nickname=f.get("nickname"), age_ok=f.get("age_ok") == "1")
        except TeamError as e:
            return fail(e)
        return joined()

    def code_page():
        """0.80.0: a join code typed before signing in: on to its join page,
        so the sign-in it leads to counts against the invite (Q11)."""
        if not on():
            return gone()
        from .teams import normalize_code
        if request.method == "POST":
            code = normalize_code(request.form.get("code", ""))
            if code and teams().invite_group(code) is not None:
                return redirect(f"/account/team/join/{code}", code=303)
            return doc("Join your team", "<h1>Join your team</h1>" + msg("That code isn't working. Ask your team "
                       "admin for a new one.") + code_box(), 400)
        return doc("Join your team", "<h1>Join your team</h1><p>Type the join code your team admin gave you.</p>"
                   + code_box())

    def code_box() -> str:
        return (f"<form method='post' action='/account/team/code'><div class='field'><label>Join code<br>"
                f"<input type='text' name='code' maxlength='{CODE_LEN + 2}' autocomplete='off' required></label>"
                "</div><button type='submit'>Next</button></form>")

    def joined():
        """After joining: no record of where the account came from (team Q12)."""
        from .measure import COOKIE
        r = redirect("/account/team", code=303)
        r.delete_cookie(COOKIE, path="/")
        return r

    def join_link(token):
        if not on():
            return gone()
        acct, err = signed_in(f"/account/team/join/{token}")
        if err:
            return err
        g = teams().invite_group(token)
        if g is None:
            return doc("Team account", "<h1>Team account</h1><p>That invite has ended. Ask your team admin for a "
                       "new one.</p>", 404)
        if request.method == "POST":
            f = request.form
            try:
                teams().join(acct, token, nickname=f.get("nickname"), age_ok=f.get("age_ok") == "1")
            except TeamError as e:
                return doc("Team account", f"<h1>Join {html.escape(g['name'])}</h1>{msg(str(e))}"
                           + join_form(f"/account/team/join/{token}", g["kind"], code=False), 400)
            return joined()
        return doc("Team account", f"<h1>Join {html.escape(g['name'])}</h1><p>Your downloads will be paid from the "
                   "team's pool while you're a member; your own tokens wait until you leave.</p>"
                   + join_form(f"/account/team/join/{token}", g["kind"], code=False))

    def leave():
        if not on():
            return gone()
        acct, err = signed_in("/account/team")
        if err:
            return err
        try:
            teams().leave(acct)
        except TeamError as e:
            return fail(e)
        return redirect("/account/team", code=303)

    def admin_group(acct):
        m = teams().membership(acct)
        return m["group_id"] if m else None

    def member_action(mid):
        if not on():
            return gone()
        acct, err = signed_in("/account/team")
        if err:
            return err
        gid = admin_group(acct)
        if gid is None or not teams().is_admin(gid, acct):
            return fail(TeamError("NOT_ADMIN", "Only a team admin can do that."))
        action = request.form.get("action")
        t = teams()
        try:
            if action == "remove":
                who = next((m for m in t.members(gid) if int(m["mid"]) == int(mid)), None)
                if who is None:
                    raise TeamError("NO_MEMBER", "That person isn't in the team.")
                if request.form.get("confirm") != "1":
                    return doc("Remove a member", f"<h1>Remove {html.escape(who['nickname'])}?</h1>"
                               "<p>Their downloads stop being paid from the team's pool at once, and a request "
                               "for more tokens they're waiting on ends. Their own account, tokens and saved "
                               "designs stay theirs. To come back they need a new join code or invite link.</p>"
                               f"<form method='post' action='/account/team/members/{int(mid)}' class='row'>"
                               "<input type='hidden' name='action' value='remove'><input type='hidden' "
                               "name='confirm' value='1'><button class='danger' type='submit'>Remove</button> "
                               "<a href='/account/team'>Cancel</a></form>")
                t.remove(gid, acct, mid)
                return team_page(f"{who['nickname']} is no longer in the team.")
            if action in ("admin", "member"):
                t.set_role(gid, acct, mid, action)
            elif action == "limit":
                t.set_limit(gid, acct, mid, request.form.get("limit"))
            else:
                return team_page("", 400)
        except TeamError as e:
            return fail(e)
        except ValueError:
            return fail(TeamError("NO_MEMBER", "That person isn't in the team."))
        return redirect("/account/team", code=303)

    def settings_action():
        if not on():
            return gone()
        acct, err = signed_in("/account/team")
        if err:
            return err
        gid = admin_group(acct)
        if gid is None or not teams().is_admin(gid, acct):
            return fail(TeamError("NOT_ADMIN", "Only a team admin can do that."))
        action = request.form.get("action")
        t = teams()
        try:
            if action == "default_limit":
                t.set_default_limit(gid, acct, request.form.get("limit"))
            elif action == "tz":
                t.set_tz(gid, acct, request.form.get("tz"))
            elif action in ("code", "link"):
                secret = t.new_invite(gid, acct, action)
                shown = {"code": secret} if action == "code" else \
                    {"link": f"{request.host_url}account/team/join/{secret}"}
                return team_page("", 200, shown)
            elif action == "notify":                    # 0.82.0
                t.set_notify(gid, acct, request.form.get("on") == "1")
            elif action in ("end_code", "end_link"):
                t.revoke_invite(gid, acct, action[4:])
            elif action == "close":
                if request.form.get("confirm") != "1":
                    return doc("Close the team", "<h1>Close the team?</h1><p>Every member leaves, the invites end, "
                               "and the tokens left in the pool end with it, as a closed account's do. Members keep "
                               "their own accounts. This can't be undone.</p>"
                               "<form method='post' action='/account/team/settings' class='row'>"
                               "<input type='hidden' name='action' value='close'><input type='hidden' name='confirm' "
                               "value='1'><button class='danger' type='submit'>Close the team</button> "
                               "<a href='/account/team'>Cancel</a></form>")
                t.close(gid, by=acct)
                return team_page("The team is closed.")
            else:
                return team_page("", 400)
        except TeamError as e:
            return fail(e)
        return redirect("/account/team", code=303)

    app.add_url_rule("/account/team", view_func=team_page, methods=["GET"])
    app.add_url_rule("/account/team/apply", view_func=apply, methods=["POST"])
    app.add_url_rule("/account/team/join", view_func=join, methods=["POST"])
    app.add_url_rule("/account/team/join/<token>", view_func=join_link, methods=["GET", "POST"])
    app.add_url_rule("/account/team/code", view_func=code_page, methods=["GET", "POST"])        # 0.80.0

    # ── 0.82.0: requests for more today ──
    def send_bump_mail(due) -> None:
        if email_sender is None:
            return
        url = request.host_url.rstrip("/") + "/account/team"
        for _, email, name, n in due:
            if "@" not in (email or ""):
                continue
            try:
                email_sender(email, BUMP_MAIL_SUBJECT.format(name=name, what="a request" if n == 1 else f"{n} requests"),
                             BUMP_MAIL_BODY.format(url=url))
            except Exception:
                app.logger.exception("team request email failed")

    def ask():
        if not on():
            return gone()
        acct, err = signed_in("/account/team")
        if err:
            return err
        try:
            got = teams().ask_bump(acct, request.form.get("amount"), request.form.get("note"))
        except TeamError as e:
            return fail(e, 409 if e.code in ("WAITING", "TOO_MANY") else 400)
        send_bump_mail(teams().bump_mail_due(got["group_id"], new=True))
        return redirect("/account/team", code=303)

    def answer(bid):
        if not on():
            return gone()
        acct, err = signed_in("/account/team")
        if err:
            return err
        gid = admin_group(acct)
        if gid is None:
            return fail(TeamError("NOT_ADMIN", "Only a team admin can do that."))
        try:
            teams().answer_bump(gid, acct, bid, approve=request.form.get("action") == "approve",
                                amount=request.form.get("amount"))
        except TeamError as e:
            return fail(e, 409 if e.code == "ANSWERED" else 400)
        return redirect("/account/team", code=303)

    last_digest = [0.0]

    @app.before_request
    def _bump_digest():
        """The waiting digests, at most once a minute from any request (no timer runs)."""
        now = accounts._clock()
        if now - last_digest[0] < 60:
            return
        last_digest[0] = now
        try:
            if on():
                due = teams().bump_mail_due()
                if due:
                    send_bump_mail(due)
        except Exception:
            pass                                    # never break a request over it

    app.add_url_rule("/account/team/bump", view_func=ask, methods=["POST"])
    app.add_url_rule("/account/team/bumps/<int:bid>", view_func=answer, methods=["POST"])

    # ── 0.81.0: the pool's receipts and their billing details, for the team's admins ──
    def pool_of_admin(acct):
        m = teams().membership(acct)
        if m is None or m["role"] != "admin" or m["status"] != "approved":
            return None
        return teams().group(m["group_id"])["pool_account"]

    def pool_billing():
        if not on():
            return gone()
        acct, err = signed_in("/account/team")
        if err:
            return err
        pool = pool_of_admin(acct)
        if pool is None:
            return fail(TeamError("NOT_ADMIN", "Only a team admin can do that."))
        from .receipts import Receipts
        Receipts(tokens.path).set_billing(pool, company=request.form.get("company"), tax_id=request.form.get("tax_id"))
        return redirect("/account/team", code=303)

    def pool_receipt(num):
        if not on():
            return gone()
        acct, err = signed_in(f"/account/team/receipts/{num}")
        if err:
            return err
        from .receipts import _CSS as RCSS, Receipts, receipts_on, render
        pool = pool_of_admin(acct)
        rec = Receipts(tokens.path).get(num) if receipts_on(tokens.path) else None
        if pool is None or rec is None or rec["account_id"] != pool:
            return gone()
        store = Receipts(tokens.path)
        credits = store.for_order(rec["provider"], rec["order_id"])
        title = ("Receipt " if rec["kind"] == "receipt" else "Credit note ") + rec["number"]
        return _doc(title, render(rec, store.billing(pool), credits, own=False), extra=f"<style>{RCSS}</style>")

    app.add_url_rule("/account/team/billing", view_func=pool_billing, methods=["POST"])
    app.add_url_rule("/account/team/receipts/<num>", view_func=pool_receipt, methods=["GET"])
    app.add_url_rule("/account/team/leave", view_func=leave, methods=["POST"])
    app.add_url_rule("/account/team/members/<int:mid>", view_func=member_action, methods=["POST"])
    app.add_url_rule("/account/team/settings", view_func=settings_action, methods=["POST"])


def team_summary(tokens, account_id: str, clock=None) -> Optional[dict]:
    """For /api/account and the account page: {"name", "pool", "role",
    "limit_left"?} while teams is on and the account is in an approved team."""
    t = TeamStore(tokens.path, clock=clock or tokens._clock)
    p = t.payer(account_id)
    if p is None:
        return None
    g = t.group(p.group_id)
    from .teams import POOL_EMPTY
    out = {"name": g["name"], "pool": tokens.balance(p.account_id), "role": p.role,
           "pool_empty": POOL_EMPTY}                    # 0.84.0: tokens.js says it on an empty pool
    st = t.limit_status(account_id)
    if st is not None:
        out["limit_left"] = st["left"]
    return out
