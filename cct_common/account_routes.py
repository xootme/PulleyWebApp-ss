"""
account_routes.py — Flask routes for email-link sign-in and the account
page's data, plus CAD add-in sign-in by device code (PulleyWebApp-ss
ADR-008). "Continue with Google / Microsoft / GitHub" comes from
cct_common.oauth, registered here when oauth_clients are given.

    from cct_common.account_routes import register_account_routes, current_account_id

    register_account_routes(app, accounts, email_sender=send_email,
                            app_name="CheapCADTools")
    ...
    account_id = current_account_id()   # inside a request; None if signed out

Routes:
    GET    /account/sign-in?next=... a sign-in page of its own: Continue with Google /
                                     Microsoft / GitHub, or email me a link; back to `next`
    POST   /account/sign-in          {email, next}  email the link
    POST   /api/account/login-link   {email, next?, ref?}  email a sign-in link (ref: a share code, 0.49.0)
    GET    /account/login?token=...  confirmation page (a button, see below); with no
                                     token, on to /account/sign-in
    POST   /account/login            uses the link, sets the session cookie
    POST   /api/account/logout
    GET    /api/account              email, balance (free / bought), expiry date, buy page,
                                     sign-in methods, sessions; the newsletter choice while
                                     newsletter_opt_in is on (0.36.0)
    POST   /api/account/newsletter   {subscribed, label_version}  the token dialog's checkbox
    POST   /account/welcome          a new account's welcome page: {newsletter, label_version, next}
    POST   /api/account/printer      {units, print_compensation_mm}  printer settings (0.41.0,
                                     the printer_settings setting; also in GET /api/account)
    POST   /api/account/save_to      {save_to: "account" | "pc"}  where designs are saved (0.94.0,
                                     the save_to setting; also in GET /api/account)
    POST   /api/newsletter/brevo-webhook   Brevo's unsubscribe and contact-deleted events (0.39.0):
                                     a 0 row (source "brevo"); needs BREVO_WEBHOOK_SECRET
    POST   /api/newsletter/subscribe       the website's box, no account needed (0.67.0;
    GET    /newsletter/confirm?t=...       cct_common.newsletter_site), behind newsletter_opt_in
    POST   /newsletter/confirm
    GET    /api/account/history      ledger rows, newest first
    GET    /account/                 the account page (0.38.0, the account_page setting;
                                     cct_common.account_page)
    DELETE /api/account/sessions/<id>   revoke one session (e.g. a lost laptop)
    POST   /api/account/delete       {confirm_email}  delete the account
    GET    /api/account/providers    OAuth sign-in methods on offer (see oauth.py)
    GET    /account/oauth/<p>/start, /account/oauth/<p>/callback

CAD add-in sign-in (device code; see AccountStore.start_device_login):
    POST   /api/account/device/start {label, surface?, client?}  -> device_code, user_code, verify_url, interval
                                     (surface, client: cct_common.measure's names, 0.62.0)
    POST   /api/account/device/poll  {device_code} -> {"status": ...} (+ "token" once approved)
    GET    /account/device?code=...  the page where a signed-in person approves the code
    POST   /account/device           {code, decision}  approve / deny (browser form)
    POST   /account/device/sign-in   {email, code|next} email a link back to that page
    GET    /account/devices          connected add-ins/agents: spend, daily limit, revoke
    POST   /account/devices          {session_id, action=save|revoke, daily_budget}

Add-in/agent tokens carry a daily token limit (AccountStore
device_daily_budget, 100 by default; chosen on the approval page, changed
on /account/devices). Browser sessions never have one.

Why the sign-in link opens a page with a button instead of signing in on
GET: mail security scanners (Outlook Safe Links and others) fetch every
link in an email before the person clicks it. A GET that used the link up
would sign the scanner in and leave the real click with a dead link.

Requests authenticate by the session cookie (browser) or an
`Authorization: Bearer <device token>` header (CAD add-ins). The cookie is
HttpOnly, SameSite=Lax and — unless secure_cookies=False for plain-http
local runs — Secure. State-changing JSON routes require a JSON body, which
a cross-site form can't send without a CORS preflight this app never
grants.
"""
from __future__ import annotations

import html
import re
from typing import Optional
from urllib.parse import quote

from .accounts import DEAD_ACCOUNT_IDLE_S, SIGNUP_WINDOW_S, AccountStore, RateLimited, normalize_email

BUDGET_CHOICES = (25, 50, 100, 250, 1000)   # offered on the pages; None = no limit

COOKIE_NAME = "cct_session"
_EXT_KEY = "cct_accounts"
_SESSION_KEY = "cct.session"


def _default_email_body(app_name: str, link: str) -> str:
    return (
        f"Hi,\n\nUse this link to sign in to {app_name}:\n\n    {link}\n\n"
        f"It works once and expires in 15 minutes. If you didn't ask to sign in, "
        f"you can ignore this email — nobody can use it without this link.\n"
    )


def current_session() -> Optional[dict]:
    """The current request's session — {id, account_id, kind, label,
    daily_budget} — from an add-in/agent's Bearer token or the browser
    cookie; None if signed out."""
    from flask import current_app, request

    # Cached on the request, not flask.g: g belongs to the app context, which
    # outlives a request whenever one is already pushed (a job's internal
    # test_client calls, a test client used as a context manager) — so a
    # g cache could hand one request another request's session.
    if _SESSION_KEY in request.environ:
        return request.environ[_SESSION_KEY]
    accounts: AccountStore = current_app.extensions[_EXT_KEY]["accounts"]
    token = None
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        token = auth[7:].strip()
    if not token:
        token = request.cookies.get(COOKIE_NAME)
    request.environ[_SESSION_KEY] = accounts.session_info(token)
    return request.environ[_SESSION_KEY]


def current_account_id() -> Optional[str]:
    """Signed-in account for the current request, or None."""
    s = current_session()
    return s["account_id"] if s else None


def parse_budget(value) -> object:
    """A daily-limit form value: '' or 'none' -> None (no limit); a whole
    number of tokens -> int; anything else -> ValueError."""
    v = str(value or "").strip().lower()
    if v in ("", "none", "off"):
        return None
    n = int(v)
    if n < 1:
        raise ValueError("limit must be at least 1")
    return n


def _safe_next(target: Optional[str], default: str = "/") -> str:
    # Only same-site paths: blocks open redirects like //evil.com or https://…
    if not target or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return default
    return target


def home_path(path) -> str:
    """Where a sign-in with no next (or an unsafe one) goes: the account page
    while it's on (0.47.0: the site footer's "Your account"), else the site."""
    from .settings import setting
    return "/account/" if setting(path, "account_page") is True else "/"


