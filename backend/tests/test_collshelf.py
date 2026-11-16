"""Collections shelf (dev45, GET /api/vod/shelf?id=collections) and the Movies grid "In a collection" filter
(catalog list coll=): tiles (display name, href, art of the most popular part), order (lately watched by this
profile first, then pop), per-profile Bodies, paging + cap, cache drop on a collections rebuild, routed through
Shelves.body, and no TMDB call on any of it. No network."""
import asyncio
import inspect
import json
import time
import unittest
from unittest import mock

from zapp import colls as cm
from zapp.shelves import Shelves

from test_colls import Base


class ShelfBase(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        ins = "INSERT INTO movies (id, name, sname, fname, year, tmdb_id, pop, genres, poster) VALUES (?,?,?,?,?,?,?,?,?)"
        self.conn.executemany(ins, [
            (20, "Big One", "big one", "big one", 2010, 301, 100, "|Action|", None),
            (21, "Big Two", "big two", "big two", 2012, 302, 20, "|Action|", 77),
            (30, "Love Again", "love again", "love again", 1980, 201, 5, "|Romance|", 88),
            (31, "Love More", "love more", "love more", 1985, 202, 6, "|Romance|", None),
        ])
        text = "INSERT INTO tmdb_text (kind, tmdb_id, ok, fetched, coll) VALUES (?,?,?,1,?)"
        self.conn.executemany(text, [
            ("movie", 301, 1, "Big Collection"), ("movie", 302, 1, "Big Collection"),
            ("movie", 201, 1, "Love Collection"), ("movie", 202, 1, "Love Collection"),
        ])
        # cached TMDB answer of Big One (the most popular part): its backdrop is the tile art
        self.conn.execute("INSERT INTO cache (key, value, fetched) VALUES (?, ?, ?)",
                          ("tmdb:movie:301", json.dumps({"poster": "/p301.jpg", "backdrop": "/b301.jpg"}), time.time()))
        self.conn.commit()
        self.th._collections(self.conn, self.conn, False)

    async def shelf(self, page=0, pid=1, seen=frozenset()):
        return json.loads((await self.c.shelf(page, pid, seen)).raw)


class ShelfTest(ShelfBase):
    async def test_order_by_pop_and_tiles(self):
        d = await self.shelf()
        self.assertEqual([x["id"] for x in d["items"]], ["big-collection", "space-trek-collection", "love-collection"])
        big, st, love = d["items"]
        self.assertEqual((big["name"], big["coll"], big["n"], big["kind"]), ("Big", "Big Collection", 2, "collection"))
        self.assertEqual(big["key"], "coll:big-collection")
        self.assertEqual(big["href"], "#/collection/big-collection?n=Big%20Collection")
        self.assertIn("b301.jpg", big["backdrop"] or "")  # cached backdrop of the most popular part
        self.assertIsNone(love["backdrop"])  # no cache row: no backdrop, poster of its top part (Love More: none)
        self.assertIsNone(love["poster"])
        self.assertEqual((d["page"], d["more"], d["seed"]), (0, False, None))

    async def test_lately_watched_first_per_profile(self):
        a = await self.shelf(pid=1)
        b = await self.shelf(pid=2, seen=frozenset({("movie", 30), ("series", 20)}))  # series id 20: not a movie
        self.assertEqual([x["id"] for x in a["items"]][0], "big-collection")
        self.assertEqual([x["id"] for x in b["items"]], ["love-collection", "big-collection", "space-trek-collection"])
        c = await self.shelf(pid=2, seen=frozenset({("movie", 30), ("movie", 3)}))  # copy of Space Trek too
        self.assertEqual([x["id"] for x in c["items"]], ["space-trek-collection", "love-collection", "big-collection"])

    async def test_cached_bodies_and_rebuild(self):
        b1 = await self.c.shelf(0, 1, frozenset())
        self.assertIs(b1, await self.c.shelf(0, 1, frozenset()))
        self.assertIs(b1, await self.c.shelf(0, 1, frozenset({("movie", 6)})))  # seen, no collection: same order
        other = await self.c.shelf(0, 2, frozenset({("movie", 30)}))
        self.assertIsNot(b1, other)
        self.conn.execute("DELETE FROM tmdb_text WHERE tmdb_id = 302")
        self.conn.commit()
        self.th._collections(self.conn, self.conn, False)  # Big drops to one part: gone
        d = json.loads((await self.c.shelf(0, 1, frozenset())).raw)
        self.assertEqual([x["id"] for x in d["items"]], ["space-trek-collection", "love-collection"])

    async def test_pages_and_cap(self):
        with mock.patch.object(cm, "SHELF_PAGE", 2), mock.patch.object(cm, "SHELF_CAP", 3):
            self.c.shelf_bodies.clear()
            p0, p1 = await self.shelf(0), await self.shelf(1)
            self.assertEqual((len(p0["items"]), p0["more"]), (2, True))
            self.assertEqual((len(p1["items"]), p1["more"]), (1, False))
            self.assertEqual((await self.shelf(5))["items"], [])
        self.assertLessEqual(cm.SHELF_CAP, 40)

    async def test_lately_beyond_cap_gets_its_tile(self):
        with mock.patch.object(cm, "SHELF_CAP", 1):
            self.c.shelf_base = None
            d = await self.shelf(pid=3, seen=frozenset({("movie", 31)}))
        self.assertEqual([x["id"] for x in d["items"]], ["love-collection"])
        self.assertEqual(d["items"][0]["name"], "Love")

    async def test_lately_plan_pk_lookups(self):
        q = inspect.getsource(cm.Colls._lately)
        self.assertIn("CROSS JOIN", q)
        plan = str(self.conn.execute(
            "EXPLAIN QUERY PLAN SELECT DISTINCT x.coll FROM movies m CROSS JOIN tmdb_text x ON x.kind = 'movie' "
            "AND x.tmdb_id = m.tmdb_id AND x.ok = 1 WHERE m.id IN (SELECT value FROM json_each(?)) "
            "AND x.coll IS NOT NULL AND x.coll <> ''", ("[1]",)).fetchall())
        self.assertIn("SEARCH m USING INTEGER PRIMARY KEY", plan)
        self.assertNotIn("tmdb_text_coll", plan)

    async def test_fast_warm(self):
        await self.c.shelf(0, 1, frozenset())
        t0 = time.perf_counter()
        for _ in range(200):
            await self.c.shelf(0, 1, frozenset())
        self.assertLess((time.perf_counter() - t0) / 200 * 1000, 2)


class RouteTest(ShelfBase):
    async def test_shelves_route_uses_profile_seen(self):
        self.state.stats = self.st
        self.state.colls = self.c
        sh = Shelves(self.state)  # tmdb = NoTmdb: any TMDB use fails
        await asyncio.to_thread(self.pb.mark, [("movie", 30, None)], True, 2)
        d1 = json.loads((await sh.body("collections", 0, 0, 1)).raw)
        d2 = json.loads((await sh.body("collections", 0, 0, 2)).raw)
        self.assertEqual(d1["items"][0]["id"], "big-collection")
        self.assertEqual(d2["items"][0]["id"], "love-collection")
        self.state.colls = None
        self.assertIsNone(await Shelves(self.state).body("collections", 0, 0, 1))


class FilterTest(ShelfBase):
    async def test_in_a_collection(self):
        d = json.loads((await self.m.alist(sort="name", coll=1)).raw)
        self.assertEqual(sorted(x["id"] for x in d["items"]), [1, 2, 3, 4, 20, 21, 30, 31])  # 5, 6: none / one part
        self.assertEqual(d["count"], 8)
        both = json.loads((await self.m.alist(sort="name", coll=1, genres=("Romance",))).raw)
        self.assertEqual(sorted(x["id"] for x in both["items"]), [30, 31])
        off = json.loads((await self.m.alist(sort="name")).raw)
        self.assertEqual(off["count"], 10)
        ser = json.loads((await self.s.alist(sort="name", coll=1)).raw)  # series: no filter
        self.assertEqual(ser["count"], 0)
        self.assertEqual(self.s._coll_stamp(), 0)

    async def test_rebuild_misses_memo(self):
        a = await self.m.alist(sort="name", coll=1)
        self.assertIs(a, await self.m.alist(sort="name", coll=1))
        self.conn.execute("DELETE FROM tmdb_text WHERE tmdb_id = 302")
        self.conn.commit()
        self.th._collections(self.conn, self.conn, False)
        d = json.loads((await self.m.alist(sort="name", coll=1)).raw)
        self.assertEqual(sorted(x["id"] for x in d["items"]), [1, 2, 3, 4, 30, 31])

    async def test_filter_plan_uses_indexes(self):
        plan = str(self.conn.execute("EXPLAIN QUERY PLAN SELECT tmdb_id FROM tmdb_text INDEXED BY tmdb_text_coll "
                                     "WHERE kind = 'movie' AND coll IN (SELECT name FROM collections) AND ok = 1").fetchall())
        self.assertIn("tmdb_text_coll (kind=? AND coll=?)", plan)  # one probe per collection, no scan
        self.assertIn("INDEXED BY tmdb_text_coll", inspect.getsource(type(self.th).coll_tids))
        plan = str(self.conn.execute("EXPLAIN QUERY PLAN SELECT id FROM movies WHERE tmdb_id IN "
                                     "(SELECT value FROM json_each(?))", ("[1]",)).fetchall())
        self.assertIn("movies_tmdb", plan)
        g = self.th.coll_gen
        a = self.th.coll_tids(self.conn)
        self.assertIs(a, self.th.coll_tids(self.conn))  # cached per rebuild
        self.assertEqual(json.loads(a), [101, 102, 103, 201, 202, 301, 302])  # 108: failed fetch row, no movie: still ok=0
        self.assertEqual(self.th.coll_gen, g)

    async def test_endpoint_param(self):
        from starlette.applications import Starlette
        from starlette.routing import Route
        from starlette.testclient import TestClient
        from zapp import main

        app = Starlette(routes=[Route("/api/vod/movies", main.vod_movies)])
        app.state.catalog = self.m
        app.state.series = self.s
        app.state.posters = mock.Mock(prefetch=lambda *a: None)
        loop = asyncio.get_running_loop()

        def call():
            with TestClient(app) as cl:
                return cl.get("/api/vod/movies?coll=1&sort=name").json(), cl.get("/api/vod/movies?coll=0").json()
        on, off = await loop.run_in_executor(None, call)
        self.assertEqual(on["count"], 8)
        self.assertEqual(off["count"], 10)


if __name__ == "__main__":
    unittest.main()
