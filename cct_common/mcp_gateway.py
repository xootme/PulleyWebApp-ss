"""
mcp_gateway.py — one MCP server for every CCT app (docs/AGENT_API.md).

A thin gateway: it knows no app's parameters. Each app describes itself at
/api/v1/describe and does its own checking and exporting (cct_common
agent_api); the gateway forwards, downloads the files, and handles sign-in.

    pip install cct_common[mcp]
    CCT_APPS="pulleys=http://127.0.0.1:5002" python -m cct_common.mcp_gateway

In an MCP client (Claude Code, Claude Desktop, …), a stdio server:

    {"command": "python", "args": ["-m", "cct_common.mcp_gateway",
     "--app", "pulleys=https://cheapcadtools.com/tools/pulleys"]}

`Gateway` is plain Python (stdlib HTTP, injectable for tests); `build_server`
wraps it in the `mcp` SDK's MCPServer, imported only there.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

TOKEN_PATH = Path.home() / ".cct" / "token"
USER_AGENT = "cct-mcp-gateway/1"


class GatewayError(Exception):
    """What an app (or the gateway) refused, in a sentence an agent can act on."""


def _urllib_http(method: str, url: str, body: dict | None = None, headers: dict | None = None):
    """(status, headers dict, bytes). No exception for HTTP error statuses."""
    data = json.dumps(body).encode() if body is not None else None
    h = {"User-Agent": USER_AGENT, **(headers or {})}
    if data is not None:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), e.read()
    except urllib.error.URLError as e:
        raise GatewayError(f"can't reach {url}: {e.reason}") from None


def parse_apps(spec: str | list | None) -> dict:
    """"name=url,name=url" (or a list of "name=url") → {name: url}."""
    items = spec if isinstance(spec, list) else [s for s in (spec or "").split(",")]
    out = {}
    for item in items:
        item = item.strip()
        if not item:
            continue
        if "=" not in item:
            raise GatewayError(f"an app is name=url, not {item!r}")
        name, url = item.split("=", 1)
        out[name.strip()] = url.strip().rstrip("/")
    return out


class Gateway:
    def __init__(self, apps: dict, token: str | None = None, http=None, token_path: Path = TOKEN_PATH,
                 local: bool = True):
        """local=False is the hosted gateway: never read CCT_TOKEN or a token
        file — each call brings its own (with_token)."""
        self.apps = dict(apps)
        self.local = local
        self.token_path = Path(token_path)
        self.token = token or ((os.environ.get("CCT_TOKEN") or self._read_token()) if local else None)
        self.http = http or _urllib_http
        self._pending = {}                       # app -> device_code awaiting approval

    def with_token(self, token: str | None) -> "Gateway":
        """The same gateway acting for one caller (the hosted gateway: the
        OAuth access token of the request being served)."""
        g = Gateway(self.apps, token=token, http=self.http, token_path=self.token_path, local=False)
        return g

    # ── plumbing ─────────────────────────────────────────────────────────
    def _read_token(self):
        try:
            return self.token_path.read_text(encoding="utf-8").strip() or None
        except OSError:
            return None

    def _base(self, app: str) -> str:
        if app not in self.apps:
            raise GatewayError(f"unknown app {app!r}; configured: {', '.join(self.apps) or 'none'}")
        return self.apps[app]

    def _url(self, app: str, path: str) -> str:
        """A URL the app gave (or a path to call) as a full URL. Paths are
        the app's own, under its base: "/download/x" and "download/x" both
        mean <base>/download/x, because online an app lives at
        /tools/<slug>/ and the site's root paths belong to another app."""
        from urllib.parse import urlsplit
        if urlsplit(path).scheme:
            return path
        return self._base(app) + "/" + path.lstrip("/")

    def _headers(self) -> dict:
        from .server_use import CLIENT_HEADER, current_client
        h = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        if current_client.get():                 # the AI client this call is for (server_use)
            h[CLIENT_HEADER] = current_client.get()
        return h

    def _call(self, app: str, method: str, path: str, body: dict | None = None) -> dict:
        status, _h, data = self.http(method, self._url(app, path), body, self._headers())
        return self._answer(app, status, data)

    @staticmethod
    def _answer(app: str, status: int, data: bytes):
        try:
            payload = json.loads(data or b"{}")
        except ValueError:
            payload = {}                         # an HTML error page: report the status alone
        if status >= 400:
            msg = payload.get("error") if isinstance(payload, dict) else None
            code = payload.get("code") if isinstance(payload, dict) else None
            raise GatewayError(f"{app}: {msg or f'HTTP {status}'}" + (f" [{code}]" if code else ""))
        return payload

    # ── tools ────────────────────────────────────────────────────────────
    def list_apps(self) -> list:
        out = []
        for name in self.apps:
            try:
                d = self._call(name, "GET", "/api/v1/describe")
                out.append({"app": name, "title": d.get("title", name), "summary": d.get("summary", ""),
                            "parts": [p["id"] for p in d.get("parts", [])]})
            except GatewayError as e:
                out.append({"app": name, "error": str(e)})
        return out

    def describe(self, app: str) -> dict:
        return self._call(app, "GET", "/api/v1/describe")

    def check(self, app: str, params: dict) -> dict:
        # fixes beside fix (0.58.0) even from an app on an older cct_common
        # 0.98.0: include_svg goes beside the params, which an app on an older
        # cct_common ignores (it would refuse an unknown parameter); its SVG is
        # left out here too.
        from .agent_api import leave_out_svg, take_include_svg, INCLUDE_SVG
        from .autofix import agent_fixes
        params, want = take_include_svg(params)
        body = {"params": params, **({INCLUDE_SVG: True} if want else {})}
        out = self._call(app, "POST", "/api/v1/check", body)
        if not isinstance(out, dict):
            return out
        out = agent_fixes(out)
        return out if want else leave_out_svg(out)

    def quote(self, app: str, params: dict, formats: list | None = None) -> dict:
        q = self._call(app, "POST", "/api/v1/quote", {"params": params, "formats": formats})
        if not self.local:
            # Hosted, an AI app's directory may forbid pointing at a checkout
            # (OpenAI's does): no buy link. Tokens are bought on the site.
            q.pop("buy_url", None)
        return q

    def export(self, app: str, params: dict, formats: list | None = None, parts: list | None = None,
               out_dir: str = ".") -> dict:
        listing = self._call(app, "POST", "/api/v1/files",
                             {"params": params, "formats": formats, "parts": parts})
        out = Path(out_dir).expanduser()
        out.mkdir(parents=True, exist_ok=True)
        saved, charged, balance, problems = [], 0, None, []
        for f in listing.get("files", []):
            status, headers, data = self.http("GET", self._url(app, f["url"]), None, self._headers())
            h = {k.lower(): v for k, v in headers.items()}
            if status >= 400:
                try:
                    msg = json.loads(data).get("error")
                except ValueError:
                    msg = None
                problems.append(f"{f['part']} {f['format']}: {msg or f'HTTP {status}'}")
                continue
            name = _filename(h.get("content-disposition", ""), f["name"])
            path = out / name
            path.write_bytes(data)
            charged += int(h.get("x-cct-tokens-charged", 0) or 0)
            if h.get("x-cct-tokens-balance"):
                balance = int(h["x-cct-tokens-balance"])
            saved.append({"part": f["part"], "format": f["format"], "path": str(path), "bytes": len(data)})
        if not saved and problems:
            raise GatewayError(f"{app}: no files downloaded — " + "; ".join(problems))
        return {"files": saved, "problems": problems, "tokens_charged": charged, "balance": balance,
                "design_id": listing.get("design_id")}

    def export_link(self, app: str, params: dict, formats: list | None = None, parts: list | None = None,
                    name: str | None = None, wait_s: float = 240.0, sleep=None) -> dict:
        """The hosted form of export: the files as one zip behind a download
        link — the app's Download-window bundle — for the person to open.
        Charged when that link is downloaded in full (cct_common.charging,
        "delivery"), refunded if it never is. A local gateway writes files
        instead (export)."""
        import time as _time
        from urllib.parse import parse_qsl, urlsplit
        sleep = sleep or _time.sleep
        listing = self._call(app, "POST", "/api/v1/files",
                             {"params": params, "formats": formats, "parts": parts})
        files = []
        for f in listing.get("files", []):
            u = urlsplit(f["url"])
            q = {k: v for k, v in parse_qsl(u.query, keep_blank_values=True) if k != "design_id"}
            files.append({"path": u.path, "params": q})
        if not files:
            raise GatewayError(f"{app}: nothing to export for those formats and parts")
        job = self._call(app, "POST", "/api/download/bundle",
                         {"design_id": listing.get("design_id"), "name": name or app, "files": files})
        if "status_url" not in job:
            raise GatewayError(f"{app}: this app can't hand out a download link yet; use it in the browser")
        waited = 0.0
        while True:
            st = self._call(app, "GET", job["status_url"])
            if st.get("status") == "done":
                break
            if st.get("status") == "failed":
                raise GatewayError(f"{app}: the export failed: {st.get('error') or 'unknown error'}")
            if waited >= wait_s:
                raise GatewayError(f"{app}: the export is still running; try again in a minute")
            sleep(2.0)
            waited += 2.0
        out = st.get("output_file") or ""
        if out:
            out = self._url(app, out)
        return {"download_url": out, "files": [f["name"] for f in listing.get("files", [])],
                "design_id": listing.get("design_id"),
                "note": "Give the person this link. Tokens are taken only when the zip is downloaded "
                        "in full; the link works for about an hour."}

    def sign_in(self, app: str) -> dict:
        d = self._call(app, "POST", "/api/account/device/start", {"label": "MCP agent"})
        self._pending[app] = d["device_code"]
        return {"user_code": d["user_code"], "verify_url": d.get("verify_url_complete") or d.get("verify_url"),
                "next": "Ask the person to open the URL and approve the code, then call sign_in_finish."}

    def sign_in_finish(self, app: str) -> dict:
        code = self._pending.get(app)
        if not code:
            raise GatewayError("call sign_in first")
        d = self._call(app, "POST", "/api/account/device/poll", {"device_code": code})
        if d.get("token"):
            self.token = d["token"]
            self.token_path.parent.mkdir(parents=True, exist_ok=True)
            self.token_path.write_text(self.token, encoding="utf-8")
            self._pending.pop(app, None)
            return {"status": "signed in", "token_saved_to": str(self.token_path)}
        return {"status": d.get("status", "pending"),
                "next": "Not approved yet: wait a few seconds and call sign_in_finish again."}

    def balance(self, app: str) -> dict:
        if not self.token:
            raise GatewayError("not signed in: call sign_in (hosted: reconnect the CheapCADTools connector)")
        d = self._call(app, "GET", "/api/account")
        return {"email": d.get("email"), "balance": d.get("balance")}

    # ── an app's own tools (cct_common.agent_tools, 0.96.0) ──────────────
    def tool_list(self, app: str, etag: str | None = None):
        """(status, etag, listing): the app's GET /api/v1/tools; 304 (listing
        None) when its ETag is still `etag`."""
        status, headers, data = self.http("GET", self._url(app, "/api/v1/tools"), None,
                                          {"If-None-Match": etag} if etag else {})
        h = {k.lower(): v for k, v in (headers or {}).items()}
        if status == 304:
            return 304, h.get("etag") or etag, None
        if status >= 400:
            raise GatewayError(f"{app}: HTTP {status} listing its tools")
        try:
            listing = json.loads(data or b"")
        except ValueError:
            raise GatewayError(f"{app}: its tool list isn't JSON") from None
        if not isinstance(listing, dict) or not isinstance(listing.get("tools"), list):
            raise GatewayError(f"{app}: its tool list has no tools")
        return status, h.get("etag"), listing

    def call_tool(self, app: str, name: str, arguments: dict | None):
        """One of the app's own tools, for this gateway's caller: at most
        MAX_IN sent and MAX_OUT taken (agent_tools), else too_large."""
        from urllib.parse import quote
        from .agent_tools import MAX_IN, MAX_OUT, TEXTS
        body = {"arguments": arguments if arguments is not None else {}}
        if len(json.dumps(body).encode()) > MAX_IN:
            raise GatewayError(f"{app}: {TEXTS['too_large_in'].format(mb=MAX_IN // 2**20)} [too_large]")
        status, _h, data = self.http("POST", self._url(app, "/api/v1/tools/" + quote(name, safe="")),
                                     body, self._headers())
        if len(data or b"") > MAX_OUT:
            raise GatewayError(f"{app}: {TEXTS['too_large_out'].format(mb=MAX_OUT // 2**20)} [too_large]")
        return self._answer(app, status, data)


