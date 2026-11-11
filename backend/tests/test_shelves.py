"""Catalog shelves: lean cards, mixed rows, paging, genre aliases, seeds,
recommendations (cached TMDB ids + genre-overlap fallback, background fetch),
cache invalidation on catalog bumps. No network."""
import asyncio
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from zapp import db, shelves
from zapp.catalog import Catalog
from zapp.playback import Playback
from zapp.shelves import Shelves, genre_names, mix, pick_seeds
from zapp.stats import SCHEMA as STATS_SCHEMA

NOW = time.time()
YEAR = time.localtime().tm_year


class FakeTmdb:
    def __init__(self, on=True):
        self.on = on
        self.cache = {}
        self.calls = []
        self.slots = 0

    def recs_cached(self, kind, tid):
        return self.cache.get((kind, tid)) if self.on else None

    async def recs(self, kind, tid):
        self.calls.append((kind, tid))
        v = self.cache[(kind, tid)] = [9001, 9002] if kind == "movie" else [8001]
        return v

    async def slot(self, rate):
        self.slots += 1


class FakeStats:
    def __init__(self, path):
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.executescript(STATS_SCHEMA)
        self.dblock = threading.Lock()
        self.pieces = {}
        self.s = SimpleNamespace(shows=SimpleNamespace(eps={}, infos={}), vod=SimpleNamespace(sources={}))


def movie(i, name, year=2000, pop=None, genres="", added=None, poster=None, tmdb=None, rating=None):
    return (i, name, name.lower(), year, rating, tmdb, poster, added, genres, pop)


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.tm = FakeTmdb()
        self.m = Catalog(None, self.conn, self.tm)
        self.s = Catalog(None, self.conn, self.tm, kind="series")
        ins = "INSERT INTO {} (id, name, sname, year, rating, tmdb_id, poster, added, genres, pop) VALUES (?,?,?,?,?,?,?,?,?,?)"
        self.conn.executemany(ins.format("movies"), [
            movie(1, "Old", 1990, 5, "|Drama|", 10, 11, 101, 7.25),
            movie(2, "Newest", YEAR, 50, "|Action|Drama|", 30, None, 102),
            movie(3, "Future", YEAR + 3, 1, "|Action|", 40),
            movie(4, "Mid", 2010, 20, "|Action|Thriller|", 20, 14, 9001),
            movie(5, "Unpop", 2011, None, "|Action|", 5, None, 9002),
            movie(6, "Space", 2012, 30, "|Science Fiction|", 6),
        ])
        self.conn.executemany(ins.format("series"), [
            movie(10, "Show A", 2005, 40, "|Action & Adventure|Drama|", 15, 21, 8001),
            movie(11, "Show B", 2020, 10, "|Sci-Fi & Fantasy|", 25),
        ])
        self.conn.execute("UPDATE series SET ryear = year")
        self.conn.execute("INSERT INTO cache (key, value, fetched) VALUES (?, ?, ?)",
                          ("tmdb:movie:9002", json.dumps({"poster": "/abcdef.jpg", "backdrop": "/bdrop1.jpg"}), NOW))
        self.conn.commit()
        self.st = FakeStats(Path(self.tmp.name) / "zapp.db")
        self.pb = Playback(self.st)
        self.state = SimpleNamespace(catalog=self.m, series=self.s, tmdb=self.tm, playback=self.pb, stats=self.st,
                                     vod=SimpleNamespace(busy=lambda: False))
        self.sh = Shelves(self.state)

    async def asyncTearDown(self):
        await self.m.close()
        await self.s.close()
        self.st.conn.close()
        self.conn.close()
        self.tmp.cleanup()

    async def get(self, sid, page=0, seed=0):
        b = await self.sh.body(sid, page, seed)
        return json.loads(b.raw)

    def play(self, kind, item, sid, start, secs):
        self.st.conn.execute("INSERT INTO plays (kind, item, name, start, stop, secs, sid) VALUES (?,?,?,?,?,?,?)",
                             (kind, str(item), "x", start, start + secs, secs, sid))
        self.st.conn.commit()


