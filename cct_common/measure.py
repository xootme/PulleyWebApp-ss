"""
measure.py — where sign-ups, downloads and purchases come from, and the GA4
tag in the apps (0.62.0). The owner's "Measure first" (2026-11-11, typed in
CCT_Business's tab; Controller campaign 2026-11-11-measure-first): "Ship the
GA tag in the apps and record where signups come from (F1)" and
"CCTCommon records surface and client on downloads, signups and purchases,
along with the ?ref= work already queued".

Both halves are business settings, off until the privacy text covers them
(CCT_WebSite's gate: the policy of Nov 8 says the tools have no analytics):

source_capture
  - A `?ref=` on any page an app serves (the website's links carry the
    placement: site-header, product-cta, ...) is kept in the first-party
    cookie COOKIE ("cct_src") for COOKIE_DAYS (30) days: the first one,
    not replaced by a later ?ref= while it lasts. Its value is a query
    string, `ref=<placement>&src=<outside site>`. HttpOnly, SameSite=Lax,
    Secure on https.
  - The outside site (0.75.0; the owner's "2 approve", 2026-11-15; the
    names agreed with CCT_WebSite): the website's site.js keeps where a
    visitor came from in its own cookie LAND_COOKIE ("cct_land",
    `src=<utm_source or the referring site's host without www.>`, first
    touch, 30 days; not HttpOnly). An app page that sets cct_src copies it
    there as `src=`, and sets cct_src for it alone when the page has no
    ?ref=, so the server's own cookie keeps it from then on. A new account
    records it as signup_src. The apps never write cct_land.
  - A new account records signup_ref (the cookie's ref when the sign-in
    was asked for), signup_src (its outside site, 0.75.0), signup_surface
    and signup_client: "page", or, for a
    sign-in made to approve a device sign-in (/account/device), that
    sign-in's: "mcp" with the AI app for the hosted MCP's connectors
    (claude, chatgpt, ...) and the local MCP ("mcp-other"), "device" for
    any other device token. /mcp sets no cookie, so those have no ref.
  - Every spend, download and refund row records surface and client from
    the session that made it ("page" for a browser); every order its
    surface and ref.
  - Device sign-ins and sessions always keep their surface and client (a
    label's reading, never more about the person): the rows above copy it
    from there once source_capture is on.

analytics_tag
  - tag(path, app) is the GA4 snippet (TAG_ID, the website's own tag) for
    a page's <head>: every app's page includes it (`{{ cct_analytics() }}`,
    a Jinja global register_account_routes adds) and cct_common's own
    account, sign-in and buy pages carry it; the admin pages never do.
  - It loads on (www.)cheapcadtools.com only, as the website's base.html
    does, so a dev host or any other is never tagged, and never under
    /admin. page_location and page_referrer go without their query strings
    and fragments, but for ref and utm_* (0.75.0, as the website's tag:
    GA's campaign reports read them): app addresses carry sign-in tokens,
    OAuth codes, share ids and whole designs.
  - Events (CCTAnalytics.event, from the shared JS): sign_up and login
    (method), purchase (transaction_id = the order id, value, currency),
    download (file_type, link_location); every one carries app, surface and
    ref. Custom dimension names: app, method, surface, ref, file_type,
    link_location. Never an email, a name or receipt details.
    A sign-in or purchase finishes on the server, so it leaves the event in
    the short-lived cookie EVENT_COOKIE and the page sends it
    (CCTAnalytics.flush(), on load and after the buy panel's payment).

consent (0.99.0; the owner's "cookies b" and "cookies all rec", 2026-12-13)
  - The website's banner decides, for the website and the tools alike: its
    consent.js is copied verbatim to static/cct/cct_consent.js (change it
    there first) and its cookie CONSENT_COOKIE ("cct_consent",
    `v=1&analytics=granted|denied`, Domain=cheapcadtools.com) is read here.
  - Nothing is kept or sent without "granted": no cct_src or cct_ev is
    written, a cct_src left from before is deleted and not read, and GA
    loads only when the banner calls window.cctAnalyticsLoad() (consent mode
    basic: ad signals denied, analytics granted, _ga for 13 months).
    gtag() and CCTAnalytics drop every call until then, so nothing made
    before consent is sent later.
  - A ?ref= or cct_land on a page seen before a choice is kept for the
    grant: the page writes cct_src itself when "Allow analytics" is clicked
    (the same value and 30 days, but not HttpOnly: a page can't set that).
  - tag() carries the banner whenever analytics_tag or source_capture is on.
    After a choice the page has a "Cookie settings" link at its foot (unless
    the page has its own [data-cookie-settings]); the account menu has one too
    (tokens.js). Both reopen the banner.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit

COOKIE = "cct_src"
COOKIE_DAYS = 30
LAND_COOKIE = "cct_land"                      # the website's (site.js): src=<outside site>, 0.75.0
EVENT_COOKIE = "cct_ev"
CONSENT_COOKIE = "cct_consent"             # the website's banner: v=1&analytics=granted|denied
CONSENT_V = "1"
EVENT_COOKIE_S = 300
TAG_ID = "GT-5DFRBV7T"
EXT_KEY = "cct_measure"
SURFACES = ("page", "mcp", "agent_api", "addin", "device")
CLIENTS = ("claude", "chatgpt", "cursor", "fusion-addin", "mcp-other", "other")
MCP_LABEL = "MCP agent"                       # cct_mcp's device sign-in (the local MCP server)
CONNECTOR_SUFFIX = " (AI connector)"          # mcp_oauth's: "<client name> (AI connector)"
_REF = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def clean_ref(value) -> Optional[str]:
    """A placement as the website writes them, else None (nothing else is kept)."""
    v = str(value or "").strip()
    return v if _REF.match(v) else None


def capture_on(path: str) -> bool:
    from .settings import setting
    return setting(path, "source_capture") is True


def tag_on(path: str) -> bool:
    from .settings import setting
    return setting(path, "analytics_tag") is True and not team_member(path)


def capture_on_for_request(path: str) -> bool:
    return capture_on(path) and not team_member(path)


def consent_state(cookie_value: Optional[str]) -> str:
    """"granted", "denied" or "unset", as the banner's consent.js reads cct_consent."""
    if not cookie_value:
        return "unset"
    try:
        v = dict(part.split("=", 1) for part in unquote(cookie_value).split("&") if "=" in part)
    except Exception:
        return "unset"
    if v.get("v") != CONSENT_V:
        return "unset"
    return v.get("analytics") if v.get("analytics") in ("granted", "denied") else "unset"


