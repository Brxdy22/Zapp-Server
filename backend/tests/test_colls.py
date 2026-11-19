"""Collections (colls.py, GET /api/vod/collection, title details coll): lookup by key and by raw name (a re-keyed
slug still opens), parts by year with provider copies once, finished parts flagged per profile (any copy),
cached Bodies dropped on a collections rebuild / index bump / marks change, display title, details chip, endpoint
answers (400 / 404 / 200), and no TMDB call on any of it. No network."""
import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from zapp import colls as cm, db
from zapp.catalog import Catalog
from zapp.colls import Colls, title_of
from zapp.playback import Playback
from zapp.themes import Themes

from test_similar import FakeStats


class NoTmdb:
    """Fails the test when anything asks TMDB. on=False: no TMDB key (dev65 header art fetch never starts)."""
    on = False

    def __getattr__(self, name):
        raise AssertionError(f"TMDB asked: {name}")


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.m = Catalog(None, self.conn, None)
        self.s = Catalog(None, self.conn, None, kind="series")
        for c in (self.m, self.s):
            c.loop.cancel()
            c.built_at = 1.0
        self.th = Themes(self.conn, None, {"movie": self.m, "series": self.s})
        ins = "INSERT INTO movies (id, name, sname, fname, year, tmdb_id, pop, genres) VALUES (?,?,?,?,?,?,?,?)"
        self.conn.executemany(ins, [
            (1, "Space Trek II", "space trek ii", "space trek ii", 2003, 102, 40, "|Sci|"),
            (2, "Space Trek", "space trek", "space trek", 2000, 101, 50, "|Sci|"),
            (3, "Space Trek", "space trek", "space trek", 2000, 101, 1, "|Sci|"),  # copy: other provider
            (4, "Space Trek III", "space trek iii", "space trek iii", None, 103, 5, "|Sci|"),  # year unknown: last
            (5, "Love Story", "love story", "love story", 1970, 106, 90, "|Romance|"),
            (6, "Lone Film", "lone film", "lone film", 1999, 107, 9, "|Drama|"),
        ])
        text = "INSERT INTO tmdb_text (kind, tmdb_id, ok, fetched, coll) VALUES (?,?,?,1,?)"
        self.conn.executemany(text, [
            ("movie", 101, 1, "Space Trek Collection"), ("movie", 102, 1, "Space Trek Collection"),
            ("movie", 103, 1, "Space Trek Collection"), ("movie", 106, 1, ""),
            ("movie", 107, 1, "Lone Collection"),  # one part: no collection
            ("movie", 108, 0, "Space Trek Collection"),  # failed fetch row: never counted
        ])
        self.conn.commit()
        self.th.sync()
        self.st = FakeStats(Path(self.tmp.name) / "zapp.db")
        self.pb = Playback(self.st)
        self.state = SimpleNamespace(catalog=self.m, series=self.s, themes=self.th, playback=self.pb, tmdb=NoTmdb())
        self.c = Colls(self.state)

    async def asyncTearDown(self):
        self.st.conn.close()
        await self.th.close()
        for c in (self.m, self.s):
            await c.close()
        self.conn.close()
        self.tmp.cleanup()

    async def get(self, key="", name="", pid=1):
        b = await self.c.body(key, name, pid)
        return None if b is None else json.loads(b.raw)