class AppTools:
    """An app's own tools (cct_common.agent_tools) as the gateway serves them
    at /mcp/<name> (0.96.0, the design agreed with PCBImporter 2026-11-27):
    its list fetched again every TTL_S, cheaply (If-None-Match: a 304 keeps
    it), so a deploy of the app changes its tools without a gateway restart.
    An app that can't be reached keeps the list it had; with none yet, it is
    asked again every RETRY_S, on the next call, so the endpoint comes up
    without it and fills in when it answers."""
    TTL_S = 300.0
    RETRY_S = 15.0

    def __init__(self, gateway: "Gateway", app: str, clock=None):
        import threading
        import time as _time
        self.gateway, self.app = gateway, app
        self.clock = clock or _time.monotonic
        self.tools: list | None = None
        self.instructions = ""
        self.title = ""
        self.etag: str | None = None
        self.fetched_at: float | None = None
        self.error = ""
        self._lock = threading.Lock()

    def refresh(self, force: bool = False) -> None:
        with self._lock:
            now = self.clock()
            due = self.TTL_S if self.tools is not None else self.RETRY_S
            if not force and self.fetched_at is not None and now - self.fetched_at < due:
                return
            self.fetched_at = now
            try:
                status, etag, listing = self.gateway.tool_list(self.app, self.etag if self.tools is not None else None)
            except GatewayError as e:
                self.error = str(e)
                return
            self.error = ""
            if status == 304:
                return
            tools = [t for t in listing["tools"] if isinstance(t, dict) and t.get("name")]
            self.tools, self.etag = tools, etag
            self.instructions = str(listing.get("instructions") or "")
            self.title = str(listing.get("title") or "")

    def listed(self) -> list:
        """The tools, fetched if due; GatewayError if there are none yet."""
        self.refresh()
        if self.tools is None:
            raise GatewayError(TEXTS_GATEWAY["unreachable"])
        return self.tools

    def get(self, name: str) -> dict | None:
        """A tool from the list in hand (no fetch)."""
        return next((t for t in self.tools or [] if t.get("name") == name), None)

    def start(self):
        """The first fetch, in the background: the gateway's start never
        waits for the app. The thread."""
        import threading
        t = threading.Thread(target=self.refresh, kwargs={"force": True}, daemon=True,
                             name=f"cct-tools-{self.app}")
        t.start()
        return t