class Shelf(Base):
    async def test_new_mixed_and_shape(self):
        d = await self.get("new")
        self.assertEqual([(x["kind"], x["id"]) for x in d["items"]],
                         [("movie", 2), ("series", 11), ("movie", 6), ("series", 10), ("movie", 5), ("movie", 4),
                          ("movie", 1)])  # future year left out
        self.assertEqual(set(d["items"][0]), {"kind", "id", "name", "year", "rating", "poster", "backdrop", "genres",
                                              "tag"})
        self.assertEqual((d["page"], d["more"], d["seed"]), (0, False, None))
        old = d["items"][-1]
        self.assertEqual((old["poster"], old["rating"]), ("/api/vod/poster/11", 7.2))
        five = next(x for x in d["items"] if x["id"] == 5)
        self.assertEqual(five["poster"], "/api/vod/image/poster/abcdef.jpg")  # TMDB cache fallback
        self.assertEqual(five["backdrop"], "/api/vod/image/card/bdrop1.jpg")
        self.assertEqual(old["backdrop"], None)
        self.assertEqual(next(x for x in d["items"] if x["id"] == 4)["genres"], ["Action", "Thriller"])

    async def test_tags(self):
        d = {(x["kind"], x["id"]): x["tag"] for x in (await self.get("new"))["items"]}
        self.assertEqual(d[("movie", 2)], "New")  # this year
        self.assertIsNone(d[("movie", 1)])
        self.conn.execute("UPDATE movies SET added = ? WHERE id = 6", (NOW - 86400,))
        self.conn.execute("UPDATE series SET year = 2019, ryear = ? WHERE id = 11", (YEAR,))
        self.conn.commit()
        self.m._bump(True)
        d = {(x["kind"], x["id"]): x["tag"] for x in (await self.get("new"))["items"]}
        self.assertEqual(d[("movie", 6)], "Recently Added")
        self.assertEqual(d[("series", 11)], "New Episodes")

    def test_tag_rules(self):
        from zapp.playback import card_tag, recent_cutoff
        cut = recent_cutoff(NOW - 3600, NOW)  # whole library imported an hour ago: nothing is "recent"
        self.assertIsNone(card_tag("movie", 2000, None, NOW - 60, cut, YEAR))
        cut = recent_cutoff(NOW - 400 * 86400, NOW)
        self.assertEqual(card_tag("movie", 2000, None, NOW - 86400, cut, YEAR), "Recently Added")
        self.assertIsNone(card_tag("movie", 2000, None, NOW - 20 * 86400, cut, YEAR))
        self.assertIsNone(recent_cutoff(None))

    async def test_added_and_popular(self):
        d = await self.get("added")
        self.assertEqual([x["id"] for x in d["items"]][:3], [3, 11, 2])
        d = await self.get("popular")
        self.assertNotIn(5, [x["id"] for x in d["items"] if x["kind"] == "movie"])  # no popularity

    async def test_genre_aliases(self):
        self.assertIn("Action & Adventure", genre_names("Action"))
        self.assertEqual(genre_names("Sci-Fi & Fantasy"), ("Sci-Fi & Fantasy", "Science Fiction", "Fantasy"))
        d = await self.get("g:Action")
        self.assertEqual([(x["kind"], x["id"]) for x in d["items"]],
                         [("movie", 2), ("series", 10), ("movie", 4), ("movie", 3), ("movie", 5)])
        d = await self.get("g:Sci-Fi & Fantasy")
        self.assertEqual({x["id"] for x in d["items"]}, {6, 11})
        self.assertEqual((await self.get("g:Nope"))["items"], [])

    async def test_unknown(self):
        self.assertIsNone(await self.sh.body("x", 0, 0))
        self.assertIsNone(await self.sh.body("g:", 0, 0))

    async def test_paging(self):
        shelves.PAGE_N, old = 2, shelves.PAGE_N
        try:
            a, b, c = await self.get("new", 0), await self.get("new", 1), await self.get("new", 3)
        finally:
            shelves.PAGE_N = old
        self.assertEqual(([x["id"] for x in a["items"]], a["more"]), ([2, 11], True))
        self.assertEqual([x["id"] for x in b["items"]], [6, 10])
        self.assertEqual((len(c["items"]), c["more"]), (1, False))

    async def test_cache_and_bump(self):
        b1 = await self.sh.body("new", 0, 0)
        self.assertIs(await self.sh.body("new", 0, 0), b1)
        self.conn.execute("DELETE FROM movies WHERE id = 2")
        self.assertIs(await self.sh.body("new", 0, 0), b1)  # cached until a bump
        self.m._bump(True)
        d = await self.get("new")
        self.assertNotIn(2, [x["id"] for x in d["items"] if x["kind"] == "movie"])

    def test_mix(self):
        self.assertEqual(mix([1, 2, 3], ["a"]), [1, "a", 2, 3])
        self.assertEqual(mix([], ["a", "b"]), ["a", "b"])