def consent_granted() -> bool:
    """The current request's visitor allowed analytics (0.99.0); False outside a request."""
    try:
        from flask import request
        return consent_state(request.cookies.get(CONSENT_COOKIE)) == "granted"
    except RuntimeError:
        return False


def team_member(path: str) -> bool:
    """0.80.0 (team accounts Q12, Q22): the signed-in account is in a team
    (any team, applied or approved) while teams is on: no Google tag, no GA
    events and no source capture for it. Never raises."""
    try:
        from .settings import setting
        if setting(path, "teams") is not True:
            return False
        from flask import has_request_context
        if not has_request_context():
            return False
        from .account_routes import current_account_id
        acct = current_account_id()
        if not acct:
            return False
        from .teams import TeamStore
        st = _TEAMS.get(path)
        if st is None:
            st = _TEAMS[path] = TeamStore(path)
        return st.membership(acct) is not None
    except Exception:
        return False


_TEAMS: dict = {}


# ── surface and client ──────────────────────────────────────────────────────

def client_of(name: Optional[str], surface: str) -> Optional[str]:
    """The fixed client name for an AI app's or add-in's own name."""
    n = (name or "").lower()
    if surface == "page":
        return None
    for key, client in (("claude", "claude"), ("chatgpt", "chatgpt"), ("openai", "chatgpt"),
                        ("cursor", "cursor"), ("fusion", "fusion-addin")):
        if key in n:
            return client
    return "mcp-other" if surface == "mcp" else "other"


