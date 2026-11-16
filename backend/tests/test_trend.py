"""Trending sort (dev46): daily TMDB trending fetch (trend.py, mocked TMDB only: no network) writes movies.trend /
series.trend (rank write + clear, failure keeps old ranks, no key = no run), catalog list sort=trending (rank
order, tie-break, popularity fallback, indexed), and the Movies grid 4K filter (q4k=1)."""
import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from zapp import db, trend as tm
from zapp.catalog import Catalog, SORTS
from zapp.themes import Themes


class Resp:
    def __init__(self, code, data=None):
        self.status_code = code
        self.data = data
        self.headers = {}

    def json(self):
        return self.data


class FakeTmdb:
    """TMDB stand-in: answers per path (a Resp or an exception), counts the calls."""

    def __init__(self, answers, on=True):
        self.on = on
        self.answers = answers
        self.calls = []
        self.api = SimpleNamespace(get=self.get)

    async def get(self, path, params=None):
        self.calls.append(path)
        a = self.answers[path]
        if isinstance(a, Exception):
            raise a
        return a

    async def slot(self, rate):
        return None

    def backoff(self, wait):
        pass


def lst(*ids):
    return Resp(200, {"results": [{"id": i} for i in ids]})


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.m = Catalog(None, self.conn, None)
        self.s = Catalog(None, self.conn, None, kind="series")
        for c in (self.m, self.s):
            c.loop.cancel()
            c.built_at = 1.0
        y = time.gmtime().tm_year
        ins = "INSERT INTO movies (id, name, sname, fname, year, tmdb_id, pop, genres, q) VALUES (?,?,?,?,?,?,?,?,?)"
        self.conn.executemany(ins, [
            (1, "Alpha", "alpha", "alpha", y, 501, 90, "|A|", None),
            (2, "Bravo", "bravo", "bravo", y, 502, 80, "|A|", "4K"),
            (3, "Bravo", "bravo", "bravo", y, 502, 10, "|A|", None),  # copy (other provider): same rank
            (4, "Charlie", "charlie", "charlie", y, 503, 70, "|A|", None),
            (5, "Delta", "delta", "delta", y, 504, 60, "|A|", "4K"),
            (6, "Echo", "echo", "echo", y, None, None, "|A|", None),
        ])
        self.conn.executemany("INSERT INTO series (id, name, sname, fname, year, tmdb_id, pop, genres) "
                              "VALUES (?,?,?,?,?,?,?,?)", [
                                  (1, "Show A", "show a", "show a", y, 901, 50, "|A|"),
                                  (2, "Show B", "show b", "show b", y, 902, 40, "|A|")])
        self.conn.commit()

    async def asyncTearDown(self):
        for c in (self.m, self.s):
            await c.close()
        self.conn.close()
        self.tmp.cleanup()

    def tr(self, answers, on=True):
        self.tmdb = FakeTmdb(answers, on)
        return tm.Trend(self.conn, self.tmdb, {"movie": self.m, "series": self.s})

    def ranks(self, table="movies"):
        return dict(self.conn.execute(f"SELECT id, trend FROM {table} WHERE trend IS NOT NULL").fetchall())

    async def ids(self, kind="m", **kw):
        c = self.m if kind == "m" else self.s
        return [x["id"] for x in json.loads((await c.alist(**kw)).raw)["items"]]


class TrendFetchTest(Base):
    async def test_rank_write_and_clear(self):
        t = self.tr({"/trending/movie/week": lst(999, 504, 502), "/trending/tv/week": lst(902)})
        await t.run()
        self.assertEqual(sorted(self.tmdb.calls), ["/trending/movie/week", "/trending/tv/week"])  # 2 calls a run
        self.assertEqual(self.ranks(), {5: 2, 2: 3, 3: 3})  # TMDB position; 999 not in the library
        self.assertEqual(self.ranks("series"), {2: 1})
        self.assertGreater(t.at, 0)
        self.assertFalse(t.due())  # next one a day later
        self.assertTrue(t.due(time.time() + tm.EVERY + 1))
        # a new list: old ranks cleared
        t2 = self.tr({"/trending/movie/week": lst(501), "/trending/tv/week": lst()})
        self.assertEqual(t2.at, t.at)  # stored in meta: a restart does not refetch
        await t2.run()
        self.assertEqual(self.ranks(), {1: 1})
        self.assertEqual(self.ranks("series"), {})

    async def test_failure_keeps_old_ranks(self):
        await self.tr({"/trending/movie/week": lst(501, 503), "/trending/tv/week": lst(901)}).run()
        for bad in (Resp(500), Resp(401), RuntimeError("boom https://x/?api_key=SECRET")):
            t = self.tr({"/trending/movie/week": bad, "/trending/tv/week": bad})
            t.at = 0
            with self.assertLogs("zapp.trend", "WARNING") as lg:
                await t.run()
            self.assertNotIn("SECRET", "".join(lg.output))  # error type / status only, never the URL
            self.assertEqual(self.ranks(), {1: 1, 4: 2})
            self.assertEqual(self.ranks("series"), {1: 1})
            self.assertTrue(t.fail_at > 0 and t.failing)
            self.assertFalse(t.due())  # retried after RETRY, not on every loop tick
            self.assertTrue(t.due(time.time() + tm.RETRY + 1))
        # second failure of a streak: logged once
        with self.assertNoLogs("zapp.trend", "WARNING"):
            await t.run()
        # one kind fails: the other is written, the failed one keeps its ranks
        t = self.tr({"/trending/movie/week": lst(504), "/trending/tv/week": Resp(503)})
        await t.run()
        self.assertEqual(self.ranks(), {5: 1})
        self.assertEqual(self.ranks("series"), {1: 1})

    async def test_no_key_never_runs(self):
        t = self.tr({}, on=False)
        self.assertFalse(t.due())
        t.tick()
        self.assertIsNone(t.task)

    async def test_index_not_ready_waits(self):
        t = self.tr({})
        self.m.built_at = self.s.built_at = 0
        self.assertFalse(t.due())

    async def test_bumps_cached_bodies(self):
        a = await self.ids(sort="trending")
        self.assertEqual(a[:2], [1, 2])  # no ranks: Most popular
        await self.tr({"/trending/movie/week": lst(503), "/trending/tv/week": lst()}).run()
        self.assertEqual((await self.ids(sort="trending"))[0], 4)  # the old body is gone

    async def test_themes_loop_ticks_trend(self):
        th = Themes(self.conn, None, {"movie": self.m, "series": self.s})
        self.assertIsInstance(th.trend, tm.Trend)
        import inspect
        self.assertIn("self.trend.tick()", inspect.getsource(Themes._loop))
        await th.close()


