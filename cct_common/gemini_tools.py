"""
gemini_tools.py — CheapCADTools for the Gemini app (Google Connected Apps;
the owner's "gemini build go", 2026-11-27).

Google's policy: a connected app declares every tool at registration and
"must not expose dynamic discovery functions ... or generic runtime
dispatchers", and a published version's schemas are frozen. So this set has
no list_apps or describe and no `app` argument: each generator gets
check_<gen> (the design's dimensions, warnings, Auto-fix and its files'
price) and export_<gen> (a download link for its files), the generator's own
parameters as typed fields; plus balance. 15 tools for today's 7 generators.

The set is a snapshot, made from the apps' describe() (snapshot()), kept as a
versioned file (gemini_tools_v1.json, in the gateway's deploy folder) and
served unchanged at /mcp/gemini/v1 (mcp_gateway.build_hosted_app,
gemini_snapshot=). drift() compares the file with what the apps describe
now: a parameter added, removed or changed is listed before it can break the
frozen version, and a change means a new version (v2).

    python -m cct_common.gemini_tools snapshot --app pulleys=https://... --out gemini_tools_v1.json
    python -m cct_common.gemini_tools drift gemini_tools_v1.json --app ...    # exit 1 on a difference

A parameter whose choices depend on another (choices_by) can't be said in a
flat schema without oneOf, which Google discourages: it takes every choice,
its description says which go with what, and check_<gen> reports a bad
combination as the app always has. Per-part parameters repeat with the
app's prefixes (p2_teeth, "pulley 2"). Export is marked destructive here:
Google asks that of tools that spend money (it spends tokens when the link is
opened), so Gemini confirms each one. The /mcp connector is unchanged.
The tool descriptions and the instructions are the owner's ("gemini tool texts ok", 2026-11-30).
"""
from __future__ import annotations

import argparse
import inspect
import json
import sys
from typing import Literal, Optional

SNAPSHOT_VERSION = 1
SCHEMA = "cct-gemini-tools"
JSON_TYPES = {"integer": "integer", "number": "number", "boolean": "boolean", "string": "string", "enum": "string"}
PY_TYPES = {"integer": int, "number": float, "boolean": bool, "string": str}

# The owner's words ("gemini tool texts ok", 2026-11-30): frozen once registered with Google.
INSTRUCTIONS = (
    "CheapCADTools designs mechanical parts: timing belt pulleys, roller-chain sprockets, involute gears, "
    "worm gears, bevel gears, planetary gear sets and 3D-printed bearings. Each generator has two tools: "
    "check_<generator> gives the design's dimensions, any spec warnings, a suggested fix and what its files "
    "would cost in tokens; export_<generator> returns a download link for the files. Call check first and "
    "put a suggested fix's values into the next check yourself, until there are no warnings. Export only "
    "after the person agrees to the cost: tokens are taken when they open the link. balance shows the "
    "account's tokens. All sizes are mm.")
CHECK_DESCRIPTION = ("Check a {title} design ({summary}): its dimensions, spec warnings, a suggested fix "
                     "(fix, and up to three in fixes) and what its files would cost in tokens. Changes nothing.")
EXPORT_DESCRIPTION = ("Make a {title} design's files ({formats}) as one zip and return its download link for "
                      "the person. Costs tokens when they open the link: check first and ask them.")
BALANCE_DESCRIPTION = "The signed-in account's token balance."


class SnapshotError(ValueError):
    """A describe() this set can't be made from (a parameter name that isn't a word, a missing part)."""


def tool_key(app: str) -> str:
    key = app.replace("-", "_")
    if not key.isidentifier():
        raise SnapshotError(f"not a tool name: {app!r}")
    return key