# The gateway's own words for an app's tool set (the owner, 2026-12-12: "approve 0.96 words").
TEXTS_GATEWAY = {
    "unreachable": "These tools can't be reached right now. Try again in a minute.",
}


def _filename(disposition: str, fallback: str) -> str:
    m = re.search(r'filename="?([^";]+)"?', disposition or "")
    name = (m.group(1) if m else fallback).strip()
    return re.sub(r'[\\/:*?"<>|]', "_", name) or "download"


# ── the MCP server ───────────────────────────────────────────────────────────

INSTRUCTIONS = (
    "CCT (CheapCADTools) parametric part generators. Start with list_apps, then "
    "describe(app) for the app's parameters (their names, units, limits and choices). "
    "check(app, params) returns the design's dimensions, spec warnings and an Auto-fix: "
    "fix is the suggested change; fixes lists up to three alternatives (fix first): pick one, "
    "put its set into the params, check again. export(app, params, formats, parts, out_dir) "
    "writes the files. Downloads can cost tokens: quote first; if an app answers "
    "SIGN_IN_REQUIRED, use sign_in / sign_in_finish. All sizes are mm.")

# Names only the tools below, and says the Auto-fix is the caller's own next
# check call: OpenAI's scan flags instructions that read as hidden operations.
INSTRUCTIONS_HOSTED = (
    "CheapCADTools designs mechanical parts (today: timing belt pulleys, roller-chain "
    "sprockets, involute gears, worm gears, bevel gears and planetary gear sets, each "
    "alone, as a two-part drive or as a planetary set) with six tools and "
    "nothing else. list_apps names the generators. describe gives "
    "one generator's parameters: names, units, limits and choices. check returns the "
    "design's dimensions, any spec warnings and a suggested fix: fix is the suggested change; "
    "fixes lists up to three alternatives (fix first): pick one, put its set into the params "
    "yourself and call check again, until there are no warnings. quote gives the token cost of the files without making them. "
    "export returns a download link for the person; it is the only tool that leads to a "
    "charge, and only when they open the link, so call quote first and export only after "
    "they agree. balance shows the account's tokens. All sizes are mm.")


