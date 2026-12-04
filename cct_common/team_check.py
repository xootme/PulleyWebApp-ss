"""
team_check.py — checking a team application for the owner (0.78.0; the
owner's "verify B., season A.", 2026-12-02): an FRC team number against The
Blue Alliance's API, and whether the applicant's email domain matches the
team's website. Both only help the owner decide; neither approves or
rejects anything by itself, and the owner still approves each team by hand.

- The key is FRC_TBA_KEY in the environment, which the owner creates in a
  myTBA account and sets on the accounts service. No session handles it, it
  is never logged, and it never appears in an answer. Without it, or when
  TBA can't be reached (TIMEOUT_S, no retries while the applicant waits), the
  application is kept as "unchecked" with the reason, and the admin's Recheck
  button tries again.
- "Active" (Q30 A): the team played in the current season or the previous
  one (TBA lists a season once the team has an event in it, so before
  kickoff only last season's are there).
- The domain hint: the email's domain is the website's host or a subdomain
  of it, or the other way round (www. ignored). A lookalike such as
  lincolnhs.org.evil.com doesn't match lincolnhs.org, and free-mail domains
  never match. This works without the public-suffix list (no new
  dependency), so a match needs the same organisation's domain, not just
  the same suffix.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Callable, Optional
from urllib.parse import urlsplit

TBA = "https://www.thebluealliance.com/api/v3"
TBA_PAGE = "https://www.thebluealliance.com/team/{n}"
FIRST_PAGE = "https://frc-events.firstinspires.org/team/{n}"
TIMEOUT_S = 5
KEY_ENV = "FRC_TBA_KEY"

FREE_MAIL = frozenset({
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "msn.com", "yahoo.com", "ymail.com",
    "icloud.com", "me.com", "mac.com", "aol.com", "proton.me", "protonmail.com", "pm.me", "gmx.com", "gmx.net",
    "gmx.de", "mail.com", "yandex.com", "yandex.ru", "zoho.com", "fastmail.com", "hey.com", "qq.com", "163.com",
    "web.de", "comcast.net", "att.net", "verizon.net", "sbcglobal.net",
})


def _get(url: str, key: str, timeout: float):
    """(status, parsed JSON or None). Tests replace this."""
    req = urllib.request.Request(url, headers={"X-TBA-Auth-Key": key, "Accept": "application/json",
                                               "User-Agent": "cct-common team check"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode() or "null")
    except urllib.error.HTTPError as e:
        return e.code, None


def season(now: float) -> int:
    return time.gmtime(now).tm_year


def check_frc(number: int, *, now: Optional[float] = None, get: Optional[Callable] = None,
              key: Optional[str] = None) -> dict:
    """{"state": "found" | "inactive" | "not_found" | "unchecked", "reason",
    "checked_at", and when found: "nickname", "name", "school", "city",
    "state_prov", "country", "website", "rookie_year", "years"}."""
    now = time.time() if now is None else now
    key = (os.environ.get(KEY_ENV) or "").strip() if key is None else key
    out = {"checked_at": now}
    if not key:
        return {**out, "state": "unchecked", "reason": "no TBA key set"}
    get = get or _get
    try:
        status, team = get(f"{TBA}/team/frc{int(number)}", key, TIMEOUT_S)
        if status == 404:
            return {**out, "state": "not_found", "reason": f"TBA has no team {int(number)}"}
        if status != 200 or not isinstance(team, dict):
            return {**out, "state": "unchecked", "reason": f"TBA answered {status}"}
        status, years = get(f"{TBA}/team/frc{int(number)}/years_participated", key, TIMEOUT_S)
        if status != 200 or not isinstance(years, list):
            return {**out, "state": "unchecked", "reason": f"TBA answered {status} for the seasons"}
    except Exception as e:                       # timeout, DNS, a reset: never the key
        return {**out, "state": "unchecked", "reason": f"TBA unreachable ({type(e).__name__})"}
    years = sorted({int(y) for y in years if isinstance(y, int)})
    this = season(now)
    active = any(y in (this + 1, this, this - 1) for y in years)
    info = {k: team.get(k) for k in ("nickname", "name", "school_name", "city", "state_prov", "country",
                                     "website", "rookie_year")}
    info["school"] = info.pop("school_name")
    return {**out, **info, "years": years[-5:], "state": "found" if active else "inactive",
            "reason": "" if active else f"no season since {this - 1} on TBA"}


def host_of(website: Optional[str]) -> Optional[str]:
    if not website:
        return None
    try:
        host = urlsplit(website if "//" in website else "//" + website).hostname or ""
    except ValueError:
        return None
    host = host.strip(".").lower()
    if host.startswith("www."):
        host = host[4:]
    try:
        host = host.encode("idna").decode("ascii")     # an IDN compares as its punycode, as an address's does
    except UnicodeError:
        pass
    return host or None


def domain_hint(email: Optional[str], website: Optional[str]) -> dict:
    """{"match": True | False, "email_domain", "site"}: whether the
    applicant's address is on the team's website's domain (a hint only)."""
    dom = (email or "").rsplit("@", 1)[-1].strip().lower() if "@" in (email or "") else ""
    try:
        dom = dom.encode("idna").decode("ascii") if dom else dom
    except UnicodeError:
        pass
    site = host_of(website)
    match = bool(dom and site and dom not in FREE_MAIL and "." in dom
                 and (dom == site or site.endswith("." + dom) or dom.endswith("." + site)))
    return {"match": match, "email_domain": dom or None, "site": site, "free_mail": dom in FREE_MAIL}


def links(number: Optional[int]) -> dict:
    if not number:
        return {}
    return {"tba": TBA_PAGE.format(n=int(number)), "first": FIRST_PAGE.format(n=int(number))}
