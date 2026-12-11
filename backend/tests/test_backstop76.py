"""dev76 404 backstop (backstop.py), remap lookup (remap.resolve), AerioTV read-side remap (remap.aerio,
Playback.set_aerio / remap_aerio), the details / info routes (main.py) and the dwatch VOD counters."""
import asyncio
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

import httpx

from zapp import backstop, db, dwatch, main, remap
from zapp.backstop import ARM_EVERY, Backstop, Gone, is404
from zapp.body import Body
from zapp.catalog import _sname


def put(c, table, i, name="T", year=2020):
    c.execute(f"INSERT OR REPLACE INTO {table} (id, name, sname, year, seen) VALUES (?,?,?,?,1)",
              (i, name, _sname(name, year), year))


def move(c, kind, old, new):
    c.execute("INSERT OR REPLACE INTO vod_remap (kind, old, new, how, at) VALUES (?,?,?,'tmdb',1)", (kind, old, new))


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Arms:
    def __init__(self):
        self.n = 0

    def arm(self):
        self.n += 1


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.c = db.connect(Path(self.tmp.name))

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()


class Resolve(Base):
    def test_one_hop(self):
        put(self.c, "movies", 20)
        move(self.c, "movie", 10, 20)
        self.assertEqual(remap.resolve(self.c, "movie", 10), 20)

    def test_unknown_and_pending(self):
        self.assertIsNone(remap.resolve(self.c, "movie", 10))
        self.c.execute("INSERT INTO vod_remap (kind, old, new, how, at) VALUES ('movie', 11, NULL, 'pending', 1)")
        self.assertIsNone(remap.resolve(self.c, "movie", 11))

    def test_new_id_must_be_in_index(self):
        move(self.c, "movie", 10, 20)  # 20 not built (yet)
        self.assertIsNone(remap.resolve(self.c, "movie", 10))

    def test_chain_takes_last_built(self):
        put(self.c, "series", 20)
        move(self.c, "series", 10, 20)
        move(self.c, "series", 20, 30)  # 30 not in the index: 20 answers
        self.assertEqual(remap.resolve(self.c, "series", 10), 20)
        put(self.c, "series", 30)
        self.assertEqual(remap.resolve(self.c, "series", 10), 30)

    def test_cycle_never_loops(self):
        put(self.c, "movies", 20)
        move(self.c, "movie", 10, 20)
        move(self.c, "movie", 20, 10)
        self.assertEqual(remap.resolve(self.c, "movie", 10), 20)
        move(self.c, "movie", 30, 30)
        self.assertIsNone(remap.resolve(self.c, "movie", 30))

    def test_kinds_apart_and_episode_end_of_walk(self):
        put(self.c, "movies", 20)
        move(self.c, "movie", 10, 20)
        self.assertIsNone(remap.resolve(self.c, "series", 10))
        move(self.c, "episode", 5, 6)
        move(self.c, "episode", 6, 7)
        self.assertEqual(remap.resolve(self.c, "episode", 5), 7)


class Arm(Base):
    def test_rate_limit(self):
        w, clk = Arms(), Clock()
        b = Backstop(self.c, w, clock=clk)
        self.assertIsNone(b.find("movie", 1))
        self.assertIsNone(b.find("movie", 2))
        self.assertIsNone(b.find("series", 3))
        self.assertEqual(w.n, 1)  # one arm per 10 min, whatever the ids
        clk.t += ARM_EVERY - 1
        b.find("movie", 4)
        self.assertEqual(w.n, 1)
        clk.t += 1
        b.find("movie", 4)
        self.assertEqual(w.n, 2)

    def test_hit_never_arms(self):
        w = Arms()
        put(self.c, "movies", 20)
        move(self.c, "movie", 10, 20)
        b = Backstop(self.c, w)
        self.assertEqual(b.find("movie", 10), 20)
        self.assertEqual((w.n, b.hits), (0, 1))

    def test_no_dwatch(self):
        self.assertFalse(Backstop(self.c, None).arm("movie", 1))

    def test_is404(self):
        r = httpx.Response(404, request=httpx.Request("GET", "http://x/"))
        self.assertTrue(is404(httpx.HTTPStatusError("x", request=r.request, response=r)))
        self.assertTrue(is404(Gone("episode not found")))
        self.assertTrue(isinstance(Gone(), RuntimeError))
        r5 = httpx.Response(502, request=r.request)
        self.assertFalse(is404(httpx.HTTPStatusError("x", request=r.request, response=r5)))
        self.assertFalse(is404(RuntimeError("x")))


