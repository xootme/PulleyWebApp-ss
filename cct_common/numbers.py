"""
numbers.py — a decimal comma reads as a decimal point (0.96.1).

The owner, 2026-12-12: "ux pulley rec" (UXReview's 2026-12-12 Pulley review,
B1, options a and c). People who write 5,5 do it by habit. Chrome's number
field drops the comma ("5,5" became a 55 mm bore), so the page fixes the
keystroke (static/cct_numbers.js), and the servers read a parameter the same
way, so an MCP agent that sends "5,5" gets 5.5 too:

    from cct_common.numbers import decimal_text
    float(decimal_text("5,5"))      # 5.5

A text with exactly one comma, digits after it and no point is a decimal:
"5,5", ",5", "-4,25", and "1,234" too, which reads 1.234 (the rule has no
thousands separator, as the page doesn't). Anything else is left as it was,
so "1,234.5", "1.234,5" and "1,2,3" still fail float() and are refused with
the parser's own message, never guessed.
"""
from __future__ import annotations

import re

_COMMA_DECIMAL = re.compile(r"\s*[+-]?\d*,\d+\s*")


def decimal_text(raw):
    """`raw` with a lone decimal comma made a point; anything else unchanged
    (a non-string too)."""
    if isinstance(raw, str) and _COMMA_DECIMAL.fullmatch(raw):
        return raw.replace(",", ".")
    return raw
