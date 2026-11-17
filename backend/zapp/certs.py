"""US age ratings (TMDB certifications) for the kid profile VOD cap (0.6-dev50).

Table vod_cert (DB v7, db._m7_certs): (kind 'movie'|'series', tmdb_id) -> cert text ('' = TMDB has no US
rating) + rank (1 = mildest; 0 = unknown / unrated / not a US scale: always BLOCKED for a kid) + fetched.

Where ratings come from, cheapest first:
- free: the title page detail calls already carry them (movie release_dates, tv content_ratings: note()), and the
  genre fill of NEW titles appends them to its one call (catalog._one), so no extra request there;
- seed at start from cached title answers (cache table, no request);
- backfill of the rest: GET /movie/<id>/release_dates | /tv/<id>/content_ratings, only while at least one kid
  profile has a VOD cap (kids.py wakes it), shared TMDB limiter at CERT_RATE req/s, at most CERT_DAY calls per
  day (meta 'cert.day'), kid-friendly genres (Family, Animation, Kids) first, then most popular. A failed batch
  waits RETRY s. Rows are kept for good (a rating rarely changes); 404 = '' (blocked).

Allowed sets (allowed()): local ids of one kind under a cap, one indexed query, memoised per (kind, cap, gen);
gen bumps when new ratings land, so kid list bodies rebuild and nobody else pays anything.
"""
import asyncio
import datetime as dt
import logging
import time

from . import db as dbm

log = logging.getLogger("zapp.certs")

SCHEMA = ("CREATE TABLE IF NOT EXISTS vod_cert (kind TEXT NOT NULL, tmdb_id INTEGER NOT NULL, cert TEXT, "
          "rank INTEGER NOT NULL DEFAULT 0, fetched REAL, PRIMARY KEY (kind, tmdb_id)) WITHOUT ROWID",
          "CREATE INDEX IF NOT EXISTS vod_cert_rank ON vod_cert (kind, rank)")
MOVIE = ("G", "PG", "PG-13", "R", "NC-17")
TV = ("TV-Y", "TV-Y7", "TV-G", "TV-PG", "TV-14", "TV-MA")
SCALE = {"movie": MOVIE, "series": TV}
CERT_RATE = 3  # TMDB requests/s for the backfill (genre fill: 15)
CERT_DAY = 5000  # backfill calls per day at most
BATCH = 30
RETRY = 1800  # s after a failed batch
KIDS_GENRES = ("|Family|", "|Animation|", "|Kids|")


def rank(kind, cert) -> int:
    s = SCALE.get(kind, ())
    c = (cert or "").strip().upper()
    return s.index(c) + 1 if c in s else 0


def cap_rank(kind, cap) -> int:
    """A kid profile's cap ('PG', 'TV-PG') -> its rank; 0 = none allowed."""
    return rank(kind, cap)


def movie_cert(release_dates) -> str:
    """US certification from TMDB /movie/<id>/release_dates (or the appended release_dates): theatrical first."""
    for c in (release_dates or {}).get("results") or []:
        if c.get("iso_3166_1") == "US":
            rows = sorted(c.get("release_dates") or [], key=lambda x: (x.get("type") != 3, x.get("type") or 9))
            return next((x.get("certification").strip() for x in rows if (x.get("certification") or "").strip()), "")
    return ""


def tv_cert(content_ratings) -> str:
    return next((c.get("rating").strip() for c in (content_ratings or {}).get("results") or []
                 if c.get("iso_3166_1") == "US" and (c.get("rating") or "").strip()), "")


