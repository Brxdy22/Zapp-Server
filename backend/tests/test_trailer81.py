"""dev81: VOD trailer id on the title page body (movie + series) from Dispatcharr custom_properties, id parsing,
kid profiles (body strip + route refused), CSP frame-src, Settings keys. No network."""
import asyncio
import json
import os
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace

import httpx
from pathlib import Path

from zapp import edge, kids, kidvod, settings
from zapp.shows import Shows
from zapp.tmdb import Tmdb
from zapp.trailer import of_props, yt_id

ID = "dQw4w9WgXcQ"


class Parse(unittest.TestCase):
    def test_plain_id(self):
        self.assertEqual(yt_id(ID), ID)
        self.assertEqual(yt_id(f"  {ID}\n"), ID)
        self.assertEqual(yt_id("a-b_C1234567"[:11]), "a-b_C123456")

    def test_url_forms(self):
        for u in (f"https://www.youtube.com/watch?v={ID}", f"https://youtube.com/watch?feature=x&v={ID}&t=3",
                  f"https://youtu.be/{ID}", f"https://www.youtube.com/embed/{ID}?rel=0",
                  f"https://www.youtube-nocookie.com/embed/{ID}", f"https://m.youtube.com/shorts/{ID}",
                  f"http://www.youtube.com/v/{ID}"):
            self.assertEqual(yt_id(u), ID, u)

    def test_junk(self):
        for v in (None, "", 5, ["x"], "short", ID + "x", "dQw4w9WgXc!", "https://vimeo.com/123456789012",
                  f"https://www.youtube.com/watch?v={ID}x", "<script>" + ID, "x" * 400 + f"youtu.be/{ID}"):
            self.assertIsNone(yt_id(v), v)

    def test_props(self):
        self.assertEqual(of_props({"youtube_trailer": ID}), ID)
        self.assertEqual(of_props({"youtube_trailer": "", "trailer": f"https://youtu.be/{ID}"}), ID)
        self.assertIsNone(of_props({"youtube_trailer": "bad"}))
        self.assertIsNone(of_props(None))
        self.assertIsNone(of_props("x"))


class FakeDc:
    def __init__(self, body):
        self.body = body
        self.calls = []

    async def get(self, path, params=None, **kw):
        self.calls.append(path)
        return httpx.Response(200, request=httpx.Request("GET", "http://d" + path), json=self.body)


class MovieBody(unittest.TestCase):
    def body(self, cp):
        os.environ.pop("TMDB_KEY", None)
        with tempfile.TemporaryDirectory() as d:
            dc = FakeDc({"id": 7, "name": "Film", "year": 2020, "custom_properties": cp})
            t = Tmdb(dc, sqlite3.connect(":memory:"), Path(d))

            async def go():
                try:
                    return await t.details(7)
                finally:
                    await t.close()

            b = asyncio.run(go())
            self.assertEqual(dc.calls, ["/api/vod/movies/7/"])  # no extra request
            return json.loads(b.raw)

    def test_trailer_passed_on(self):
        self.assertEqual(self.body({"youtube_trailer": ID})["trailer"], ID)

    def test_absent_or_bad(self):
        self.assertNotIn("trailer", self.body({}))
        self.assertNotIn("trailer", self.body(None))
        self.assertNotIn("trailer", self.body({"youtube_trailer": "nope"}))


class SeriesBody(unittest.TestCase):
    def body(self, cp):
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE series (id INTEGER PRIMARY KEY, poster TEXT, tmdb_id INTEGER)")
        db.execute("INSERT INTO series VALUES (5, NULL, NULL)")
        dc = FakeDc({"name": "Show", "custom_properties": cp, "episodes": {"1": [
            {"id": 11, "uuid": "u11", "season_number": 1, "episode_number": 1}]}})
        s = Shows(dc, db, SimpleNamespace(on=False), None)
        return json.loads(asyncio.run(s.details(5)).raw)

    def test_trailer_passed_on(self):
        self.assertEqual(self.body({"youtube_trailer": f"https://www.youtube.com/watch?v={ID}"})["trailer"], ID)

    def test_absent(self):
        self.assertNotIn("trailer", self.body({}))


class Kid(unittest.IsolatedAsyncioTestCase):
    async def run_kid(self, path, body):
        ce = SimpleNamespace(gen=1, wake=lambda: None)

        async def aallowed(kind, cap):
            return frozenset({1}) if kind == "movie" else frozenset({8})

        ce.aallowed = aallowed
        state = SimpleNamespace(kids=SimpleNamespace(ranks={2: (2, 2)}), certs=ce, shows=SimpleNamespace(eps={}))
        out = []

        async def inner(scope, receive, send):
            raw = json.dumps(body).encode()
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"content-type", b"application/json")]})
            await send({"type": "http.response.body", "body": raw})

        async def send(msg):
            out.append(msg)

        await kidvod.handle(state, {"type": "http", "path": path, "headers": [], "state": {"profile": 2}}, None, send,
                            inner)
        return json.loads(out[-1]["body"])

    async def test_details_stripped(self):
        b = await self.run_kid("/api/vod/movies/1/details", {"id": 1, "name": "F", "trailer": ID})
        self.assertEqual(b, {"id": 1, "name": "F"})
        b = await self.run_kid("/api/vod/series/8/details", {"id": 8, "trailer": ID, "seasons": []})
        self.assertNotIn("trailer", b)

    def test_route_refused(self):
        k = kids.Kids.__new__(kids.Kids)
        k.cfg = {2: {}}
        k.ranks = {2: (2, 2)}
        self.assertTrue(k.refuse(2, "/api/vod/trailer", "GET"))
        self.assertFalse(k.refuse(1, "/api/vod/trailer", "GET"))  # not a kid profile


class Csp(unittest.TestCase):
    def test_frame_src_youtube_nocookie_only(self):
        c = edge.csp_for(b"<html></html>")
        fs = [p.strip() for p in c.split(";") if p.strip().startswith("frame-src")]
        self.assertEqual(fs, ["frame-src https://www.youtube-nocookie.com"])
        self.assertIn("frame-ancestors 'self'", c)
        self.assertIn("default-src 'self'", c)


class Keys(unittest.TestCase):
    def test_defaults(self):
        self.assertIs(settings.DEFAULTS["trailers"], True)
        self.assertIs(settings.DEFAULTS["trailersTv"], False)

    def test_validators(self):
        self.assertEqual(settings.clean({"trailers": False, "trailersTv": True}), {"trailers": False, "trailersTv": True})
        self.assertIsNone(settings.clean({"trailers": 1}))
        self.assertIsNone(settings.clean({"trailersTv": "on"}))


if __name__ == "__main__":
    unittest.main()
