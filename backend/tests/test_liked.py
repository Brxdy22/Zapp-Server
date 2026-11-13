"""Liked titles: table, /api/vod/liked endpoints, the `liked` shelf and its cache bust. No network."""
import unittest

from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from zapp import main
from test_shelves import Base


class Liked(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.state.shelves = self.sh
        app = Starlette(routes=[
            Route("/api/vod/shelf", main.vod_shelf),
            Route("/api/vod/liked", main.vod_liked),
            Route("/api/vod/liked/ids", main.vod_liked_ids),
            Route("/api/vod/liked/{kind}/{id:int}", main.vod_liked_one, methods=["PUT", "DELETE"]),
            Route("/api/vod/watchlater/ids", main.vod_later_ids),
            Route("/api/vod/watchlater/{kind}/{id:int}", main.vod_later_one, methods=["PUT", "DELETE"]),
        ])
        app.state.shelves = self.sh
        self.c = TestClient(app)

    def put(self, kind, i):
        return self.c.put(f"/api/vod/liked/{kind}/{i}").status_code

    def items(self):
        return [(x["kind"], x["id"]) for x in self.c.get("/api/vod/liked").json()["items"]]

    async def test_empty(self):
        self.assertEqual(self.items(), [])
        self.assertEqual(self.c.get("/api/vod/liked/ids").json(), {"movie": [], "series": []})
        r = self.c.get("/api/vod/shelf?id=liked")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["items"], [])

    async def test_add_list_remove(self):
        self.assertEqual(self.put("movie", 4), 204)
        self.conn.execute("UPDATE liked SET added = added - 10")
        self.assertEqual(self.put("series", 10), 204)
        self.assertEqual(self.put("movie", 4), 204)  # idempotent, keeps its place
        self.assertEqual(self.items(), [("series", 10), ("movie", 4)])
        card = self.c.get("/api/vod/liked").json()["items"][1]
        self.assertEqual(set(card), {"kind", "id", "name", "year", "rating", "poster", "backdrop", "genres", "tag"})
        self.assertEqual(self.c.get("/api/vod/liked/ids").json(), {"movie": [4], "series": [10]})
        self.assertEqual(self.c.delete("/api/vod/liked/series/10").status_code, 204)
        self.assertEqual(self.c.delete("/api/vod/liked/series/10").status_code, 204)
        self.assertEqual(self.items(), [("movie", 4)])

    async def test_separate_from_watch_later(self):
        self.put("movie", 4)
        self.assertEqual(self.c.get("/api/vod/watchlater/ids").json(), {"movie": [], "series": []})
        self.c.put("/api/vod/watchlater/movie/2")
        self.assertEqual(self.c.get("/api/vod/liked/ids").json(), {"movie": [4], "series": []})
        self.assertEqual(self.c.get("/api/vod/watchlater/ids").json(), {"movie": [2], "series": []})

    async def test_bad_input(self):
        self.assertEqual(self.put("episode", 4), 404)
        self.assertEqual(self.c.delete("/api/vod/liked/foo/4").status_code, 404)
        self.assertEqual(self.c.put("/api/vod/liked/movie/abc").status_code, 404)
        self.assertEqual(self.c.get("/api/vod/liked/movie/4").status_code, 405)

    async def test_unknown_title_once_index_ready(self):
        self.m.built_at = 0
        self.assertEqual(self.put("movie", 999), 204)
        self.assertEqual(self.items(), [])
        self.m.built_at = 1.0
        self.assertEqual(self.put("movie", 998), 404)

    async def test_shelf_cache_busted(self):
        self.assertEqual((await self.get("liked"))["items"], [])
        self.put("movie", 2)
        d = await self.get("liked")
        self.assertEqual([(x["kind"], x["id"]) for x in d["items"]], [("movie", 2)])
        etag = self.c.get("/api/vod/liked/ids").headers["etag"]
        self.assertEqual(self.c.get("/api/vod/liked/ids", headers={"if-none-match": etag}).status_code, 304)
        self.c.delete("/api/vod/liked/movie/2")
        self.assertEqual((await self.get("liked"))["items"], [])
        self.assertNotEqual(self.c.get("/api/vod/liked/ids").headers["etag"], etag)

    async def test_table_in_schema(self):
        cols = [r[1] for r in self.conn.execute("PRAGMA table_info(liked)")]
        self.assertEqual(cols, ["profile_id", "kind", "id", "added"])


if __name__ == "__main__":
    unittest.main()