class FakeShows:
    def __init__(self, eps):
        self.eps = eps
        self.asked = []

    async def _info(self, sid, stale=True):
        self.asked.append(sid)
        return {"eps": self.eps.get(sid, [])}


class Episode(Base):
    def test_vod_remap_first(self):
        move(self.c, "episode", 5, 6)
        sh = FakeShows({})
        self.assertEqual(asyncio.run(Backstop(self.c, Arms(), sh).episode(5)), 6)
        self.assertEqual(sh.asked, [])  # no request when the remap knows it

    def test_season_episode_in_moved_series(self):
        self.c.execute("INSERT INTO ep_keys (id, sid, season, ep, at) VALUES (5, 100, 2, 3, 1)")
        put(self.c, "series", 200)
        move(self.c, "series", 100, 200)
        sh = FakeShows({200: [{"id": 70, "s": 2, "n": 2}, {"id": 71, "s": 2, "n": 3}]})
        w = Arms()
        self.assertEqual(asyncio.run(Backstop(self.c, w, sh).episode(5)), 71)
        self.assertEqual((sh.asked, w.n), ([200], 0))

    def test_aerio_row_gives_season_episode(self):
        self.c.execute("INSERT INTO aerio_progress (kind, item, sid, season, ep, pos, dur, updated, done) "
                       "VALUES ('episode', 5, 100, 1, 1, 10, 100, 1, 0)")
        sh = FakeShows({100: [{"id": 9, "s": 1, "n": 1}]})
        self.assertEqual(asyncio.run(Backstop(self.c, Arms(), sh).episode(5)), 9)

    def test_unknown_arms(self):
        w = Arms()
        sh = FakeShows({})
        self.assertIsNone(asyncio.run(Backstop(self.c, w, sh).episode(5)))
        self.assertEqual((sh.asked, w.n), ([], 1))

    def test_same_id_in_list_is_no_move(self):
        self.c.execute("INSERT INTO ep_keys (id, sid, season, ep, at) VALUES (5, 100, 1, 1, 1)")
        sh = FakeShows({100: [{"id": 5, "s": 1, "n": 1}]})
        w = Arms()
        self.assertIsNone(asyncio.run(Backstop(self.c, w, sh).episode(5)))
        self.assertEqual(w.n, 1)


def arow(kind, item, sid=None, s=None, e=None, upd=1.0):
    return (kind, item, sid, s, e, 10.0, 100.0, upd, 0)


class Aerio(Base):
    def test_no_remap_same_rows(self):
        rows = [arow("movie", 1), arow("episode", 5, 100, 1, 1)]
        self.assertEqual(remap.aerio(self.c, rows), rows)

    def test_movie_series_episode(self):
        move(self.c, "movie", 1, 2)
        move(self.c, "series", 100, 200)
        move(self.c, "episode", 5, 6)
        out = remap.aerio(self.c, [arow("movie", 1), arow("episode", 5, 100, 1, 1), arow("movie", 3)])
        self.assertEqual(sorted((r[0], r[1], r[2]) for r in out),
                         [("episode", 6, 200), ("movie", 2, None), ("movie", 3, None)])

    def test_episode_by_season_from_memory_list(self):
        move(self.c, "series", 100, 200)
        asked = []

        def eps(sid):
            asked.append(sid)
            return {(1, 1): 50, (1, 2): 51} if sid == 200 else None
        out = remap.aerio(self.c, [arow("episode", 5, 100, 1, 2), arow("episode", 6, 100, 1, 1),
                                   arow("episode", 51, 100, 1, 2)], eps)
        self.assertEqual(sorted(r[1] for r in out), [50, 51, 51])
        self.assertEqual(asked, [200])  # one list lookup per series

    def test_newest_wins_clash(self):
        move(self.c, "movie", 1, 2)
        out = remap.aerio(self.c, [arow("movie", 2, upd=5.0), arow("movie", 1, upd=9.0)])
        self.assertEqual(out[-1][7], 9.0)  # INSERT OR REPLACE: the last one stays


