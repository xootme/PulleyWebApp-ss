"""
save_to.py — where a customer's designs are saved: "account" (My account)
or "pc" (This PC) (0.94.0; the owner's "two storage options", 2026-12-07, in
E-Box's tab: ONE setting for every CCT app, an account preference beside the
printer settings, kept in the browser when signed out; the default when
signed in is My account, and signed out it is always This PC). Behind the
save_to business setting, off until the owner turns it on: while off nothing
is read, saved or shown, and nothing changes until an app adopts it.

- Kept in the account_prefs row (printer_settings' table), its own column
  save_to: None means never chosen, which is My account. Deleting the account
  deletes the row (accounts.delete_account); "Download all my data" carries it
  in printer_settings.json once chosen.
- GET /api/account says save_to: "account" | "pc" while the setting is on;
  POST /api/account/save_to {save_to} keeps the choice (account_routes).
- The page side (tokens.js): cctTokens.saveTo is "pc" signed out, the
  account's choice (or "account") signed in; cctTokens.setSaveTo(value) keeps
  it in the account, signed in, and in the browser's own copy
  (localStorage "cct-save-to"), which is what a signed-out page reads.
  Signed out, "account" can't be chosen: My account needs a sign-in.
"""
from __future__ import annotations

import time
from typing import Callable, Optional

from .printer_settings import SCHEMA
from .sqlite_db import SqliteDB

VALUES = ("account", "pc")
SIGNED_IN_DEFAULT = "account"
SIGNED_OUT = "pc"
COLUMNS = {"save_to": "TEXT"}
_READY: set = set()                  # databases whose account_prefs has the column


class SaveToError(ValueError):
    """A value that can't be kept, in a sentence that says why."""


def clean(value) -> str:
    if isinstance(value, dict):
        value = value.get("save_to")
    if value not in VALUES:
        raise SaveToError("Save my designs to is account or pc.")
    return value


def effective(signed_in: bool, value: Optional[str]) -> str:
    """Where a save goes: signed out always This PC; signed in, the choice, or My account."""
    if not signed_in:
        return SIGNED_OUT
    return value if value in VALUES else SIGNED_IN_DEFAULT


class SaveTo(SqliteDB):
    """The save_to column of account_prefs, in the accounts database."""

    def __init__(self, path: str, *, clock: Callable[[], float] = time.time):
        super().__init__(path, SCHEMA)
        self._clock = clock
        if self.path not in _READY:
            self._ensure_columns("account_prefs", COLUMNS)
            _READY.add(self.path)

    def get(self, account_id: str) -> Optional[str]:
        """The account's choice, or None (never chosen)."""
        with self._read() as db:
            row = db.execute("SELECT save_to FROM account_prefs WHERE account_id = ?", (account_id,)).fetchone()
        return row["save_to"] if row and row["save_to"] in VALUES else None

    def set(self, account_id: str, value) -> str:
        v = clean(value)
        with self._write() as db:
            db.execute("INSERT INTO account_prefs (account_id, save_to, updated_at) VALUES (?, ?, ?) "
                       "ON CONFLICT (account_id) DO UPDATE SET save_to = excluded.save_to, "
                       "updated_at = excluded.updated_at", (account_id, v, self._clock()))
        return v


__all__ = ["VALUES", "SIGNED_IN_DEFAULT", "SIGNED_OUT", "SaveTo", "SaveToError", "clean", "effective"]
