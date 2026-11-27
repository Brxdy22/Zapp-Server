"""dev83: trailer fallback from TMDB /videos (best YouTube trailer pick, own cache key, shared limiter) and the
GET /api/vod/trailer route (library titles only, bad input refused). No network."""
import json
import sqlite3
import time
import unittest
from types import SimpleNamespace

from starlette.requests import Request

from zapp import main, trailer

A, B, C, D = "AAAAAAAAAAA", "BBBBBBBBBBB", "CCCCCCCCCCC", "DDDDDDDDDDD"


def v(key, type="Trailer", site="YouTube", official=True, lang="en", size=1080, at="2020-01-01"):
    return {"key": key, "type": type, "site": site, "official": official, "iso_639_1": lang, "size": size,
            "published_at": at}


class Trim(unittest.TestCase):
    def test_pick(self):
        self.assertEqual(trailer.trim_videos({"results": [v(A, type="Teaser"), v(B)]}), B)  # trailer over teaser
        self.assertEqual(trailer.trim_videos({"results": [v(A, official=False), v(B)]}), B)  # official first
        self.assertEqual(trailer.trim_videos({"results": [v(A, lang="de"), v(B)]}), B)  # English first
        self.assertEqual(trailer.trim_videos({"results": [v(A, size=720), v(B, size=2160)]}), B)
        self.assertEqual(trailer.trim_videos({"results": [v(A, at="2019"), v(B, at="2021")]}), B)
        self.assertEqual(trailer.trim_videos({"results": [v(A, type="Teaser")]}), A)

    def test_none(self):
        self.assertIs(trailer.trim_videos({"results": [v(A, site="Vimeo"), v(B, type="Featurette"), v("bad")]}), False)
        self.assertIs(trailer.trim_videos({"results": []}), False)
        self.assertIs(trailer.trim_videos({}), False)
        self.assertIs(trailer.trim_videos(None), False)
        self.assertIs(trailer.trim_videos({"results": ["x", None, {"site": "YouTube"}]}), False)


class FakeTmdb:
    def __init__(self, on=True, answer=C, cached=None):
        self.on = on
        self.answer = answer
        self.cache = dict(cached or {})
        self.calls = []
        self.slots = 0

    def _cached(self, key, ttl=0):
        return self.cache.get(key)

    async def slot(self, rate):
        self.slots += 1

    async def _tmdb(self, key, path, params, trim, ttl=0):
        self.calls.append((key, path))
        val = trim({"results": [v(self.answer)]} if self.answer else {"results": []})
        self.cache[key] = val
        return val


class Find(unittest.IsolatedAsyncioTestCase):
    async def test_movie_and_tv_paths_own_key(self):
        t = FakeTmdb()
        self.assertEqual(await trailer.find(t, "movie", 5), C)
        self.assertEqual(await trailer.find(t, "series", 6), C)
        self.assertEqual(t.calls, [("tmdb:videos:movie:5", "/movie/5/videos"), ("tmdb:videos:tv:6", "/tv/6/videos")])
        self.assertEqual(t.slots, 2)
        self.assertEqual(await trailer.find(t, "movie", 5), C)  # cached: no call, no limiter wait
        self.assertEqual((len(t.calls), t.slots), (2, 2))

    async def test_miss_and_off(self):
        t = FakeTmdb(answer=None)
        self.assertIsNone(await trailer.find(t, "movie", 5))
        self.assertIs(t.cache["tmdb:videos:movie:5"], False)  # cached miss
        self.assertIsNone(await trailer.find(t, "movie", 5))
        self.assertEqual(len(t.calls), 1)
        off = FakeTmdb(on=False)
        self.assertIsNone(await trailer.find(off, "movie", 5))
        self.assertEqual(off.calls, [])
        self.assertIsNone(await trailer.find(FakeTmdb(), "movie", None))

    def test_key_not_matched_by_cert_seed(self):
        # certs.seed reads cache keys LIKE 'tmdb:movie:%' / 'tmdb:tv:%': the videos key stays out of it
        self.assertFalse(trailer._key("movie", 5).startswith(("tmdb:movie:", "tmdb:tv:")))


class Route(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute("CREATE TABLE movies (id INTEGER PRIMARY KEY, tmdb_id INTEGER)")
        self.db.execute("CREATE TABLE series (id INTEGER PRIMARY KEY, tmdb_id INTEGER)")
        self.db.execute("INSERT INTO movies VALUES (1, 500)")
        self.db.execute("INSERT INTO series VALUES (2, 600)")
        self.tm = FakeTmdb()

    async def get(self, qs):
        state = SimpleNamespace(db=self.db, tmdb=self.tm)
        req = Request({"type": "http", "method": "GET", "path": "/api/vod/trailer", "query_string": qs.encode(),
                       "headers": [], "app": SimpleNamespace(state=state)})
        r = await main.vod_trailer(req)
        return r.status_code, json.loads(r.body), r.headers.get("cache-control")

    async def test_found(self):
        self.assertEqual((await self.get("kind=movie&tmdb=500"))[:2], (200, {"trailer": C}))
        st, b, cc = await self.get("kind=series&tmdb=600")
        self.assertEqual(b, {"trailer": C})
        self.assertIn("max-age=86400", cc)
        self.assertEqual([c[1] for c in self.tm.calls], ["/movie/500/videos", "/tv/600/videos"])

    async def test_not_in_library_no_call(self):
        self.assertEqual((await self.get("kind=movie&tmdb=600"))[:2], (200, {"trailer": None}))
        self.assertEqual((await self.get("kind=series&tmdb=500"))[:2], (200, {"trailer": None}))
        self.assertEqual(self.tm.calls, [])

    async def test_bad_input(self):
        for qs in ("", "kind=movie", "kind=x&tmdb=500", "kind=movie&tmdb=-1", "kind=movie&tmdb=abc",
                   "kind=movie&tmdb=0", "kind=movie&tmdb=99999999999"):
            self.assertEqual((await self.get(qs))[0], 400, qs)
        self.assertEqual(self.tm.calls, [])


if __name__ == "__main__":
    unittest.main()