def build_server(gateway: Gateway, *, hosted: bool = False, provider=None, auth=None):
    """The MCP server. hosted=True is the online gateway: every call acts for
    the caller's OAuth token (provider: cct_common.mcp_oauth), export returns
    a download link, and the device sign-in tools are gone (OAuth does it)."""
    from mcp.server.mcpserver import MCPServer
    from mcp.types import Icon, ToolAnnotations
    from . import __version__
    kw = {"auth_server_provider": provider, "auth": auth} if hosted else {}
    # subscriptions=False: our tool list never changes, so nothing to listen
    # for. Served, a 2026-07-28 client (Claude) opens subscriptions/listen
    # and the stateless gateway holds that POST open, pinging, until Cloud
    # Run's timeout: 301 s billed per reconnect (2026-10-29 spend cap).
    server = MCPServer(name="cct", title="CheapCADTools", version=__version__, subscriptions=False,
                       website_url="https://cheapcadtools.com/ai/",
                       icons=[Icon(src="https://cheapcadtools.com/assets/img/brand/icon-512.png",
                                   mime_type="image/png", sizes=["512x512"])],
                       instructions=INSTRUCTIONS_HOSTED if hosted else INSTRUCTIONS, **kw)

    # Every tool has a title and says whether it changes anything (the
    # directories require it; clients use it to decide what to confirm).
    def reads(title):
        return {"title": title, "annotations": ToolAnnotations(
            title=title, read_only_hint=True, destructive_hint=False, idempotent_hint=True,
            open_world_hint=False)}

    def acts(title):
        return {"title": title, "annotations": ToolAnnotations(
            title=title, read_only_hint=False, destructive_hint=False, idempotent_hint=False,
            open_world_hint=False)}

    def gw() -> Gateway:
        if not hosted:
            return gateway
        from mcp.server.auth.middleware.auth_context import get_access_token
        tok = get_access_token()
        return gateway.with_token(tok.token if tok else None)

    def run(name, *a, **kw):
        try:
            return getattr(gw(), name)(*a, **kw)
        except GatewayError as e:
            return {"error": str(e)}

    @server.tool(**reads("List the CAD tools"), description="The CCT apps this gateway reaches: name, title, summary, parts.")
    def list_apps() -> list:
        return run("list_apps")

    @server.tool(**reads("Describe a tool's parameters"), description="An app's parameters (name, type, unit, min/max, choices, default, "
                             "when they matter), its parts and formats. Read before check/export.")
    def describe(app: str) -> dict:
        return run("describe", app)

    @server.tool(**reads("Check a design"), description="Check a design: dimensions, spec warnings, and an Auto-fix — "
                             "fix is the suggested change; fixes lists up to three alternatives "
                             "(fix first): pick one, put its set into the params, check again. "
                             # the owner's words ("svg words ok", 2026-12-13)
                             "Drawings (SVG) are left out and listed in omitted; add include_svg: true "
                             "to the params to get them.")
    def check(app: str, params: dict) -> dict:
        return run("check", app, params)

    @server.tool(**reads("Quote the token cost"), description="What exporting the design would cost in tokens (formats: step, "
                             "stl, svg, dxf). tokens=false means the app doesn't charge.")
    def quote(app: str, params: dict, formats: list[str] | None = None) -> dict:
        return run("quote", app, params, formats)

    if hosted:
        @server.tool(**acts("Export the design's files"), description="Make the design's files (formats: step, stl, svg, dxf; parts from "
                                 "describe) as one zip and return its download link for the person. "
                                 "Costs tokens when they download it: quote first and ask them.")
        def export(app: str, params: dict, formats: list[str] | None = None,
                   parts: list[str] | None = None) -> dict:
            return run("export_link", app, params, formats, parts)
    else:
        @server.tool(**acts("Export the design's files"), description="Write the design's files (formats: step, stl, svg, dxf; parts from "
                                 "describe) into out_dir; returns their paths. May cost tokens.")
        def export(app: str, params: dict, formats: list[str] | None = None,
                   parts: list[str] | None = None, out_dir: str = ".") -> dict:
            return run("export", app, params, formats, parts, out_dir)

        @server.tool(**acts("Start sign-in"), description="Start device sign-in: returns a code and a URL for the person to "
                                 "approve in their browser. Then call sign_in_finish.")
        def sign_in(app: str) -> dict:
            return run("sign_in", app)

        @server.tool(**acts("Finish sign-in"), description="Finish sign-in once the person has approved the code; saves the token.")
        def sign_in_finish(app: str) -> dict:
            return run("sign_in_finish", app)

    @server.tool(**reads("Token balance"), description="The signed-in account's token balance.")
    def balance(app: str) -> dict:
        return run("balance", app)

    return server