# Where the approval page may send the person after they decide: only the
# hosted MCP gateway's sign-in callback (cct_common.mcp_oauth), which turns the
# approved device code into an OAuth code for the AI app that asked.
MCP_CALLBACK_PATH = "/mcp/oauth/callback"

# Brevo's webhook events that mean the person left (0.39.0).
BREVO_LEAVE_EVENTS = frozenset({"unsubscribed", "unsubscribe", "contact_deleted", "contactDeleted"})
BREVO_SECRET_HEADER = "X-CCT-Webhook-Secret"


def _brevo_lists(ev: dict) -> set:
    """The list ids a Brevo event names (list_id, listId, listIds, list_ids:
    a number or a list of them); empty when it names none."""
    out = set()
    for key in ("list_id", "listId", "listIds", "list_ids"):
        v = ev.get(key)
        for x in (v if isinstance(v, list) else [v]):
            try:
                out.add(int(x))
            except (TypeError, ValueError):
                pass
    return out


def _brevo_credentials(headers) -> list:
    """What a Brevo webhook may carry as the secret (0.41.0): Brevo's docs
    don't say how its "Token" (auth type bearer) arrives, so every form it can
    be set up to send counts: "Authorization: Bearer <secret>", the bare
    secret in Authorization, Basic with the secret as the password (the
    URL's user:password@), or a custom header X-CCT-Webhook-Secret."""
    import base64
    out = [headers.get(BREVO_SECRET_HEADER, "").strip()]
    auth = headers.get("Authorization", "").strip()
    if auth[:7].lower() == "bearer ":
        out.append(auth[7:].strip())
    elif auth[:6].lower() == "basic ":
        try:
            out.append(base64.b64decode(auth[6:].strip(), validate=True).decode("utf-8").partition(":")[2])
        except (ValueError, UnicodeDecodeError):
            pass
    elif auth:
        out.append(auth)
    return out                     # an empty one never matches a 16+ character secret


def _safe_then(target: Optional[str]) -> Optional[str]:
    """The approval page's return address, if it's the MCP callback; else None."""
    t = _safe_next(target)
    return t if t.startswith(MCP_CALLBACK_PATH + "?") else None


