"""Every route the page names is one of the app's. The page's async map once named
/api/download/all-dxf-async and all-svg-async, which were never routes: no button called them, but
Googlebot read them out of the script and its GETs showed up as download failures (2026-12-05;
Controller's dead-code task). The served page's quoted /api/..., /download/..., /account/...,
/admin/... and /static/... paths must each match a route (any method). A path ending in "/" is a
prefix the page completes ('/api/bug-report-file/' + name). The session queue's own routes count
too: they're registered only with SESSION_QUEUE on (_queue_route), and the page's queue code calls
them only then."""
import re
from pathlib import Path

from werkzeug.exceptions import MethodNotAllowed, NotFound
from werkzeug.routing import Map, Rule

ROOT = Path(__file__).resolve().parent.parent
NAMED = re.compile(r"""['"`](/(?:api|download|account|admin|static)[A-Za-z0-9_\-/.]*)['"`?]""")


def _matches(adapter, path: str) -> bool:
    try:
        adapter.match(path, method="GET")
        return True
    except MethodNotAllowed:
        return True
    except NotFound:
        return False


def test_every_route_the_page_names_is_the_apps(client, monkeypatch):
    monkeypatch.setenv("QUEUE_DISABLED", "1")
    import app as appmod
    page = client.get("/").get_data(as_text=True)
    named = sorted(set(NAMED.findall(page)))
    assert "/api/download/all-step-async" in named and len(named) > 20, named      # the reading works
    queue = Map([Rule(r) for r in re.findall(r"_queue_route\('([^']+)'",
                                             (ROOT / "app.py").read_text(encoding="utf-8"))])
    adapters = [appmod.app.url_map.bind("localhost"), queue.bind("localhost")]
    missing = [p for p in named
               if not any(_matches(a, p + "x" if p.endswith("/") else p) for a in adapters)]
    assert missing == [], f"the page names paths that are no route of this app: {missing}"