def build_tools_server(tools: AppTools, *, name: str, provider=None, auth=None, token=None):
    """An app's own tools as an MCP server (hosted: provider and auth; the
    caller's token from the OAuth context, or token() for tests). Its list is
    the app's, fetched as AppTools says; each call goes to the app's
    POST /api/v1/tools/<name> for the caller. Nothing here knows a tool."""
    import anyio
    from mcp.server.mcpserver import MCPServer
    from mcp.shared.exceptions import MCPError
    from mcp.types import INTERNAL_ERROR, CallToolResult, Icon, TextContent, ToolAnnotations
    from mcp.types import Tool as MCPTool
    from . import __version__

    def caller_token():
        if token is not None:
            return token()
        from mcp.server.auth.middleware.auth_context import get_access_token
        tok = get_access_token()
        return tok.token if tok else None

    class ToolsServer(MCPServer):
        async def list_tools(self):
            try:
                listed = await anyio.to_thread.run_sync(tools.listed)
            except GatewayError as e:
                raise MCPError(code=INTERNAL_ERROR, message=str(e)) from None
            out = []
            for t in listed:
                a = t.get("annotations") or {}
                out.append(MCPTool(name=t["name"], title=t.get("title"), description=t.get("description"),
                                   input_schema=t.get("inputSchema") or {"type": "object", "properties": {}},
                                   annotations=ToolAnnotations.model_validate(a) if a else None))
            return out

        def _tool_input_schema(self, tool_name: str):
            t = tools.get(tool_name)
            return t.get("inputSchema") if t else None

        async def call_tool(self, tool_name, arguments, context=None):
            gw = tools.gateway.with_token(caller_token())
            try:
                result = await anyio.to_thread.run_sync(gw.call_tool, tools.app, tool_name, arguments)
            except GatewayError as e:
                return CallToolResult(content=[TextContent(type="text", text=str(e))], is_error=True)
            return CallToolResult(content=[TextContent(type="text", text=json.dumps(result, ensure_ascii=False))],
                                  structured_content=result if isinstance(result, dict) else None)

    kw = {"auth_server_provider": provider, "auth": auth} if provider is not None else {}
    server = ToolsServer(name=f"cct-{name}", title="CheapCADTools", version=__version__, subscriptions=False,
                         website_url="https://cheapcadtools.com/ai/",
                         icons=[Icon(src="https://cheapcadtools.com/assets/img/brand/icon-512.png",
                                     mime_type="image/png", sizes=["512x512"])], **kw)
    # initialize's instructions are the app's, as last fetched: read when
    # asked, not fixed at start (the app may not have answered yet).
    low = server._lowlevel_server

    class _Live(type(low)):
        @property
        def instructions(self):
            return tools.instructions or None

        @instructions.setter
        def instructions(self, value):
            pass

    low.__class__ = _Live
    return server


