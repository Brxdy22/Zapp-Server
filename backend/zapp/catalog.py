"""Local movie and series indexes (SQLite) for the Movies and Series grids,
plus a slow background TMDB fill for genres and popularity. One Catalog per
kind (KINDS); both share the TMDB rate limiter (tmdb.slot).

Index: every Dispatcharr movie (DB-only API paging, no provider traffic),
built in the background at start and rebuilt daily. Dispatcharr's movie list
has no category field, so the build pages the list per VOD category (empty
ones answer in ~10 ms); that also yields each movie's categories. Movies seen
in no category (a relation without one) come from one plain list paging. Sort, filter, search and
paging run in SQL here, so the grid never waits on Dispatcharr.

TMDB fill: one /movie/<id> call per distinct tmdb_id that has no row yet in
tmdb_meta (kept for good: resumable, new titles only after a rebuild).
Throttled (FILL_RATE req/s, FILL_RATE_BUSY while a movie plays), backs off on
429, small batches that yield to the event loop. Titles opened in the app
write their TMDB answer here too, so they are never fetched twice.
"""
import asyncio
import json
import logging
import re
import threading
import time
from collections import Counter
from datetime import datetime

from . import db as dbm
from . import remap
from .dispatcharr import ajson
from .body import Body, Lru
from .search import APOS, fold, qforms, unaccent
from .titles import clean, disp
from .playback import _img, card_tag, is_new, recent_cutoff, slide, tmdb_text

log = logging.getLogger("zapp.catalog")

SCHEMA = """
CREATE TABLE IF NOT EXISTS movies (
  id INTEGER PRIMARY KEY, uuid TEXT, name TEXT, sname TEXT, year INTEGER,
  drating REAL, rating REAL, tmdb_id INTEGER, poster INTEGER, added REAL,
  dur INTEGER, dgenres TEXT, genres TEXT, pop REAL, few INTEGER DEFAULT 0, seen REAL, fname TEXT,
  q TEXT, trend INTEGER);
CREATE INDEX IF NOT EXISTS movies_sname ON movies (sname);
CREATE INDEX IF NOT EXISTS movies_year ON movies (year, sname);
DROP INDEX IF EXISTS movies_rating;
CREATE INDEX IF NOT EXISTS movies_rating_d ON movies (few, rating DESC, sname);
CREATE INDEX IF NOT EXISTS movies_added ON movies (added);
CREATE INDEX IF NOT EXISTS movies_pop ON movies (pop);
CREATE INDEX IF NOT EXISTS movies_tmdb ON movies (tmdb_id);
-- Dispatcharr VOD categories (movie type) and movie <-> category links;
-- a movie can sit in several (one per provider relation)
CREATE TABLE IF NOT EXISTS categories (id INTEGER PRIMARY KEY, name TEXT, enabled INTEGER, ord INTEGER);
CREATE INDEX IF NOT EXISTS categories_name ON categories (name);
CREATE TABLE IF NOT EXISTS movie_cats (
  cat INTEGER, movie INTEGER, seen REAL, PRIMARY KEY (cat, movie)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS movie_cats_movie ON movie_cats (movie);
CREATE TABLE IF NOT EXISTS tmdb_meta (
  tmdb_id INTEGER PRIMARY KEY, genres TEXT, pop REAL, vote REAL, votes INTEGER,
  ok INTEGER, fetched REAL);
"""

# Series: same shape; eps = episode count, ryear = last air year (TMDB) or
# start year, used by the Popular recency tiers. TMDB tv ids are their own
# namespace: own meta table.
SCHEMA_SERIES = """
CREATE TABLE IF NOT EXISTS series (
  id INTEGER PRIMARY KEY, uuid TEXT, name TEXT, sname TEXT, year INTEGER, ryear INTEGER,
  drating REAL, rating REAL, tmdb_id INTEGER, poster INTEGER, added REAL,
  eps INTEGER, dgenres TEXT, genres TEXT, pop REAL, few INTEGER DEFAULT 0, seen REAL, fname TEXT,
  q TEXT, trend INTEGER);
CREATE INDEX IF NOT EXISTS series_sname ON series (sname);
CREATE INDEX IF NOT EXISTS series_year ON series (year, sname);
CREATE INDEX IF NOT EXISTS series_ryear ON series (ryear);
CREATE INDEX IF NOT EXISTS series_rating_d ON series (few, rating DESC, sname);
CREATE INDEX IF NOT EXISTS series_added ON series (added);
CREATE INDEX IF NOT EXISTS series_pop ON series (pop);
CREATE INDEX IF NOT EXISTS series_tmdb ON series (tmdb_id);
CREATE TABLE IF NOT EXISTS series_categories (id INTEGER PRIMARY KEY, name TEXT, enabled INTEGER, ord INTEGER);
CREATE INDEX IF NOT EXISTS series_categories_name ON series_categories (name);
CREATE TABLE IF NOT EXISTS series_cats (
  cat INTEGER, item INTEGER, seen REAL, PRIMARY KEY (cat, item)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS series_cats_item ON series_cats (item);
CREATE TABLE IF NOT EXISTS tmdb_tv_meta (
  tmdb_id INTEGER PRIMARY KEY, genres TEXT, pop REAL, vote REAL, votes INTEGER,
  ok INTEGER, fetched REAL, last INTEGER);
"""

# v6 (0.6-dev43, db._m6_discovery): q = quality badge from the name (titles.clean: "4K" or NULL), written at every
# index build; trend = TMDB trending rank (1 = top, NULL = not trending), filled by the trending fetch (dev46).
# Their indexes stay out of SCHEMA: m1 runs SCHEMA on old tables that do not have the columns yet.
V6_COLS = (("q", "TEXT"), ("trend", "INTEGER"))


def refold(conn, table) -> int:
    """dev92: re-derive fname (= fold(name)) for titles whose name holds an apostrophe and whose stored fname is
    still the pre-dev80.1 split fold ("don t"), so "Dont" finds "Don't" without waiting for the next catalog build.
    Derived data only (fname is rebuilt from name by every build); no user row, no schema change; idempotent.
    Startup only: one table scan in SQL (instr) picks the apostrophe names, Python folds only those few."""
    cond = " OR ".join(["instr(name, ?) > 0"] * len(APOS))
    rows = conn.execute(f"SELECT id, name, fname FROM {table} WHERE {cond}", tuple(APOS)).fetchall()
    fix = [(f, i) for i, n, old in rows if (f := fold(n)) != old]
    if fix:
        conn.executemany(f"UPDATE {table} SET fname=? WHERE id=?", fix)
    return len(fix)


def v6_schema(conn, table):
    """The v6 columns (add-if-missing) + indexes of movies / series (same as db._m6_discovery): a no-op on a
    migrated DB, the shape for bare test connections."""
    for col, decl in V6_COLS:
        dbm._add_col(conn, table, col, decl)
    for st in dbm.V6_INDEXES[table]:
        conn.execute(st)


PAGE_SIZE = 60
BUILD_TTL = 86400  # index rebuilt daily
FILL_RATE = 15  # TMDB requests/s (TMDB allows ~40-50)
FILL_RATE_BUSY = 4  # while a movie plays
FILL_BATCH = 40
FILL_RETRY = 86400  # failed (non-404) ids retried after a day
FEW_VOTES = 25  # TMDB votes below this: sorted after real ratings
OVERLAP_POOL = 2000  # most popular titles scored for the genre-overlap fallback
CAT_PROBE = 6  # categories recounted per dwatch VOD probe (cats_moved)
GEN_EVERY = 300  # during the fill, cached bodies (lists, shelves, search) are dropped at most this often
BODIES_MAX = 400  # grid list bodies kept (LRU)
ROW_N = 20  # dev111 smart home row: cards per row (grid page 1, first ROW_N)


