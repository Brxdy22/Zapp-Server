"""Watch later: table, /api/vod/watchlater endpoints, the `later` shelf and its cache bust. No network."""
import json
import unittest

from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from zapp import main
from test_shelves import Base


class WatchLater(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.state.shelves = self.sh
        app = Starlette(routes=[
            Route("/api/vod/shelf", main.vod_shelf),
            Route("/api/vod/watchlater", main.vod_later),
            Route("/api/vod/watchlater/ids", main.vod_later_ids),
            Route("/api/vod/watchlater/{kind}/{id:int}", main.vod_later_one, methods=["PUT", "DELETE"]),
        ])
        app.state.shelves = self.sh
        self.c = TestClient(app)

    def put(self, kind, i):
        return self.c.put(f"/api/vod/watchlater/{kind}/{i}").status_code

    def items(self):
        return [(x["kind"], x["id"]) for x in self.c.get("/api/vod/watchlater").json()["items"]]

    async def test_empty(self):
        self.assertEqual(self.items(), [])
        self.assertEqual(self.c.get("/api/vod/watchlater/ids").json(), {"movie": [], "series": []})
        r = self.c.get("/api/vod/shelf?id=later")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["items"], [])

    async def test_add_list_remove(self):
        self.assertEqual(self.put("movie", 4), 204)
        self.conn.execute("UPDATE watchlater SET added = added - 10")
        self.assertEqual(self.put("series", 10), 204)
        self.assertEqual(self.put("movie", 4), 204)  # idempotent, keeps its place
        self.assertEqual(self.items(), [("series", 10), ("movie", 4)])
        card = self.c.get("/api/vod/watchlater").json()["items"][1]
        self.assertEqual(set(card), {"kind", "id", "name", "year", "rating", "poster", "backdrop", "genres", "tag"})
        self.assertEqual((card["name"], card["poster"], card["genres"]), ("Mid", "/api/vod/poster/14",
                                                                          ["Action", "Thriller"]))
        self.assertEqual(self.c.get("/api/vod/watchlater/ids").json(), {"movie": [4], "series": [10]})
        self.assertEqual(self.c.delete("/api/vod/watchlater/series/10").status_code, 204)
        self.assertEqual(self.c.delete("/api/vod/watchlater/series/10").status_code, 204)
        self.assertEqual(self.items(), [("movie", 4)])
        self.assertEqual(self.c.get("/api/vod/watchlater/ids").json(), {"movie": [4], "series": []})

    async def test_bad_input(self):
        self.assertEqual(self.put("episode", 4), 404)
        self.assertEqual(self.c.delete("/api/vod/watchlater/foo/4").status_code, 404)
        self.assertEqual(self.c.put("/api/vod/watchlater/movie/abc").status_code, 404)
        self.assertEqual(self.c.get("/api/vod/watchlater/movie/4").status_code, 405)

    async def test_unknown_title_once_index_ready(self):
        self.m.built_at = 0
        self.assertEqual(self.put("movie", 999), 204)  # index not built yet: accepted, list skips it
        self.assertEqual(self.items(), [])
        self.m.built_at = 1.0
        self.assertEqual(self.put("movie", 998), 404)
        self.assertEqual(self.put("movie", 1), 204)
        self.assertEqual(self.items(), [("movie", 1)])

    async def test_missing_title_left_out(self):
        self.put("movie", 5)
        self.put("movie", 6)
        self.conn.execute("DELETE FROM movies WHERE id = 5")
        self.conn.commit()
        self.sh.changed()
        self.assertEqual(self.items(), [("movie", 6)])

    async def test_shelf_cache_busted(self):
        d = await self.get("later")
        self.assertEqual(d["items"], [])
        self.put("movie", 2)
        d = await self.get("later")
        self.assertEqual([(x["kind"], x["id"]) for x in d["items"]], [("movie", 2)])
        self.assertEqual((d["page"], d["more"], d["seed"]), (0, False, None))
        etag = self.c.get("/api/vod/watchlater/ids").headers["etag"]
        self.assertEqual(self.c.get("/api/vod/watchlater/ids", headers={"if-none-match": etag}).status_code, 304)
        self.c.delete("/api/vod/watchlater/movie/2")
        self.assertEqual((await self.get("later"))["items"], [])
        self.assertNotEqual(self.c.get("/api/vod/watchlater/ids").headers["etag"], etag)

    async def test_cap(self):
        from zapp import shelves
        old = shelves.LATER_MAX
        shelves.LATER_MAX = 2
        try:
            for i in (1, 2, 4):
                self.put("movie", i)
                self.conn.execute("UPDATE watchlater SET added = added - 1")
            self.assertEqual(self.items(), [("movie", 4), ("movie", 2)])
        finally:
            shelves.LATER_MAX = old

    async def test_table_in_schema(self):
        cols = [r[1] for r in self.conn.execute("PRAGMA table_info(watchlater)")]
        self.assertEqual(cols, ["profile_id", "kind", "id", "added"])
        json.dumps(cols)


if __name__ == "__main__":
    unittest.main()