def label_source(label: Optional[str]) -> tuple:
    """(surface, client) a device sign-in's label says, for one started
    without them (cct_mcp's, and those from before 0.62.0)."""
    label = (label or "").strip()
    if label == MCP_LABEL:
        return "mcp", "mcp-other"
    if label.endswith(CONNECTOR_SUFFIX):
        return "mcp", client_of(label[:-len(CONNECTOR_SUFFIX)], "mcp")
    return "device", "other"


def device_source(label: Optional[str], surface=None, client=None) -> tuple:
    """(surface, client) for a device sign-in: what its starter said, when
    it's one of SURFACES / CLIENTS, else what its label says."""
    surface = surface if surface in SURFACES and surface != "page" else None
    client = client if client in CLIENTS else None
    if surface is None:
        return label_source(label)
    return surface, client or client_of(label, surface)


def session_source(session: Optional[dict]) -> tuple:
    """(surface, client) of the session that made a request: "page" for a
    browser (or none), a device session's own."""
    if not session or session.get("kind") != "device":
        return "page", None
    if session.get("surface"):
        return session["surface"], session.get("client")
    return label_source(session.get("label"))


# ── the request's ref ───────────────────────────────────────────────────────

def _cookie_key(cookie_value: Optional[str], key: str) -> Optional[str]:
    if not cookie_value:
        return None
    try:
        return clean_ref((parse_qs(unquote(cookie_value)).get(key) or [None])[0])
    except Exception:
        return None


def cookie_ref(cookie_value: Optional[str]) -> Optional[str]:
    return _cookie_key(cookie_value, "ref")


def cookie_src(cookie_value: Optional[str]) -> Optional[str]:
    """The outside site in cct_src's or cct_land's value (the same strict reading as a ref)."""
    return _cookie_key(cookie_value, "src")


def request_ref() -> Optional[str]:
    """The current request's ref: the cookie's, else its own ?ref= (the
    first page, whose answer sets the cookie). None without consent (0.99.0)."""
    from flask import request
    if not consent_granted():
        return None
    return cookie_ref(request.cookies.get(COOKIE)) or clean_ref(request.args.get("ref"))


def request_src() -> Optional[str]:
    """The current request's outside site: cct_src's, else the website's cct_land's.
    None without consent (0.99.0)."""
    from flask import request
    if not consent_granted():
        return None
    return cookie_src(request.cookies.get(COOKIE)) or cookie_src(request.cookies.get(LAND_COOKIE))


def request_source(path: str) -> dict:
    """{ref, surface, client} of the current request while source_capture
    is on, else all None (nothing is recorded)."""
    if not capture_on_for_request(path):
        return {"ref": None, "surface": None, "client": None}
    from .account_routes import current_session
    surface, client = session_source(current_session())
    return {"ref": request_ref(), "surface": surface, "client": client}


def signup_source(path: str, next_path: Optional[str], device_lookup=None) -> Optional[dict]:
    """What a sign-in asked for now records if it makes an account (kept
    with the sign-in link or the OAuth state, then given to sign_in):
    the request's ref, and the surface of where the sign-in goes — a
    device sign-in's approval page gives that device sign-in's, else
    "page". None while source_capture is off. device_lookup(user_code) ->
    (surface, client) or None."""
    if not capture_on(path):
        return None
    surface, client = "page", None
    parts = urlsplit(next_path or "")
    if parts.path.rstrip("/") == "/account/device":
        code = (parse_qs(parts.query).get("code") or [""])[0]
        found = device_lookup(code) if (device_lookup and code) else None
        surface, client = found or ("device", "other")
    return {"ref": request_ref(), "src": request_src(), "surface": surface, "client": client}


