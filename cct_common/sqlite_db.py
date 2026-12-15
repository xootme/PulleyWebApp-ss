"""
sqlite_db.py — the database plumbing shared by cct_common.tokens and
cct_common.accounts (and any app store built on SqliteDB), which live in
one database.

The store's `path` picks the backend:
- a file path  -> SQLite (local runs, tests, a single-server deploy);
- a postgresql:// URL -> PostgreSQL (Cloud Run: no disk, several servers).

The stores' SQL is written once, in the SQLite dialect, and translated for
Postgres here: `?` placeholders, `INSERT OR IGNORE`, `REAL` timestamps
(DOUBLE PRECISION — Postgres REAL is too coarse for epoch seconds) and
`INTEGER PRIMARY KEY AUTOINCREMENT`. Rows support both row["name"] and
row[0] on either backend. Write `RETURNING id`, not `lastrowid`.

Durability and concurrency (see PulleyWebApp-ss ADR-008 "data safety"):
- SQLite: WAL journal + synchronous=FULL; writes take BEGIN IMMEDIATE, so
  a check-then-write sequence (spend the last token) can't interleave
  across workers or processes.
- Postgres: every write transaction first takes one transaction-scoped
  advisory lock, so writes serialise exactly as they do on SQLite — the
  same guarantee across servers. Each INSERT inside one runs in its own
  savepoint (0.61.4): Postgres aborts the whole transaction on any error,
  so a store that catches an IntegrityError (a credit already there, a
  share code taken) and goes on would fail its next statement, where
  SQLite only undoes the one INSERT. Connections come from a small pool per
  database URL, with server-side prepared statements off so it also works
  behind a transaction-mode pooler (Neon's pooled endpoint, PgBouncer).
- On Postgres the stores' schema statements (CREATE ... IF NOT EXISTS,
  _ensure_columns) wait for the process's first read or write of that
  database (0.87.0, the owner's "neon recs"), so a server started for a
  request that needs no data (a bot, a static file) never wakes Neon. That
  first use runs every store's pending statements, in the order the stores
  were made, in one transaction under the write lock, once per process; it
  can't sit inside another store's transaction, being the first. A store
  made after it runs its own at once, as every store did before.
- integrity_check() and backup() are the SQLite startup check and the
  scheduled copy; on Postgres the provider's backups (Neon point-in-time
  restore) take backup()'s place.
"""
from __future__ import annotations

import atexit
import logging
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Iterator

from . import forksafe

POSTGRES_PREFIXES = ("postgresql://", "postgres://")
_PG_WRITE_LOCK = 0x4343545F4442   # arbitrary constant key: "CCT_DB"

# When this process last used each database (time.monotonic()), for writes
# that can wait until the database is awake anyway (0.86.0: server_use; Neon
# sleeps after 5 quiet minutes, and any query wakes it).
_LAST_USED: dict = {}
# "Awake anyway": used this recently. 60 s since 0.92.1 (the owner's "neon r1 go"; it was
# 240): what rides along follows a real use by at most a minute, so Neon's 5 quiet minutes
# start then, not 4 minutes later.
AWAKE_S = 60
_UNMARKED = threading.local()


def last_used(path) -> float:
    """time.monotonic() of this process's last read or write of `path`; 0 if never."""
    return _LAST_USED.get(str(path), 0.0)


def awake(path, within: float = AWAKE_S) -> bool:
    """Whether this process used `path` in the last `within` seconds, so
    another query now won't be what wakes it (0.92.0)."""
    return time.monotonic() - last_used(path) < within


@contextmanager
def unmarked() -> Iterator:
    """Reads and writes on this thread inside it don't count as using the
    database (last_used): background sweeps that ride along (0.92.0), which
    would otherwise keep a database they only follow awake for ever."""
    _UNMARKED.depth = getattr(_UNMARKED, "depth", 0) + 1
    try:
        yield
    finally:
        _UNMARKED.depth -= 1


def _mark(path) -> None:
    if not getattr(_UNMARKED, "depth", 0):
        _LAST_USED[path] = time.monotonic()


# Postgres schema setup at the first use (0.87.0). _PENDING: URL -> stores
# made before it, in order; _WARM: URLs whose first use has run them;
# _SCHEMA_DONE: (URL, statement) already run, which a store with the same
# schema skips. A forked worker keeps its parent's (the database has them).
_PENDING: dict = {}
_WARM: set = set()
_SCHEMA_DONE: set = set()
_SCHEMA_LOCK = threading.RLock()