def _sorts(yc):
    d = {
        "name": "sname, id",
        "name_desc": "sname DESC, id DESC",
        "added_asc": "added IS NULL, added, id",
        "year": "year DESC, sname, id",  # SQLite: NULLs last in DESC
        "year_asc": "year IS NULL, year, sname, id",
        "rating": "few, rating DESC, sname, id",
        "rating_asc": "rating IS NULL, few, rating, sname, id",
        "added": "added DESC, id DESC",
        "relevance": "added DESC, id DESC",  # with a query: theme search rank (themes.py); without: added
        # recent titles (this year and 2 back) first by TMDB popularity, then 3-6 years back, then the rest
        "popular": (f"pop IS NULL, (CASE WHEN {yc} BETWEEN CAST(strftime('%Y','now') AS INTEGER) - 2 "
                    "AND CAST(strftime('%Y','now') AS INTEGER) THEN 0 "
                    f"WHEN {yc} BETWEEN CAST(strftime('%Y','now') AS INTEGER) - 6 "
                    "AND CAST(strftime('%Y','now') AS INTEGER) THEN 1 ELSE 2 END), pop DESC, id"),
    }
    # TMDB weekly trending rank (trend.py) first, then Most popular; list() reads it in two indexed parts
    d["trending"] = "trend IS NULL, trend, " + d["popular"]
    return d


SORTS = _sorts("year")
WATCH = ("unwatched", "progress", "watched")  # list(ws=)
ARTICLE = re.compile(r"^(the|a|an)\s+", re.I)
LEAD = re.compile(r"^[\W_]+")


def _sname(name: str, year=None) -> str:
    """Name-sort key: the clean display title (titles.clean: no "NF - " / "4K-" tags, no trailing 4K), then no
    leading punctuation or article, lower case, Latin accents dropped (dev65: Étoile with E). Sort only: name / fname (matching, search, TMDB) stay raw."""
    s = LEAD.sub("", unaccent(clean(name or "", year if isinstance(year, int) else None)[0].strip()))
    return ARTICLE.sub("", s) or s


def _qual(name, year=None):
    """movies/series.q: the quality badge of the name ("4K" or None), same as the cards show (titles.clean)."""
    return clean(name or "", year if isinstance(year, int) else None)[1]


def _num(x):
    try:
        return round(float(x), 1) or None
    except (TypeError, ValueError):
        return None


def _tid(x):
    s = str(x or "").strip()
    return int(s) if s.isdigit() and int(s) > 0 else None


def _ts(s):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def _gjoin(gs):
    gs = [g.strip() for g in gs if g and g.strip()]
    return "|" + "|".join(gs) + "|" if gs else ""


def _year(s):
    try:
        return int(str(s)[:4]) or None
    except (TypeError, ValueError):
        return None


# denormalise TMDB data into the index (effective genres / rating / popularity):
# TMDB first (same numbers as the title page), Dispatcharr's as the fallback
def _apply(t, meta, extra=""):
    sub = f"(SELECT t.{{}} FROM {meta} t WHERE t.tmdb_id = {t}.tmdb_id AND t.ok = 1)"
    return (f"UPDATE {t} SET pop = {sub.format('pop')}, "
            f"genres = COALESCE(NULLIF({sub.format('genres')}, ''), dgenres), "
            f"rating = COALESCE({sub.format('vote')}, drating), "
            f"few = COALESCE({sub.format(f'votes < {FEW_VOTES}')}, 0)"
            + (f", ryear = COALESCE({sub.format('last')}, year)" if extra else ""))


def _movie_row(m):
    return (m.get("year") or None, m.get("duration_secs"), _gjoin((m.get("genre") or "").split(",")))


def _series_row(m):
    cp = m.get("custom_properties") or {}
    return (m.get("year") or _year(cp.get("releaseDate")), m.get("episode_count"),
            _gjoin(re.split(r"[,/]", m.get("genre") or "")))


class Kind:
    def __init__(self, **kw):
        self.__dict__.update(kw)


KINDS = {
    "movie": Kind(kind="movie", table="movies", cats="categories", link="movie_cats", col="movie", meta="tmdb_meta",
                  built="catalog_built", path="/api/vod/movies/", ctype="movie", tmdb="movie", extra="dur",
                  out="duration", schema=SCHEMA, row=_movie_row, sorts=SORTS, ryear=False, delay=15, noun="movie"),
    "series": Kind(kind="series", table="series", cats="series_categories", link="series_cats", col="item",
                   meta="tmdb_tv_meta", built="series_built", path="/api/vod/series/", ctype="series", tmdb="tv",
                   extra="eps", out="episodes", schema=SCHEMA_SERIES, row=_series_row, sorts=_sorts("ryear"),
                   ryear=True, delay=60, noun="series"),
}