GEMINI_PATH = "/mcp/gemini/v1"


def build_hosted_app(apps: dict, database_url: str, site_url: str, http=None, gemini_snapshot=None,
                     approval_url=None, tool_apps: dict | None = None):
    """The online gateway as an ASGI app: MCP at /mcp (streamable HTTP,
    stateless, so any Cloud Run instance can answer any request), OAuth at
    the site's root (/.well-known/…, /authorize, /token, /register, /revoke)
    and the sign-in callback at /mcp/oauth/callback. The accounts database
    is the apps' own (DATABASE_URL), where the approval page records the
    person's decision. gemini_snapshot (a cct_common.gemini_tools snapshot,
    or its file) adds the Gemini app's fixed tools at GEMINI_PATH, signed in
    the same way; /mcp is the same with or without it. tool_apps ({name:
    url}, CCT_TOOL_APPS) adds each app's own tools (cct_common.agent_tools)
    at /mcp/<name>, signed in the same way (0.96.0: /mcp/pcb, PCB Importer's
    AI Assist); /mcp keeps its six tools whatever they are."""
    from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
    from .accounts import AccountStore
    from .mcp_oauth import SCOPE, CCTOAuthProvider, OAuthStore, token_route
    from .tokens import TokenStore

    site = site_url.rstrip("/")
    accounts = AccountStore(TokenStore(database_url))
    provider = CCTOAuthProvider(accounts, OAuthStore(database_url), site,          # 0.89.0: a test gateway's
                                approval_url or os.environ.get("CCT_APPROVAL_URL") or None)   # -test app
    auth = AuthSettings(
        issuer_url=site, resource_server_url=f"{site}/mcp",
        service_documentation_url=f"{site}/agents/",
        client_registration_options=ClientRegistrationOptions(
            enabled=True, valid_scopes=[SCOPE], default_scopes=[SCOPE]),
        revocation_options=RevocationOptions(enabled=True), required_scopes=[SCOPE])
    server = build_server(Gateway(apps, http=http, local=False), hosted=True, provider=provider, auth=auth)
    server.custom_route("/mcp/oauth/callback", methods=["GET"])(provider.callback)
    # DNS-rebinding protection: only our own host names. In production the
    # Cloudflare Worker forwards to the Cloud Run address, which arrives as
    # the Host: list it in CCT_MCP_ALLOWED_HOSTS (comma-separated).
    from urllib.parse import urlsplit
    from mcp.server.transport_security import TransportSecuritySettings
    host = urlsplit(site).netloc
    extra = [h.strip() for h in os.environ.get("CCT_MCP_ALLOWED_HOSTS", "").split(",") if h.strip()]
    hosts = [host, f"{host}:*"] + [x for h in extra for x in (h, f"{h}:*")]
    security = TransportSecuritySettings(allowed_hosts=hosts,
                                         allowed_origins=[site] + [f"https://{h}" for h in extra])
    app = server.streamable_http_app(stateless_http=True, json_response=True, transport_security=security)
    _post_only(app)
    gemini_names = []
    if gemini_snapshot is not None:
        gemini_names = _mount_gemini(app, gemini_snapshot, Gateway(apps, http=http, local=False), provider,
                                     site, security)
    tool_paths = _mount_tool_apps(app, tool_apps or {}, http, provider, site, security)
    # Ours ahead of the SDK's /revoke (still the one the metadata advertises):
    # see CCTOAuthProvider.revoke for why the SDK's can't revoke our tokens.
    from starlette.routing import Route
    app.router.routes.insert(0, Route("/revoke", provider.revoke, methods=["POST"]))
    # Ours ahead of the SDK's /token too: the secret by either method, and every
    # refusal logged with why (mcp_oauth.token_authenticator, 0.56.7: Glama's 401).
    app.router.routes.insert(0, token_route(provider))
    app.router.routes.insert(0, Route("/mcp/api/health", _health, methods=["GET"]))
    # 0.92.1, the owner's "neon r1 go": connection upkeep reads no database.
    from .mcp_oauth import upkeep_asgi
    inner = upkeep_asgi(app, ["/mcp"] + ([GEMINI_PATH] if gemini_snapshot is not None else []) + tool_paths)
    # What the gateway spends its billed time on (the admin page's Server use tab).
    from .security_headers import nosniff_asgi          # 0.71.2: on every response, the 401s too
    from .server_use import ServerUseStore, Tracker, _Who, server_use_asgi, service_name, tool_name
    if os.environ.get("CCT_SERVER_USE", "1") == "0":
        return nosniff_asgi(inner)
    tracker = Tracker(ServerUseStore(database_url), service_name("mcp"), tool_name("mcp"))
    who = _Who(accounts.tokens, known=provider.cached_account)    # 0.92.1: the token cache first
    return nosniff_asgi(server_use_asgi(inner, tracker, who, tools=list(apps) + list(tool_apps or {}),
                                        methods=[t.name for t in server._tool_manager.list_tools()]
                                        + gemini_names))


