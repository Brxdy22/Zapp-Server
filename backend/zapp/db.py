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
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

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


def connect(data_dir: Path) -> sqlite3.Connection:
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / "zapp.db"
    conn = sqlite3.connect(path, check_same_thread=False, factory=Conn)
    conn._setup_readers(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    # 0.4: favourites keep their order (AerioTV sync is ordered); old rows sort by id
    if "pos" not in {r[1] for r in conn.execute("PRAGMA table_info(favourites)")}:
        conn.execute("ALTER TABLE favourites ADD COLUMN pos INTEGER")
        conn.execute("UPDATE favourites SET pos = channel_id")
        conn.commit()
    return conn