class Catalog:
    def __init__(self, dc, db, tmdb, busy=lambda: False, kind="movie"):
        self.k = k = KINDS[kind]
        self.dc = dc
        self.db = db
        self.tmdb = tmdb
        self.busy = busy
        db.executescript(k.schema)
        v6_schema(db, k.table)  # no-op once migrated (v6)
        # dev92: stale pre-dev80.1 fname of apostrophe titles ("don t" -> "dont"), once per DB (~50 ms on 46k
        # titles); every catalog build after that writes fold(name) itself
        fk = f"{k.table}_refold92"
        if not db.execute("SELECT 1 FROM meta WHERE key=?", (fk,)).fetchone():
            if n := refold(db, k.table):
                log.info("%s index: re-folded %d apostrophe titles", k.noun, n)
            db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, '1')", (fk,))
        if kind == "movie":
            # old index format / spike test rows: gone
            db.execute("DELETE FROM cache WHERE key IN ('vodindex', 'vodspike') OR key LIKE 'vodfail:%'")
        db.commit()
        row = db.execute("SELECT value FROM meta WHERE key=?", (k.built,)).fetchone()
        self.built_at = float(row[0]) if row else 0.0
        # index from before categories: one early rebuild (old index stays served meanwhile)
        self.recat = self.ready and not db.execute(f"SELECT 1 FROM {k.link} LIMIT 1").fetchone()
        self.apply = _apply(k.table, k.meta, k.ryear)
        self.gen = 0
        self.gen_at = 0.0
        self.bodies = Lru(BODIES_MAX)  # list / genres / categories bodies of this generation
        self.inflight = {}  # body key -> future: one cold build per key, however many askers
        self.on_bump = []  # callbacks after a generation bump (shelves.py warms its slow rows)
        self.themes = None  # themes.Themes (set by it): theme search for list(q=)
        self.qual = None  # quality.Quality (set by main): probe badges on cards (qs), a dict lookup per card
        self.build_task = None
        self.build_fail = 0.0
        self.cat_at = 0  # cats_moved: where the next batch starts
        self.fill_task = None
        self.fill_fail = 0.0  # TMDB unreachable: next fill run after 10 min
        self.fill_state = {"running": False, "rate": 0.0, "started": None, "fetched": 0}
        self.certs = None  # certs.Certs (main): age ratings ride along with the fill call
        self.on_remap = []  # callbacks (kind, stats) after the build moved user rows to new ids (main.py: caches)
        self.on_built = []  # callbacks () after a build stored its rows (main.py: dwatch.vod_built, web + TV refetch)
        self.daily = None  # dwatch.DWatch.daily (main): the daily rebuild goes through the one sync, only while in use
        self.remap_stat = None  # last remap stats (log / Settings)
        self._certs = []
        self._fill_stat = (0.0, None)
        self.loop = asyncio.create_task(self._loop())

    @property
    def ready(self) -> bool:
        return self.built_at > 0

    async def close(self):
        for t in (self.loop, self.build_task, self.fill_task):
            if t:
                t.cancel()

    async def _loop(self):
        await asyncio.sleep(self.k.delay)  # let the live guide (and the movie index) load first
        while True:
            self.ensure()
            await asyncio.sleep(1800)

    def ensure(self):
        stale = time.time() - self.built_at > BUILD_TTL or self.recat
        if stale and (self.build_task is None or self.build_task.done()) and time.time() - self.build_fail > 60:
            if self.ready and not self.recat and self.daily is not None:
                self.daily(self.k.kind)  # daily safety net: dwatch rebuilds it while Zapp is in use (else later)
                return
            self.build_task = asyncio.create_task(self._build())
        elif (self.ready and self.tmdb.on and (self.fill_task is None or self.fill_task.done())
              and time.time() - self.fill_fail > 600):
            self.fill_task = asyncio.create_task(self._fill())

    def reindex(self) -> bool:
        """Settings tab: rebuild now (old index stays served meanwhile). False if one already runs."""
        if self.build_task is not None and not self.build_task.done():
            return False
        self.build_fail = 0.0
        self.build_task = asyncio.create_task(self._build())
        return True

    def refill(self) -> bool:
        """Settings tab: TMDB fill now, titles that failed before included. False if TMDB is off,
        the index is not built yet or a fill already runs (it picks the reset rows up anyway)."""
        if not self.tmdb.on:
            return False
        self.db.execute(f"UPDATE {self.k.meta} SET fetched = 0 WHERE ok < 0")
        self.db.commit()
        self.fill_fail = 0.0
        self._fill_stat = (0.0, None)
        if not self.ready or (self.fill_task is not None and not self.fill_task.done()):
            return False
        self.fill_task = asyncio.create_task(self._fill())
        return True

    async def wait_ready(self, timeout: float):
        self.ensure()
        if not self.ready and self.build_task:
            await asyncio.wait({self.build_task}, timeout=timeout)
        return self.ready

    def _bump(self, force=False):
        if force or time.time() - self.gen_at > GEN_EVERY:
            self.gen += 1
            self.gen_at = time.time()
            self.bodies.clear()
            for f in self.on_bump:
                try:
                    f()
                except Exception as e:
                    log.debug("on_bump: %s", type(e).__name__)

    def rd(self):
        """Read connection of the calling thread (db.reader): heavy reads never hold the write connection."""
        return dbm.reader(self.db)

    async def _memo(self, key, fn, *args, **kw):
        """Cached Body for key on the loop (fast path), else fn(*args, **kw) once on the read pool."""
        hit = self.bodies.get(key)
        if hit is not None:
            return hit
        fk = (self.gen, key)  # a build started before a bump is not shared after it
        f = self.inflight.get(fk)
        if f is None:
            f = self.inflight[fk] = asyncio.ensure_future(dbm.run(fn, *args, **kw))
            f.add_done_callback(lambda _f, fk=fk: self.inflight.pop(fk, None))
        return await asyncio.shield(f)

    # ---------- index build ----------
    async def _dcats(self):
        """Dispatcharr's categories of this kind as [(id, name, enabled)], or None.
        Enabled: on for at least one M3U account (or tied to none)."""
        ct = self.k.ctype
        try:
            r = await self.dc.get("/api/vod/categories/", params={"category_type": ct})
            if r.status_code != 200:
                return None
            d = await ajson(r)
        except Exception as e:
            log.info("vod categories: %s", type(e).__name__)
            return None
        out = []
        for c in d if isinstance(d, list) else d.get("results") or []:
            if c.get("category_type", ct) != ct or not c.get("id") or not (c.get("name") or "").strip():
                continue
            accts = c.get("m3u_accounts") or []
            out.append((int(c["id"]), c["name"].strip(), 1 if not accts or any(a.get("enabled") for a in accts) else 0))
        return out

    async def cats_moved(self) -> dict:
        """{category: titles now} of the categories whose size differs from what the last build indexed ({}: none
        seen). Titles moved between categories (a plugin re-sorting them after an account refresh, maybe after the
        build) change neither the title count nor the newest id, so dwatch also recounts CAT_PROBE categories per
        probe, in turn (one tiny GET each). The batch stays until it matches or a build replaces the counts, so
        dwatch can see the same answer twice before it rebuilds."""
        if self.build_task is not None and not self.build_task.done():
            return {}
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (self.k.built + ":cats",)).fetchone()
        had = json.loads(row[0]) if row else {}
        names = sorted(had)
        if not names:
            return {}
        at = self.cat_at % len(names)
        out = {}
        for name in (names[at:] + names[:at])[:CAT_PROBE]:
            r = await self.dc.get(self.k.path, params={"category": f"{name}|{self.k.ctype}", "page": 1, "page_size": 1})
            if r.status_code != 200:
                continue
            n = int((await ajson(r) or {}).get("count") or 0)
            if n != had[name]:
                out[name] = n
        if not out:
            self.cat_at = at + CAT_PROBE
        return out

    async def _build(self):
        """Pages Dispatcharr's list (DB only) per VOD category, 4 pages at a
        time; a plain list paging only when that misses titles."""
        k = self.k
        t0 = time.time()
        stamp = t0
        w = self._writer()
        wlock = threading.Lock()  # held by the thread using w: a cancelled build closes w only after it

        def call(fn, *a):
            with wlock:
                return fn(w, *a)

        def shut():
            with wlock:
                w.close()  # a transaction left open by a failed write is rolled back

        async def wr(fn, *a):
            """fn(connection, *a): the build's own connection in a worker thread (dev108: the page writes and the
            full-table TMDB UPDATE, ~0.4 s, no longer run on the event loop); plain connections (tests): inline."""
            if w is None:
                return fn(self.db, *a)
            if self.db.in_transaction:  # as _remap: a write left open on the shared connection would hold
                self.db.commit()        # the write lock the build thread waits for
            return await asyncio.to_thread(call, fn, *a)

        try:
            async def fetch(n, extra=None, size=100):
                # created_at: Dispatcharr ignores "id" (not an ordering field) and pages by name; new titles land
                # on the last pages, so a re-import running meanwhile shifts fewer pages
                params = {"page": n, "page_size": size, "ordering": "created_at", **(extra or {})}
                for attempt in range(3):
                    r = await self.dc.get(k.path, params=params)
                    if r.status_code == 404:
                        return {}
                    if r.status_code == 200:
                        return await ajson(r)
                    await asyncio.sleep(1 + attempt)
                r.raise_for_status()

            seen = set()
            calls = 0
            ins = (f"INSERT INTO {k.table} (id, uuid, name, sname, year, drating, tmdb_id, poster, added, {k.extra}, "
                   f"dgenres, seen, fname, q) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET uuid=excluded.uuid, "
                   "name=excluded.name, sname=excluded.sname, fname=excluded.fname, q=excluded.q, year=excluded.year, "
                   "drating=excluded.drating, "
                   "tmdb_id=excluded.tmdb_id, poster=excluded.poster, added=excluded.added, "
                   f"{k.extra}=excluded.{k.extra}, dgenres=excluded.dgenres, seen=excluded.seen")
            lnk = (f"INSERT INTO {k.link} (cat, {k.col}, seen) VALUES (?,?,?) "
                   f"ON CONFLICT(cat, {k.col}) DO UPDATE SET seen=excluded.seen")

            def store(c, part):
                """part: [(category id, answer)] -> rows of all of them, one commit (build writer thread)."""
                rows, links = [], []
                for cid, d in part:
                    for m in (d or {}).get("results") or []:
                        year, extra, dg = k.row(m)
                        rows.append((m["id"], m.get("uuid"), m.get("name") or "", _sname(m.get("name"), year), year,
                                     _num(m.get("rating")), _tid(m.get("tmdb_id")), (m.get("logo") or {}).get("id"),
                                     _ts(m.get("created_at")), extra, dg, stamp, fold(m.get("name")),
                                     _qual(m.get("name"), year)))
                        if cid:
                            links.append((cid, m["id"], stamp))
                        seen.add(m["id"])
                    # executemany per answer, as before (same row order, same conflict outcomes)
                    c.executemany(ins, rows)
                    if links:
                        c.executemany(lnk, links)
                    rows, links = [], []
                c.commit()

            async def run(jobs):
                """jobs: [(page, extra params, category id)], 4 in flight; returns each answer's "count" only
                (dev108: the pages themselves are not kept: a full build held every page of the list in RAM)."""
                nonlocal calls
                out = []
                for i in range(0, len(jobs), 4):
                    part = jobs[i:i + 4]
                    ds = await asyncio.gather(*(fetch(n, ex) for n, ex, _ in part))
                    calls += len(part)
                    await wr(store, [(cid, d) for (_, _, cid), d in zip(part, ds)])
                    out += [int((d or {}).get("count") or 0) for d in ds]
                    del ds
                    await asyncio.sleep(0)
                return out

            total = int((await fetch(1, size=1)).get("count") or 0)
            cats = await self._dcats() if total else None
            sizes = {}  # category -> titles as indexed (cats_moved)
            if cats:
                q = lambda name: {"category": f"{name}|{k.ctype}"}  # noqa: E731
                firsts = await run([(1, q(name), cid) for cid, name, _ in cats])
                sizes = {name: cnt for (_, name, _), cnt in zip(cats, firsts) if cnt}
                rest = [(p, q(name), cid) for (cid, name, _), cnt in zip(cats, firsts)
                        for p in range(2, -(-cnt // 100) + 1)]
                await run(rest)
            if total and len(seen) < total:  # no categories, or titles in none of them
                log.info("%s index: %d of %d in categories, paging the full list", k.noun, len(seen), total)
                await run([(p, None, None) for p in range(1, -(-total // 100) + 1)])
            n = len(seen)
            if n:
                await self._remap(stamp)  # BEFORE the delete: stale rows still hold their name / year / tmdb id
                order = (sorted(cats, key=lambda c: (c[1].casefold() == "uncategorized", c[1].casefold(), c[0]))
                         if cats else None)
                built = time.time()
                await wr(self._finish, stamp, order, built, sizes)
                self.built_at = built
                self._bump(True)
                self.recat = False
                for f in self.on_built:
                    try:
                        f()
                    except Exception as e:
                        log.debug("on_built: %s", type(e).__name__)
            log.info("%s index: %d titles, %d categories, %d calls in %.1f s",
                     k.noun, n, len(cats or ()), calls, time.time() - t0)
            if self.tmdb.on and (self.fill_task is None or self.fill_task.done()):
                self.fill_task = asyncio.create_task(self._fill())
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self.build_fail = time.time()
            log.warning("%s index build failed: %s (retry in 60 s)", k.noun, type(e).__name__)
        finally:
            if w is not None:
                if wlock.acquire(blocking=False):  # no thread on it (the usual case): close here
                    try:
                        w.close()
                    except Exception:
                        pass
                    finally:
                        wlock.release()
                else:  # cancelled while a write runs: the thread closes it when done
                    threading.Thread(target=shut, daemon=True).start()

    def _writer(self):
        """A short write connection of the build's own (WAL: readers and the shared connection keep working; the
        readers see each committed page batch and the final swap as one transaction, as before), or None."""
        path = getattr(self.db, "_path", None)
        if path is None:
            return None
        c = dbm.open_file(str(path), timeout=10, check_same_thread=False)  # to_thread: any worker thread
        c.execute(f"PRAGMA busy_timeout = {dbm.STATS_BUSY_MS}")
        return c

    def _finish(self, c, stamp, order, built, sizes=None):
        """The build's last transaction: stale rows / categories / links out, TMDB data applied, built stamp."""
        k = self.k
        try:
            c.execute(f"DELETE FROM {k.table} WHERE seen < ?", (stamp,))
            if order is not None:
                c.execute(f"DELETE FROM {k.cats}")
                c.executemany(f"INSERT INTO {k.cats} (id, name, enabled, ord) VALUES (?,?,?,?)",
                              [(x[0], x[1], x[2], i) for i, x in enumerate(order)])
                c.execute(f"DELETE FROM {k.link} WHERE seen < ?", (stamp,))
                c.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                          (k.built + ":cats", json.dumps(sizes or {})))
            c.execute(self.apply)
            c.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (k.built, str(built)))
            c.commit()
        except BaseException:
            c.rollback()
            raise

    async def _remap(self, stamp):
        """remap.run for this kind: old ids of titles Dispatcharr made again -> their new ids, user rows rewritten.
        Worker thread on a short connection of its own (the shared write connection, plain test connections:
        inline). Errors never fail the build: nothing moved, stale rows deleted as before (pending rows kept)."""
        k = self.k
        if self.db.in_transaction:
            self.db.commit()
        try:
            path = getattr(self.db, "_path", None)
            st = (await asyncio.to_thread(remap.run_path, str(path), k.kind, stamp) if path
                  else remap.run(self.db, k.kind, stamp))
        except Exception as e:
            log.warning("%s id remap failed: %s", k.noun, e)
            return None
        self.remap_stat = st
        if st["mapped"] or st["pending"] or st["ambiguous"]:
            log.info("%s id remap: %d stale, %d moved (tmdb %d, name %d, known %d, rescued %d), %d ambiguous, "
                     "%d pending, rows %s, %.0f ms (write %.0f ms)", k.noun, st["stale"], st["mapped"], st["tmdb"],
                     st["name"], st["known"], st["rescued"], st["ambiguous"], st["pending"], st["rows"], st["ms"],
                     st["tx_ms"])
        if st["rows"]:
            for f in self.on_remap:
                try:
                    f(k.kind, st)
                except Exception as e:
                    log.debug("on_remap: %s", type(e).__name__)
        return st

    # ---------- TMDB fill ----------
    def _meta_row(self, tid, genres, pop, vote, votes, ok, last=None):
        row = (tid, _gjoin(genres), pop, vote, votes or 0, ok, time.time())
        return row + (last,) if self.k.ryear else row

    def note(self, tid: int, t: dict):
        """A trimmed TMDB answer from the title page (has 'pop')."""
        if not tid or not isinstance(t, dict) or "pop" not in t:
            return
        self._store([self._meta_row(tid, t.get("genres") or [], t.get("pop"), t.get("vote"), t.get("votes"), 1,
                                    _year(t.get("last")))])

    def _store(self, rows):
        k = self.k
        cols = "tmdb_id, genres, pop, vote, votes, ok, fetched" + (", last" if k.ryear else "")
        self.db.executemany(f"INSERT OR REPLACE INTO {k.meta} ({cols}) VALUES ({','.join('?' * len(rows[0]))})", rows)
        ids = [r[0] for r in rows if r[5] == 1]
        if ids:
            self.db.execute(self.apply + f" WHERE tmdb_id IN ({','.join('?' * len(ids))})", ids)
        self.db.commit()
        self._bump()

    def _todo(self, n):
        k = self.k
        return [r[0] for r in self.rd().execute(
            f"SELECT m.tmdb_id FROM {k.table} m LEFT JOIN {k.meta} t ON t.tmdb_id = m.tmdb_id "
            "WHERE m.tmdb_id IS NOT NULL AND (t.tmdb_id IS NULL OR (t.ok < 0 AND t.fetched < ?)) "
            "GROUP BY m.tmdb_id ORDER BY MAX(m.year) DESC LIMIT ?",  # newest first: Popular needs them
            (time.time() - FILL_RETRY, n)).fetchall()]

    async def _one(self, tid):
        """meta row (ok -1: retried after FILL_RETRY)."""
        hit = self.tmdb._cached(f"tmdb:{self.k.tmdb}:{tid}")  # opened before: no request
        if isinstance(hit, dict) and "pop" in hit:
            return self._meta_row(tid, hit.get("genres") or [], hit.get("pop"), hit.get("vote"), hit.get("votes"), 1,
                                  _year(hit.get("last")))
        for attempt in range(5):
            await self.tmdb.slot(FILL_RATE_BUSY if self.busy() else FILL_RATE)
            try:
                ce = getattr(self, "certs", None)
                params = {"language": "en-US"}
                if ce is not None:  # US age rating in the same call (kid VOD cap, certs.py)
                    params["append_to_response"] = "release_dates" if self.k.kind == "movie" else "content_ratings"
                r = await self.tmdb.api.get(f"/{self.k.tmdb}/{tid}", params=params)
            except Exception as e:  # never str(e): it can hold the request URL
                log.debug("fill %s: %s", tid, type(e).__name__)
                await asyncio.sleep(2 + attempt * 3)
                continue
            if r.status_code == 200:
                d = r.json()
                self.fill_state["fetched"] += 1
                if ce is not None and ("release_dates" in d or "content_ratings" in d):
                    from .certs import movie_cert, tv_cert

                    self._certs.append((self.k.kind, tid, movie_cert(d.get("release_dates")) if self.k.kind == "movie"
                                        else tv_cert(d.get("content_ratings"))))
                return self._meta_row(tid, (g.get("name") for g in d.get("genres") or []),
                                      round(d.get("popularity") or 0, 3), _num(d.get("vote_average")),
                                      d.get("vote_count"), 1, _year(d.get("last_air_date")))
            if r.status_code == 404:
                return self._meta_row(tid, [], None, None, 0, 0)
            if r.status_code == 429:
                try:
                    wait = float(r.headers.get("retry-after") or 0)
                except ValueError:
                    wait = 0
                wait = max(wait, 2) * (2 ** attempt)
                self.tmdb.backoff(wait)
                log.info("fill: TMDB 429, pausing %.0f s", wait)
                continue
            log.info("fill %s: HTTP %s", tid, r.status_code)
            return self._meta_row(tid, [], None, None, 0, -1)
        return self._meta_row(tid, [], None, None, 0, -1)

    async def _fill(self):
        st = self.fill_state
        st.update(running=True, started=time.time(), fetched=0)
        t0, n0 = time.time(), 0
        try:
            while True:
                ids = await dbm.run(self._todo, FILL_BATCH)  # grouped scan of the index: off the loop
                if not ids:
                    break
                # FILL_BATCH requests in flight at most; the shared limiter spaces them
                rows = await asyncio.gather(*(self._one(t) for t in ids))
                if all(r[5] < 0 for r in rows):  # TMDB down: keep them unfilled, try later
                    self.fill_fail = time.time()
                    log.warning("tmdb fill (%s): batch failed, retry in 10 min", self.k.noun)
                    break
                self._store(rows)
                if self._certs and getattr(self, "certs", None) is not None:
                    self.certs.note_many(self._certs)
                self._certs = []
                n0 += len(rows)
                st["rate"] = round(n0 / max(time.time() - t0, 1), 1)
                await asyncio.sleep(0.05)  # yield
            if n0:
                log.info("tmdb fill (%s): %d titles in %.0f s (%d requests)", self.k.noun, n0, time.time() - t0,
                         st["fetched"])
                self._bump(True)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("tmdb fill stopped: %s", type(e).__name__)
        finally:
            st["running"] = False

    def fill(self) -> dict:
        at, hit = self._fill_stat
        if hit and time.time() - at < 5:
            return hit
        t, m = self.k.table, self.k.meta
        rd = self.rd()
        total = rd.execute(f"SELECT COUNT(DISTINCT tmdb_id) FROM {t} WHERE tmdb_id IS NOT NULL").fetchone()[0]
        done = rd.execute(f"SELECT COUNT(*) FROM {m} WHERE ok >= 0 AND tmdb_id IN "
                               f"(SELECT tmdb_id FROM {t} WHERE tmdb_id IS NOT NULL)").fetchone()[0]
        out = {"on": self.tmdb.on, "ready": self.ready, "total": total, "done": done,
               "pct": round(100 * done / total, 1) if total else (100.0 if self.ready else 0.0),
               "running": self.fill_state["running"], "rate": self.fill_state["rate"]}
        self._fill_stat = (time.time(), out)
        return out

    def fill_cached(self):
        """fill() answer if fresh (no query), else None."""
        at, hit = self._fill_stat
        return hit if hit and time.time() - at < 5 else None

    # ---------- queries ----------
    # Sync methods read through rd(); the async a*() wrappers serve a memo hit on the loop and run a cold
    # build on the read pool (db.run), so a slow query never stalls the event loop.
    @staticmethod
    def _list_key(sort="year", q="", year_from=None, year_to=None, min_rating=None, genres=(), all_genres=True,
                  tmdb=False, page=1, category="", ws="", marks="{}", coll=0, cap=0, capgen=0):
        # ws: keyed by the marks too (profile + progress scoped); len + hash keeps the key short
        # coll: 0 = off, else 1 + the collections table generation (themes.coll_gen: a rebuild misses the memo)
        w = f"|{ws}|{len(marks)}:{hash(marks)}" if ws else ""
        c = f"|c{coll}" if coll else ""
        if cap:
            c += f"|k{cap}:{capgen}"  # kid VOD cap + ratings generation (certs.py)
        return f"{sort}|{q}|{year_from}|{year_to}|{min_rating}|{','.join(genres)}|{all_genres}|{tmdb}|{page}|{category}{w}{c}"

    async def alist(self, **kw) -> Body:
        if kw.get("coll"):
            kw["coll"] = self._coll_stamp()
        return await self._memo(self._list_key(**kw), self.list, **kw)

    async def arow(self, n=ROW_N, **kw) -> Body:
        """dev111 smart home row: the first n cards of grid page 1 for the same filter (same alist key, so the
        same SQL, kid cap and memo; "See all" then opens on a memo hit). Own small memo per list key."""
        if kw.get("coll"):
            kw["coll"] = self._coll_stamp()
        kw["page"] = 1
        key = "\0row|" + self._list_key(**kw)
        hit = self.bodies.get(key)
        if hit is not None:
            return hit
        gen = self.gen
        b = await self._memo(self._list_key(**kw), self.list, **kw)
        o = json.loads(b.raw)
        items = o.get("items") or []
        out = Body({"count": o.get("count", 0), "items": items[:n], "index": True})
        out.pids = tuple(i["poster"] for i in items[:n] if i.get("poster"))
        return self._keep(gen, key, out)

    def _coll_stamp(self):
        """coll= filter value: 1 + the collections table generation (movies only; series: 0, no filter)."""
        if self.k.kind != "movie":
            return 0
        return 1 + getattr(self.themes, "coll_gen", 0)

    async def agenres(self) -> Body:
        return await self._memo("\0genres", self.genres)

    async def acategories(self) -> Body:
        return await self._memo("\0cats", self.categories)

    @staticmethod
    def _like(s):
        return "%" + s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"

    def list(self, sort="year", q="", year_from=None, year_to=None, min_rating=None, genres=(), all_genres=True,
             tmdb=False, page=1, category="", ws="", marks="{}", coll=0, cap=0, capgen=0) -> Body:
        """ws: watch status filter (unwatched | progress | watched) over marks, Playback.watch_marks JSON
        of this kind (movie: id -> 1 finished / 0 in progress; series: id -> finished episodes).
        coll: movies in a listed TMDB collection (the `collections` table, >= 2 library parts; tmdb_text
        (kind, coll) index); truthy = on (alist passes 1 + coll_gen), movies only.
        sort=trending: TMDB trending rank (trend, 1 = top) then Most popular, as two indexed reads: the ranked
        titles by the (trend) index, then the rest (trend IS NULL) in Most popular order."""
        k = self.k
        if coll and k.kind != "movie":
            coll = 0
        key = self._list_key(sort, q, year_from, year_to, min_rating, genres, all_genres, tmdb, page, category,
                             ws, marks, coll, cap, capgen)
        hit = self.bodies.get(key)
        if hit:
            return hit
        gen, rd = self.gen, self.rd()
        where, args = [], []
        if category:
            where.append(f"id IN (SELECT {k.col} FROM {k.link} WHERE cat IN (SELECT id FROM {k.cats} WHERE name = ?))")
            args.append(category)
        th = self.themes
        rk = th.ranked(k.kind, q, rd) if q and th is not None else None
        if rk is not None:  # theme search: title LIKE or FTS match (titles, keywords, cast, plot...), ranked
            ranked = json.dumps(rk[1])
            if sort != "relevance":
                where.append("id IN (SELECT value FROM json_each(?))")
                args.append(ranked)
        else:
            ranked = None
        if rk is None and q:  # accent/case-free on fname; a punctuation-only query falls back to the raw name
            fs = qforms(q)  # usually one form; apostrophe variants ("don't" / "don t" / "dont") OR'd
            if fs:
                where.append("(" + " OR ".join(["fname LIKE ? ESCAPE '\\'"] * len(fs)) + ")" if len(fs) > 1
                             else "fname LIKE ? ESCAPE '\\'")
                args += [self._like(f) for f in fs]
            else:
                where.append("name LIKE ? ESCAPE '\\'")
                args.append(self._like(q))
        # dev80: the query alone (+ the kid cap), for the "more matches hidden by your filters" hint
        qw, qa = (list(where[1:]), list(args[1:])) if category else (list(where), list(args))
        if rk is not None and sort == "relevance":
            qw.append("id IN (SELECT value FROM json_each(?))")
            qa.append(ranked)
        if year_from:
            where.append("year >= ?")
            args.append(year_from)
        if year_to:
            where.append("year <= ?")
            args.append(year_to)
        if min_rating:
            where.append("rating >= ?")
            args.append(min_rating)
        if genres:
            g = ["instr(genres, ?) > 0" for _ in genres]
            where.append("(" + (" AND " if all_genres else " OR ").join(g) + ")")
            args += [f"|{x}|" for x in genres]
        if tmdb:
            where.append("tmdb_id IS NOT NULL")
        if coll:  # member TMDB ids (themes.coll_tids, cached per collections rebuild) -> movies_tmdb probes
            where.append("tmdb_id IN (SELECT value FROM json_each(?))")
            args.append(th.coll_tids(rd) if th is not None else "[]")
        if cap:  # kid profile: US age rating 1..cap only (vod_cert, kind + rank index); unrated never shows
            where.append("tmdb_id IN (SELECT tmdb_id FROM vod_cert WHERE kind = ? AND rank BETWEEN 1 AND ?)")
            args += [k.kind, cap]
            qw.append(where[-1])
            qa += [k.kind, cap]
        if ws in WATCH:
            ids = "SELECT CAST(key AS INTEGER) FROM json_each(?)"
            # series done = finished episodes reach its episode count (unknown count: never done)
            done = (f"(COALESCE(eps, 0) > 0 AND eps <= json_extract(?, '$.\"' || id || '\"'))" if k.extra == "eps"
                    else "(json_extract(?, '$.\"' || id || '\"') >= 1)")
            if ws == "unwatched":
                where.append(f"id NOT IN ({ids})")
                args.append(marks)
            else:
                where.append(f"id IN ({ids}) AND {'' if ws == 'watched' else 'NOT '}{done}")
                args += [marks, marks]
        w = (" WHERE " + " AND ".join(where)) if where else ""
        order = k.sorts.get(sort) or k.sorts["year"]
        cols = f"id, uuid, name, year, rating, tmdb_id, poster, {k.extra}, added"
        if ranked is not None and sort == "relevance":  # rank order: the position in the ranked id list
            # dev80: filters -> the passing ids (IN list: one ephemeral index), kept in rank order in Python, then
            # only this page's rows. The old JOIN json_each was quadratic with a category on: "christmas" (2.4k
            # matches) took 8 s, a common word minutes.
            order = rk[1]
            if where:
                ok = {r[0] for r in rd.execute(f"SELECT id FROM {k.table}{w} AND id IN (SELECT value FROM json_each(?))",
                                               args + [ranked])}
                order = [i for i in order if i in ok]
            count = len(order)
            pg = order[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]
            got = {r[0]: r for r in rd.execute(f"SELECT {cols} FROM {k.table} WHERE id IN (SELECT value FROM json_each(?))",
                                               (json.dumps(pg),))} if pg else {}
            rows = [got[i] for i in pg if i in got]
        elif sort == "trending":
            count = rd.execute(f"SELECT COUNT(*) FROM {k.table}{w}", args).fetchone()[0]
            rows = self._trending(rd, cols, where, args, (page - 1) * PAGE_SIZE)
        else:
            count = rd.execute(f"SELECT COUNT(*) FROM {k.table}{w}", args).fetchone()[0]
            rows = rd.execute(
                f"SELECT {cols} FROM {k.table}{w} ORDER BY {order} LIMIT ? OFFSET ?",
                args + [PAGE_SIZE, (page - 1) * PAGE_SIZE]).fetchall()
        items = [disp({"id": r[0], "uuid": r[1], "name": r[2], "year": r[3], "rating": r[4], "tmdb_id": r[5],
                       "poster": r[6], k.out: r[7]}) for r in rows]
        # dev93: "New" badge (added lately, not the first import: playback.recent_cutoff, MIN on the added index)
        cut = recent_cutoff(rd.execute(f"SELECT MIN(added) FROM {k.table}").fetchone()[0]) if rows else None
        if cut is not None:
            for it, r in zip(items, rows):
                if is_new(r[8], cut):
                    it["nw"] = 1
        # dev80: a search with filters on (category, years, rating, genres, watch status, collection) also counts
        # every match of the query alone: titles the filters hide get a hint + "Search all" (the Dashboard search
        # box never filters, so the same query found more there). One COUNT, only for a query with filters on.
        alln = None
        if q and qw and (category or year_from or year_to or min_rating or genres or tmdb or coll or ws in WATCH):
            alln = rd.execute(f"SELECT COUNT(*) FROM {k.table} WHERE " + " AND ".join(qw), qa).fetchone()[0]
        if self.qual is not None and self.qual.map:
            for c in items:
                self.qual.apply(c, k.kind, c["id"])
        out = {"count": count, "page": page, "more": page * PAGE_SIZE < count, "items": items, "index": True}
        if alln is not None and alln > count:
            out["all"] = alln
        b = Body(out)
        b.pids = tuple(i["poster"] for i in items if i["poster"])
        return self._keep(gen, key, b)

    def _trending(self, rd, cols, where, args, off):
        """One grid page in Trending order: ranked titles (trend index range, a few dozen rows) then the rest
        (trend IS NULL) in Most popular order. Ties (one title from several providers): popular order."""
        k = self.k
        tw = " WHERE " + " AND ".join(where + ["trend IS NOT NULL"])
        pop = k.sorts["popular"]
        ix = f" INDEXED BY {k.table}_trend"  # the planner scans on small / unanalyzed tables otherwise
        rows = rd.execute(f"SELECT {cols} FROM {k.table}{ix}{tw} ORDER BY trend, {pop} LIMIT ? OFFSET ?",
                          args + [PAGE_SIZE, off]).fetchall()
        need = PAGE_SIZE - len(rows)
        if need <= 0:
            return rows
        nt = len(rows) + off if rows else rd.execute(f"SELECT COUNT(*) FROM {k.table}{ix}{tw}", args).fetchone()[0]
        rw = " WHERE " + " AND ".join(where + ["+trend IS NULL"])  # +: not by the trend index (most rows)
        return rows + rd.execute(f"SELECT {cols} FROM {k.table}{rw} ORDER BY {pop} LIMIT ? OFFSET ?",
                                 args + [need, max(0, off - nt)]).fetchall()

    def _keep(self, gen, key, b):
        """Memo b unless a bump came while it was built (it may hold old data: served once, not kept)."""
        if self.gen == gen:
            self.bodies.put(key, b)
        return b

    movies = list  # old name

    def genres(self) -> Body:
        hit = self.bodies.get("\0genres")
        if hit:
            return hit
        gen = self.gen
        c = Counter()
        for (g,) in self.rd().execute(f"SELECT genres FROM {self.k.table} WHERE genres != ''"):
            c.update(x for x in g.split("|") if x)
        out = {"genres": [{"name": k, "count": v} for k, v in c.most_common() if v >= 3], "ready": self.ready}
        return self._keep(gen, "\0genres", Body(out))

    def categories(self) -> Body:
        """Enabled categories with titles, in Dispatcharr's order (name), Uncategorized last."""
        hit = self.bodies.get("\0cats")
        if hit:
            return hit
        gen = self.gen
        rows = self.cat_counts()
        return self._keep(gen, "\0cats", Body({"categories": [{"name": r[0], "count": r[1]} for r in rows],
                                                "ready": self.ready}))

    def cat_counts(self) -> list:
        """[(name, titles)] of the enabled categories with titles, in Dispatcharr's order."""
        k = self.k
        return self.rd().execute(
            f"SELECT c.name, COUNT(*) FROM {k.cats} c JOIN {k.link} mc ON mc.cat = c.id "
            f"JOIN {k.table} m ON m.id = mc.{k.col} WHERE c.enabled = 1 GROUP BY c.id ORDER BY MIN(c.ord)").fetchall()

    def cats_of(self, mid: int) -> list:
        k = self.k
        return [r[0] for r in self.rd().execute(
            f"SELECT c.name FROM {k.link} mc JOIN {k.cats} c ON c.id = mc.cat "
            f"WHERE mc.{k.col} = ? AND c.enabled = 1 ORDER BY c.ord", (mid,))]

    # Catalog tab shelves (shelves.py): lean cards, index-backed orders, no COUNT
    def _shelf_order(self, sort):
        yc = "ryear" if self.k.ryear else "year"
        return {
            "new": (f"{yc} IS NOT NULL AND {yc} <= CAST(strftime('%Y','now') AS INTEGER)",
                    f"{yc} DESC, added DESC, id DESC"),
            "added": ("added IS NOT NULL", "added DESC, id DESC"),
            "popular": ("pop IS NOT NULL", self.k.sorts["popular"]),
            "genre": ("", "pop DESC, id DESC"),  # movies_pop / series_pop index, NULL pop last
        }.get(sort)

    def _ccols(self):
        """Columns cards() reads, in order (ryear NULL for movies)."""
        return "id, name, year, rating, poster, tmdb_id, genres, added, " + ("ryear" if self.k.ryear else "NULL")

    def cards(self, rows) -> list:
        """_ccols() rows -> shelf cards. poster = zapp URL (Dispatcharr logo, else the TMDB poster),
        backdrop = TMDB backdrop at tile size (/api/vod/image/card/..., both from the cache rows, one batched query), genres (up to 3),
        tag = tile badge (playback.card_tag) or None."""
        tk = self.k.tmdb
        need = list(dict.fromkeys(f"tmdb:{tk}:{r[5]}" for r in rows if r[5]))
        art = {}
        for i in range(0, len(need), 500):
            part = need[i:i + 500]
            for key, po, bd in self.rd().execute(
                    f"SELECT key, json_extract(value, '$.poster'), json_extract(value, '$.backdrop') FROM cache "
                    f"WHERE key IN ({','.join('?' * len(part))}) AND json_valid(value)", part):
                art[key] = (po, bd)
        cut = recent_cutoff(self.rd().execute(f"SELECT MIN(added) FROM {self.k.table}").fetchone()[0]) if rows else None
        cur = time.localtime().tm_year
        out = []
        for r in rows:
            po, bd = art.get(f"tmdb:{tk}:{r[5]}", (None, None))
            out.append(disp({"kind": self.k.kind, "id": r[0], "name": r[1], "year": r[2],
                             "rating": round(r[3], 1) if r[3] else None,
                             "poster": f"/api/vod/poster/{r[4]}" if r[4] else _img("poster", po),
                             "backdrop": _img("card", bd),
                             "genres": [g for g in (r[6] or "").split("|") if g][:3],
                             "tag": card_tag(self.k.kind, r[2], r[8], r[7], cut, cur)}))
            if is_new(r[7], cut):
                out[-1]["nw"] = 1  # dev93: "New" tile badge (same rule as the "Just added" tag)
        if self.qual is not None and self.qual.map:
            for c in out:
                self.qual.apply(c, self.k.kind, c["id"])
        return out

    def card(self, cid: int):
        """One title's lean card from the local index (title page fallback when details fail), or None."""
        try:
            rows = self.rd().execute(f"SELECT {self._ccols()} FROM {self.k.table} WHERE id = ?", (cid,)).fetchall()
        except Exception:  # index not built yet
            return None
        return self.cards(rows)[0] if rows else None

    def shelf(self, sort, genres=(), page=0, n=20) -> list:
        """One shelf page of this kind as lean cards. sort: new|added|popular|genre
        (genre: any of `genres`)."""
        o = self._shelf_order(sort)
        if o is None:
            return []
        where, args = ([o[0]] if o[0] else []), []
        if genres:
            where.append("(" + " OR ".join("instr(genres, ?) > 0" for _ in genres) + ")")
            args += [f"|{g}|" for g in genres]
        elif sort == "genre":
            return []
        sel = f"SELECT {self._ccols()} FROM {self.k.table}"
        if sort == "popular":
            # the Popular sort's year buckets, one index-backed query each (no sort of every row)
            yc = "ryear" if self.k.ryear else "year"
            y = time.localtime().tm_year
            rows, want = [], (page + 1) * n
            for cond, a in ((f"{yc} BETWEEN ? AND ?", [y - 2, y]), (f"{yc} BETWEEN ? AND ?", [y - 6, y - 3]),
                            (f"({yc} IS NULL OR {yc} < ? OR {yc} > ?)", [y - 6, y])):
                rows += self.rd().execute(f"{sel} WHERE pop IS NOT NULL AND {cond} ORDER BY pop DESC, id LIMIT ?",
                                        a + [want - len(rows)]).fetchall()
                if len(rows) >= want:
                    break
            return self.cards(rows[page * n:want])
        w = (" WHERE " + " AND ".join(where)) if where else ""
        rows = self.rd().execute(f"{sel}{w} ORDER BY {o[1]} LIMIT ? OFFSET ?", args + [n, page * n]).fetchall()
        return self.cards(rows)

    def overlap(self, genres, n, skip=()) -> list:
        """Genre-overlap fallback for recommendations: titles sharing most of `genres`,
        then most popular (among the OVERLAP_POOL most popular). `skip`: ids left out."""
        genres = [g for g in genres if g][:6]
        if not genres:
            return []
        score = " + ".join("(instr(genres, ?) > 0)" for _ in genres)
        args = [f"|{g}|" for g in genres]
        rows = self.rd().execute(
            f"SELECT {self._ccols()} FROM (SELECT *, ({score}) AS sc FROM "
            f"(SELECT * FROM {self.k.table} ORDER BY pop DESC, id DESC LIMIT ?)) "
            f"WHERE sc > 0 ORDER BY sc DESC, pop DESC, id DESC LIMIT ?",
            args + [OVERLAP_POOL, n + len(skip)]).fetchall()
        return self.cards([r for r in rows if r[0] not in skip][:n])

    def tmdb_cards(self, tids, skip=()) -> list:
        """Cards for TMDB ids in the library, in the given order (first row per id), `skip` ids left out."""
        tids = [t for t in dict.fromkeys(tids) if isinstance(t, int)][:500]
        if not tids:
            return []
        rows = {}
        for r in self.rd().execute(f"SELECT {self._ccols()} FROM {self.k.table} "
                                 f"WHERE tmdb_id IN ({','.join('?' * len(tids))}) ORDER BY id", tids):
            rows.setdefault(r[5], r)
        return self.cards([r for t in tids if (r := rows.get(t)) and r[0] not in skip])

    def by_tmdb(self, tids) -> dict:
        """tmdb id -> first catalogue row [id, name, year, poster, rating]."""
        out = {}
        tids = [t for t in tids]
        for i in range(0, len(tids), 500):
            part = tids[i:i + 500]
            for r in self.rd().execute(f"SELECT tmdb_id, id, name, year, poster, rating FROM {self.k.table} "
                                     f"WHERE tmdb_id IN ({','.join('?' * len(part))}) ORDER BY id", part):
                out.setdefault(r[0], [x for x in r[1:]])
        return out

    def cat_shelf(self, name, sort, n=20) -> list:
        """Streaming service rows (shelves.py svc:<name>:new|pop): titles of one enabled category (exact
        name: "<Service> Kids" stays its own category) as lean cards. new: release year, newest first
        (future / unknown years last); pop: the Popular sort (recent years by TMDB popularity), titles without
        popularity after, by rating then date added, so a row is never empty while the TMDB fill runs."""
        return self.cards(self._cat_rows(name, sort, n))

    def cat_slides(self, name, n=16) -> list:
        """Service box billboard (shelves.py svc:<name>:hero): the first n titles of the category's pop row
        as Spotlight slides (playback.slide: full-size backdrop, overview, TMDB genres), art and text from
        the local TMDB cache rows only (one batched query, never a request)."""
        rows = self._cat_rows(name, "pop", n)
        tk = self.k.tmdb
        need = list(dict.fromkeys(f"tmdb:{tk}:{r[5]}" for r in rows if r[5]))
        art = {}
        if need:
            for key, *v in self.rd().execute(
                    "SELECT key, json_valid(value), json_extract(value, '$.backdrop'), json_extract(value, '$.poster'), "
                    "json_extract(value, '$.overview'), json_extract(value, '$.genres') FROM cache "
                    f"WHERE key IN ({','.join('?' * len(need))})", need):
                art[key] = tmdb_text(*v)
        cut = recent_cutoff(self.rd().execute(f"SELECT MIN(added) FROM {self.k.table}").fetchone()[0]) if rows else None
        cur = time.localtime().tm_year
        empty = (None, None, "", [])
        return [slide(self.k.kind, r, art.get(f"tmdb:{tk}:{r[5]}", empty), cut, cur) for r in rows]

    def cat_genre(self, name, genres, n=20) -> list:
        """Genre row of one streaming service (shelves.py svc:<name>:g:<Genre>): titles of the category
        with any of `genres`, in the service's Popular order, as lean cards."""
        return self.cards(self._cat_rows(name, "pop", n, genres))

    def _cat_rows(self, name, sort, n, genres=()):
        k = self.k
        yc = "ryear" if k.ryear else "year"
        if sort == "new":
            order = (f"({yc} IS NULL OR {yc} > CAST(strftime('%Y','now') AS INTEGER)), {yc} DESC, "
                     "added DESC, id DESC")
        elif sort == "pop":
            order = k.sorts["popular"].removesuffix(", id") + ", few, rating DESC, added DESC, id DESC"
        else:
            return []
        gw = (" AND (" + " OR ".join("instr(genres, ?) > 0" for _ in genres) + ")") if genres else ""
        rows = self.rd().execute(
            f"SELECT {self._ccols()} FROM {k.table} WHERE id IN (SELECT mc.{k.col} FROM {k.link} mc "
            f"JOIN {k.cats} c ON c.id = mc.cat WHERE c.name = ? AND c.enabled = 1){gw} ORDER BY {order} LIMIT ?",
            (name, *[f"|{g}|" for g in genres], n)).fetchall()
        return rows