# 0.100.1 (the owner's "neon a", 2026-12-14): the schema's first run in a
# process may meet a connection the database broke while it woke (Neon after
# a suspend; ebox-test exited 1 at start on one). Waits before each retry, on
# a fresh pooled connection: the broken one is discarded, never handed out.
_SCHEMA_RETRY_S = (0.5, 1, 2, 4)
_LOG = logging.getLogger(__name__)


def _broken_connection(exc: BaseException) -> bool:
    """A connection the database or the network broke, worth another try: an
    OperationalError with no SQLSTATE (libpq's own: closed, reset, SSL,
    refused), a connection exception (08xxx), or the server shutting down or
    starting (57P01-57P03). Never an error a statement caused, though some
    are OperationalErrors too (57014 canceled, 40001, 40P01), and never the
    pool's own timeout, which has waited already."""
    try:
        import psycopg
        from psycopg_pool import PoolTimeout
    except ImportError:                      # no Postgres driver: nothing of Postgres to retry
        return False
    if not isinstance(exc, psycopg.OperationalError) or isinstance(exc, PoolTimeout):
        return False
    state = getattr(exc, "sqlstate", None)
    return state is None or state.startswith("08") or state in ("57P01", "57P02", "57P03")
forksafe.renew_after_fork(globals(), "_SCHEMA_LOCK", factory=threading.RLock)


def is_postgres(path) -> bool:
    return str(path).startswith(POSTGRES_PREFIXES)


def _errors(sqlite_error, pg_name):
    errs = [sqlite_error]
    try:
        import psycopg
        errs.append(getattr(psycopg.errors, pg_name) if pg_name != "Error" else psycopg.Error)
    except ImportError:
        pass
    return tuple(errs)


# Catch these rather than sqlite3's own classes, so a store works on both.
INTEGRITY_ERRORS = _errors(sqlite3.IntegrityError, "IntegrityError")
DB_ERRORS = _errors(sqlite3.DatabaseError, "Error")


# ── Postgres translation and connections ─────────────────────────────────

def _pg_sql(sql: str, has_params: bool) -> str:
    if has_params:
        sql = sql.replace("%", "%%").replace("?", "%s")
    if re.match(r"\s*INSERT\s+OR\s+IGNORE\s+INTO", sql, re.I):
        sql = re.sub(r"INSERT\s+OR\s+IGNORE\s+INTO", "INSERT INTO", sql, count=1, flags=re.I)
        sql = sql.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
    return sql


def _pg_ddl(sql: str) -> str:
    sql = re.sub(r"INTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT",
                 "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY", sql, flags=re.I)
    return re.sub(r"\bREAL\b", "DOUBLE PRECISION", sql)


class Row(tuple):
    """A result row readable by position or by column name, like sqlite3.Row."""

    def __new__(cls, values, names):
        row = super().__new__(cls, values)
        row._names = names
        return row

    def __getitem__(self, key):
        if isinstance(key, str):
            return tuple.__getitem__(self, self._names.index(key))
        return tuple.__getitem__(self, key)

    def keys(self):
        return list(self._names)


def _row_factory(cursor):
    if cursor.description is None:
        return lambda values: values
    names = [d.name for d in cursor.description]
    return lambda values: Row(values, names)


_INSERT = re.compile(r"\s*INSERT\b", re.I)


class _PgConnection:
    """Presents a psycopg connection with sqlite3's execute() and SQL dialect."""

    def __init__(self, conn, savepoints: bool = True):
        self._conn = conn
        self._savepoints = savepoints

    def execute(self, sql: str, params=()):
        params = tuple(params) if params else ()
        sql = _pg_sql(sql, bool(params))
        if self._savepoints and _INSERT.match(sql) and self._conn.info.transaction_status == _in_transaction():
            with self._conn.transaction():          # nested: a savepoint, undone alone on an error
                return self._conn.execute(sql, params or None)
        return self._conn.execute(sql, params or None)


def _in_transaction():
    from psycopg import pq
    return pq.TransactionStatus.INTRANS


# 0.92.0 (the owner's "neon fixes rec"): no connection is kept open for its
# own sake. min_size 0, and a connection idle for POOL_IDLE_S is closed, so a
# quiet process holds none and Neon can suspend.
POOL_IDLE_S = 60