class Because(Base):
    async def test_no_seeds(self):
        d = await self.get("because")
        self.assertEqual((d["items"], d["seed"], d["more"]), ([], None, False))

    def test_pick_seeds(self):
        plays = [("movie", "1", None, NOW - 100, 4000), ("movie", "2", None, NOW - 50, 60),  # 2: too short
                 ("episode", "77", 10, NOW - 10, 1200), ("episode", "78", None, NOW, 9000),  # no series id
                 ("live", "5", None, NOW, 9000)]
        rows = [("movie", 4, None, None, 900, 6000, NOW - 5, 0, None, None)]  # in progress
        seeds, seen = pick_seeds(plays, [r for r in rows], NOW)
        self.assertEqual(set(seeds), {("movie", 1), ("series", 10), ("movie", 4)})
        self.assertEqual(seeds[0], ("movie", 1))  # most watched seconds
        self.assertEqual(seen, {("movie", 1), ("series", 10), ("movie", 4)})

    async def test_fallback_then_tmdb(self):
        self.play("movie", 1, None, NOW - 100, 4000)  # Old: Drama, tmdb 101
        d = await self.get("because")
        self.assertEqual(d["seed"], {"kind": "movie", "id": 1, "name": "Old"})
        ids = [(x["kind"], x["id"]) for x in d["items"]]
        self.assertNotIn(("movie", 1), ids)  # the seed itself
        self.assertEqual(ids[:2], [("movie", 2), ("series", 10)])  # genre overlap, mixed
        await self.sh.task  # background TMDB fetch, through the shared limiter
        self.assertEqual((self.tm.calls, self.tm.slots), ([("movie", 101)], 1))
        d = await self.get("because")
        self.assertEqual([x["id"] for x in d["items"] if x["kind"] == "movie"][:2], [4, 5])  # TMDB order first
        n = len(self.tm.calls)
        await self.get("because")
        self.assertEqual(len(self.tm.calls), n)  # cached, no second call

    async def test_excludes_watched_and_seed_rows(self):
        self.play("movie", 1, None, NOW - 100, 4000)
        self.play("movie", 2, None, NOW - 200, 3000)  # watched: never recommended
        self.play("episode", 50, 10, NOW - 300, 2000)
        self.tm.cache[("movie", 101)] = [102, 9001]  # 102 = movie 2
        d = await self.get("because")
        self.assertEqual(d["seed"]["id"], 1)
        ids = [(x["kind"], x["id"]) for x in d["items"]]
        self.assertNotIn(("movie", 2), ids)
        self.assertNotIn(("series", 10), ids)
        self.assertEqual(ids[0], ("movie", 4))
        third = await self.get("because", 0, 2)
        self.assertEqual(third["seed"]["kind"], "series")
        self.assertEqual((await self.get("because", 0, 2))["seed"], third["seed"])

    async def test_tmdb_off(self):
        self.tm.on = False
        self.play("movie", 4, None, NOW, 4000)
        d = await self.get("because")
        self.assertEqual(d["seed"]["id"], 4)
        self.assertIsNone(self.sh.task)
        self.assertTrue(d["items"])


if __name__ == "__main__":
    unittest.main()