def _field(p: dict, label: str = "") -> dict:
    t = p.get("type")
    if t not in JSON_TYPES:
        raise SnapshotError(f"{p.get('name')!r}: no JSON type for {t!r}")
    out: dict = {"type": JSON_TYPES[t]}
    words = [str(p.get("help") or p["name"]).strip()]
    if label:
        words.append(f"({label})")
    if p.get("unit"):
        words.append(f"in {p['unit']}")
    if t == "enum":
        choices = list(p.get("choices") or [])
        by = p.get("choices_by") or {}
        for other, table in by.items():                    # every choice; which go with what, in words
            for value, allowed in table.items():
                choices += [c for c in allowed if c not in choices]
                words.append(f"With {other}={value}: {', '.join(map(str, allowed))}.")
        if not choices:
            raise SnapshotError(f"{p['name']!r}: an enum with no choices")
        out["enum"] = [str(c) for c in choices]
    for key, schema_key in (("min", "minimum"), ("max", "maximum")):
        if p.get(key) is not None and t in ("integer", "number"):
            out[schema_key] = p[key]
    if p.get("default") is not None:
        words.append(f"Default {p['default']}.")
    out["description"] = " ".join(words)
    return out


def _properties(desc: dict) -> dict:
    props: dict = {}
    prefixes = desc.get("prefixes") or {}
    for p in desc.get("params") or []:
        name = str(p.get("name") or "")
        if not name.isidentifier():
            raise SnapshotError(f"{desc.get('app')}: a parameter name isn't a word: {name!r}")
        props[name] = _field(p)
        if p.get("per_part"):
            for prefix, label in prefixes.items():
                props[prefix + name] = _field(p, label)
    return props


def tools_for(app: str, desc: dict) -> list:
    """check_<app> and export_<app> from one app's describe()."""
    key, title = tool_key(app), desc.get("title") or app
    summary = desc.get("summary") or title
    params = _properties(desc)
    formats = sorted({f for part in desc.get("parts") or [] for f in part.get("formats") or []})
    parts = [part["id"] for part in desc.get("parts") or []]
    if not formats or not parts:
        raise SnapshotError(f"{app}: describe() lists no parts or formats")
    export_props = {**params,
                    "formats": {"type": "array", "items": {"type": "string", "enum": formats},
                                "description": "The file formats to make. Default: all."},
                    "parts": {"type": "array", "items": {"type": "string", "enum": parts},
                              "description": "Which parts. Default: every part the design has."}}
    return [
        {"name": f"check_{key}", "app": app, "kind": "check", "title": f"Check a {title} design",
         "description": CHECK_DESCRIPTION.format(title=title, summary=summary),
         "inputSchema": {"type": "object", "properties": params, "additionalProperties": False},
         "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True,
                         "openWorldHint": False}},
        {"name": f"export_{key}", "app": app, "kind": "export", "title": f"Export a {title} design's files",
         "description": EXPORT_DESCRIPTION.format(title=title, formats=", ".join(f.upper() for f in formats)),
         "inputSchema": {"type": "object", "properties": export_props, "additionalProperties": False},
         "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False,
                         "openWorldHint": False}},
    ]


def snapshot(describes: dict) -> dict:
    """The tool set from {app: describe() JSON}, in the apps' order, then balance."""
    tools = [t for app, desc in describes.items() for t in tools_for(app, desc)]
    tools.append({"name": "balance", "app": next(iter(describes), ""), "kind": "balance",
                  "title": "Token balance", "description": BALANCE_DESCRIPTION,
                  "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
                  "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True,
                                  "openWorldHint": False}})
    names = [t["name"] for t in tools]
    if len(set(names)) != len(names):
        raise SnapshotError(f"two tools by one name: {names}")
    return {"schema": SCHEMA, "version": SNAPSHOT_VERSION, "instructions": INSTRUCTIONS, "tools": tools}


def drift(saved: dict, now: dict) -> list:
    """What differs between a saved snapshot and one made now: one line each, [] when none."""
    out = []
    a = {t["name"]: t for t in saved.get("tools", [])}
    b = {t["name"]: t for t in now.get("tools", [])}
    for name in sorted(set(a) - set(b)):
        out.append(f"{name}: gone")
    for name in sorted(set(b) - set(a)):
        out.append(f"{name}: new")
    for name in sorted(set(a) & set(b)):
        pa, pb = a[name]["inputSchema"]["properties"], b[name]["inputSchema"]["properties"]
        for field in sorted(set(pa) - set(pb)):
            out.append(f"{name}.{field}: gone")
        for field in sorted(set(pb) - set(pa)):
            out.append(f"{name}.{field}: new")
        for field in sorted(set(pa) & set(pb)):
            if pa[field] != pb[field]:
                out.append(f"{name}.{field}: changed")
        for key in ("description", "title", "annotations"):
            if a[name].get(key) != b[name].get(key):
                out.append(f"{name}: its {key} changed")
    if saved.get("instructions") != now.get("instructions"):
        out.append("the instructions changed")
    return out


