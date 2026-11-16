"""Trending sort (Movies / Series "Trending"): TMDB's weekly trending lists mapped to the library.

Once a day (Themes background loop, tick()): GET /trending/movie/week + /trending/tv/week (page 1, 20 ids each,
2 calls through the shared TMDB limiter), matched to library titles by tmdb_id, written to movies.trend /
series.trend (1 = hottest, NULL = not trending; v6 columns + <table>_trend index). Per kind one write
transaction: old ranks cleared, new ones set. A kind whose call fails keeps its old ranks (logged once per
failure streak, retried after an hour). No TMDB_KEY: nothing runs, the sort falls back to popularity (all NULL).
No request ever calls TMDB: the grid reads the column (catalog.list, sort=trending).
"""
import asyncio
import logging
import sqlite3
import time

from . import db as dbm

log = logging.getLogger("zapp.trend")

EVERY = 86400  # one fetch a day
RETRY = 3600  # after a failed call
RATE = 4  # TMDB requests/s (2 calls a run)
KINDS = (("movie", "movie", "movies"), ("series", "tv", "series"))  # (catalog kind, TMDB kind, table)
META = "trend.at"


class Trend:
    def __init__(self, db, tmdb, cats):
        self.db = db
        self.tmdb = tmdb
        self.cats = cats  # {"movie": Catalog, "series": Catalog}
        self.task = None
        self.fail_at = 0.0
        self.failing = False  # a failure streak was logged
        try:
            row = db.execute("SELECT value FROM meta WHERE key = ?", (META,)).fetchone()
            self.at = float(row[0]) if row else 0.0
        except (sqlite3.Error, ValueError):
            self.at = 0.0

    def due(self, now=None) -> bool:
        now = time.time() if now is None else now
        if self.tmdb is None or not getattr(self.tmdb, "on", False):
            return False
        if self.task is not None and not self.task.done():
            return False
        if not any(getattr(c, "ready", False) for c in self.cats.values()):
            return False
        return now - self.at > EVERY and now - self.fail_at > RETRY

    def tick(self):
        """Themes loop: start a fetch when one is due (never blocks)."""
        if self.due():
            self.task = asyncio.create_task(self.run())

    async def close(self):
        if self.task:
            self.task.cancel()

    async def _ids(self, tk):
        """TMDB ids of the weekly trending list (rank order), or None on any failure."""
        await self.tmdb.slot(RATE)
        try:
            r = await self.tmdb.api.get(f"/trending/{tk}/week", params={"language": "en-US"})
        except Exception as e:  # never str(e): it can hold the request URL
            return self._fail(tk, type(e).__name__)
        if r.status_code == 429:
            self.tmdb.backoff(30)
        if r.status_code != 200:
            return self._fail(tk, f"HTTP {r.status_code}")
        try:
            out = []
            for x in r.json().get("results") or []:
                tid = x.get("id") if isinstance(x, dict) else None
                if isinstance(tid, int) and tid > 0 and tid not in out:
                    out.append(tid)
            return out
        except Exception as e:
            return self._fail(tk, type(e).__name__)

    def _fail(self, tk, why):
        if not self.failing:
            log.warning("trending %s: %s, old ranks kept, retry in %d min", tk, why, RETRY // 60)
        else:
            log.debug("trending %s: %s", tk, why)
        return None

    async def run(self):
        """One fetch: both lists, then each fetched kind written (thread). Returns {kind: titles ranked}."""
        got = {}
        for kind, tk, table in KINDS:
            if kind in self.cats:
                got[kind] = (table, await self._ids(tk))
        ok = {k: v for k, v in got.items() if v[1] is not None}
        done = {}
        if ok:
            try:
                done = await dbm.run(self.write, {v[0]: v[1] for v in ok.values()})
            except Exception as e:
                log.warning("trending write failed: %s", type(e).__name__)
                ok = {}
        for kind, (table, _) in got.items():
            if kind in ok:
                c = self.cats.get(kind)
                if c is not None:
                    c._bump(True)  # grid bodies hold the old order
        now = time.time()
        if len(ok) == len(got) and got:
            self.at, self.failing = now, False
            self.db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (META, str(now)))
            self.db.commit()
            log.info("trending: %s", ", ".join(f"{t} {n}" for t, n in done.items()))
        else:
            self.fail_at, self.failing = now, True
        return done

    def _writer(self):
        path = getattr(self.db, "_path", None)
        if path is None:
            return self.db, False
        return sqlite3.connect(path, timeout=30, isolation_level=None, check_same_thread=False), True

    def write(self, lists: dict) -> dict:
        """{table: [tmdb ids, hottest first]} -> per table one transaction: clear old ranks, set new ones
        (rank = TMDB position, 1-based; copies of one title from several providers share it). Thread."""
        w, own = self._writer()
        out = {}
        try:
            for table, ids in lists.items():
                if table not in ("movies", "series"):
                    continue
                w.execute("BEGIN IMMEDIATE") if own else None
                try:
                    w.execute(f"UPDATE {table} SET trend = NULL WHERE trend IS NOT NULL")  # <table>_trend index
                    cur = w.executemany(f"UPDATE {table} SET trend = ? WHERE tmdb_id = ?",  # <table>_tmdb index
                                        [(i + 1, tid) for i, tid in enumerate(ids)])
                    out[table] = max(cur.rowcount, 0)
                    w.execute("COMMIT") if own else w.commit()
                except BaseException:
                    if own:
                        w.execute("ROLLBACK")
                    else:
                        w.rollback()
                    raise
        finally:
            if own:
                w.close()
        return out