class Certs:
    def __init__(self, conn, tmdb=None, cats=None):
        self.conn = conn
        self.tmdb = tmdb
        self.cats = cats or {}  # kind -> Catalog (movies / series index)
        for st in SCHEMA:  # migrated DBs have it (v7); bare test connections too
            conn.execute(st)
        conn.commit()
        self.gen = 0
        self.memo = {}
        self.task = None
        self.wanted = False
        self.fail_at = 0.0
        self.woke = 0.0
        self.stat = {"fetched": 0, "running": False}

    # ---------- store ----------
    def note_many(self, rows):
        """rows: [(kind, tmdb_id, cert)] -> stored (kept rows replaced), gen bumps."""
        rows = [(k, int(t), c or "", rank(k, c), time.time()) for k, t, c in rows if t and k in SCALE]
        if not rows:
            return
        self.conn.executemany("INSERT OR REPLACE INTO vod_cert (kind, tmdb_id, cert, rank, fetched) VALUES (?,?,?,?,?)",
                              rows)
        self.conn.commit()
        self.gen += 1
        self.memo.clear()

    def note(self, kind, tid, cert):
        """One rating from a title answer: written only when new or changed (a PK read otherwise)."""
        if not tid:
            return
        r = self.conn.execute("SELECT cert FROM vod_cert WHERE kind = ? AND tmdb_id = ?", (kind, int(tid))).fetchone()
        if r is None or (r[0] or "") != (cert or ""):
            self.note_many([(kind, tid, cert)])

    def seed(self):
        """Ratings already in cached title answers (no request). Returns how many were stored."""
        import json

        rows = []
        for key, val in self.conn.execute("SELECT key, value FROM cache WHERE key LIKE 'tmdb:movie:%' OR key LIKE 'tmdb:tv:%'"):
            try:
                tid = int(key.rsplit(":", 1)[1])
                d = json.loads(val)
            except (ValueError, TypeError):
                continue
            if isinstance(d, dict) and "cert" in d:
                rows.append(("movie" if key.startswith("tmdb:movie:") else "series", tid, d.get("cert") or ""))
        have = {(k, t) for k, t in self.conn.execute("SELECT kind, tmdb_id FROM vod_cert")}
        rows = [r for r in rows if (r[0], r[1]) not in have]
        self.note_many(rows)
        return len(rows)

    # ---------- allowed sets (kid requests only) ----------
    def allowed(self, kind, cap: int) -> frozenset:
        """Local ids of this kind rated 1..cap (frozenset; empty for cap 0)."""
        if cap <= 0:
            return frozenset()
        cat = self.cats.get(kind)
        key = (kind, cap, self.gen, getattr(cat, "gen", 0))
        hit = self.memo.get(key)
        if hit is None:
            table = "movies" if kind == "movie" else "series"
            hit = frozenset(r[0] for r in dbm.reader(self.conn).execute(
                f"SELECT m.id FROM {table} m JOIN vod_cert c ON c.kind = ? AND c.tmdb_id = m.tmdb_id "
                "WHERE c.rank BETWEEN 1 AND ?", (kind, cap)))
            if len(self.memo) > 32:
                self.memo.clear()
            self.memo[key] = hit
        return hit

    async def aallowed(self, kind, cap: int) -> frozenset:
        """allowed() with a cold build on the read pool (the event loop never waits on the join)."""
        cat = self.cats.get(kind)
        hit = self.memo.get((kind, cap, self.gen, getattr(cat, "gen", 0)))
        return hit if hit is not None else await dbm.run(self.allowed, kind, cap)

    def coverage(self) -> dict:
        out = {}
        for kind, table in (("movie", "movies"), ("series", "series")):
            total = self.conn.execute(f"SELECT COUNT(DISTINCT tmdb_id) FROM {table} WHERE tmdb_id IS NOT NULL").fetchone()[0]
            rated = self.conn.execute(
                f"SELECT COUNT(*) FROM vod_cert WHERE kind = ? AND rank > 0 AND tmdb_id IN (SELECT tmdb_id FROM {table})",
                (kind,)).fetchone()[0]
            none = self.conn.execute(
                f"SELECT COUNT(*) FROM vod_cert WHERE kind = ? AND rank = 0 AND tmdb_id IN (SELECT tmdb_id FROM {table})",
                (kind,)).fetchone()[0]
            out[kind] = {"titles": total, "rated": rated, "unrated": none, "todo": total - rated - none}
        return out

    # ---------- backfill ----------
    def _budget(self, use=0):
        """Calls left today (and spend `use`)."""
        today = dt.date.today().isoformat()
        r = self.conn.execute("SELECT value FROM meta WHERE key = 'cert.day'").fetchone()
        day, n = (r[0].split(":") + ["0"])[:2] if r and r[0] else (today, "0")
        n = int(n) if day == today and n.isdigit() else 0
        if use:
            n += use
            self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('cert.day', ?)", (f"{today}:{n}",))
            self.conn.commit()
        return max(0, CERT_DAY - n)

    def _todo(self, kind, n):
        table = "movies" if kind == "movie" else "series"
        kid = " OR ".join("instr(m.genres, ?) > 0" for _ in KIDS_GENRES)
        return [r[0] for r in dbm.reader(self.conn).execute(
            f"SELECT m.tmdb_id FROM {table} m LEFT JOIN vod_cert c ON c.kind = ? AND c.tmdb_id = m.tmdb_id "
            f"WHERE m.tmdb_id IS NOT NULL AND c.tmdb_id IS NULL GROUP BY m.tmdb_id "
            f"ORDER BY MAX(CASE WHEN {kid} THEN 1 ELSE 0 END) DESC, MAX(m.pop) DESC LIMIT ?",
            (kind, *KIDS_GENRES, n)).fetchall()]

    def wake(self):
        """A kid profile has a VOD cap: run the backfill (no-op when it runs, no TMDB key, or it failed lately)."""
        self.wanted = True
        now = time.time()
        if now - self.woke < 60:
            return
        self.woke = now
        if self.tmdb is None or not getattr(self.tmdb, "on", False):
            return
        if self.task is not None and not self.task.done():
            return
        if time.time() - self.fail_at < RETRY:
            return
        try:
            self.task = asyncio.get_running_loop().create_task(self._run())
        except RuntimeError:
            pass

    async def _one(self, kind, tid):
        """(kind, tid, cert) | None (failed: retried later)."""
        path = f"/movie/{tid}/release_dates" if kind == "movie" else f"/tv/{tid}/content_ratings"
        for attempt in range(3):
            await self.tmdb.slot(CERT_RATE)
            try:
                r = await self.tmdb.api.get(path)
            except Exception as e:  # never str(e): it can hold the request URL
                log.debug("cert %s: %s", tid, type(e).__name__)
                await asyncio.sleep(2 + attempt * 3)
                continue
            if r.status_code == 200:
                d = r.json()
                return kind, tid, movie_cert(d) if kind == "movie" else tv_cert(d)
            if r.status_code == 404:
                return kind, tid, ""
            if r.status_code == 429:
                self.tmdb.backoff(max(2.0, float(r.headers.get("retry-after") or 2)) * (2 ** attempt))
                continue
            return None
        return None

    async def _run(self):
        self.stat["running"] = True
        n0, t0 = 0, time.time()
        try:
            while self.wanted:
                left = self._budget()
                if left <= 0:
                    break
                todo = []
                for kind in ("movie", "series"):
                    todo += [(kind, t) for t in await dbm.run(self._todo, kind, BATCH)]
                todo = todo[:min(left, BATCH * 2)]
                if not todo:
                    break
                got = await asyncio.gather(*(self._one(k, t) for k, t in todo))
                self._budget(len(todo))
                ok = [g for g in got if g is not None]
                if not ok:
                    self.fail_at = time.time()
                    log.warning("cert backfill: batch failed, retry in %d min", RETRY // 60)
                    break
                self.note_many(ok)
                n0 += len(ok)
                self.stat["fetched"] += len(ok)
                await asyncio.sleep(0.05)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self.fail_at = time.time()
            log.warning("cert backfill stopped: %s", type(e).__name__)
        finally:
            self.stat["running"] = False
            if n0:
                log.info("cert backfill: %d titles in %.0f s", n0, time.time() - t0)

    async def close(self):
        self.wanted = False
        if self.task and not self.task.done():
            self.task.cancel()