# ── serving the snapshot (mcp_gateway) ────────────────────────────────────

def _annotation(prop: dict):
    if "enum" in prop:
        return Optional[Literal[tuple(prop["enum"])]]
    if prop.get("type") == "array":
        return Optional[list[Literal[tuple(prop["items"]["enum"])]]]
    return Optional[PY_TYPES[prop["type"]]]


def register_snapshot(server, snap: dict, gw) -> list:
    """Each snapshot tool on an MCPServer, its schema exactly as saved; gw() is
    the Gateway acting for the caller. The names registered."""
    from mcp.types import ToolAnnotations
    from pydantic import ConfigDict
    from .mcp_gateway import GatewayError

    def make(tool: dict):
        app, kind, props = tool["app"], tool["kind"], tool["inputSchema"]["properties"]

        def call(**kw):
            given = {k: v for k, v in kw.items() if v is not None}
            try:
                g = gw()
                if kind == "balance":
                    return g.balance(app)
                if kind == "export":
                    formats, parts = given.pop("formats", None), given.pop("parts", None)
                    return g.export_link(app, given, formats, parts)
                out = g.check(app, given)
                try:
                    out["price"] = g.quote(app, given)
                except GatewayError as e:
                    out["price"] = {"error": str(e)}
                return out
            except GatewayError as e:
                return {"error": str(e)}

        call.__name__ = tool["name"]
        call.__signature__ = inspect.Signature([
            inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY, default=None, annotation=_annotation(p))
            for name, p in props.items()])
        return call

    names = []
    for tool in snap["tools"]:
        a = tool["annotations"]
        server.tool(name=tool["name"], title=tool["title"], description=tool["description"],
                    annotations=ToolAnnotations(title=tool["title"], read_only_hint=a["readOnlyHint"],
                                                destructive_hint=a["destructiveHint"],
                                                idempotent_hint=a["idempotentHint"],
                                                open_world_hint=a["openWorldHint"]))(make(tool))
        registered = server._tool_manager.get_tool(tool["name"])
        registered.parameters = tool["inputSchema"]                    # exactly as saved: frozen
        base = registered.fn_metadata.arg_model                        # and a name not in it is refused
        registered.fn_metadata.arg_model = type(base.__name__, (base,), {
            "model_config": ConfigDict(**{**base.model_config, "extra": "forbid"})})
        names.append(tool["name"])
    return names


def load(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        snap = json.load(f)
    if snap.get("schema") != SCHEMA or snap.get("version") != SNAPSHOT_VERSION:
        raise SnapshotError(f"{path} isn't a {SCHEMA} v{SNAPSHOT_VERSION} snapshot")
    return snap


def dumps(snap: dict) -> str:
    return json.dumps(snap, indent=1, ensure_ascii=False) + "\n"


def main(argv=None, *, http=None) -> int:
    from .mcp_gateway import Gateway, parse_apps
    ap = argparse.ArgumentParser(prog="python -m cct_common.gemini_tools",
                                 description="The Gemini app's fixed tool set, from the apps' describe().")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("snapshot", help="make the snapshot file")
    s.add_argument("--app", action="append", default=[], required=True, help="name=url, in order (repeatable)")
    s.add_argument("--out", required=True)
    d = sub.add_parser("drift", help="compare a snapshot with what the apps describe now; exit 1 on a difference")
    d.add_argument("snapshot")
    d.add_argument("--app", action="append", default=[], required=True)
    a = ap.parse_args(argv)
    g = Gateway(parse_apps(a.app), http=http, local=False)
    now = snapshot({app: g.describe(app) for app in g.apps})
    if a.cmd == "snapshot":
        with open(a.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(dumps(now))
        print(f"gemini tools: {len(now['tools'])} tools -> {a.out}", flush=True)
        return 0
    lines = drift(load(a.snapshot), now)
    for line in lines:
        print(line, flush=True)
    print(f"gemini tools drift: {len(lines)} difference{'' if len(lines) == 1 else 's'}", flush=True)
    return 1 if lines else 0


if __name__ == "__main__":
    sys.exit(main())
