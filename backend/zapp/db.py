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
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

log = logging.getLogger("zapp.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS favourites (profile_id INTEGER NOT NULL DEFAULT 1, channel_id INTEGER NOT NULL, pos INTEGER,
  PRIMARY KEY (profile_id, channel_id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, value TEXT, fetched REAL);
CREATE TABLE IF NOT EXISTS watchlater (profile_id INTEGER NOT NULL DEFAULT 1, kind TEXT NOT NULL, id INTEGER NOT NULL,
  added REAL, PRIMARY KEY (profile_id, kind, id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS liked (profile_id INTEGER NOT NULL DEFAULT 1, kind TEXT NOT NULL, id INTEGER NOT NULL,
  added REAL, PRIMARY KEY (profile_id, kind, id)) WITHOUT ROWID;
"""

READ_THREADS = 4  # heavy catalog reads in flight at once (one reader connection each)
_pool = None


BUSY_MS = 5000  # main write connection: also used on the event loop, so no longer than the old default
STATS_BUSY_MS = 10000  # stats / reader connections (worker threads only)
IDLE_TX = 30.0  # s between tend() checks: a transaction open at two checks in a row is ended
FAST_FAIL = 0.5  # s: a "locked" faster than this did not wait for a lock (stale snapshot)
CHECKPOINT_EVERY = 300.0  # s between PASSIVE WAL checkpoints (upkeep())


def _locked(e) -> bool:
    s = str(e).lower()
    return "locked" in s or "busy" in s


class Safe(sqlite3.Connection):
    """A connection that heals the "stuck transaction" lock (0.6-dev71).

    Python's sqlite3 opens a transaction (BEGIN) before an INSERT/UPDATE/DELETE. When that write gets
    "database is locked" (another connection writing) and the caller swallows the error without rollback(),
    the transaction stays open with no write lock; the next SELECT on this connection then pins a read
    snapshot inside it, and every later write fails at once with SQLITE_BUSY_SNAPSHOT ("database is
    locked", the busy timeout never waits for it) until someone ends the transaction. The WAL cannot be
    checkpointed past that snapshot either, so it grows without bound.

    Here a write that fails "locked" while a transaction is open always rolls it back (so nothing is left
    behind, whatever the caller does with the error). That is safe: had this transaction written anything, it
    would hold the write lock and could not get "locked", so no pending row is dropped. When the failure was
    instant (the stale snapshot case, no busy wait) the write is retried once at once; after a real lock wait
    it is not, so the event loop never waits twice."""

    def _heal(self, e, t0, fn, *a):
        if not (_locked(e) and self.in_transaction):
            raise e
        try:
            self.rollback()
        except sqlite3.Error:
            raise e from None
        if time.monotonic() - t0 > FAST_FAIL:
            raise e  # a real lock wait: clean state now, the caller decides
        log.warning("db: stale transaction ended after %s, retrying once", e)
        try:
            return fn(*a)
        except sqlite3.OperationalError as e2:
            if _locked(e2) and self.in_transaction:
                self.rollback()  # never leave the retry's transaction behind either
            raise

    def execute(self, sql, params=(), /):
        t0 = time.monotonic()
        try:
            return super().execute(sql, params)
        except sqlite3.OperationalError as e:
            return self._heal(e, t0, super().execute, sql, params)

    def executemany(self, sql, seq, /):
        seq = seq if isinstance(seq, (list, tuple)) else list(seq)  # a retry needs the rows again
        t0 = time.monotonic()
        try:
            return super().executemany(sql, seq)
        except sqlite3.OperationalError as e:
            return self._heal(e, t0, super().executemany, sql, seq)


def tend(conn) -> bool:
    """Called every IDLE_TX s (upkeep()). A transaction seen open at two calls in a row is most likely one a
    write path left behind (no commit / rollback after an error): end it with commit(). Commit, not rollback:
    a read-only one just ends (frees the stale snapshot), and should a real write be in it, nothing is lost.
    Real write transactions here are short (ms), so two hits 30 s apart are rare and harmless. True when it
    ended one. No I/O when nothing is open."""
    if not conn.in_transaction:
        conn._zapp_tx = False
        return False
    if not getattr(conn, "_zapp_tx", False):
        conn._zapp_tx = True  # first sighting: look again next time
        return False
    conn._zapp_tx = False
    try:
        conn.commit()
        log.warning("db: open transaction left behind, committed")
    except sqlite3.Error as e:
        log.warning("db: open transaction left behind, rolled back (%s)", e)
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
    return True


def open_file(path, **kw) -> sqlite3.Connection:
    """sqlite3.connect() + synchronous=NORMAL (dev108). With WAL that is still crash-safe (a power cut can lose
    the last commits, never corrupts); FULL fsyncs the WAL on every commit, NORMAL only at checkpoints."""
    c = sqlite3.connect(path, **kw)
    c.execute("PRAGMA synchronous = NORMAL")
    return c


def _write_file(path, sql, params):
    c = open_file(path, timeout=10)
    try:
        c.execute(f"PRAGMA busy_timeout = {STATS_BUSY_MS}")
        with c:
            c.execute(sql, params)
    finally:
        c.close()


async def write_off(conn, sql, params=()):
    """One big write (guide blob: several MB) + commit in a worker thread on a short connection of its own, so
    neither the event loop nor the shared connection's mutex is held for it. Plain connections (tests): inline."""
    path = getattr(conn, "_path", None)
    if path is None:
        conn.execute(sql, params)
        conn.commit()
        return
    await asyncio.to_thread(_write_file, str(path), sql, params)


def checkpoint(path) -> tuple:
    """PASSIVE WAL checkpoint on a short connection of its own (never holds the shared connection's mutex,
    never waits for readers or writers). -> (busy, wal frames, frames checkpointed)."""
    c = open_file(path, timeout=1)
    try:
        return tuple(c.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone())
    finally:
        c.close()


async def upkeep(conns, path, every=IDLE_TX):
    """Background task: tend() each (connection, its lock or None) every `every` s (a busy lock = skipped this
    round); a PASSIVE checkpoint every CHECKPOINT_EVERY s (worker thread). Runs until cancelled; errors are
    logged, never raised."""
    last_ck = time.monotonic()
    while True:
        await asyncio.sleep(every)
        for c, lock in conns:
            if lock is not None and not lock.acquire(blocking=False):
                continue
            try:
                tend(c)
            except Exception as e:  # never kills the task
                log.debug("db tend: %s", e)
            finally:
                if lock is not None:
                    lock.release()
        if time.monotonic() - last_ck >= CHECKPOINT_EVERY:
            last_ck = time.monotonic()
            try:
                busy, frames, done = await asyncio.to_thread(checkpoint, path)
                if frames > 20000 and done < frames:
                    log.warning("db: WAL checkpoint behind (%d of %d frames)", done, frames)
            except Exception as e:
                log.debug("db checkpoint: %s", e)


class Conn(Safe):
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
            c = open_file(self._path, check_same_thread=False)  # closed from close(), any thread
            c.execute(f"PRAGMA busy_timeout = {STATS_BUSY_MS}")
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


# v2 shapes, frozen here (the module schemas may change later; a shipped migration must not)
_V2_TABLES = {
    "favourites": ("CREATE TABLE favourites (profile_id INTEGER NOT NULL DEFAULT 1, channel_id INTEGER NOT NULL, "
                   "pos INTEGER, PRIMARY KEY (profile_id, channel_id)) WITHOUT ROWID", "channel_id, pos"),
    "watchlater": ("CREATE TABLE watchlater (profile_id INTEGER NOT NULL DEFAULT 1, kind TEXT NOT NULL, "
                   "id INTEGER NOT NULL, added REAL, PRIMARY KEY (profile_id, kind, id)) WITHOUT ROWID",
                   "kind, id, added"),
    "liked": ("CREATE TABLE liked (profile_id INTEGER NOT NULL DEFAULT 1, kind TEXT NOT NULL, id INTEGER NOT NULL, "
              "added REAL, PRIMARY KEY (profile_id, kind, id)) WITHOUT ROWID", "kind, id, added"),
    "resume": ("CREATE TABLE resume (profile_id INTEGER NOT NULL DEFAULT 1, kind TEXT NOT NULL, item INTEGER NOT NULL, "
               "sid INTEGER, name TEXT, pos REAL, dur REAL, updated REAL, PRIMARY KEY (profile_id, kind, item)) "
               "WITHOUT ROWID", "kind, item, sid, name, pos, dur, updated"),
}
V2_INDEXES = ("CREATE INDEX IF NOT EXISTS resume_updated ON resume (updated)",
              "CREATE INDEX IF NOT EXISTS resume_profile ON resume (profile_id, updated)",
              "CREATE INDEX IF NOT EXISTS plays_profile_start ON plays (profile_id, start)")


def _m2_profiles(conn):
    """0.5 profiles: table `profiles` with the Default profile (id 1); profile_id on favourites, watch later,
    liked, resume (part of the primary key: tables rebuilt, rows copied into profile 1), plays and devices
    (added column, default 1). Tables made by m1 on this version already have the column and are kept."""
    from . import profiles

    conn.execute(profiles.SCHEMA)
    conn.execute("INSERT OR IGNORE INTO profiles (id, name, color, emoji, created) VALUES (?, 'Default', ?, '', "
                 "CAST(strftime('%s', 'now') AS REAL))", (profiles.DEFAULT, profiles.DEFAULT_COLOR))
    for table, (create, cols) in _V2_TABLES.items():
        if "profile_id" in _cols(conn, table):
            continue
        conn.execute(f"ALTER TABLE {table} RENAME TO {table}_v1")
        conn.execute(create)
        conn.execute(f"INSERT OR IGNORE INTO {table} (profile_id, {cols}) SELECT 1, {cols} FROM {table}_v1")
        conn.execute(f"DROP TABLE {table}_v1")
    _add_col(conn, "plays", "profile_id", "INTEGER NOT NULL DEFAULT 1")
    _add_col(conn, "devices", "profile_id", "INTEGER NOT NULL DEFAULT 1")
    for st in V2_INDEXES:
        conn.execute(st)


def _m3_login(conn):
    """0.5 Dispatcharr login: table `sessions` (sha256 of the token only, see auth.py); the PIN lock is gone, so
    its hash and cookie secret leave `meta`. One way: an older Zapp on this DB runs with no lock at all."""
    from . import auth

    conn.execute(auth.SCHEMA)
    conn.execute("DELETE FROM meta WHERE key IN ('auth.pin', 'auth.secret')")


def _m4_hidden(conn):
    """0.6 hidden channels / groups per profile (hidden.py) and chan_keys (channels.py: favourites and hidden
    marks follow a channel Dispatcharr made again under a new id). Additive: an older Zapp ignores them."""
    from . import hidden

    for st in _stmts(hidden.SCHEMA):
        conn.execute(st)
    conn.execute("CREATE TABLE IF NOT EXISTS chan_keys (id INTEGER PRIMARY KEY, uuid TEXT, tvg_id TEXT)")


def _m5_clean_sname(conn):
    """0.6 name sort on the clean title: movies/series.sname recomputed with titles.clean (no "NF - " / "4K-NF - "
    tags, no trailing 4K), so "NF - The Swarm" sorts under S. Data only, no new column: sname is already the sort
    key behind every name / year / rating index. Only changed rows are written. An older Zapp reads it fine and its
    next index rebuild writes its own keys back."""
    from .catalog import _sname  # lazy: catalog imports db

    for table in ("movies", "series"):
        if table not in {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
            continue
        rows = conn.execute(f"SELECT id, name, year, sname FROM {table}").fetchall()
        todo = [(new, i) for i, n, y, old in rows if (new := _sname(n, y)) != old]
        if todo:
            conn.executemany(f"UPDATE {table} SET sname=? WHERE id=?", todo)


# v6 new tables, frozen here (the module schemas may change later; a shipped migration must not).
# collections: also in themes.SCHEMA (rebuilt by the theme sync). vod_quality: probe badges (dev47).
# history_hidden: History "Remove" tombstones (dev48).
V6_TABLES = (
    "CREATE TABLE IF NOT EXISTS collections (key TEXT PRIMARY KEY, name TEXT, n INTEGER, y0 INTEGER, y1 INTEGER, "
    "art INTEGER, pop REAL, coll_id INTEGER)",
    "CREATE TABLE IF NOT EXISTS vod_quality (kind TEXT NOT NULL, id INTEGER NOT NULL, flags TEXT, probed REAL, "
    "PRIMARY KEY (kind, id)) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS history_hidden (profile_id INTEGER NOT NULL, kind TEXT NOT NULL, item INTEGER NOT NULL, "
    "at REAL, PRIMARY KEY (profile_id, kind, item)) WITHOUT ROWID",
)
V6_INDEXES = {
    "movies": ("CREATE INDEX IF NOT EXISTS movies_q_added ON movies (q, added)",
               "CREATE INDEX IF NOT EXISTS movies_trend ON movies (trend)"),
    "series": ("CREATE INDEX IF NOT EXISTS series_q_added ON series (q, added)",
               "CREATE INDEX IF NOT EXISTS series_trend ON series (trend)"),
}


def _m6_discovery(conn):
    """0.6-dev43 VOD discovery, additive only: movies/series.q (name quality badge, filled for the rows that have
    one) + trend (TMDB trending rank, NULL until the dev46 fetch), indexes (q, added) and (trend);
    tmdb_text.coll_id (NULL for old rows, captured by the text fill going forward) + index (kind, coll); tables
    collections, vod_quality, history_hidden. An older Zapp ignores all of it."""
    from .titles import clean  # lazy: keep db import-light

    have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table in ("movies", "series"):
        if table not in have:
            continue
        _add_col(conn, table, "q", "TEXT")
        _add_col(conn, table, "trend", "INTEGER")
        for st in V6_INDEXES[table]:
            conn.execute(st)
        rows = conn.execute(f"SELECT id, name, year, q FROM {table}").fetchall()
        todo = [(new, i) for i, n, y, old in rows
                if (new := clean(n or "", y if isinstance(y, int) else None)[1]) != old]
        if todo:
            conn.executemany(f"UPDATE {table} SET q=? WHERE id=?", todo)
    if "tmdb_text" in have:  # made by themes.py at startup: absent on a fresh DB (its SCHEMA has the v6 shape)
        _add_col(conn, "tmdb_text", "coll_id", "INTEGER")
        conn.execute("CREATE INDEX IF NOT EXISTS tmdb_text_coll ON tmdb_text (kind, coll)")
    for st in V6_TABLES:
        conn.execute(st)


def _m7_certs(conn):
    """0.6-dev50 kid profile VOD cap, additive only: table vod_cert (US age ratings per TMDB id, certs.py) +
    index (kind, rank). An older Zapp (dev49: v6) sees v7, logs "newer than this Zapp" and runs as before."""
    from .certs import SCHEMA as CERT_SCHEMA

    for st in CERT_SCHEMA:
        conn.execute(st)


# v8 tables, frozen here (chancolls.SCHEMA may change later; a shipped migration must not).
V8_TABLES = (
    "CREATE TABLE IF NOT EXISTS chan_colls (profile_id INTEGER NOT NULL, coll_id INTEGER NOT NULL, "
    "name TEXT NOT NULL, pos INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (profile_id, coll_id)) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS chan_coll_items (profile_id INTEGER NOT NULL, coll_id INTEGER NOT NULL, "
    "uuid TEXT NOT NULL, pos INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (profile_id, coll_id, uuid)) WITHOUT ROWID",
)


def _m8_chancolls(conn):
    """0.6-dev59 named channel collections per profile (chancolls.py), additive only: tables chan_colls +
    chan_coll_items (keyed by Dispatcharr channel uuid). An older Zapp (dev58: v7) sees v8, logs "newer than
    this Zapp" and ignores them."""
    for st in V8_TABLES:
        conn.execute(st)


def _m9_device_app(conn):
    """0.6-dev68 TV app version per device (devices.py): column devices.app (e.g. "0.6.0", from the X-Zapp-App
    header or the ZappTV/<v> user agent). Additive: an older Zapp (dev67: v8) sees v9, logs "newer than this Zapp"
    and ignores the column."""
    _add_col(conn, "devices", "app", "TEXT")


# v10 tables, frozen here (remap.py uses them; a shipped migration must not change).
# vod_remap: old Dispatcharr movie / series / episode id -> new id (new NULL = "pending": an unmatched title user rows
# still point at, kept with its name / year / tmdb id so a later build can still match it). ep_keys: episode id ->
# (series id, season, episode), for moving episode marks when a series is made again under new ids.
V10_TABLES = (
    "CREATE TABLE IF NOT EXISTS vod_remap (kind TEXT NOT NULL, old INTEGER NOT NULL, new INTEGER, how TEXT, at REAL, "
    "name TEXT, year INTEGER, tmdb_id INTEGER, PRIMARY KEY (kind, old)) WITHOUT ROWID",
    "CREATE INDEX IF NOT EXISTS vod_remap_new ON vod_remap (kind, new)",
    "CREATE TABLE IF NOT EXISTS ep_keys (id INTEGER PRIMARY KEY, sid INTEGER, season INTEGER, ep INTEGER, at REAL)",
    "CREATE INDEX IF NOT EXISTS ep_keys_sid ON ep_keys (sid)",
)
EP_SE = r"S(\d{1,3})\s*E(\d{1,4})"  # "Show · S1 E2 · Title" (resume / plays names)


def _m10_remap(conn):
    """0.6-dev75 VOD id remap, additive only: tables vod_remap + ep_keys, index plays (sid). ep_keys is seeded from
    what is known today: AerioTV progress (season / ep columns), then the "S1 E2" in resume / plays names. The
    remap itself (rewriting user rows to new ids) runs in the index build, not here. An older Zapp (dev74: v9)
    logs "newer than this Zapp" and ignores the tables."""
    import re

    for st in V10_TABLES:
        conn.execute(st)
    have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "plays" in have:
        conn.execute("CREATE INDEX IF NOT EXISTS plays_sid ON plays (sid)")
    rows = []
    if "aerio_progress" in have:
        rows += conn.execute("SELECT item, sid, season, ep FROM aerio_progress WHERE kind = 'episode' AND item IS NOT "
                             "NULL AND season IS NOT NULL AND ep IS NOT NULL").fetchall()
    se = re.compile(EP_SE, re.I)
    for t in ("resume", "plays"):
        if t not in have:
            continue
        for item, sid, name in conn.execute(f"SELECT item, sid, name FROM {t} WHERE kind = 'episode' AND name IS NOT "
                                            "NULL"):
            m = se.search(name or "")
            if m and str(item).isdigit():
                rows.append((int(item), sid, int(m.group(1)), int(m.group(2))))
    if rows:
        conn.executemany("INSERT OR IGNORE INTO ep_keys (id, sid, season, ep, at) VALUES (?, ?, ?, ?, "
                         "CAST(strftime('%s', 'now') AS REAL))", rows)


# v11 table, frozen here (reports.py reads / writes it; a shipped migration must not change).
# reports: one row per channel + kind problem report (merged within an hour). pid / src (s:<session id> or d:<device
# id>) / by: who reported last; facts: JSON captured from memory at report time; undo: JSON snapshot of the channel
# fields an apply changed (before / after). status open | applied | dismissed | undone. Pruned 90 days after updated.
V11_TABLES = (
    "CREATE TABLE IF NOT EXISTS reports (id INTEGER PRIMARY KEY AUTOINCREMENT, pid INTEGER, src TEXT, "
    "cid INTEGER NOT NULL, ch_uuid TEXT, kind TEXT NOT NULL, note TEXT, facts TEXT, n INTEGER NOT NULL DEFAULT 1, "
    "kid INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'open', action TEXT, undo TEXT, created REAL, "
    "updated REAL, by TEXT)",
    "CREATE INDEX IF NOT EXISTS reports_key ON reports (cid, kind, status, updated)",
    "CREATE INDEX IF NOT EXISTS reports_updated ON reports (updated)",
)


def _m11_reports(conn):
    """0.6-dev139 Report a problem (reports.py), additive only: table reports + indexes (merge lookup, prune / list
    order). An older Zapp (dev138: v10) logs "newer than this Zapp" and ignores the table."""
    for st in V11_TABLES:
        conn.execute(st)


def _m12_device_cfg(conn):
    """1.1.4-dev1 server-pushed TV config (devices.py): column devices.tvcfg (TEXT, JSON of one TV's override, NULL =
    follow the all-TVs default in meta "tv.cfg"). Additive: 1.1.3 (v11 code) logs "newer than this Zapp" and ignores
    the column (its SELECT names its columns)."""
    _add_col(conn, "devices", "tvcfg", "TEXT")


# Ordered, append only. Entry N (1-based) moves the DB from user_version N-1 to N. Never edit or reorder
# a shipped entry: add a new function at the end.
MIGRATIONS = [
    _m1_baseline,
    _m2_profiles,
    _m3_login,
    _m4_hidden,
    _m5_clean_sname,
    _m6_discovery,
    _m7_certs,
    _m8_chancolls,
    _m9_device_app,
    _m10_remap,
    _m11_reports,
    _m12_device_cfg,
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


def v2_indexes(conn):
    """The v2 profile indexes, for module schemas run on bare connections (tests); no-op once migrated."""
    for st in V2_INDEXES:
        try:
            conn.execute(st)
        except sqlite3.OperationalError:
            pass  # table not there (yet) on this connection


def connect(data_dir: Path) -> sqlite3.Connection:
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / "zapp.db"
    conn = open_file(path, check_same_thread=False, factory=Conn)
    conn._setup_readers(path)
    conn.execute(f"PRAGMA busy_timeout = {BUSY_MS}")
    conn.execute("PRAGMA journal_mode=WAL")
    migrate(conn)
    return conn