# ── the cookie and the events ───────────────────────────────────────────────

def _secure() -> bool:
    from flask import request
    return request.is_secure or request.headers.get("X-Forwarded-Proto", "") == "https"


def keep_ref(path: str, response):
    """after_request: a page answering a ?ref=, or carrying the website's
    cct_land (0.75.0), sets the cookie, once: its ref and outside site.
    Only with consent (0.99.0); without it a cct_src left from before goes."""
    from flask import request
    try:
        if not consent_granted():
            if request.cookies.get(COOKIE):
                response.delete_cookie(COOKIE, path="/", secure=_secure(), httponly=True, samesite="Lax")
            return response
        if (request.method != "GET" or response.status_code != 200 or response.mimetype != "text/html"
                or request.path.startswith("/admin") or request.cookies.get(COOKIE)):
            return response
        ref = clean_ref(request.args.get("ref"))
        src = cookie_src(request.cookies.get(LAND_COOKIE))
        if (ref or src) and capture_on_for_request(path):      # 0.80.0: never for a team member
            value = urlencode([(k, v) for k, v in (("ref", ref), ("src", src)) if v])
            response.set_cookie(COOKIE, value, max_age=COOKIE_DAYS * 24 * 3600, path="/",
                                secure=_secure(), httponly=True, samesite="Lax")
    except Exception:
        pass                                     # never break a page over it
    return response


def queue_event(path: str, response, name: str, params: dict):
    """Leave an event for the page to send (CCTAnalytics.flush) while the
    tag is on: a sign-in or a payment that finished on the server."""
    from flask import request
    try:
        if not tag_on(path) or not consent_granted():
            return response
        queued = []
        try:
            queued = json.loads(unquote(request.cookies.get(EVENT_COOKIE) or "[]"))
        except ValueError:
            pass
        queued = [q for q in queued if isinstance(q, list)][-4:] + [[name, params]]
        response.set_cookie(EVENT_COOKIE, quote(json.dumps(queued, separators=(",", ":"))),
                            max_age=EVENT_COOKIE_S, path="/", secure=_secure(), httponly=False,
                            samesite="Lax")
    except Exception:
        pass
    return response


# ── the tag ─────────────────────────────────────────────────────────────────