# One pool per (process, URL). gunicorn's preload_app imports the app — and
# so opens the pool — in the master, then forks the workers: a pool the
# child inherited shares its sockets with every other worker, and its
# maintenance threads didn't survive the fork. So a child ignores any pool
# it didn't open itself.
_POOLS: dict = {}
_POOLS_LOCK = threading.Lock()
forksafe.renew_after_fork(globals(), "_POOLS_LOCK")


def _pool(url: str):
    from psycopg_pool import ConnectionPool
    key = (os.getpid(), url)
    with _POOLS_LOCK:
        pool = _POOLS.get(key)
        if pool is None:
            pool = ConnectionPool(
                url, min_size=0, max_size=int(os.environ.get("CCT_DB_POOL_MAX", "8")),
                max_idle=POOL_IDLE_S, open=True,
                # Checked (a round trip) before each use: a hosted database
                # closes idle connections and suspends when quiet (Neon, after
                # 5 minutes), so a pooled connection may be dead by the time
                # it's handed out. A dead one is replaced, not returned.
                check=ConnectionPool.check_connection,
                kwargs={"autocommit": True, "row_factory": _row_factory,
                        "prepare_threshold": None})
            _POOLS[key] = pool
        return pool


def close_pool(url: str) -> None:
    """Close this process's connection pool for a database URL (tests, shutdown)."""
    with _POOLS_LOCK:
        pool = _POOLS.pop((os.getpid(), url), None)
    if pool is not None:
        pool.close()


def close_pools() -> int:
    """Close every pool this process opened; the number closed. A pool a
    forked worker inherited from gunicorn's master is the master's, and its
    sockets are the master's too: it is left alone, never closed."""
    me = os.getpid()
    with _POOLS_LOCK:
        mine = [_POOLS.pop(k) for k in [k for k in _POOLS if k[0] == me]]
    for pool in mine:
        try:
            pool.close()
        except Exception:                    # noqa: BLE001 — at exit, the next pool still gets closed
            pass
    return len(mine)


# At exit, before the interpreter finalizes (0.62.10; Pulley's and Gear's
# nights, 2026-11-16): a pool still open then is closed by its __del__ during
# finalization, which joins its worker threads, and Python 3.14 refuses that
# ("PythonFinalizationError: cannot join thread at interpreter shutdown", one
# traceback per gunicorn worker per instance stop, at ERROR). An atexit
# handler runs before finalization, where the join is allowed. Registered
# here, at import, so it runs after the handlers registered later (atexit
# goes last in, first out), such as server_use's last flush, which still
# writes through the pool. A forked worker inherits the handler and closes
# only its own pools.
atexit.register(close_pools)


# ── the store base class ──────────────────────────────────────────────────

