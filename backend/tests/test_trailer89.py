"""dev89: movie and series title pages get a trailer the same way. Details bodies carry the stored id for both
kinds (Dispatcharr's real custom_properties shape: other keys beside youtube_trailer), and the TMDB fallback
route takes exactly the kinds the title page sends ('movie' / 'series'). No network."""
import asyncio
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from starlette.requests import Request

from zapp import main
from zapp.shows import Shows
from zapp.tmdb import Tmdb

from test_trailer81 import FakeDc
from test_trailer83 import FakeTmdb, C

ID = "dQw4w9WgXcQ"
CP = {"imdb_titles": [{"t": "x"}], "youtube_trailer": ID, "actors": "A, B", "backdrop_path": []}


def movie_body(cp):
    os.environ.pop("TMDB_KEY", None)
    with tempfile.TemporaryDirectory() as d:
        dc = FakeDc({"id": 7, "name": "Film", "year": 2020, "tmdb_id": "909", "custom_properties": cp})
        t = Tmdb(dc, sqlite3.connect(":memory:"), Path(d))

        async def go():
            try:
                return await t.details(7)
            finally:
                await t.close()

        return json.loads(asyncio.run(go()).raw)


def series_body(cp):
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE series (id INTEGER PRIMARY KEY, poster TEXT, tmdb_id INTEGER)")
    db.execute("INSERT INTO series VALUES (5, NULL, 808)")
    dc = FakeDc({"name": "Show", "tmdb_id": "808", "custom_properties": cp, "episodes": {"1": [
        {"id": 11, "uuid": "u11", "season_number": 1, "episode_number": 1}]}})
    async def no_tmdb(*a, **k):
        return None

    s = Shows(dc, db, SimpleNamespace(on=False, _tmdb=no_tmdb), None)
    return json.loads(asyncio.run(s.details(5)).raw)


class BothKinds(unittest.TestCase):
    def test_stored_id_movie_and_series(self):
        m, s = movie_body(CP), series_body(CP)
        self.assertEqual(m["trailer"], ID)
        self.assertEqual(s["trailer"], ID)
        # the page's fallback needs these on both kinds when no id is stored
        for b in (m, s):
            self.assertEqual(b["tmdb_id"] in (909, 808), True)
            self.assertIn("tmdb", b)

    def test_no_stored_id_both_kinds_keep_tmdb_id(self):
        cp = {"imdb_titles": []}
        m, s = movie_body(cp), series_body(cp)
        self.assertNotIn("trailer", m)
        self.assertNotIn("trailer", s)
        self.assertEqual((m["tmdb_id"], s["tmdb_id"]), (909, 808))


class RouteKinds(unittest.IsolatedAsyncioTestCase):
    async def get(self, qs, tm):
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE movies (id INTEGER PRIMARY KEY, tmdb_id INTEGER)")
        db.execute("CREATE TABLE series (id INTEGER PRIMARY KEY, tmdb_id INTEGER)")
        db.execute("INSERT INTO movies VALUES (7, 909)")
        db.execute("INSERT INTO series VALUES (5, 808)")
        req = Request({"type": "http", "method": "GET", "path": "/api/vod/trailer", "query_string": qs.encode(),
                       "headers": [], "app": SimpleNamespace(state=SimpleNamespace(db=db, tmdb=tm))})
        r = await main.vod_trailer(req)
        return r.status_code, json.loads(r.body)

    async def test_page_kinds(self):
        tm = FakeTmdb()
        self.assertEqual(await self.get("kind=movie&tmdb=909", tm), (200, {"trailer": C}))
        self.assertEqual(await self.get("kind=series&tmdb=808", tm), (200, {"trailer": C}))
        self.assertEqual([c[1] for c in tm.calls], ["/movie/909/videos", "/tv/808/videos"])

    async def test_page_sends_these_kinds(self):
        src = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "Title.svelte")
        if not src.exists():
            self.skipTest("frontend not mounted")
        self.assertIn("/api/vod/trailer?kind=${series ? 'series' : 'movie'}", src.read_text())
        tm = FakeTmdb()
        self.assertEqual((await self.get("kind=movies&tmdb=909", tm))[0], 400)  # plural is not a kind
        self.assertEqual(tm.calls, [])


if __name__ == "__main__":
    unittest.main()
