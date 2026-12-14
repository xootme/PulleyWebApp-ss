"""
agent_tools.py — an app's own MCP tools, served to the hosted gateway (0.96.0;
the PCB Importer cloud move, the owner's "pcb cloud build go", 2026-12-09;
PCBImporter's CLOUD_MOVE_PLAN.md §6 and §9 item 3, the design agreed with
PCBImporter on 2026-11-27).

The CAD generators share six tools (agent_api, mcp_gateway's /mcp). An app
whose work isn't a generator's (PCB Importer's AI Assist: next_task,
propose_board, …) describes its own tools here, and the gateway serves them
at /mcp/<name>, forwarding each call with the caller's token. The gateway
knows no app's logic; the app does it all.

    from cct_common.agent_tools import AgentTool, register_agent_tools

    def next_task(caller, args):          # caller: account_id, session, client
        return tasks.next(caller.account_id, caller.session, label=caller.client)

    register_agent_tools(app, "pcbimporter", [
        AgentTool("next_task", "Take the next task", "The next task the page queued …",
                  {"type": "object", "properties": {}}, next_task),
    ], account=lambda request: store.session_account(bearer(request)),
       instructions="PCB Importer …")

- GET  /api/v1/tools         the list: app, title, instructions, each tool's
                             name, title, description, inputSchema and
                             annotations. An ETag; If-None-Match → 304.
- POST /api/v1/tools/<name>  {"arguments": {...}} → the tool's JSON answer.

- At most MAX_IN (1 MB) in and MAX_OUT (4 MB) out; more is refused with
  code "too_large" (413 in, 500 out).
- The arguments are checked against the tool's schema's top level: a name
  not in its properties, a missing required one, or a value of the wrong
  JSON type is refused, every problem listed ("bad_arguments", 400). What
  is inside an object or a list is the tool's to check.
- The caller: account_id from the app's own `account(request)` (the
  gateway forwards the person's token as a Bearer, an ordinary device
  session, so AccountStore.session_account reads it, 1(a) of the agreed
  design); session, the same token's hash, the assistant's connection
  (agent_tasks' taker); client, the AI client the gateway names
  (server_use's X-CCT-Client). A tool with sign_in=True (the default) is
  refused with SIGN_IN_REQUIRED (401) without an account.
- A refusal the tool raises — a ValueError, or anything with a `code`
  (AgentTaskError) — goes back as {"error", "code"}, 400; anything else is
  a crash, the app's 500.
- TEXTS are the words for each refusal, as the owner approved them
  (2026-12-12: "approve 0.96 words").
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

API_VERSION = 1
MAX_IN = 1024 * 1024
MAX_OUT = 4 * 1024 * 1024
NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
JSON_TYPES = {"string": (str,), "integer": (int,), "number": (int, float), "boolean": (bool,),
              "object": (dict,), "array": (list,), "null": (type(None),)}

# The words for each refusal, by code (the owner, 2026-12-12: "approve 0.96 words").
TEXTS = {
    "too_large_in": "This request is too large: at most {mb} MB.",
    "too_large_out": "The answer is too large to send: over {mb} MB.",
    "unknown_tool": "There is no tool called {name!r}.",
    "sign_in": "Sign in first: reconnect the connector.",
    "no_arguments": "Send a JSON object: {{\"arguments\": {{...}}}}.",
    "unknown_argument": "unknown argument {name!r}",
    "missing_argument": "{name} is required",
    "wrong_type": "{name} must be {kind}",
}

_KIND = {"string": "a string", "integer": "a whole number", "number": "a number",
         "boolean": "true or false", "object": "an object", "array": "a list", "null": "null"}


class ToolRefused(ValueError):
    """A call refused before or after the tool runs; code is what the
    gateway shows after the words."""

    def __init__(self, message: str, code: str, status: int = 400, details: list | None = None):
        super().__init__(message)
        self.code, self.status, self.details = code, status, details or []


@dataclass(frozen=True)
class Caller:
    account_id: str | None
    session: str               # the token's hash: one assistant connection
    client: str = ""           # the AI client, as the gateway names it


@dataclass(frozen=True)
class AgentTool:
    name: str
    title: str
    description: str
    input_schema: dict
    handler: object            # handler(caller, arguments) -> dict | list
    read_only: bool = False
    destructive: bool = False
    idempotent: bool = False
    sign_in: bool = True
    open_world: bool = False

    def __post_init__(self):
        if not NAME.match(self.name):
            raise ValueError(f"a tool's name is lower-case letters, digits and _: not {self.name!r}")
        s = self.input_schema
        if not isinstance(s, dict) or s.get("type") != "object" or not isinstance(s.get("properties", {}), dict):
            raise ValueError(f"{self.name}: input_schema must be a JSON schema of type object")
        if not (self.title and self.description):
            raise ValueError(f"{self.name}: a tool needs a title and a description")

    def to_json(self) -> dict:
        schema = {"properties": {}, **self.input_schema}
        return {"name": self.name, "title": self.title, "description": self.description,
                "inputSchema": schema, "signIn": self.sign_in,
                "annotations": {"title": self.title, "readOnlyHint": self.read_only,
                                "destructiveHint": self.destructive, "idempotentHint": self.idempotent,
                                "openWorldHint": self.open_world}}


@dataclass
class ToolSet:
    app: str
    tools: list
    title: str = ""
    instructions: str = ""
    by_name: dict = field(init=False)

    def __post_init__(self):
        self.by_name = {}
        for t in self.tools:
            if t.name in self.by_name:
                raise ValueError(f"two tools called {t.name!r}")
            self.by_name[t.name] = t

    def to_json(self) -> dict:
        return {"api_version": API_VERSION, "app": self.app, "title": self.title or self.app,
                "instructions": self.instructions, "tools": [t.to_json() for t in self.tools]}

    def etag(self) -> str:
        body = json.dumps(self.to_json(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return '"' + hashlib.sha256(body.encode("utf-8")).hexdigest()[:32] + '"'


def check_arguments(tool: AgentTool, arguments) -> dict:
    """The arguments, if the schema's top level allows them; else every
    problem, refused at once."""
    if not isinstance(arguments, dict):
        raise ToolRefused(TEXTS["no_arguments"], "bad_arguments")
    props = tool.input_schema.get("properties", {})
    problems = [TEXTS["unknown_argument"].format(name=k) for k in arguments if k not in props]
    for name in tool.input_schema.get("required", []):
        if arguments.get(name) is None:
            problems.append(TEXTS["missing_argument"].format(name=name))
    for name, value in arguments.items():
        spec = props.get(name)
        if not isinstance(spec, dict) or value is None:
            continue
        kinds = spec.get("type")
        kinds = [kinds] if isinstance(kinds, str) else list(kinds or [])
        kinds = [k for k in kinds if k in JSON_TYPES]
        if kinds and not any(_is(value, k) for k in kinds):
            problems.append(TEXTS["wrong_type"].format(name=name, kind=" or ".join(_KIND[k] for k in kinds)))
        elif "enum" in spec and value not in spec["enum"]:
            problems.append(f"{name} must be one of {', '.join(str(c) for c in spec['enum'])}")
    if problems:
        raise ToolRefused("; ".join(problems), "bad_arguments", details=problems)
    return arguments


def _is(value, kind: str) -> bool:
    if kind in ("integer", "number") and isinstance(value, bool):
        return False                                  # JSON's true is not a number
    if kind == "integer" and isinstance(value, float):
        return value.is_integer()
    return isinstance(value, JSON_TYPES[kind])


def session_of(token: str | None) -> str:
    """The assistant's connection, as agent_tasks names its taker: the token's
    hash, never the token."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:32] if token else ""