class SqliteDB:
    """Base for stores backed by one database — a SQLite file or a Postgres
    URL. Subclasses pass their schema (SQLite dialect); several stores may
    share a database (schemas use IF NOT EXISTS)."""

    def __init__(self, path: str, schema: str):
        self.path = path
        self._schema_pending: list = []
        if self.is_postgres:
            # Under the write lock: several servers starting at once must
            # not race each other creating the same tables. At the
            # database's first use in this process, or now if that's past.
            self._schema_pending = [s.strip() for s in _pg_ddl(schema).split(";") if s.strip()]
            self._schema_wait()
            return
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
        with self._read() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(schema)

    @property
    def is_postgres(self) -> bool:
        return is_postgres(self.path)

    def _connect(self) -> sqlite3.Connection:
        # isolation_level=None lets us issue BEGIN IMMEDIATE ourselves.
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def _schema_wait(self) -> None:
        """Before the database's first use: join the stores waiting for it.
        After: run this store's pending statements now."""
        with _SCHEMA_LOCK:
            if self.path not in _WARM:
                waiting = _PENDING.setdefault(self.path, [])
                if not any(s is self for s in waiting):
                    waiting.append(self)
                return
        self._schema_ready()

    def _schema_ready(self) -> None:
        """Run what's pending: every waiting store's statements at the first
        use, then only this store's (0.87.0)."""
        if self.path in _WARM and not getattr(self, "_schema_pending", None):
            return
        with _SCHEMA_LOCK:
            stores = _PENDING.get(self.path, [])
            stores = stores + [self] if not any(s is self for s in stores) else list(stores)
            todo = []
            for st in stores:
                for stmt in getattr(st, "_schema_pending", []):
                    if (self.path, stmt) not in _SCHEMA_DONE and stmt not in todo:
                        todo.append(stmt)
            if todo:
                for wait in (*_SCHEMA_RETRY_S, None):
                    try:
                        with self._pg_write() as db:  # on an error all stays pending, for the next use
                            for stmt in todo:
                                db.execute(stmt)
                        break
                    except Exception as exc:
                        if wait is None or not _broken_connection(exc):
                            raise
                        # the class and state only: a message may name the host
                        _LOG.warning("cct_common: the schema's connection broke (%s, %s); again in %s s",
                                     type(exc).__name__, getattr(exc, "sqlstate", None), wait)
                        time.sleep(wait)
                _SCHEMA_DONE.update((self.path, s) for s in todo)
            for st in stores:
                st._schema_pending = []
            _PENDING.pop(self.path, None)
            _WARM.add(self.path)

    @contextmanager
    def _pg_write(self) -> Iterator:
        with _pool(self.path).connection() as conn:
            with conn.transaction():
                conn.execute("SELECT pg_advisory_xact_lock(%s)", (_PG_WRITE_LOCK,))
                yield _PgConnection(conn)

    @contextmanager
    def _read(self) -> Iterator:
        _mark(self.path)
        if self.is_postgres:
            self._schema_ready()
            with _pool(self.path).connection() as conn:
                yield _PgConnection(conn)
            return
        db = self._connect()
        try:
            yield db
        finally:
            db.close()

    @contextmanager
    def _write(self) -> Iterator:
        _mark(self.path)
        if self.is_postgres:
            self._schema_ready()
            with self._pg_write() as db:
                yield db
            return
        with self._sqlite_write() as db:
            yield db

    @contextmanager
    def _unlocked_write(self, transaction: bool = True) -> Iterator:
        """A write that needs no ordering against any other (0.86.0:
        server_use's additive upserts, each atomic): on Postgres without the
        global advisory lock and its wait, without a savepoint per INSERT,
        and with transaction=False a single statement in autocommit (one
        round trip). It doesn't count as using the database (last_used).
        SQLite still takes BEGIN IMMEDIATE."""
        if self.is_postgres:
            self._schema_ready()
            with _pool(self.path).connection() as conn:
                if not transaction:
                    yield _PgConnection(conn, savepoints=False)
                    return
                with conn.transaction():
                    yield _PgConnection(conn, savepoints=False)
            return
        with self._sqlite_write() as db:
            yield db

    @contextmanager
    def _sqlite_write(self) -> Iterator:
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")
        finally:
            db.close()

    def _ensure_columns(self, table: str, columns: dict) -> None:
        """Add columns that a newer version of a schema introduced to a
        database created by an older one ({name: "TYPE ..."}). On Postgres
        they wait with the store's schema (0.87.0)."""
        if self.is_postgres:
            self._schema_pending = getattr(self, "_schema_pending", []) + [
                f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {name} {_pg_ddl(decl)}"
                for name, decl in columns.items()]
            self._schema_wait()
            return
        with self._write() as db:
            have = {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}
            for name, decl in columns.items():
                if name not in have:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")

    def integrity_check(self) -> list[str]:
        """Problems found in the database; an empty list means healthy.
        Run at startup and refuse to charge if it isn't empty. (On Postgres:
        that the database answers — its storage is the provider's to check.)"""
        try:
            with self._read() as db:
                if self.is_postgres:
                    db.execute("SELECT 1").fetchone()
                    return []
                rows = [r[0] for r in db.execute("PRAGMA integrity_check").fetchall()]
        except DB_ERRORS as e:
            return [str(e)]
        return [] if rows == ["ok"] else rows

    def backup(self, dest_path: str) -> str:
        """Consistent copy of the live SQLite database to dest_path, taken
        without stopping writers (SQLite's online backup API). Returns
        dest_path. Copy the result off the server: a backup on the same disk
        dies with it. Postgres databases are backed up by their provider."""
        if self.is_postgres:
            raise NotImplementedError("Postgres: use the provider's backups "
                                      "(e.g. Neon point-in-time restore)")
        parent = os.path.dirname(os.path.abspath(dest_path))
        os.makedirs(parent, exist_ok=True)
        tmp = dest_path + ".partial"
        src = self._connect()
        try:
            dst = sqlite3.connect(tmp)
            try:
                src.backup(dst)
                # The copy inherits WAL mode from the live file, and a WAL
                # database grows -wal/-shm side files whenever it's opened.
                # A backup should be one self-contained file.
                dst.execute("PRAGMA journal_mode=DELETE")
            finally:
                dst.close()
        finally:
            src.close()
        os.replace(tmp, dest_path)
        return dest_path
