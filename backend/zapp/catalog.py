"""Local movie index (SQLite) for the Movies grid, plus a slow background
TMDB fill for genres and popularity.

Index: every Dispatcharr movie (DB-only API paging, no provider traffic),
built in the background at start and rebuilt daily. Sort, filter, search and
paging run in SQL here, so the grid never waits on Dispatcharr.

TMDB fill: one /movie/<id> call per distinct tmdb_id that has no row yet in
tmdb_meta (kept for good: resumable, new titles only after a rebuild).
Throttled (FILL_RATE req/s, FILL_RATE_BUSY while a movie plays), backs off on
429, small batches that yield to the event loop. Titles opened in the app
write their TMDB answer here too, so they are never fetched twice.
"""
import asyncio
import logging
import re
import time
from collections import Counter
from datetime import datetime

from .body import Body

log = logging.getLogger("zapp.catalog")

SCHEMA = """
CREATE TABLE IF NOT EXISTS movies (
  id INTEGER PRIMARY KEY, uuid TEXT, name TEXT, sname TEXT, year INTEGER,
  drating REAL, rating REAL, tmdb_id INTEGER, poster INTEGER, added REAL,
  dur INTEGER, dgenres TEXT, genres TEXT, pop REAL, few INTEGER DEFAULT 0, seen REAL);
CREATE INDEX IF NOT EXISTS movies_sname ON movies (sname);
CREATE INDEX IF NOT EXISTS movies_year ON movies (year, sname);
DROP INDEX IF EXISTS movies_rating;
CREATE INDEX IF NOT EXISTS movies_rating_d ON movies (few, rating DESC, sname);
CREATE INDEX IF NOT EXISTS movies_added ON movies (added);
CREATE INDEX IF NOT EXISTS movies_pop ON movies (pop);
CREATE INDEX IF NOT EXISTS movies_tmdb ON movies (tmdb_id);
CREATE TABLE IF NOT EXISTS tmdb_meta (
  tmdb_id INTEGER PRIMARY KEY, genres TEXT, pop REAL, vote REAL, votes INTEGER,
  ok INTEGER, fetched REAL);
"""

PAGE_SIZE = 60
BUILD_TTL = 86400  # index rebuilt daily
FILL_RATE = 15  # TMDB requests/s (TMDB allows ~40-50)
FILL_RATE_BUSY = 4  # while a movie plays
FILL_BATCH = 40
FILL_RETRY = 86400  # failed (non-404) ids retried after a day
FEW_VOTES = 25  # TMDB votes below this: sorted after real ratings
GEN_EVERY = 60  # during the fill, cached list bodies are refreshed at most this often
SORTS = {
    "name": "sname, id",
    "year": "year DESC, sname, id",  # SQLite: NULLs last in DESC
    "year_asc": "year IS NULL, year, sname, id",
    "rating": "few, rating DESC, sname, id",
    "rating_asc": "rating IS NULL, few, rating, sname, id",
    "added": "added DESC, id DESC",
    # recent titles (this year and 2 back) first by TMDB popularity, then 3-6 years back, then the rest
    "popular": ("pop IS NULL, (CASE WHEN year BETWEEN CAST(strftime('%Y','now') AS INTEGER) - 2 "
                "AND CAST(strftime('%Y','now') AS INTEGER) THEN 0 "
                "WHEN year BETWEEN CAST(strftime('%Y','now') AS INTEGER) - 6 "
                "AND CAST(strftime('%Y','now') AS INTEGER) THEN 1 ELSE 2 END), pop DESC, id"),
}
ARTICLE = re.compile(r"^(the|a|an)\s+", re.I)
LEAD = re.compile(r"^[\W_]+")


def _sname(name: str) -> str:
    s = LEAD.sub("", (name or "").strip())
    return ARTICLE.sub("", s).lower() or s.lower()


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