class Pb(Base):
    def make(self, infos=None):
        from zapp.playback import Playback
        st = SimpleNamespace(s=SimpleNamespace(shows=SimpleNamespace(infos=infos or {}), vod=None),
                             conn=self.c, dblock=threading.Lock(), pieces={})
        return Playback(st)

    def test_set_aerio_maps_pull(self):
        move(self.c, "movie", 1, 2)
        p = self.make()
        p.set_aerio([arow("movie", 1)])
        self.assertEqual(self.c.execute("SELECT item FROM aerio_progress").fetchall(), [(2,)])

    def test_remap_aerio_after_build(self):
        p = self.make({200: (0, {"eps": [{"id": 50, "s": 1, "n": 1}]})})
        p.set_aerio([arow("episode", 5, 100, 1, 1), arow("movie", 1)])
        self.assertFalse(p.remap_aerio())  # nothing known: untouched
        move(self.c, "series", 100, 200)
        move(self.c, "movie", 1, 3)
        self.assertTrue(p.remap_aerio())
        self.assertEqual(sorted(self.c.execute("SELECT kind, item, sid FROM aerio_progress").fetchall()),
                         [("episode", 50, 200), ("movie", 3, None)])
        self.assertFalse(p.remap_aerio())  # idempotent


class Req:
    def __init__(self, state, **pp):
        self.app = SimpleNamespace(state=state)
        self.path_params = pp
        self.query_params = {}
        self.headers = {}


class NoBackstop:
    def find(self, *a):
        raise AssertionError("backstop on a normal answer")

    async def episode(self, *a):
        raise AssertionError("backstop on a normal answer")


class Routes(Base):
    def test_details_normal_path_never_asks_backstop(self):
        async def get(i):
            return Body({"id": i})
        st = SimpleNamespace(backstop=NoBackstop())
        r = asyncio.run(main._details(Req(st), "movie", 5, get, None))
        self.assertEqual((r.status_code, json.loads(r.body)), (200, {"id": 5}))

    def test_details_old_id_serves_new_body(self):
        put(self.c, "movies", 20)
        move(self.c, "movie", 10, 20)
        asked = []

        async def get(i):
            asked.append(i)
            return Body({"id": i}) if i == 20 else None
        st = SimpleNamespace(backstop=Backstop(self.c, Arms()))
        r = asyncio.run(main._details(Req(st), "movie", 10, get, None))
        self.assertEqual((r.status_code, json.loads(r.body)["id"], asked), (200, 20, [10, 20]))

    def test_details_gone_404_arms_no_loop(self):
        put(self.c, "movies", 20)
        move(self.c, "movie", 10, 20)
        asked = []

        async def get(i):
            asked.append(i)
            return None  # the new id is gone too
        w = Arms()
        st = SimpleNamespace(backstop=Backstop(self.c, w))
        r = asyncio.run(main._details(Req(st), "movie", 10, get, None))
        self.assertEqual((r.status_code, asked, w.n), (404, [10, 20], 0))  # one hop only, never a loop
        r = asyncio.run(main._details(Req(st), "movie", 11, get, None))
        self.assertEqual((r.status_code, w.n), (404, 1))
        self.assertNotIn("moved", json.loads(r.body))

    def test_info_404_moved(self):
        put(self.c, "movies", 20)
        move(self.c, "movie", 10, 20)
        rq = httpx.Request("GET", "http://x/")
        err = httpx.HTTPStatusError("x", request=rq, response=httpx.Response(404, request=rq))

        class Vod:
            async def info(self, mid, refresh=False, v=None):
                raise err
        st = SimpleNamespace(backstop=Backstop(self.c, Arms()), vod=Vod())
        r = asyncio.run(main.vod_info(Req(st, mid=10)))
        self.assertEqual((r.status_code, json.loads(r.body)), (404, {"error": "not found", "moved": 20}))
        self.assertEqual(r.headers["cache-control"], "no-store")

    def test_episode_info_gone(self):
        move(self.c, "episode", 5, 6)

        class Vod:
            async def info(self, mid, refresh=False, v=None):
                raise Gone("episode not found")
        st = SimpleNamespace(backstop=Backstop(self.c, Arms(), FakeShows({})), vod=Vod())
        r = asyncio.run(main.vod_info(Req(st, eid=5)))
        self.assertEqual(json.loads(r.body).get("moved"), 6)


class Counters(unittest.TestCase):
    def test_status_carries_vod_rev(self):
        c = sqlite3.connect(":memory:")
        c.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        w = dwatch.DWatch(None, c)
        self.assertEqual((w.status()["vod"]["rev"], w.status()["vod"]["mv"]), (0, 0))
        w.vod_built()
        w.vod_built(moved=True)
        self.assertEqual((w.status()["vod"]["rev"], w.status()["vod"]["mv"]), (1, 1))


if __name__ == "__main__":
    unittest.main()