TOOL_APP_NAME = re.compile(r"^[a-z][a-z0-9]{0,30}$")
RESERVED = ("api", "oauth", "gemini")             # /mcp/api/health, /mcp/oauth/callback, GEMINI_PATH


def _mount_tool_apps(app, tool_apps: dict, http, provider, site: str, security) -> list:
    """Each app's own tools at /mcp/<name> (AppTools, build_tools_server):
    its own protected-resource metadata, the same OAuth. The paths."""
    from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
    from .mcp_oauth import SCOPE
    paths = []
    for name in tool_apps:
        if not TOOL_APP_NAME.match(name) or name in RESERVED:
            raise GatewayError(f"a tool app's name is lower-case letters and digits, not one of "
                               f"{', '.join(RESERVED)}: not {name!r}")
        path = f"/mcp/{name}"
        auth = AuthSettings(
            issuer_url=site, resource_server_url=f"{site}{path}", service_documentation_url=f"{site}/agents/",
            client_registration_options=ClientRegistrationOptions(enabled=True, valid_scopes=[SCOPE],
                                                                  default_scopes=[SCOPE]),
            revocation_options=RevocationOptions(enabled=True), required_scopes=[SCOPE])
        tools = AppTools(Gateway(tool_apps, http=http, local=False), name)
        _mount_server(app, build_tools_server(tools, name=name, provider=provider, auth=auth), path, security,
                      on_start=tools.start)
        app.state.tool_apps = {**getattr(app.state, "tool_apps", {}), name: tools}
        paths.append(path)
    return paths