class CollTest(Base):
    def test_title(self):
        self.assertEqual(title_of("Star Wars Collection"), "Star Wars")
        self.assertEqual(title_of("Vacation: Collection"), "Vacation")
        self.assertEqual(title_of("The Recollection"), "The Recollection")
        self.assertEqual(title_of("Collection"), "Collection")
        self.assertEqual(title_of(""), "")

    async def test_parts_by_year_copies_once(self):
        d = await self.get("space-trek-collection")
        self.assertEqual((d["key"], d["name"], d["title"]), ("space-trek-collection", "Space Trek Collection", "Space Trek"))
        self.assertEqual([p["id"] for p in d["parts"]], [2, 1, 4])  # 2000, 2003, unknown year last; copy 3 out
        self.assertEqual([p["tmdb"] for p in d["parts"]], [101, 102, 103])
        self.assertEqual(d["n"], 3)
        self.assertEqual((d["y0"], d["y1"]), (2000, 2003))
        self.assertFalse(any("w" in p for p in d["parts"]))
        self.assertEqual(set(d["parts"][0]) - set(cm.CARD_KEYS) - {"tmdb"}, set())

    async def test_lookup_by_name_when_key_changed(self):
        by_name = await self.get("old-key-gone", "Space Trek Collection")
        self.assertEqual(by_name["key"], "space-trek-collection")
        self.assertEqual((await self.get(name="space trek COLLECTION"))["key"], "space-trek-collection")  # casefold
        self.assertIsNone(await self.get("nope"))
        self.assertIsNone(await self.get(name="Lone Collection"))  # one part only: not a collection
        self.assertIsNone(await self.get(""))

    async def test_watched_per_profile_any_copy(self):
        await asyncio.to_thread(self.pb.mark, [("movie", 3, None)], True, 2)  # profile 2 finished the copy of 2
        await asyncio.to_thread(self.pb.mark, [("movie", 1, None)], False, 2)  # unwatched row: not finished
        a = await self.get("space-trek-collection", pid=1)
        b = await self.get("space-trek-collection", pid=2)
        self.assertFalse(any(p.get("w") for p in a["parts"]))
        self.assertEqual([p["id"] for p in b["parts"] if p.get("w")], [2])
        b1 = await self.c.body("space-trek-collection", "", 2)
        self.assertIs(b1, await self.c.body("space-trek-collection", "", 2))  # cached Body
        await asyncio.to_thread(self.pb.mark, [("movie", 4, None)], True, 2)
        b2 = await self.get("space-trek-collection", pid=2)
        self.assertEqual([p["id"] for p in b2["parts"] if p.get("w")], [2, 4])  # marks change: new body

    async def test_rebuild_and_index_bump(self):
        await self.get("space-trek-collection")
        self.conn.execute("INSERT INTO movies (id, name, sname, fname, year, tmdb_id, pop) "
                          "VALUES (9, 'Space Trek IV', 'space trek iv', 'space trek iv', 2010, 104, 3)")
        self.conn.execute("INSERT INTO tmdb_text (kind, tmdb_id, ok, fetched, coll) "
                          "VALUES ('movie', 104, 1, 1, 'Space Trek Collection')")
        self.conn.commit()
        g = self.th.coll_gen
        self.th._collections(self.conn, self.conn, False)
        self.assertEqual(self.th.coll_gen, g + 1)
        self.assertEqual(len((await self.get("space-trek-collection"))["parts"]), 4)
        self.conn.execute("DELETE FROM movies WHERE id = 9")
        self.conn.commit()
        self.m._bump(True)
        self.assertEqual(len((await self.get("space-trek-collection"))["parts"]), 3)

    async def test_of_tmdb_details_chip(self):
        self.assertEqual(self.c.of_tmdb(102), {"key": "space-trek-collection", "name": "Space Trek Collection",
                                               "title": "Space Trek", "n": 3})
        self.assertIsNone(self.c.of_tmdb(106))  # no collection
        self.assertIsNone(self.c.of_tmdb(107))  # one part only
        self.assertIsNone(self.c.of_tmdb(None))

    async def test_parts_query_uses_coll_index(self):
        plan = self.conn.execute("EXPLAIN QUERY PLAN SELECT tmdb_id FROM tmdb_text INDEXED BY tmdb_text_coll "
                                 "WHERE kind = 'movie' AND coll = ? AND ok = 1", ("x",)).fetchall()
        self.assertIn("tmdb_text_coll", str(plan))
        self.assertIn("INDEXED BY tmdb_text_coll", open(cm.__file__).read())

    async def test_fast(self):
        await self.get("space-trek-collection")
        t0 = time.perf_counter()
        for _ in range(200):
            await self.c.body("space-trek-collection", "", 1)
        self.assertLess((time.perf_counter() - t0) / 200 * 1000, 2)  # warm: < 2 ms


class EndpointTest(Base):
    async def test_routes(self):
        from starlette.applications import Starlette
        from starlette.routing import Route
        from starlette.testclient import TestClient
        from zapp import main

        app = Starlette(routes=[Route("/api/vod/collection", main.vod_collection)])
        app.state.colls = self.c
        loop = asyncio.get_running_loop()

        def call():
            with TestClient(app) as cl:
                return (cl.get("/api/vod/collection"), cl.get("/api/vod/collection?key=x"),
                        cl.get("/api/vod/collection?key=x&name=Space%20Trek%20Collection"))
        # the app runs its own loop in TestClient: Colls only touches the read pool + to_thread there
        bad, miss, ok = await loop.run_in_executor(None, call)
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(miss.status_code, 404)
        self.assertEqual(ok.status_code, 200)
        self.assertEqual([p["id"] for p in ok.json()["parts"]], [2, 1, 4])
        self.assertIn("ETag", ok.headers)


if __name__ == "__main__":
    unittest.main()


class FakeTmdb:
    on = True

    def __init__(self, val):
        self.val, self.calls, self.gate = val, [], asyncio.Event()

    @staticmethod
    def _trim_movie(d):
        return d

    async def _tmdb(self, key, path, params, trim, ttl=0):
        self.calls.append(key)
        await self.gate.wait()
        return self.val


class ArtTest(Base):
    """dev65: header art fetched once in the background when no part has a cached backdrop."""

    async def test_art_later_then_set(self):
        tm = self.state.tmdb = FakeTmdb({"backdrop": "/movie.jpg", "cbackdrop": "/coll.jpg"})
        d = await self.get("space-trek-collection")
        self.assertIsNone(d["art"])
        self.assertTrue(d["later"])
        d2 = await self.get("space-trek-collection")  # second asker while it runs: no second call
        self.assertTrue(d2["later"])
        self.assertEqual(len(tm.calls), 1)
        self.assertTrue(tm.calls[0].startswith("tmdb:movie:"))
        tm.gate.set()
        for _ in range(5):
            await asyncio.sleep(0)
        d3 = await self.get("space-trek-collection")
        self.assertEqual(d3["art"], "/api/vod/image/backdrop/coll.jpg")  # the collection's own backdrop first
        self.assertNotIn("later", d3)
        self.assertEqual(len(tm.calls), 1)

    async def test_no_art_at_tmdb_tried_once(self):
        tm = self.state.tmdb = FakeTmdb(False)
        tm.gate.set()
        await self.get("space-trek-collection")
        for _ in range(5):
            await asyncio.sleep(0)
        d = await self.get("space-trek-collection")
        self.assertIsNone(d["art"])
        self.assertNotIn("later", d)
        await self.get("space-trek-collection")
        self.assertEqual(len(tm.calls), 1)

    async def test_movie_backdrop_fallback(self):
        tm = self.state.tmdb = FakeTmdb({"backdrop": "/movie.jpg", "cbackdrop": None})
        tm.gate.set()
        await self.get("space-trek-collection")
        for _ in range(5):
            await asyncio.sleep(0)
        self.assertEqual((await self.get("space-trek-collection"))["art"], "/api/vod/image/backdrop/movie.jpg")