class TrendSortTest(Base):
    async def test_sort_order_and_tiebreak(self):
        self.assertIn("trending", SORTS)
        await self.tr({"/trending/movie/week": lst(504, 502), "/trending/tv/week": lst(902)}).run()
        # ranked first (Bravo copies tie: by popularity), then the rest in Most popular order, no pop last
        self.assertEqual(await self.ids(sort="trending"), [5, 2, 3, 1, 4, 6])
        self.assertEqual(await self.ids("s", sort="trending"), [2, 1])
        self.assertEqual(await self.ids(sort="trending", q4k=1), [5, 2])

    async def test_fallback_popular_without_ranks(self):
        self.assertEqual(await self.ids(sort="trending"), await self.ids(sort="popular"))

    async def test_paging_across_the_seam(self):
        await self.tr({"/trending/movie/week": lst(504, 502), "/trending/tv/week": lst()}).run()
        full = await self.ids(sort="trending")
        with mock.patch("zapp.catalog.PAGE_SIZE", 2):
            self.m.bodies.clear()
            pages = []
            for p in (1, 2, 3):
                d = json.loads((await self.m.alist(sort="trending", page=p)).raw)
                pages += [x["id"] for x in d["items"]]
                self.assertEqual(d["count"], 6)
        self.assertEqual(pages, full)

    async def test_indexed_plans(self):
        seen = []
        real = self.m.rd

        def spy():
            c = real()
            return SimpleNamespace(execute=lambda sql, a=(): (seen.append(sql), c.execute(sql, a))[1])
        with mock.patch.object(self.m, "rd", spy):
            await self.ids(sort="trending")
        ranked = [x for x in seen if "trend IS NOT NULL" in x]
        self.assertTrue(ranked)
        for sql in ranked:
            p = str(self.conn.execute("EXPLAIN QUERY PLAN " + sql, (60, 0) if "LIMIT" in sql else ()).fetchall())
            self.assertIn("movies_trend", p)
        p = str(self.conn.execute("EXPLAIN QUERY PLAN UPDATE movies SET trend = NULL WHERE trend IS NOT NULL").fetchall())
        self.assertIn("movies_trend", p)
        p = str(self.conn.execute("EXPLAIN QUERY PLAN UPDATE movies SET trend = 1 WHERE tmdb_id = 5").fetchall())
        self.assertIn("movies_tmdb", p)
        p = str(self.conn.execute("EXPLAIN QUERY PLAN SELECT COUNT(*) FROM movies WHERE q = '4K'").fetchall())
        self.assertIn("movies_q_added", p)


class FourKTest(Base):
    async def test_filter_and_memo(self):
        self.assertEqual(sorted(await self.ids(sort="name", q4k=1)), [2, 5])
        self.assertEqual(len(await self.ids(sort="name")), 6)
        a = await self.m.alist(sort="name", q4k=1)
        self.assertIs(a, await self.m.alist(sort="name", q4k=1))
        self.assertIsNot(a, await self.m.alist(sort="name"))
        self.assertEqual(await self.ids("s", sort="name", q4k=1), [])

    async def test_genres_body_counts_4k(self):
        self.assertEqual(json.loads((await self.m.agenres()).raw)["q4k"], 2)
        self.assertEqual(json.loads((await self.s.agenres()).raw)["q4k"], 0)  # Series: chip hidden

    async def test_endpoint_params(self):
        from starlette.applications import Starlette
        from starlette.routing import Route
        from starlette.testclient import TestClient
        from zapp import main

        app = Starlette(routes=[Route("/api/vod/movies", main.vod_movies)])
        app.state.catalog = self.m
        app.state.series = self.s
        app.state.posters = mock.Mock(prefetch=lambda *a: None)

        def call():
            with TestClient(app) as cl:
                return (cl.get("/api/vod/movies?q4k=1").json(), cl.get("/api/vod/movies?q4k=0").json(),
                        cl.get("/api/vod/movies?sort=trending").json())
        on, off, tr = await asyncio.get_running_loop().run_in_executor(None, call)
        self.assertEqual((on["count"], off["count"]), (2, 6))
        self.assertEqual([x["id"] for x in tr["items"]], [1, 2, 4, 5, 3, 6])  # valid sort (popular, not the year fallback)


if __name__ == "__main__":
    unittest.main()