def _bearer(request) -> str | None:
    h = request.headers.get("Authorization", "")
    if h[:7].lower() != "bearer ":
        return None
    return h[7:].strip() or None


def register_agent_tools(app, name: str, tools: list, *, account=None, instructions: str = "",
                         title: str = "", prefix: str = "/api/v1") -> ToolSet:
    """The two routes on a Flask app; the ToolSet. account(request) ->
    account id or None: the app's own sign-in reading (a Bearer the gateway
    forwards is a device session)."""
    from flask import Response, jsonify, request

    from .server_use import CLIENT_HEADER
    toolset = ToolSet(name, list(tools), title=title, instructions=instructions)
    listing = toolset.to_json()
    etag = toolset.etag()

    def refused(e: ToolRefused):
        return jsonify({"error": str(e), "code": e.code, "details": e.details}), e.status

    def list_route():
        if etag in [t.strip() for t in request.headers.get("If-None-Match", "").split(",")]:
            return Response(status=304, headers={"ETag": etag})
        r = jsonify(listing)
        r.headers["ETag"] = etag
        return r

    def call_route(tool_name):
        try:
            tool = toolset.by_name.get(tool_name)
            if tool is None:
                raise ToolRefused(TEXTS["unknown_tool"].format(name=tool_name), "unknown_tool", 404)
            if (request.content_length or 0) > MAX_IN:
                raise ToolRefused(TEXTS["too_large_in"].format(mb=MAX_IN // 2**20), "too_large", 413)
            raw = request.get_data(cache=False)
            if len(raw) > MAX_IN:
                raise ToolRefused(TEXTS["too_large_in"].format(mb=MAX_IN // 2**20), "too_large", 413)
            try:
                body = json.loads(raw or b"null")
            except ValueError:
                body = None
            if not isinstance(body, dict):
                raise ToolRefused(TEXTS["no_arguments"], "bad_arguments")
            arguments = check_arguments(tool, body.get("arguments", {}))
            token = _bearer(request)
            acct = account(request) if account is not None else None
            if tool.sign_in and not acct:
                raise ToolRefused(TEXTS["sign_in"], "SIGN_IN_REQUIRED", 401)
            caller = Caller(acct, session_of(token), request.headers.get(CLIENT_HEADER, "")[:80])
            try:
                result = tool.handler(caller, arguments)
            except ToolRefused:
                raise
            except Exception as e:
                code = getattr(e, "code", None)
                if code is None and not isinstance(e, ValueError):
                    raise                                   # a crash: the app's own 500
                raise ToolRefused(str(e), str(code or "BAD_REQUEST"),
                                  details=list(getattr(e, "details", []) or [])) from None
            out = json.dumps(result, ensure_ascii=False).encode("utf-8")
            if len(out) > MAX_OUT:
                raise ToolRefused(TEXTS["too_large_out"].format(mb=MAX_OUT // 2**20), "too_large", 500)
            return Response(out, mimetype="application/json")
        except ToolRefused as e:
            return refused(e)

    app.add_url_rule(f"{prefix}/tools", "agent_tools_list", list_route, methods=["GET"])
    app.add_url_rule(f"{prefix}/tools/<tool_name>", "agent_tools_call", call_route, methods=["POST"])
    return toolset
