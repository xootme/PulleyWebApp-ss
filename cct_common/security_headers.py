"""
security_headers.py — X-Content-Type-Options: nosniff on every response
served through cct_common (0.71.2; the owner's "nosniff a", 2026-11-15,
from Worm's hardening note of 11-11).

A browser that "sniffs" may treat a file we serve as a type we didn't
declare (a text or JSON answer read as HTML or script); nosniff tells it to
take the Content-Type as given. Every app that registers cct_common
(register_account_routes, register_agent_api, register_admin) gets it on
all its responses, its own pages, error pages and downloads included,
through one Flask after_request; agent_links' WSGI answer sets it itself;
the hosted MCP gateway gets it through nosniff_asgi. A response that sets
the header itself keeps its own value.
"""
from __future__ import annotations

HEADER, VALUE = "X-Content-Type-Options", "nosniff"


def register_nosniff(app) -> None:
    """Once per Flask app (the registrations call it)."""
    if app.extensions.get("cct_nosniff"):
        return

    @app.after_request
    def _cct_nosniff(response):
        response.headers.setdefault(HEADER, VALUE)
        return response

    app.extensions["cct_nosniff"] = True


def nosniff_asgi(app):
    """The ASGI app with the header on every HTTP response (the MCP gateway)."""
    name = HEADER.lower().encode()

    async def with_nosniff(scope, receive, send):
        if scope.get("type") != "http":
            return await app(scope, receive, send)

        async def sending(message):
            if message.get("type") == "http.response.start":
                headers = list(message.get("headers") or [])
                if not any(bytes(k).lower() == name for k, _ in headers):
                    headers.append((name, VALUE.encode()))
                message = {**message, "headers": headers}
            await send(message)

        await app(scope, receive, sending)

    return with_nosniff