_TAG_JS = r"""window.dataLayer=window.dataLayer||[];
(function(c){
var on=c.tag&&/^(www\.)?cheapcadtools\.com$/.test(location.hostname)&&!/^\/admin(\/|$)/.test(location.pathname);
var loaded=false;
function gtag(){if(loaded)dataLayer.push(arguments);}
window.gtag=gtag;
var ref=c.ref||null;
function clean(u){try{var x=new URL(u,location.href),r=x.searchParams.get('ref'),k=[];
if(r&&!ref&&x.origin===location.origin)ref=r;
x.searchParams.forEach(function(v,n){if(n==='ref'||/^utm_[a-z]+$/.test(n))
k.push(encodeURIComponent(n)+'='+encodeURIComponent(v));});
return x.origin+x.pathname+(k.length?'?'+k.join('&'):'');}catch(e){return '';}}
var loc=clean(location.href),from=document.referrer?clean(document.referrer):'';
var base={app:c.app,surface:'page'};if(ref)base.ref=ref;
function event(n,p){if(!loaded)return;var q={},k;for(k in base)q[k]=base[k];for(k in p||{})q[k]=p[k];
q.page_location=loc;q.page_referrer=from;gtag('event',n,q);}
function flush(){if(!loaded)return;var m=document.cookie.match(/(?:^|;\s*)cct_ev=([^;]*)/);if(!m)return;
document.cookie='cct_ev=; Max-Age=0; Path=/; SameSite=Lax';
try{JSON.parse(decodeURIComponent(m[1])).forEach(function(e){event(e[0],e[1]);});}catch(e){}}
window.CCTAnalytics={on:on,event:event,flush:flush};
function keep(){if(!c.keep||/(?:^|;\s*)cct_src=/.test(document.cookie))return;
document.cookie='cct_src='+encodeURIComponent(c.keep)+'; Max-Age='+c.keepS+'; Path=/; SameSite=Lax'+(location.protocol==='https:'?'; Secure':'');}
window.cctAnalyticsLoad=function(){keep();if(!on)return;
if(loaded){gtag('consent','update',{analytics_storage:'granted'});return;}loaded=true;
gtag('consent','default',{ad_storage:'denied',ad_user_data:'denied',ad_personalization:'denied',analytics_storage:'granted'});
var s=document.createElement('script');s.async=true;
s.src='https://www.googletagmanager.com/gtag/js?id='+c.id;document.head.appendChild(s);
gtag('js',new Date());
gtag('set',{page_location:loc,page_referrer:from});
var cfg={page_location:loc,page_referrer:from,app:c.app,surface:'page',cookie_expires:34128000};if(ref)cfg.ref=ref;
gtag('config',c.id,cfg);
flush();};
function foot(){if(document.querySelector('[data-cookie-settings]'))return;
var p=document.createElement('p');p.className='cct-cookie-foot';
p.style.cssText='margin:.75rem 0;text-align:center;font-size:12px';
var a=document.createElement('a');a.href='#';a.setAttribute('data-cookie-settings','');a.textContent='Cookie settings';
p.appendChild(a);document.body.appendChild(p);}
function ready(){var k=window.CCTConsent;if(!k)return;
if(k.state()!=='unset')foot();else k.onChange(foot);}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',ready);else ready();
})(%s);"""

# The website's banner, verbatim (static/cct/cct_consent.js), after the hooks above.
CONSENT_JS = (Path(__file__).with_name("static") / "cct_consent.js").read_bytes().decode("utf-8")
assert "</script" not in CONSENT_JS.lower()


def tag(path: str, app: str) -> str:
    """The page's <head> part while analytics_tag or source_capture is on
    (0.99.0: the consent banner, and GA only after "Allow analytics"), else ""."""
    try:
        tag_ = tag_on(path)
        capture = capture_on_for_request(path)
        if not (tag_ or capture):
            return ""
        ref, keep = None, None
        try:
            from flask import request
            ref = request_ref()
            if capture and not consent_granted():     # keep_ref drops an old cct_src on this answer
                r = clean_ref(request.args.get("ref"))
                src = cookie_src(request.cookies.get(LAND_COOKIE))
                if r or src:
                    keep = urlencode([(k, v) for k, v in (("ref", r), ("src", src)) if v])
        except RuntimeError:                     # outside a request
            pass
        cfg = json.dumps({"id": TAG_ID, "app": str(app)[:40], "ref": ref, "tag": tag_, "keep": keep,
                          "keepS": COOKIE_DAYS * 24 * 3600}).replace("</", "<\\/")
        return "<script>" + (_TAG_JS % cfg) + "</script><script>" + CONSENT_JS + "</script>"
    except Exception:
        return ""


def register(app, path: str, app_label: str) -> None:
    """The cookie on pages answering a ?ref=, and `cct_analytics()` for the
    app's templates (register_account_routes calls this)."""
    from markupsafe import Markup
    app.after_request(lambda response: keep_ref(path, response))
    app.jinja_env.globals["cct_analytics"] = lambda: Markup(tag(path, app_label))
    app.extensions[EXT_KEY] = (path, app_label)


def page_tag() -> str:
    """tag() for a page cct_common itself serves (the account, sign-in and
    buy pages) in an app that called register(); "" elsewhere."""
    try:
        from flask import current_app
        found = current_app.extensions.get(EXT_KEY)
        return tag(*found) if found else ""
    except Exception:
        return ""
