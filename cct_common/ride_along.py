"""
ride_along.py — request-time sweeps that never wake the database (0.92.0,
the owner's "neon fixes rec", 2026-12-06).

Some upkeep runs from whatever request comes along, at most once a minute:
job charges whose file was never fetched go back (charging), a team's
waiting request digests are mailed (team_pages), waiting newsletter jobs are
sent (account_routes). Each used to query the database on any request, a
health check or a static file included, and so kept Neon (which suspends
after 5 quiet minutes) awake.

sweep() runs one only while this process used that database in the last
sqlite_db.AWAKE_S for something else, and its own queries don't count as
use (sqlite_db.unmarked), so it rides along and never keeps the database up
alone. A request that finds the database asleep runs it after itself, if
the request used the database: the next real use still sweeps. Health
checks and static files never run one (quiet_request).
"""
from __future__ import annotations

import re
import time
from typing import Callable

from . import sqlite_db

# Paths that never run a sweep: health checks (the dashboard's and Cloud
# Run's) and static files.
QUIET_PATHS = re.compile(r"^/api/health$|^/healthz?$|^/static/|^/favicon\.ico$|^/robots\.txt$")


def quiet_request(request) -> bool:
    return request.endpoint == "static" or bool(QUIET_PATHS.match(request.path or ""))


def sweep(app, path, fn: Callable[[], object], *, every: float = 60.0,
          clock: Callable[[], float] = time.monotonic) -> None:
    """Run fn() from requests to `app`, at most every `every` seconds by
    `clock`, only while this process has used database `path` in the last
    AWAKE_S (see the module docstring). Never raises into a request."""
    from flask import request

    state = {"next": 0.0}
    key = f"cct.ride_along.{id(state)}"

    def run():
        state["next"] = clock() + every
        try:
            with sqlite_db.unmarked():
                fn()
        except Exception:
            pass                                    # never break a request over it

    def before():
        if quiet_request(request) or clock() < state["next"]:
            return
        if sqlite_db.awake(path):
            run()
        else:
            request.environ[key] = True             # asleep: after this request, if it used it

    def after(exc=None):
        try:
            if request.environ.pop(key, False) and clock() >= state["next"] and sqlite_db.awake(path):
                run()
        except Exception:
            pass

    app.before_request(before)
    app.teardown_request(after)