def _mount_gemini(app, snap, gateway: Gateway, provider, site: str, security) -> list:
    """The Gemini app's tools (cct_common.gemini_tools) at GEMINI_PATH, in the
    same ASGI app: its own MCP server and protected-resource metadata, the
    same OAuth (the routes already there are kept), its lifespan run with the
    gateway's. The tool names."""
    from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
    from mcp.server.mcpserver import MCPServer
    from mcp.types import Icon
    from . import __version__
    from .gemini_tools import load, register_snapshot
    from .mcp_oauth import SCOPE
    if isinstance(snap, (str, os.PathLike)):
        snap = load(str(snap))
    auth = AuthSettings(
        issuer_url=site, resource_server_url=f"{site}{GEMINI_PATH}", service_documentation_url=f"{site}/agents/",
        client_registration_options=ClientRegistrationOptions(enabled=True, valid_scopes=[SCOPE],
                                                              default_scopes=[SCOPE]),
        revocation_options=RevocationOptions(enabled=True), required_scopes=[SCOPE])
    server = MCPServer(name="cct-gemini", title="CheapCADTools", version=__version__, subscriptions=False,
                       website_url="https://cheapcadtools.com/ai/",
                       icons=[Icon(src="https://cheapcadtools.com/assets/img/brand/icon-512.png",
                                   mime_type="image/png", sizes=["512x512"])],
                       instructions=snap["instructions"], auth_server_provider=provider, auth=auth)

    def gw() -> Gateway:
        from mcp.server.auth.middleware.auth_context import get_access_token
        tok = get_access_token()
        return gateway.with_token(tok.token if tok else None)

    names = register_snapshot(server, snap, gw)
    _mount_server(app, server, GEMINI_PATH, security)
    return names


def _mount_server(app, server, path: str, security, on_start=None) -> None:
    """Another MCP server at `path` in the gateway's ASGI app: POST only, the
    routes already there kept (the OAuth ones), its lifespan run inside the
    gateway's."""
    from contextlib import asynccontextmanager
    sub = server.streamable_http_app(streamable_http_path=path, stateless_http=True, json_response=True,
                                     transport_security=security)
    _post_only(sub, path)
    have = {getattr(r, "path", None) for r in app.router.routes}
    app.router.routes.extend(r for r in sub.router.routes if getattr(r, "path", None) not in have)
    outer, inner = app.router.lifespan_context, sub.router.lifespan_context

    @asynccontextmanager
    async def both(a):
        async with outer(a):
            async with inner(sub):
                if on_start is not None:
                    on_start()
                yield

    app.router.lifespan_context = both


def _post_only(app, path: str = "/mcp"):
    """/mcp answers only POST: anything else 405, after the token check (an
    unsigned request still gets the 401 that points to sign-in). Stateless,
    a 2025-era GET stream has nothing to carry and would stay open to Cloud
    Run's timeout, billed; the spec lets a server refuse it with 405."""
    from starlette.responses import Response
    auth = next(r for r in app.router.routes if getattr(r, "path", None) == path).app
    inner = auth.app                                  # RequireAuthMiddleware → the MCP transport

    async def post_only(scope, receive, send):
        if scope["type"] == "http" and scope["method"] != "POST":
            await Response(status_code=405, headers={"Allow": "POST"})(scope, receive, send)
            return
        await inner(scope, receive, send)
    auth.app = post_only


async def _health(request):
    """/mcp/api/health: the gateway's cct_common, as the apps' /api/health
    reports theirs (the admin Status tab's Services list)."""
    from starlette.responses import JSONResponse
    from . import __version__
    from .release import health_fields
    return JSONResponse({"status": "ok", "version": __version__, **health_fields()})


def main(argv=None):
    ap = argparse.ArgumentParser(description="One MCP server for the CCT apps: stdio (local), "
                                             "or --http (the hosted gateway).")
    ap.add_argument("--app", action="append", default=[], help="name=url (repeatable); or CCT_APPS")
    ap.add_argument("--http", action="store_true", help="serve the hosted gateway over HTTP")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8080")))
    ap.add_argument("--site", default=os.environ.get("CCT_SITE_URL", "https://cheapcadtools.com"),
                    help="the public site the gateway and its OAuth live under")
    args = ap.parse_args(argv)
    apps = parse_apps(args.app) or parse_apps(os.environ.get("CCT_APPS", ""))
    if not apps:
        sys.exit("no apps: give --app name=url or set CCT_APPS")
    if not args.http:
        build_server(Gateway(apps)).run("stdio")
        return
    db = os.environ.get("DATABASE_URL")
    if not db:
        sys.exit("the hosted gateway needs DATABASE_URL (the apps' accounts database)")
    import uvicorn
    gemini = os.environ.get("CCT_GEMINI_TOOLS") or None       # the snapshot file, when the Gemini app is on
    tool_apps = parse_apps(os.environ.get("CCT_TOOL_APPS", ""))   # name=url: /mcp/<name> (0.96.0)
    uvicorn.run(build_hosted_app(apps, db, args.site, gemini_snapshot=gemini, tool_apps=tool_apps),
                host=args.host, port=args.port,
                proxy_headers=True, forwarded_allow_ips="*")


if __name__ == "__main__":
    main()