# denormalise TMDB data into movies (effective genres / rating / popularity):
# TMDB first (same numbers as the title page), Dispatcharr's as the fallback
_APPLY = """
UPDATE movies SET
  pop = (SELECT t.pop FROM tmdb_meta t WHERE t.tmdb_id = movies.tmdb_id AND t.ok = 1),
  genres = COALESCE(NULLIF((SELECT t.genres FROM tmdb_meta t WHERE t.tmdb_id = movies.tmdb_id AND t.ok = 1), ''), dgenres),
  rating = COALESCE((SELECT t.vote FROM tmdb_meta t WHERE t.tmdb_id = movies.tmdb_id AND t.ok = 1), drating),
  few = COALESCE((SELECT t.votes < {few} FROM tmdb_meta t WHERE t.tmdb_id = movies.tmdb_id AND t.ok = 1), 0)
""".format(few=FEW_VOTES)


class Catalog:
    def __init__(self, dc, db, tmdb, busy=lambda: False):
        self.dc = dc
        self.db = db
        self.tmdb = tmdb
        self.busy = busy
        db.executescript(SCHEMA)
        # old index format / spike test rows: gone
        db.execute("DELETE FROM cache WHERE key IN ('vodindex', 'vodspike') OR key LIKE 'vodfail:%'")
        db.commit()
        row = db.execute("SELECT value FROM meta WHERE key='catalog_built'").fetchone()
        self.built_at = float(row[0]) if row else 0.0
        self.gen = 0
        self.gen_at = 0.0
        self.bodies: dict[str, Body] = {}
        self.build_task = None
        self.build_fail = 0.0
        self.fill_task = None
        self.fill_fail = 0.0  # TMDB unreachable: next fill run after 10 min
        self.fill_state = {"running": False, "rate": 0.0, "started": None, "fetched": 0}
        self._next = 0.0  # rate limiter: earliest next request start
        self._pause = 0.0  # 429 backoff until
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
        await asyncio.sleep(15)  # let the live guide load first
        while True:
            self.ensure()
            await asyncio.sleep(1800)

    def ensure(self):
        stale = time.time() - self.built_at > BUILD_TTL
        if stale and (self.build_task is None or self.build_task.done()) and time.time() - self.build_fail > 60:
            self.build_task = asyncio.create_task(self._build())
        elif (self.ready and self.tmdb.on and (self.fill_task is None or self.fill_task.done())
              and time.time() - self.fill_fail > 600):
            self.fill_task = asyncio.create_task(self._fill())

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

    # ---------- index build ----------
    async def _build(self):
        """Pages through Dispatcharr's movie list (DB only), 4 pages at a time."""
        t0 = time.time()
        stamp = t0
        try:
            async def fetch(n):
                for attempt in range(3):
                    r = await self.dc.get("/api/vod/movies/", params={"page": n, "page_size": 100, "ordering": "id"})
                    if r.status_code == 404:
                        return {}
                    if r.status_code == 200:
                        return r.json()
                    await asyncio.sleep(1 + attempt)
                r.raise_for_status()

            first = await fetch(1)
            pages = -(-int(first.get("count") or 0) // 100)
            page = lambda n: asyncio.sleep(0, first) if n == 1 else fetch(n)
            n = 0
            for i in range(1, pages + 1, 4):
                rows = []
                for d in await asyncio.gather(*(page(k) for k in range(i, min(i + 4, pages + 1)))):
                    for m in (d or {}).get("results") or []:
                        dg = _gjoin((m.get("genre") or "").split(","))
                        rows.append((m["id"], m.get("uuid"), m.get("name") or "", _sname(m.get("name")), m.get("year") or None,
                                     _num(m.get("rating")), _tid(m.get("tmdb_id")), (m.get("logo") or {}).get("id"),
                                     _ts(m.get("created_at")), m.get("duration_secs"), dg, stamp))
                self.db.executemany(
                    "INSERT INTO movies (id, uuid, name, sname, year, drating, tmdb_id, poster, added, dur, dgenres, seen) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET uuid=excluded.uuid, name=excluded.name, "
                    "sname=excluded.sname, year=excluded.year, drating=excluded.drating, tmdb_id=excluded.tmdb_id, "
                    "poster=excluded.poster, added=excluded.added, dur=excluded.dur, dgenres=excluded.dgenres, seen=excluded.seen",
                    rows)
                self.db.commit()
                n += len(rows)
                await asyncio.sleep(0)
            if pages and n:
                self.db.execute("DELETE FROM movies WHERE seen < ?", (stamp,))
                self.db.execute(_APPLY)
                self.built_at = time.time()
                self.db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('catalog_built', ?)", (str(self.built_at),))
                self.db.commit()
                self._bump(True)
            log.info("movie index: %d movies from %d pages in %.1f s", n, pages, time.time() - t0)
            if self.tmdb.on and (self.fill_task is None or self.fill_task.done()):
                self.fill_task = asyncio.create_task(self._fill())
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self.build_fail = time.time()
            log.warning("movie index build failed: %s (retry in 60 s)", type(e).__name__)

    # ---------- TMDB fill ----------
    def note(self, tid: int, t: dict):
        """A TMDB movie answer from the title page (trimmed, has 'pop')."""
        if not tid or not isinstance(t, dict) or "pop" not in t:
            return
        self._store([(tid, _gjoin(t.get("genres") or []), t.get("pop"), t.get("vote"), t.get("votes") or 0, 1, time.time())])

    def _store(self, rows):
        self.db.executemany("INSERT OR REPLACE INTO tmdb_meta (tmdb_id, genres, pop, vote, votes, ok, fetched) "
                            "VALUES (?,?,?,?,?,?,?)", rows)
        ids = [r[0] for r in rows if r[5] == 1]
        if ids:
            self.db.execute(_APPLY + f" WHERE tmdb_id IN ({','.join('?' * len(ids))})", ids)
        self.db.commit()
        self._bump()

    def _todo(self, n):
        return [r[0] for r in self.db.execute(
            "SELECT m.tmdb_id FROM movies m LEFT JOIN tmdb_meta t ON t.tmdb_id = m.tmdb_id "
            "WHERE m.tmdb_id IS NOT NULL AND (t.tmdb_id IS NULL OR (t.ok < 0 AND t.fetched < ?)) "
            "GROUP BY m.tmdb_id ORDER BY MAX(m.year) DESC LIMIT ?",  # newest first: Popular needs them
            (time.time() - FILL_RETRY, n)).fetchall()]

    async def _slot(self):
        while True:
            now = time.time()
            if now < self._pause:
                await asyncio.sleep(self._pause - now)
                continue
            gap = 1 / (FILL_RATE_BUSY if self.busy() else FILL_RATE)
            if now >= self._next:
                self._next = now + gap
                return
            await asyncio.sleep(self._next - now)

    async def _one(self, tid):
        """tmdb_meta row, or None to retry later in this run."""
        hit = self.tmdb._cached(f"tmdb:movie:{tid}")  # opened before: no request
        if isinstance(hit, dict) and "pop" in hit:
            return (tid, _gjoin(hit.get("genres") or []), hit.get("pop"), hit.get("vote"), hit.get("votes") or 0, 1, time.time())
        for attempt in range(5):
            await self._slot()
            try:
                r = await self.tmdb.api.get(f"/movie/{tid}", params={"language": "en-US"})
            except Exception as e:  # never str(e): it can hold the request URL
                log.debug("fill %s: %s", tid, type(e).__name__)
                await asyncio.sleep(2 + attempt * 3)
                continue
            if r.status_code == 200:
                d = r.json()
                self.fill_state["fetched"] += 1
                return (tid, _gjoin(g.get("name") for g in d.get("genres") or []), round(d.get("popularity") or 0, 3),
                        _num(d.get("vote_average")), d.get("vote_count") or 0, 1, time.time())
            if r.status_code == 404:
                return (tid, "", None, None, 0, 0, time.time())
            if r.status_code == 429:
                try:
                    wait = float(r.headers.get("retry-after") or 0)
                except ValueError:
                    wait = 0
                wait = max(wait, 2) * (2 ** attempt)
                self._pause = max(self._pause, time.time() + wait)
                log.info("fill: TMDB 429, pausing %.0f s", wait)
                continue
            log.info("fill %s: HTTP %s", tid, r.status_code)
            return (tid, "", None, None, 0, -1, time.time())  # retried after FILL_RETRY
        return (tid, "", None, None, 0, -1, time.time())

    async def _fill(self):
        st = self.fill_state
        st.update(running=True, started=time.time(), fetched=0)
        t0, n0 = time.time(), 0
        try:
            while True:
                ids = self._todo(FILL_BATCH)
                if not ids:
                    break
                # FILL_BATCH requests in flight at most; the limiter spaces them
                rows = await asyncio.gather(*(self._one(t) for t in ids))
                if all(r[5] < 0 for r in rows):  # TMDB down: keep them unfilled, try later
                    self.fill_fail = time.time()
                    log.warning("tmdb fill: batch failed, retry in 10 min")
                    break
                self._store(rows)
                n0 += len(rows)
                st["rate"] = round(n0 / max(time.time() - t0, 1), 1)
                await asyncio.sleep(0.05)  # yield
            if n0:
                log.info("tmdb fill: %d titles in %.0f s (%d requests)", n0, time.time() - t0, st["fetched"])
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
        total = self.db.execute("SELECT COUNT(DISTINCT tmdb_id) FROM movies WHERE tmdb_id IS NOT NULL").fetchone()[0]
        done = self.db.execute("SELECT COUNT(*) FROM tmdb_meta WHERE ok >= 0 AND tmdb_id IN "
                               "(SELECT tmdb_id FROM movies WHERE tmdb_id IS NOT NULL)").fetchone()[0]
        out = {"on": self.tmdb.on, "ready": self.ready, "total": total, "done": done,
               "pct": round(100 * done / total, 1) if total else (100.0 if self.ready else 0.0),
               "running": self.fill_state["running"], "rate": self.fill_state["rate"]}
        self._fill_stat = (time.time(), out)
        return out

    # ---------- queries ----------
    @staticmethod
    def _like(s):
        return "%" + s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"

    def movies(self, sort="year", q="", year_from=None, year_to=None, min_rating=None, genres=(), all_genres=True,
               tmdb=False, page=1) -> Body:
        key = f"{sort}|{q}|{year_from}|{year_to}|{min_rating}|{','.join(genres)}|{all_genres}|{tmdb}|{page}"
        hit = self.bodies.get(key)
        if hit:
            return hit
        where, args = [], []
        if q:
            where.append("name LIKE ? ESCAPE '\\'")
            args.append(self._like(q))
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
            g = [f"instr(genres, ?) > 0" for _ in genres]
            where.append("(" + (" AND " if all_genres else " OR ").join(g) + ")")
            args += [f"|{x}|" for x in genres]
        if tmdb:
            where.append("tmdb_id IS NOT NULL")
        w = (" WHERE " + " AND ".join(where)) if where else ""
        count = self.db.execute(f"SELECT COUNT(*) FROM movies{w}", args).fetchone()[0]
        rows = self.db.execute(
            f"SELECT id, uuid, name, year, rating, tmdb_id, poster, dur FROM movies{w} ORDER BY {SORTS[sort]} LIMIT ? OFFSET ?",
            args + [PAGE_SIZE, (page - 1) * PAGE_SIZE]).fetchall()
        items = [{"id": r[0], "uuid": r[1], "name": r[2], "year": r[3], "rating": r[4], "tmdb_id": r[5],
                  "poster": r[6], "duration": r[7]} for r in rows]
        b = Body({"count": count, "page": page, "more": page * PAGE_SIZE < count, "items": items, "index": True})
        if len(self.bodies) > 400:
            self.bodies.clear()
        self.bodies[key] = b
        return b

    def genres(self) -> Body:
        hit = self.bodies.get("\0genres")
        if hit:
            return hit
        c = Counter()
        for (g,) in self.db.execute("SELECT genres FROM movies WHERE genres != ''"):
            c.update(x for x in g.split("|") if x)
        out = {"genres": [{"name": k, "count": v} for k, v in c.most_common() if v >= 3], "ready": self.ready}
        b = self.bodies["\0genres"] = Body(out)
        return b

    def by_tmdb(self, tids) -> dict:
        """tmdb id -> first catalogue row [id, name, year, poster, rating]."""
        out = {}
        tids = list(tids)
        for i in range(0, len(tids), 500):
            part = tids[i:i + 500]
            for r in self.db.execute(f"SELECT tmdb_id, id, name, year, poster, rating FROM movies "
                                     f"WHERE tmdb_id IN ({','.join('?' * len(part))}) ORDER BY id", part):
                out.setdefault(r[0], list(r[1:]))
        return out
