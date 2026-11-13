"""SQLite via stdlib.

One shared write connection (connect(): event loop + a few worker threads, as before) plus read-only
connections for the heavy catalog reads (grid lists, shelves, search, genres, categories): one per
thread (reader()), opened lazily on the same file. WAL lets them read while the writer writes, so a
cold catalog query in a worker thread never holds the write connection's mutex (which the event loop
needs for every small query). Heavy reads run on a small dedicated pool (run()), so they never queue
behind other to_thread work and the number of reader connections stays bounded.
"""
import asyncio
import functools
import logging
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

log = logging.getLogger("zapp.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS favourites (channel_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, value TEXT, fetched REAL);
CREATE TABLE IF NOT EXISTS watchlater (kind TEXT, id INTEGER, added REAL, PRIMARY KEY (kind, id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS liked (kind TEXT, id INTEGER, added REAL, PRIMARY KEY (kind, id)) WITHOUT ROWID;
"""

READ_THREADS = 4  # heavy catalog reads in flight at once (one reader connection each)
_pool = None


class Conn(sqlite3.Connection):
    """The write connection, plus per-thread read connections on the same file (reader())."""

    def _setup_readers(self, path):
        self._path = path
        self._local = threading.local()
        self._readers = []
        self._rlock = threading.Lock()

    def reader(self) -> sqlite3.Connection:
        """This thread's read-only connection (made on first use)."""
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self._path, check_same_thread=False)  # closed from close(), any thread
            c.execute("PRAGMA query_only = 1")
            self._local.c = c
            with self._rlock:
                self._readers.append(c)
        return c

    def close(self):
        with self._rlock:
            rs, self._readers = self._readers, []
        for c in rs:
            try:
                c.close()
            except sqlite3.Error:
                pass
        super().close()


def reader(conn) -> sqlite3.Connection:
    """The calling thread's read connection of `conn`, or `conn` itself (plain connections, tests)."""
    f = getattr(conn, "reader", None)
    return f() if f is not None else conn


async def run(fn, *args, **kw):
    """fn(*args, **kw) on the catalog read pool (off the event loop)."""
    global _pool
    if _pool is None:
        _pool = ThreadPoolExecutor(READ_THREADS, thread_name_prefix="zapp-db")
    return await asyncio.get_running_loop().run_in_executor(_pool, functools.partial(fn, *args, **kw))


def _stmts(script: str):
    """Split a schema script into statements (ours hold no ';' inside), for execute() inside a transaction
    (executescript() would COMMIT first)."""
    return [x.strip() for x in script.split(";") if x.strip()]


def _cols(conn, table) -> set:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _add_col(conn, table, col, decl) -> bool:
    """ALTER TABLE ADD COLUMN unless the table already has it. True if added."""
    if col in _cols(conn, table):
        return False
    conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
    return True


# ---------- migrations: PRAGMA user_version, see docs/MIGRATIONS.md ----------
def _m1_baseline(conn):
    """0.5 baseline: the whole schema as of 0.5-dev12. Idempotent, so it also upgrades every older DB
    (user_version 0), whatever columns it already has: CREATE IF NOT EXISTS + add-if-missing for the
    columns added after their table (favourites.pos 0.4, plays.sid 0.4, movies/series.fname 0.5)."""
    from . import catalog, devices, playback, settings, stats  # lazy: these import db

    for script in (SCHEMA, settings.SCHEMA, devices.SCHEMA, stats.SCHEMA, playback.RESUME_SCHEMA,
                   catalog.SCHEMA, catalog.SCHEMA_SERIES):
        for st in _stmts(script):
            conn.execute(st)
    if _add_col(conn, "favourites", "pos", "INTEGER"):
        conn.execute("UPDATE favourites SET pos = channel_id")  # favourites keep their order; old rows by id
    _add_col(conn, "plays", "sid", "INTEGER")  # old rows: filled from the series name by playback.py
    for table in ("movies", "series"):  # fname = fold(name), the accent/case-free search key
        _add_col(conn, table, "fname", "TEXT")
        todo = conn.execute(f"SELECT id, name FROM {table} WHERE fname IS NULL").fetchall()
        if todo:
            from .search import fold

            conn.executemany(f"UPDATE {table} SET fname=? WHERE id=?", [(fold(n), i) for i, n in todo])


# Ordered, append only. Entry N (1-based) moves the DB from user_version N-1 to N. Never edit or reorder
# a shipped entry: add a new function at the end.
MIGRATIONS = [
    _m1_baseline,
]
VERSION = len(MIGRATIONS)


def migrate(conn, migrations=None) -> int:
    """Run the pending migrations, each in its own transaction with its user_version bump (all or nothing per
    step). A DB newer than this code (downgrade) is left alone. Returns the version afterwards."""
    ms = MIGRATIONS if migrations is None else migrations
    cur = conn.execute("PRAGMA user_version").fetchone()[0]
    if cur > len(ms):
        log.warning("database schema v%d is newer than this Zapp (v%d): not migrating", cur, len(ms))
        return cur
    for n in range(cur + 1, len(ms) + 1):
        if conn.in_transaction:
            conn.commit()
        conn.execute("BEGIN IMMEDIATE")
        try:
            ms[n - 1](conn)
            conn.execute(f"PRAGMA user_version = {n}")
        except BaseException:
            conn.rollback()
            log.exception("migration %d (%s) failed: rolled back", n, ms[n - 1].__name__)
            raise
        conn.commit()
        log.info("database migrated to v%d (%s)", n, ms[n - 1].__name__)
    return len(ms)


def connect(data_dir: Path) -> sqlite3.Connection:
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / "zapp.db"
    conn = sqlite3.connect(path, check_same_thread=False, factory=Conn)
    conn._setup_readers(path)
    conn.execute("PRAGMA journal_mode=WAL")
    migrate(conn)
    return conn