def register_account_routes(app, accounts: AccountStore, *, email_sender,
                            app_name: str = "CheapCADTools",
                            email_subject: Optional[str] = None,
                            email_body=None, secure_cookies: bool = True,
                            oauth_clients: Optional[dict] = None, oauth_http=None):
    """email_sender(to, subject, body) -> (ok, err), e.g.
    cct_common.resend_email.send. oauth_clients: {"google": (client_id,
    client_secret), "microsoft": ..., "github": ...} for OAuth sign-in
    (see cct_common.oauth); oauth_http is a requests-like session (tests)."""
    from flask import jsonify, redirect, request, Response

    app.extensions[_EXT_KEY] = {"accounts": accounts}
    tokens = accounts.tokens
    # Server-use counting (cct_common.server_use), knowing who's signed in.
    from .server_use import register_server_use
    from .shared_static import register_shared_static
    register_server_use(app, accounts, tool=app_name)
    register_shared_static(app)            # static/cct/: tokens.js and the other shared page files
    from .security_headers import register_nosniff
    register_nosniff(app)                  # 0.71.2: X-Content-Type-Options on every response
    # 0.62.0: the ?ref= cookie and {{ cct_analytics() }} for the app's pages (cct_common.measure)
    from . import measure
    analytics_app = tokens.app or app_name
    measure.register(app, tokens.path, analytics_app)
    subject = email_subject or f"Sign in to {app_name}"
    body_fn = email_body or (lambda link: _default_email_body(app_name, link))

    def _client_ip():
        # remote_addr, never the raw X-Forwarded-For header: its first entry
        # is whatever the visitor chose to send, so per-IP limits keyed on it
        # could be dodged at will. Behind a proxy, the app sets remote_addr
        # from the entries its own proxies added (werkzeug's ProxyFix).
        return request.remote_addr or None

    def _page(title: str, inner: str, status: int = 200) -> Response:
        doc = (
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<meta name='referrer' content='no-referrer'>"
            f"<title>{html.escape(title)}</title>" + measure.tag(tokens.path, analytics_app) +
            "<style>body{font-family:system-ui,sans-serif;max-width:28rem;margin:4rem auto;"
            "padding:0 1rem;line-height:1.5}button,.btn{font-size:1rem;padding:.6rem 1.4rem;"
            "cursor:pointer}.btn{display:inline-block;border:1px solid #888;border-radius:4px;"
            "color:inherit;text-decoration:none;min-width:14rem;text-align:center}"
            ".oauth{display:flex;flex-direction:column;gap:.6rem;margin:1.2rem 0}"
            ".btn-oauth{display:flex;align-items:center;justify-content:center;gap:.7rem;"
            "box-sizing:border-box;width:100%;padding:.7rem 1rem;border:1px solid #dadce0;"
            "border-radius:6px;background:#fff;color:#1f1f1f;font-weight:500;text-decoration:none;"
            "box-shadow:0 1px 2px rgba(0,0,0,.06)}.btn-oauth:hover{background:#f6f8fa;border-color:#c4c7cc}"
            ".btn-oauth svg{flex:none}.or{display:flex;align-items:center;gap:.7rem;color:#666;"
            "font-size:.9rem;margin:1.2rem 0}.or::before,.or::after{content:'';flex:1;"
            "border-top:1px solid #ddd}"
            "input[type=email]{box-sizing:border-box;width:100%;font-size:1rem;padding:.6rem .7rem;"
            "border:1px solid #c8c8c8;border-radius:6px}"
            "button{border:1px solid #0078d4;border-radius:6px;background:#0078d4;color:#fff;"
            "font-weight:500}button:hover{filter:brightness(.95)}button+button{margin-left:.5rem}"
            "button.secondary{background:#fff;color:#333;border-color:#c8c8c8}"
            ".logo{display:block;margin-bottom:1.5rem}.logo img{height:44px;width:auto}"
            "h1{font-size:1.6rem;line-height:1.25}</style></head><body>"
            # Every CCT app ships the shared logo at /static/logo.png (cct_common/static).
            "<a class='logo' href='/'><img src='/static/logo.png' alt='CheapCADTools'></a>"
            f"<h1>{html.escape(title)}</h1>{inner}</body></html>")
        r = Response(doc, status=status, mimetype="text/html")
        r.headers["Cache-Control"] = "no-store"
        r.headers["Referrer-Policy"] = "no-referrer"
        return r

    def _invite_of(nxt: str) -> Optional[str]:
        """0.80.0 (team Q11): the team invite a sign-in started from, when
        it goes on to that invite's join page."""
        m = re.match(r"^/account/team/join/([A-Za-z0-9_-]{6,64})$", nxt or "")
        return m.group(1) if m else None

    def _with_code(body: str, code: Optional[str]) -> str:
        """0.80.0 (team Q16, while teams is on): the email's 6-digit code,
        for when the link can't be used (a school's link filter, another
        device). Words mine, awaiting the owner's review."""
        if not code:
            return body
        return body + (f"\n\nOr type this code on the page where you asked for the link: {code[:3]} {code[3:]}\n"
                       "It works once, within 15 minutes.\n")

    def _email_code_form(email: str, nxt: str, note: str = "") -> str:
        return ("<form method='post' action='/account/sign-in/code'>"
                f"<input type='hidden' name='email' value='{html.escape(email, quote=True)}'>"
                f"<input type='hidden' name='next' value='{html.escape(nxt, quote=True)}'>"
                "<p><label>Or type the 6-digit code from the email<br><input name='code' inputmode='numeric' "
                "autocomplete='one-time-code' maxlength='7' style='font-size:1.2rem;padding:.4rem;width:8rem'>"
                f"</label></p>{note}<button type='submit'>Sign in</button></form>")

    def _require_account():
        acct = current_account_id()
        if not acct:
            return None, (jsonify({"error": "sign in required", "code": "SIGN_IN_REQUIRED"}), 401)
        return acct, None

    def login_link():
        data = request.get_json(silent=True)
        if data is None:
            return jsonify({"error": "JSON body required"}), 400
        try:
            email = normalize_email(data.get("email", ""))
        except ValueError:
            return jsonify({"error": "Enter a valid email address."}), 400
        try:
            nxt = _safe_next(data.get("next"), home_path(tokens.path))
            code: dict = {}
            token = accounts.create_login_link(email, ip=_client_ip(), ref=data.get("ref"),
                                               source=measure.signup_source(tokens.path, nxt,
                                                                            accounts.device_source),
                                               invite=_invite_of(nxt), code_out=code)
        except RateLimited:
            return jsonify({"error": "Too many sign-in emails requested. Try again in an hour.",
                            "code": "RATE_LIMITED"}), 429
        link = f"{request.host_url}account/login?token={token}"
        if nxt != "/":
            link += f"&next={quote(nxt, safe='/')}"
        ok, err = email_sender(email, subject, _with_code(body_fn(link), code.get("code")))
        if not ok:
            return jsonify({"error": "Couldn't send the sign-in email. Please try again."}), 502
        # Same answer whether or not the email has an account, so the
        # route can't be used to find out who's registered.
        return jsonify({"ok": True})

    def login_page():
        token = request.args.get("token", "")
        nxt = _safe_next(request.args.get("next"), home_path(tokens.path))
        if not token:       # not from an emailed link: a button here could never work
            return redirect(f"/account/sign-in?next={quote(nxt, safe='/')}", code=302)
        return _page(f"Sign in to {app_name}", (
            "<p>Press the button to finish signing in.</p>"
            "<form method='post' action='/account/login'>"
            f"<input type='hidden' name='token' value='{html.escape(token, quote=True)}'>"
            f"<input type='hidden' name='next' value='{html.escape(nxt, quote=True)}'>"
            "<button type='submit'>Sign in</button></form>"))

    def login_submit():
        account_id = accounts.redeem_login_link(request.form.get("token", ""),
                                                ip=_client_ip())
        if not account_id:
            return _page("Link expired", (
                "<p>This sign-in link has expired or was already used. "
                "Links work once and last 15 minutes.</p>"
                "<p><a href='/'>Request a new one</a></p>"), status=400)
        return _finish_sign_in(account_id, request.form.get("next"), method="email")

    # ── Directory reviewers' sign-in ──────────────────────────────────────
    # Anthropic's and OpenAI's directory reviewers need a test account they
    # can enter without our emailed links. A secret link signs into one
    # account: /account/review?key=<REVIEW_LOGIN_KEY>. It exists only while
    # REVIEW_LOGIN_EMAIL and REVIEW_LOGIN_KEY (32+ characters) are set; unset
    # either to shut it. Linked from nowhere; any wrong key is a plain 404.
    import hmac
    import os
    review_email = (os.environ.get("REVIEW_LOGIN_EMAIL") or "").strip()
    review_key = os.environ.get("REVIEW_LOGIN_KEY") or ""
    review_on = bool(review_email) and len(review_key) >= 32

    def _review_ok(key: str) -> bool:
        return review_on and hmac.compare_digest(key.encode(), review_key.encode())

    def review_page():
        key = request.args.get("key", "")
        if not _review_ok(key):
            return _page("Not found", "<p>That page isn't here.</p>", status=404)
        nxt = _safe_next(request.args.get("next"))
        # A button, not a sign-in on GET: link previews and prefetchers mustn't sign in.
        return _page(f"Sign in to {app_name}", (
            "<p>This is the test account for directory reviewers.</p>"
            "<form method='post' action='/account/review'>"
            f"<input type='hidden' name='key' value='{html.escape(key, quote=True)}'>"
            f"<input type='hidden' name='next' value='{html.escape(nxt, quote=True)}'>"
            "<button type='submit'>Sign in to the test account</button></form>"))

    def review_submit():
        if not _review_ok(request.form.get("key", "")):
            return _page("Not found", "<p>That page isn't here.</p>", status=404)
        account_id = tokens.get_or_create_account(normalize_email(review_email), signup_grant=0)
        return _finish_sign_in(account_id, request.form.get("next"))

    # The same account by email and password, for a review form that wants
    # a login rather than a link (OpenAI's): /account/review-login, with
    # REVIEW_LOGIN_EMAIL and REVIEW_LOGIN_KEY as the password. A 404 while off.
    def _review_login_form(nxt: str, error: str = "", status: int = 200) -> Response:
        return _page(f"Sign in to {app_name}", (
            "<p>The test account for directory reviewers.</p>"
            + (f"<p><strong>{html.escape(error)}</strong></p>" if error else "")
            + "<form method='post' action='/account/review-login'>"
            f"<input type='hidden' name='next' value='{html.escape(nxt, quote=True)}'>"
            "<p><label>Email<br><input type='email' name='email' autocomplete='username' required></label></p>"
            "<p><label>Password<br><input type='password' name='password' "
            "autocomplete='current-password' required></label></p>"
            "<button type='submit'>Sign in</button></form>"), status=status)

    def review_login_page():
        if not review_on:
            return _page("Not found", "<p>That page isn't here.</p>", status=404)
        return _review_login_form(_safe_next(request.args.get("next")))

    def review_login_submit():
        if not review_on:
            return _page("Not found", "<p>That page isn't here.</p>", status=404)
        email_ok = request.form.get("email", "").strip().lower() == review_email.lower()
        if not (_review_ok(request.form.get("password", "")) and email_ok):
            return _review_login_form(_safe_next(request.form.get("next")),
                                      "Wrong email or password.", status=403)
        account_id = tokens.get_or_create_account(normalize_email(review_email), signup_grant=0)
        return _finish_sign_in(account_id, request.form.get("next"))

    def _oauth_buttons(nxt: str, safe: str = "/") -> str:
        """'Continue with Google / GitHub …' with each one's logo, for the
        providers this app has set up; empty if none. Back to `nxt` after."""
        from .oauth import ICONS, PROVIDERS
        enc = html.escape(quote(nxt, safe=safe), quote=True)
        links = "".join(
            f"<a class='btn-oauth' href='/account/oauth/{p}/start?next={enc}'>{ICONS[p]}"
            f"<span>Continue with {html.escape(PROVIDERS[p]['label'])}</span></a>"
            for p in app.extensions[_EXT_KEY].get("oauth_providers") or [])
        return f"<div class='oauth'>{links}</div>" if links else ""

    def sign_in_page():
        """For pages outside the tool (the admin dashboard, a bookmarked
        link) that need a signed-in visitor; the tool itself signs in from
        its own dialog."""
        nxt = _safe_next(request.args.get("next"), home_path(tokens.path))
        # The owner's note (2026-11-01), signed out and signed in, only until
        # the account page is on: it goes when account_page does, with no
        # second change.
        from .settings import setting
        soon = ("" if setting(tokens.path, "account_page") is True else
                "<p style='font-size:.9rem;color:#666;margin-top:1.2rem'>Coming soon to your account: "
                "personalized settings, download history and more.</p>")
        acct = current_account_id()
        if acct:
            return _page("Signed in", (
                f"<p>You're signed in as <strong>{html.escape(tokens.account_email(acct) or '')}"
                "</strong>.</p>"
                f"<p><a href='{html.escape(nxt, quote=True)}'>Continue</a></p>"
                "<p><button class='secondary' type='button' onclick=\"fetch('/api/account/logout',{method:'POST'})"
                ".then(()=>location.reload())\">Sign in with a different account</button></p>" + soon))
        buttons = _oauth_buttons(nxt)
        return _page(f"Sign in to {app_name}", (
            buttons + ("<div class='or'>or</div>" if buttons else "")
            + "<form method='post' action='/account/sign-in'>"
            f"<input type='hidden' name='next' value='{html.escape(nxt, quote=True)}'>"
            "<p><input type='email' name='email' placeholder='you@example.com' required "
            "style='font-size:1rem;padding:.4rem;width:100%'></p>"
            "<button type='submit'>Email me a sign-in link</button></form>" + soon))

    def sign_in_submit():
        nxt = _safe_next(request.form.get("next"), home_path(tokens.path))
        try:
            email = normalize_email(request.form.get("email", ""))
        except ValueError:
            return _page(f"Sign in to {app_name}", "<p>Enter a valid email address.</p>", 400)
        code: dict = {}
        try:
            token = accounts.create_login_link(email, ip=_client_ip(),
                                               source=measure.signup_source(tokens.path, nxt,
                                                                            accounts.device_source),
                                               invite=_invite_of(nxt), code_out=code)
        except RateLimited:
            return _page(f"Sign in to {app_name}",
                         "<p>Too many sign-in emails requested. Try again in an hour.</p>", 429)
        link = f"{request.host_url}account/login?token={token}&next={quote(nxt, safe='/')}"
        ok, _ = email_sender(email, subject, _with_code(body_fn(link), code.get("code")))
        if not ok:
            return _page(f"Sign in to {app_name}",
                         "<p>Couldn't send the sign-in email. Please try again.</p>", 502)
        return _page("Check your inbox", (
            f"<p>We sent a sign-in link to {html.escape(email)}. It works once, within 15 "
            "minutes, and brings you back here. Check your junk folder if it isn't there.</p>"
            + (_email_code_form(email, nxt) if code.get("code") else "")))

    def sign_in_code():
        """0.80.0 (team Q16): the emailed code typed instead of the link."""
        nxt = _safe_next(request.form.get("next"), home_path(tokens.path))
        email = request.form.get("email", "")
        account_id = accounts.redeem_login_code(email, request.form.get("code", ""), ip=_client_ip())
        if not account_id:
            return _page("Check your inbox", "<p>That code didn't work. Check it, or use the link in the "
                         "email. After 5 wrong codes, ask for a new email.</p>" + _email_code_form(email, nxt), 400)
        return _finish_sign_in(account_id, nxt, method="email")

    def _newsletter_on() -> bool:
        from .settings import setting
        return setting(tokens.path, "newsletter_opt_in") is True

    def _news_app() -> str:
        return tokens.app or "site"

    def _finish_sign_in(account_id: str, nxt: Optional[str], method: Optional[str] = None):
        """Start a browser session and go on to `nxt` — shared by the email
        link and OAuth. A new account gets a welcome page first, once: with
        the newsletter checkbox while newsletter_opt_in is on (0.36.0), and
        saying why when it was made without its free tokens (the per-network
        daily limit). method ("email", "google", ...): the page then sends
        GA4's sign_up or login while the tag is on (0.62.0); none for the
        reviewers' test account."""
        nxt = _safe_next(nxt, home_path(tokens.path))
        # Only the browser's name ("Chrome on Windows"), never the raw user agent:
        # what the privacy policy says a session keeps (0.38.1).
        from .account_page import browser_name
        session = accounts.create_session(account_id, kind="web",
                                          label=browser_name(request.user_agent.string))
        new = accounts.take_welcome(account_id)
        withheld = accounts.take_signup_notice(account_id)
        no_grant = ("<p>New accounts usually start with free tokens, but this network has "
                    "already had its free tokens for today, so this account starts with none. "
                    "You can buy tokens whenever you need them.</p>") if withheld else ""
        if new and _newsletter_on():
            from .newsletter import LABEL_VERSION, LABELS
            r = _page("You're signed in", (
                "<p>Welcome! Your account is ready.</p>" + no_grant
                + "<form method='post' action='/account/welcome'>"
                f"<input type='hidden' name='next' value='{html.escape(nxt, quote=True)}'>"
                f"<input type='hidden' name='label_version' value='{LABEL_VERSION}'>"
                "<p><label style='display:flex;gap:.6rem;align-items:flex-start'>"
                "<input type='checkbox' name='newsletter' value='1' style='margin-top:.35rem'>"
                f"<span>{html.escape(LABELS[LABEL_VERSION])}</span></label></p>"
                "<button type='submit'>Continue</button></form>"))
        elif withheld:
            r = _page("You're signed in", (
                "<p>Welcome! Your account is ready.</p>" + no_grant
                + f"<p><a href='{html.escape(nxt, quote=True)}'>Continue</a></p>"))
        else:
            r = redirect(nxt, code=303)
        r.set_cookie(COOKIE_NAME, session, max_age=30 * 24 * 3600, httponly=True,
                     secure=secure_cookies, samesite="Lax", path="/")
        if method:
            measure.queue_event(tokens.path, r, "sign_up" if new else "login", {"method": method})
        return r

    def welcome_submit():
        """The welcome page's Continue: keep a ticked box (source signup), then
        on to `next`. Unticked keeps nothing: no row is not subscribed."""
        nxt = _safe_next(request.form.get("next"), home_path(tokens.path))
        acct = current_account_id()
        if acct and request.form.get("newsletter") == "1" and _newsletter_on():
            from .newsletter import Newsletter, label_version
            # An account older than a day didn't come from its welcome page.
            made = tokens.account_created_at(acct) or 0
            source = "signup" if accounts._clock() - made <= SIGNUP_WINDOW_S else "account"
            Newsletter(tokens.path, clock=accounts._clock).record(
                acct, True, app=_news_app(), source=source,
                label_version=label_version(request.form.get("label_version")))
        return redirect(nxt, code=303)

    def newsletter_save():
        """The token dialog's checkbox: {subscribed, label_version}. 404 while
        newsletter_opt_in is off."""
        if not _newsletter_on():
            return jsonify({"error": "not found"}), 404
        acct, err = _require_account()
        if err:
            return err
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not isinstance(data.get("subscribed"), bool):
            return jsonify({"error": "Send {subscribed: true or false}."}), 400
        from .newsletter import Newsletter, label_version
        state = Newsletter(tokens.path, clock=accounts._clock).record(
            acct, data["subscribed"], app=_news_app(), source="account",
            label_version=label_version(data.get("label_version")))
        return jsonify(state)

    def brevo_webhook():
        """Brevo's unsubscribe link (and a contact deleted in Brevo): the
        account leaves the newsletter here too, and the contact is deleted.
        Acts whether or not newsletter_opt_in is still on (a promise kept).
        Only with the secret Brevo was given (BREVO_WEBHOOK_SECRET)."""
        import os
        secret = os.environ.get("BREVO_WEBHOOK_SECRET") or ""
        if len(secret) < 16 or not any(hmac.compare_digest(g.encode(), secret.encode())
                                       for g in _brevo_credentials(request.headers)):
            # The header names only, never their values: which form Brevo used.
            from flask import current_app
            current_app.logger.warning("Brevo webhook refused (secret %s); headers: %s",
                                       "set" if len(secret) >= 16 else "missing",
                                       ", ".join(sorted(request.headers.keys())))
            return jsonify({"error": "not found"}), 404
        body = request.get_json(silent=True)
        events = body if isinstance(body, list) else [body] if isinstance(body, dict) else []
        from .newsletter import Newsletter
        from .newsletter_sync import enqueue, kick
        news = Newsletter(tokens.path, clock=accounts._clock)
        from .settings import setting
        ours = setting(tokens.path, "newsletter_list_id")
        for ev in events:
            if not isinstance(ev, dict) or ev.get("event") not in BREVO_LEAVE_EVENTS:
                continue
            # One Brevo account, two lists (the real one and the test one): an
            # event for another list is that environment's (0.41.0). One with no
            # list (a contact deleted, a global unsubscribe) is everyone's.
            lists = _brevo_lists(ev)
            if lists and ours is not None and int(ours) not in lists:
                continue
            try:
                email = normalize_email(ev.get("email") or "")
            except ValueError:
                continue
            acct = tokens.account_by_email(email)
            from .newsletter import site_key
            if acct and news.state(acct)["subscribed"]:
                news.record(acct, False, app="brevo", source="brevo")     # queues the delete
            elif not acct and news.state(site_key(email))["subscribed"]:  # the website's box (0.67.0)
                news.record(site_key(email), False, app="brevo", source="brevo")
            elif ev.get("event") not in ("contact_deleted", "contactDeleted"):
                with news._write() as db:                                  # not ours: delete it all the same
                    enqueue(db, acct or "", email, "delete", accounts._clock())
                kick(tokens.path, clock=accounts._clock)
            if not acct:                       # no account: the address and its rows go (privacy policy)
                from .newsletter_site import forget
                with news._write() as db:
                    forget(db, email)
        return jsonify({"ok": True})

    def printer_save():
        """The account page's printer settings. 404 while printer_settings is off."""
        from .settings import setting
        if setting(tokens.path, "printer_settings") is not True:
            return jsonify({"error": "not found"}), 404
        acct, err = _require_account()
        if err:
            return err
        from .printer_settings import PrinterSettings, PrinterSettingsError
        try:
            return jsonify(PrinterSettings(tokens.path, clock=accounts._clock).set(acct, request.get_json(silent=True)))
        except PrinterSettingsError as e:
            return jsonify({"error": str(e)}), 400

    def save_to_save():
        """"Save my designs to", one for every tool (0.94.0). 404 while save_to is off."""
        from .settings import setting
        if setting(tokens.path, "save_to") is not True:
            return jsonify({"error": "not found"}), 404
        acct, err = _require_account()
        if err:
            return err
        from .save_to import SaveTo, SaveToError
        try:
            return jsonify({"save_to": SaveTo(tokens.path, clock=accounts._clock).set(acct, request.get_json(silent=True))})
        except SaveToError as e:
            return jsonify({"error": str(e)}), 400

    def logout():
        token = request.cookies.get(COOKIE_NAME)
        if token:
            accounts.revoke_session(token)
        r = jsonify({"ok": True})
        r.delete_cookie(COOKIE_NAME, path="/")
        return r

    def _buy_url() -> str:
        """The buy page: as the app attached it (Charges.attach), else the buy_url setting."""
        given = app.extensions[_EXT_KEY].get("buy_url")
        if given is not None:
            return given
        from .settings import setting
        return setting(tokens.path, "buy_url")

    # ── the offer: what a new account gets and what things cost (0.28.0) ──
    def offer():
        """Public: the signup grant, tier prices, packs per provider and
        tokens per dollar, from the business settings (cct_common.settings).
        The apps' pages and the site's build read it."""
        from .settings import offer as current_offer
        from .tokens import FORMAT_TIER, TOKEN_PRICE_CENTS
        body = current_offer(tokens.path, cents_per_token=TOKEN_PRICE_CENTS, format_tier=FORMAT_TIER)
        body["buy_url"] = _buy_url()
        r = jsonify(body)
        r.headers["Cache-Control"] = "public, max-age=60"
        return r

    def account_info():
        acct, err = _require_account()
        if err:
            return err
        cookie = request.cookies.get(COOKIE_NAME)
        current = accounts.session_id(cookie) if cookie else None
        sessions = accounts.list_sessions(acct)
        for s in sessions:
            s["current"] = s["id"] == current
        # When tokens go (accounts.py, inactivity): all of them, when the
        # account closes after 5 years without a sign-in — counted from the
        # last sign-in, so each sign-in pushes it out. Free tokens are shown
        # apart because they can't be refunded.
        last = accounts.last_sign_in(acct)
        free = tokens.free_remaining(acct)
        from flask import current_app
        from .settings import setting
        extra = {"saved_designs": True} if setting(tokens.path, "saved_designs") is True else {}
        if setting(tokens.path, "account_page") is True:
            extra["account_page"] = True      # 0.38.0: the token dialog links /account/
        if setting(tokens.path, "printer_settings") is True:
            from .printer_settings import PrinterSettings
            extra["printer"] = PrinterSettings(tokens.path).get(acct)    # 0.41.0: tokens.js hands it to the app
        if setting(tokens.path, "save_to") is True:      # 0.94.0: where this account's designs are saved
            from .save_to import SaveTo, effective
            extra["save_to"] = effective(True, SaveTo(tokens.path).get(acct))
        if setting(tokens.path, "rewards") is True:     # 0.51.0: the dialog's rewards lines (step 6)
            from .rewards import progress_lines, state
            since = tokens.paid_first_since()
            with tokens._read() as db:
                lines = progress_lines(state(db, tokens, acct, since)) if since is not None else []
            extra["rewards"] = {"lines": lines}
        if setting(tokens.path, "teams") is True:     # 0.77.0: the team pool that pays, for a member
            from .team_pages import team_summary
            team = team_summary(tokens, acct, accounts._clock)
            if team is not None:
                extra["team"] = team
        if _newsletter_on():                  # 0.36.0: the token dialog's checkbox
            from .newsletter import LABEL_VERSION, LABELS, Newsletter
            extra["newsletter"] = dict(Newsletter(tokens.path, clock=accounts._clock).state(acct),
                                       label=LABELS[LABEL_VERSION], label_version=LABEL_VERSION)
        return jsonify({
            **extra,                          # 0.34.0: My designs, Save, the thumbnail (tokens.js)
            "email": tokens.account_email(acct),
            "balance": tokens.balance(acct),
            "free": free,
            "purchased": tokens.purchased_remaining(acct),
            "last_sign_in": last,
            "account_expires": last + DEAD_ACCOUNT_IDLE_S,
            "buy_url": _buy_url(),
            "identities": accounts.identities(acct),
            "sessions": sessions,
        })

    def account_history():
        acct, err = _require_account()
        if err:
            return err
        try:
            limit = max(1, min(200, int(request.args.get("limit", 50))))
        except ValueError:
            limit = 50
        rows = tokens.history(acct, limit=limit)
        return jsonify([{k: r[k] for k in ("id", "ts", "kind", "amount", "tier", "fmt", "detail")}
                        for r in rows])

    def revoke(session_id: int):
        acct, err = _require_account()
        if err:
            return err
        if not accounts.revoke_session_id(acct, session_id):
            return jsonify({"error": "no such session"}), 404
        return jsonify({"ok": True})

    def delete_account():
        acct, err = _require_account()
        if err:
            return err
        data = request.get_json(silent=True) or {}
        if (data.get("confirm_email") or "").strip().lower() != tokens.account_email(acct):
            return jsonify({"error": "Type your account email to confirm."}), 400
        from .teams import LAST_ADMIN_DELETE, TeamStore       # 0.77.0
        teams = TeamStore(tokens.path, clock=accounts._clock)
        if teams.on() and teams.last_admin(acct):
            return jsonify({"error": LAST_ADMIN_DELETE, "code": "LAST_TEAM_ADMIN"}), 409
        accounts.delete_account(acct)
        request.environ[_SESSION_KEY] = None
        r = jsonify({"ok": True})
        r.delete_cookie(COOKIE_NAME, path="/")
        # 0.62.6 (the owner, 2026-11-14): the first link that brought them
        # (cct_common.measure's cct_src) goes with the account too
        r.delete_cookie(measure.COOKIE, path="/")
        return r

    # ── CAD add-in sign-in (device code) ──────────────────────────────────

    def device_start():
        data = request.get_json(silent=True) or {}
        try:
            d = accounts.start_device_login(label=str(data.get("label") or ""), ip=_client_ip(),
                                            surface=data.get("surface"), client=data.get("client"))
        except RateLimited:
            return jsonify({"error": "Too many sign-in attempts. Try again in an hour.",
                            "code": "RATE_LIMITED"}), 429
        page = f"{request.host_url}account/device"
        return jsonify(dict(d, verify_url=page,
                            verify_url_complete=f"{page}?code={quote(d['user_code'])}"))

    def device_poll():
        data = request.get_json(silent=True) or {}
        status, token = accounts.poll_device(str(data.get("device_code") or ""))
        if status == "invalid":
            return jsonify({"status": status, "error": "unknown or already used code"}), 400
        body = {"status": status}
        if token:
            body["token"] = token
        return jsonify(body)

    def _device_page(title, inner, status=200, ai=False):
        warn = ("Only approve if you just chose to connect CheapCADTools from your own AI app."
                if ai else "Only approve a code you just saw in your own CAD add-in.")
        return _page(title, inner + f"<p style='color:#666;font-size:.9rem'>{warn} "
                     "Never approve a request someone sent you.</p>", status)

    def _then_field(then):
        return (f"<input type='hidden' name='then' value='{html.escape(then, quote=True)}'>"
                if then else "")

    def _code_form(value="", then=None):
        return ("<form method='get' action='/account/device'>"
                "<p><label>Code shown in your add-in<br>"
                f"<input name='code' value='{html.escape(value, quote=True)}' autocomplete='off' "
                "style='font:1.2rem monospace;letter-spacing:.1em;padding:.4rem;margin-top:.3rem'>"
                f"</label></p>{_then_field(then)}<button type='submit'>Continue</button></form>")

    def device_page():
        code = accounts.normalize_user_code(request.args.get("code", ""))
        # An AI app connecting through the hosted MCP gateway (cct_common.mcp_oauth)
        # comes here with then=<its callback>: the same approval, then back to it.
        then = _safe_then(request.args.get("then"))
        what = "an AI app" if then else "your CAD add-in"
        heading = "Connect an AI app" if then else "Connect a CAD add-in"
        acct = current_account_id()
        if not acct:
            # Google / GitHub … come back to this very page (code and then kept).
            buttons = _oauth_buttons(request.full_path, safe="")
            return _device_page(f"Sign in to {app_name}", (
                f"<p>To connect {what}, sign in first.</p>"
                + (buttons + "<div class='or'>or get an email link</div>" if buttons else
                   "<p>We'll email you a link that brings you back here.</p>")
                + "<form method='post' action='/account/device/sign-in'>"
                f"<input type='hidden' name='code' value='{html.escape(code, quote=True)}'>"
                f"{_then_field(then)}"
                "<p><input type='email' name='email' placeholder='you@example.com' required "
                "style='font-size:1rem;padding:.4rem;width:100%'></p>"
                "<button type='submit'>Email me a link</button></form>"), ai=bool(then))
        req = accounts.device_request(code) if code else None
        if not req:
            msg = "<p>That code isn't recognised. Check it and try again.</p>" if code else ""
            return _device_page(heading, msg + _code_form(code, then), ai=bool(then))
        if req["state"] != "pending":
            if then and req["state"] in ("approved", "denied"):
                return redirect(then, code=303)          # the callback finishes it
            again = "Start connecting again in your AI app." if then else "Start sign-in again in the add-in."
            text = {"approved": "This add-in is already connected. You can close this page and go back to your "
                                "CAD program.",                     # 0.85.0, the owner's "ok"
                    "denied": "This request was denied.",
                    "expired": f"This code has expired. {again}"}[req["state"]]
            return _device_page(heading, f"<p>{text}</p>", ai=bool(then))
        limit_for = "this AI app" if then else "this add-in"
        return _device_page(heading, (
            f"<p>Allow <strong>{html.escape(req['label'])}</strong> to use your account "
            f"({html.escape(tokens.account_email(acct) or '')})?</p>"
            + ("" if then else
               f"<p style='font:1.4rem monospace;letter-spacing:.12em'>{html.escape(code)}</p>")
            + "<form method='post' action='/account/device'>"
            f"<input type='hidden' name='code' value='{html.escape(code, quote=True)}'>"
            f"{_then_field(then)}"
            f"<p><label>Daily limit for {limit_for}<br>"
            f"{_budget_select(accounts.device_daily_budget)}</label><br>"
            "<span style='color:#666;font-size:.9rem'>It stops at this many tokens in any "
            "24 hours and we email you. Change it any time on "
            "<a href='/account/devices'>your connected add-ins page</a>.</span></p>"
            "<p style='display:flex;gap:.6rem'>"
            "<button type='submit' name='decision' value='approve'>Approve</button>"
            "<button class='secondary' type='submit' name='decision' value='deny'>Deny</button></p></form>"),
            ai=bool(then))

    def device_decide():
        acct = current_account_id()
        if not acct:
            return redirect("/account/device", code=303)
        code = request.form.get("code", "")
        approve = request.form.get("decision") == "approve"
        extra = {}
        if approve and "daily_budget" in request.form:
            try:
                extra["daily_budget"] = parse_budget(request.form["daily_budget"])
            except ValueError:
                return _device_page("Connect a CAD add-in",
                                    "<p>Choose a daily limit from the list.</p>", status=400)
        then = _safe_then(request.form.get("then"))
        if not accounts.decide_device(code, acct, approve=approve, **extra):
            return _device_page("Connect a CAD add-in",
                                "<p>This code has expired or was already used. "
                                "Start sign-in again in the add-in.</p>", status=400, ai=bool(then))
        if then:
            return redirect(then, code=303)              # back to the AI app, approved or not
        if approve:
            return _device_page("Add-in connected",
                                "<p>Done — go back to your CAD program; it will finish signing in "
                                "by itself. You can close this tab.</p>")
        return _device_page("Request denied", "<p>The add-in was not connected.</p>")

    def device_sign_in():
        code = accounts.normalize_user_code(request.form.get("code", ""))
        back = _safe_next(request.form.get("next"))
        try:
            email = normalize_email(request.form.get("email", ""))
        except ValueError:
            return _device_page(f"Sign in to {app_name}", "<p>Enter a valid email address.</p>", 400)
        try:
            token = accounts.create_login_link(email, ip=_client_ip())
        except RateLimited:
            return _device_page(f"Sign in to {app_name}",
                                "<p>Too many sign-in emails requested. Try again in an hour.</p>", 429)
        then = _safe_then(request.form.get("then"))
        nxt = back if back != "/" else "/account/device" + (f"?code={code}" if code else "")
        if then and back == "/":
            nxt += ("&" if "?" in nxt else "?") + "then=" + quote(then, safe="")
        link = f"{request.host_url}account/login?token={token}&next={quote(nxt, safe='/')}"
        ok, _ = email_sender(email, subject, body_fn(link))
        if not ok:
            return _device_page(f"Sign in to {app_name}",
                                "<p>Couldn't send the sign-in email. Please try again.</p>", 502)
        return _device_page("Check your inbox", (
            f"<p>We sent a sign-in link to {html.escape(email)}. It brings you back here to "
            "approve the add-in. The link works once and expires in 15 minutes.</p>"))

    def _budget_select(current, name="daily_budget"):
        opts = list(BUDGET_CHOICES)
        if current is not None and current not in opts:
            opts = sorted(opts + [current])
        html_opts = "".join(
            f"<option value='{n}'{' selected' if n == current else ''}>{n} tokens a day</option>"
            for n in opts)
        html_opts += f"<option value='none'{' selected' if current is None else ''}>No limit</option>"
        return f"<select name='{name}' style='font-size:1rem;padding:.3rem'>{html_opts}</select>"

    def devices_page(notice=""):
        acct = current_account_id()
        if not acct:
            return _page(f"Sign in to {app_name}", (
                "<p>Sign in to see the add-ins and agents connected to your account. We'll email "
                "you a link that brings you back here.</p>"
                "<form method='post' action='/account/device/sign-in'>"
                "<input type='hidden' name='next' value='/account/devices'>"
                "<p><input type='email' name='email' placeholder='you@example.com' required "
                "style='font-size:1rem;padding:.4rem;width:100%'></p>"
                "<button type='submit'>Email me a link</button></form>"))
        rows = [s for s in accounts.list_sessions(acct) if s["kind"] == "device"]
        if not rows:
            body = "<p>No add-ins or agents are connected.</p>"
        else:
            body = ""
            for s in rows:
                limit = s["daily_budget"]
                body += (
                    "<form method='post' action='/account/devices' "
                    "style='border-top:1px solid #ddd;padding:.8rem 0'>"
                    f"<strong>{html.escape(s['label'] or 'Add-in')}</strong><br>"
                    f"<span style='color:#666'>Spent in the last 24 hours: {s['spent_24h']} "
                    f"token{'s' if s['spent_24h'] != 1 else ''}"
                    + (f" of {limit}" if limit is not None else "") + "</span>"
                    f"<input type='hidden' name='session_id' value='{s['id']}'>"
                    f"<p><label>Daily limit {_budget_select(limit)}</label></p>"
                    "<p style='display:flex;gap:.6rem'>"
                    "<button type='submit' name='action' value='save'>Save</button>"
                    "<button class='secondary' type='submit' name='action' value='revoke'>Disconnect</button></p></form>")
        return _page("Connected add-ins", (notice + body + (
            "<p style='color:#666;font-size:.9rem'>A limit stops an add-in or agent once it has "
            "spent that many tokens in any 24 hours, and emails you. It doesn't affect downloads "
            "you make in the browser.</p>")))

    def devices_update():
        acct = current_account_id()
        if not acct:
            return redirect("/account/devices", code=303)
        try:
            sid = int(request.form.get("session_id", ""))
        except ValueError:
            return devices_page("<p style='color:#b00020'>Unknown add-in.</p>"), 400
        if request.form.get("action") == "revoke":
            ok = accounts.revoke_session_id(acct, sid)
            return devices_page("<p>Disconnected.</p>" if ok
                                else "<p style='color:#b00020'>Unknown add-in.</p>")
        try:
            budget = parse_budget(request.form.get("daily_budget"))
        except ValueError:
            return devices_page("<p style='color:#b00020'>Choose a daily limit.</p>")
        ok = accounts.set_session_budget(acct, sid, budget)
        return devices_page("<p>Saved.</p>" if ok else "<p style='color:#b00020'>Unknown add-in.</p>")

    app.add_url_rule("/account/devices", view_func=devices_page, methods=["GET"])
    app.add_url_rule("/account/devices", endpoint="account_devices_update",
                     view_func=devices_update, methods=["POST"])
    app.add_url_rule("/api/account/device/start", view_func=device_start, methods=["POST"])
    app.add_url_rule("/api/account/device/poll", view_func=device_poll, methods=["POST"])
    app.add_url_rule("/account/device", view_func=device_page, methods=["GET"])
    app.add_url_rule("/account/device", endpoint="account_device_decide",
                     view_func=device_decide, methods=["POST"])
    app.add_url_rule("/account/device/sign-in", view_func=device_sign_in, methods=["POST"])
    from .e2e_signin import register_e2e_route     # 0.89.0: -test services only, while CCT_E2E_KEY is set
    register_e2e_route(app, accounts, _client_ip)
    app.add_url_rule("/account/review", view_func=review_page, methods=["GET"])
    app.add_url_rule("/account/review", endpoint="account_review_submit",
                     view_func=review_submit, methods=["POST"])
    app.add_url_rule("/account/review-login", view_func=review_login_page, methods=["GET"])
    app.add_url_rule("/account/review-login", endpoint="account_review_login_submit",
                     view_func=review_login_submit, methods=["POST"])
    app.add_url_rule("/account/sign-in", view_func=sign_in_page, methods=["GET"])
    app.add_url_rule("/account/sign-in/code", view_func=sign_in_code, methods=["POST"])       # 0.80.0
    app.add_url_rule("/account/sign-in", endpoint="account_sign_in_submit",
                     view_func=sign_in_submit, methods=["POST"])
    app.add_url_rule("/api/account/login-link", view_func=login_link, methods=["POST"])
    app.add_url_rule("/account/login", view_func=login_page, methods=["GET"])
    app.add_url_rule("/account/login", endpoint="account_login_submit",
                     view_func=login_submit, methods=["POST"])
    app.add_url_rule("/api/account/logout", view_func=logout, methods=["POST"])
    app.add_url_rule("/api/account", view_func=account_info, methods=["GET"])
    app.add_url_rule("/api/offer", view_func=offer, methods=["GET"])
    app.add_url_rule("/api/account/history", view_func=account_history, methods=["GET"])
    app.add_url_rule("/api/account/sessions/<int:session_id>", view_func=revoke, methods=["DELETE"])
    app.add_url_rule("/api/account/delete", view_func=delete_account, methods=["POST"])
    app.add_url_rule("/api/account/newsletter", view_func=newsletter_save, methods=["POST"])
    from .account_page import register_account_page
    register_account_page(app, accounts, buy_url=_buy_url, email_sender=email_sender)
    from .author_questions import register_author_questions
    register_author_questions(app, accounts, email_sender=email_sender)     # 0.72.0, behind author_questions
    from .projects import register_projects
    register_projects(app, accounts)                   # 0.46.0, behind the projects setting
    from .team_pages import register_team_pages
    register_team_pages(app, accounts, email_sender=email_sender)   # 0.77.0, behind the teams setting
    from .share_links import noindex
    noindex(app)                                       # 0.46.1: shared views stay out of search engines
    app.add_url_rule("/account/welcome", view_func=welcome_submit, methods=["POST"])
    app.add_url_rule("/api/newsletter/brevo-webhook", view_func=brevo_webhook, methods=["POST"])
    from .newsletter_site import register_site_routes             # 0.67.0: the website's box
    register_site_routes(app, accounts, email_sender=email_sender, page=_page, client_ip=_client_ip,
                         opt_in_on=_newsletter_on)
    app.add_url_rule("/api/account/printer", view_func=printer_save, methods=["POST"])
    app.add_url_rule("/api/account/save_to", view_func=save_to_save, methods=["POST"])

    def _newsletter_drain():
        # Every app's waiting newsletter jobs, from the one process with the key
        # (0.41.0), riding along with a request that uses the database (0.92.0).
        from .newsletter_sync import maybe_kick
        maybe_kick(tokens.path)

    from . import ride_along
    ride_along.sweep(app, tokens.path, _newsletter_drain, every=0)   # maybe_kick keeps its own pace

    from .oauth import register_oauth_routes
    app.extensions[_EXT_KEY]["oauth_providers"] = register_oauth_routes(
        app, accounts, clients=oauth_clients or {}, finish=_finish_sign_in, page=_page,
        client_ip=_client_ip, secure_cookies=secure_cookies, http=oauth_http,
        clock=accounts._clock)
