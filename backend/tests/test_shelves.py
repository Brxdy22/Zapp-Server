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
from unittest import mock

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
        self.assertEqual(d[("movie", 2)], "New release")  # this year
        self.assertIsNone(d[("movie", 1)])
        self.conn.execute("UPDATE movies SET added = ? WHERE id = 6", (NOW - 86400,))
        self.conn.execute("UPDATE series SET year = 2019, ryear = ? WHERE id = 11", (YEAR,))
        self.conn.commit()
        self.m._bump(True)
        d = {(x["kind"], x["id"]): x["tag"] for x in (await self.get("new"))["items"]}
        self.assertEqual(d[("movie", 6)], "Just added")
        self.assertEqual(d[("series", 11)], "New episodes")

    def test_card_fallback(self):
        # title page fallback (details 502): one index card by id, None when unknown
        c = self.m.card(1)
        self.assertEqual((c["id"], c["name"], c["year"], c["poster"]), (1, "Old", 1990, "/api/vod/poster/11"))
        self.assertEqual(self.s.card(10)["name"], "Show A")
        self.assertIsNone(self.m.card(999))

    def test_tag_rules(self):
        from zapp.playback import card_tag, recent_cutoff
        cut = recent_cutoff(NOW - 3600, NOW)  # whole library imported an hour ago: nothing is "recent"
        self.assertIsNone(card_tag("movie", 2000, None, NOW - 60, cut, YEAR))
        cut = recent_cutoff(NOW - 400 * 86400, NOW)
        self.assertEqual(card_tag("movie", 2000, None, NOW - 86400, cut, YEAR), "Just added")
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

    async def test_genre_tiles(self):
        d = await self.get("genres")
        # art = most popular title of the genre that has art, each title once; genres without art left out
        self.assertEqual([(x["name"], x["kind"], x["title"]) for x in d["items"]],
                         [("Action", "movie", "Mid"), ("Drama", "movie", "Old"), ("Adventure", "movie", "Show A")])
        self.assertEqual(set(d["items"][0]), {"name", "kind", "poster", "backdrop", "title"})
        self.assertEqual(d["items"][0]["poster"], "/api/vod/poster/14")
        self.assertFalse(d["more"])
        self.assertEqual((await self.get("genres", 1))["items"], [])
        b = await self.sh.body("genres", 0, 0)
        self.assertIs(await self.sh.body("genres", 0, 0), b)  # cached until a bump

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
        self.conn.commit()  # readers (db.reader) see committed rows only, as after every real index write
        self.assertIs(await self.sh.body("new", 0, 0), b1)  # cached until a bump
        self.m._bump(True)
        d = await self.get("new")
        self.assertNotIn(2, [x["id"] for x in d["items"] if x["kind"] == "movie"])

    def test_mix(self):
        self.assertEqual(mix([1, 2, 3], ["a"]), [1, "a", 2, 3])
        self.assertEqual(mix([], ["a", "b"]), ["a", "b"])


class Services(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        c = self.conn
        c.executemany("INSERT INTO categories (id, name, enabled, ord) VALUES (?,?,?,?)", [
            (1, "Netflix", 1, 0), (2, "Netflix Kids", 1, 1), (3, "Hulu", 1, 2), (4, "Uncategorized", 1, 3),
            (5, "Off", 0, 4), (6, "Tiny", 1, 5), (7, "AMC+", 1, 6)])
        c.executemany("INSERT INTO series_categories (id, name, enabled, ord) VALUES (?,?,?,?)", [
            (1, "Netflix", 1, 0), (2, "Prime Video", 1, 1), (3, "AMC+", 1, 2), (4, "Hulu", 1, 3)])
        mc = [(1, i) for i in (1, 2, 3, 4, 5, 6)] + [(2, i) for i in (1, 2, 3, 4, 5, 6)] + [(3, i) for i in (1, 2, 4, 5, 6)] + \
             [(4, i) for i in (1, 2, 3, 4, 5, 6)] + [(5, i) for i in (1, 2, 3, 4, 5, 6)] + [(6, 1)] + \
             [(7, i) for i in (1, 2, 3, 4, 5)]
        c.executemany("INSERT INTO movie_cats (cat, movie, seen) VALUES (?,?,0)", mc)
        # series 12..17 for Prime Video (6 titles), Netflix: 10, 11; AMC+: 10; Hulu: 11
        c.executemany("INSERT INTO series (id, name, sname, year, ryear, added) VALUES (?,?,?,?,?,?)",
                      [(i, f"P{i}", f"p{i}", 2000 + i, 2000 + i, i) for i in range(12, 18)])
        c.executemany("INSERT INTO series_cats (cat, item, seen) VALUES (?,?,0)",
                      [(1, 10), (1, 11), (3, 10), (4, 11)] + [(2, i) for i in range(12, 18)])
        c.commit()

    def names(self):
        return [x["name"] for x in json.loads(self.sh.services().raw)["services"]]

    async def test_list_order_and_filter(self):
        d = json.loads(self.sh.services().raw)
        # Kids, Uncategorized, disabled, fewer than SVC_MIN titles left out; SVC_FIRST order, then alphabetical
        self.assertEqual(self.names(), ["Netflix", "Prime Video", "Hulu", "AMC+"])
        self.assertEqual(d["services"][0], {"name": "Netflix", "movies": 6, "series": 2})
        self.assertEqual(shelves.service_order(["Zed", "PBS", "Hulu", "amc+", "Netflix"]),
                         ["Netflix", "Hulu", "amc+", "PBS", "Zed"])
        self.assertFalse(shelves.is_service("Disney+ Kids"))
        self.assertTrue(shelves.is_service("Disney+"))

    async def test_rows_mixed_and_kids_out(self):
        d = await self.get("svc:Netflix:new")
        self.assertEqual([(x["kind"], x["id"]) for x in d["items"]],
                         [("movie", 2), ("series", 11), ("movie", 6), ("series", 10), ("movie", 5), ("movie", 4),
                          ("movie", 1), ("movie", 3)])  # future year last, not dropped
        hulu = await self.get("svc:Hulu:new")
        self.assertNotIn(3, [x["id"] for x in hulu["items"]])
        self.assertEqual(set(d["items"][0]), set(shelves.CARD_KEYS))

    async def test_popular_with_fallback(self):
        d = await self.get("svc:Netflix:pop")
        self.assertEqual([x["id"] for x in d["items"] if x["kind"] == "movie"], [2, 6, 4, 1, 3, 5])  # no pop last
        pv = await self.get("svc:Prime Video:pop")  # nothing has popularity: never empty
        self.assertEqual([x["id"] for x in pv["items"]], [17, 16, 15, 14, 13, 12])

    async def test_genre_rows(self):
        d = await self.get("svc:Netflix:g:Action")  # Action + its TV twin, service Popular order, kinds mixed
        self.assertEqual([(x["kind"], x["id"]) for x in d["items"]],
                         [("movie", 2), ("series", 10), ("movie", 4), ("movie", 3), ("movie", 5)])
        self.assertEqual(set(d["items"][0]), set(shelves.CARD_KEYS))
        h = await self.get("svc:Hulu:g:Action")  # only the service's own titles
        self.assertEqual([(x["kind"], x["id"]) for x in h["items"]], [("movie", 2), ("movie", 4), ("movie", 5)])
        self.assertEqual((await self.get("svc:Netflix:g:Western"))["items"], [])
        self.assertIsNone(await self.sh.body("svc:Netflix:g:", 0, 0))
        self.assertIsNone(await self.sh.body("svc:Nope:g:Action", 0, 0))
        self.assertIsNone(await self.sh.body("svc:Netflix Kids:g:Action", 0, 0))
        b = await self.sh.body("svc:Netflix:g:Action", 0, 0)
        self.assertIs(await self.sh.body("svc:Netflix:g:Action", 0, 0), b)  # cached body
        self.assertTrue(shelves._is_all("svc:Netflix:allnew"))
        self.assertFalse(shelves._is_all("svc:Netflix:g:Drama"))

    async def test_view_all_pages(self):
        row = await self.get("svc:Netflix:new")
        d = await self.get("svc:Netflix:allnew")
        # same order and card shape as the row, every title, total + per for the grid
        self.assertEqual([(x["kind"], x["id"]) for x in d["items"]], [(x["kind"], x["id"]) for x in row["items"]])
        self.assertEqual(d["items"], row["items"])
        self.assertEqual((d["total"], d["per"], d["more"], d["page"]), (8, shelves.PAGE_ALL, False, 0))
        p = await self.get("svc:Netflix:allpop")
        self.assertEqual(p["items"], (await self.get("svc:Netflix:pop"))["items"])
        self.assertEqual((await self.get("svc:Netflix:allnew", 1))["items"], [])
        self.assertIsNone(await self.sh.body("svc:Netflix Kids:allnew", 0, 0))
        self.assertIsNone(await self.sh.body("svc:Netflix:allhero", 0, 0))
        b = await self.sh.body("svc:Hulu:allnew", 0, 0)
        self.assertIs(await self.sh.body("svc:Hulu:allnew", 0, 0), b)

    async def test_view_all_paging_and_keep(self):
        old = shelves.PAGE_ALL
        shelves.PAGE_ALL = 3
        try:
            got = []
            for pg in range(3):
                d = await self.get("svc:Netflix:allnew", pg)
                self.assertEqual((d["per"], d["total"], d["more"]), (3, 8, pg < 2))
                got += [(x["kind"], x["id"]) for x in d["items"]]
            self.assertEqual(got, [(x["kind"], x["id"]) for x in (await self.get("svc:Netflix:new"))["items"]])
        finally:
            shelves.PAGE_ALL = old
        for n in ("Netflix", "Hulu", "AMC+", "Prime Video"):
            for srt in ("allnew", "allpop"):
                await self.sh.body(f"svc:{n}:{srt}", 0, 0)
        alls = [k for k in self.sh.lists if k[0].rpartition(":")[2] in shelves.SVC_ALL]
        self.assertEqual(alls, [("svc:AMC+:allnew", 0), ("svc:AMC+:allpop", 0), ("svc:Prime Video:allnew", 0),
                                ("svc:Prime Video:allpop", 0)])  # newest ALL_KEEP kept
        self.assertGreater(shelves.PAGES_MAX, 50)

    async def test_view_all_endpoint_pages(self):
        from starlette.applications import Starlette
        from starlette.routing import Route
        from starlette.testclient import TestClient
        from zapp import main
        app = Starlette(routes=[Route("/api/vod/shelf", main.vod_shelf)])
        app.state.shelves = self.sh
        c = TestClient(app)
        r = c.get("/api/vod/shelf?id=svc:Netflix:allnew&page=60")  # View all pages go past the row limit
        self.assertEqual(r.status_code, 200)
        self.assertEqual((r.json()["items"], r.json()["total"]), ([], 8))
        self.assertEqual(c.get(f"/api/vod/shelf?id=svc:Netflix:allnew&page={shelves.PAGES_MAX + 1}").status_code, 400)
        self.assertEqual(c.get("/api/vod/shelf?id=new&page=60").status_code, 400)
        self.assertEqual(c.get("/api/vod/shelf?id=svc:Nope:allnew").status_code, 404)

    async def test_view_all_bump(self):
        await self.sh.body("svc:Hulu:allnew", 0, 0)
        self.conn.execute("DELETE FROM movies WHERE id = 1")
        self.conn.commit()
        self.m._bump(True)
        d = await self.get("svc:Hulu:allnew")
        self.assertNotIn(("movie", 1), [(x["kind"], x["id"]) for x in d["items"]])

    async def test_hero_slides(self):
        self.conn.execute("INSERT INTO cache (key, value, fetched) VALUES (?, ?, ?)",
                          ("tmdb:tv:8001", json.dumps({"backdrop": "/tvbd.jpg", "overview": "A  long\nstory.",
                                                       "genres": ["Drama", "Crime", "War", "Extra"]}), NOW))
        self.conn.commit()
        d = await self.get("svc:Netflix:hero")
        # backdrop titles first per kind (pop order kept otherwise), kinds alternating, capped at HERO_N
        self.assertEqual([(x["kind"], x["id"]) for x in d["items"]],
                         [("movie", 5), ("series", 10), ("movie", 2), ("series", 11), ("movie", 6), ("movie", 4),
                          ("movie", 1), ("movie", 3)])
        self.assertEqual(len(d["items"]), shelves.HERO_N)
        self.assertFalse(d["more"])
        a, b = d["items"][0], d["items"][1]
        self.assertEqual(set(a), set(shelves.SLIDE_KEYS))
        self.assertEqual(a["backdrop"], "/api/vod/image/backdrop/bdrop1.jpg")  # full size, not the tile file
        self.assertEqual(b["overview"], "A long story.")
        self.assertEqual(b["genres"], ["Drama", "Crime", "War"])  # TMDB genres win over the index ones
        self.assertEqual(d["items"][2]["genres"], ["Action", "Drama"])  # no cache row: index genres
        self.assertEqual(d["items"][2]["overview"], "")
        self.assertIsNone(d["items"][2]["backdrop"])
        self.assertIs(await self.sh.body("svc:Netflix:hero", 0, 0), await self.sh.body("svc:Netflix:hero", 0, 0))
        self.assertIsNone(await self.sh.body("svc:Netflix Kids:hero", 0, 0))
        self.assertTrue(self.sh._svc_id("svc:Netflix:hero"))
        pv = await self.get("svc:Prime Video:hero")  # nothing has popularity or art: still slides
        self.assertEqual([x["id"] for x in pv["items"]], [17, 16, 15, 14, 13, 12])

    def test_spotlight_same_shape(self):
        self.st.s.catalog, self.st.s.series = self.m, self.s
        pop = self.pb._popular()["items"]
        self.assertTrue(pop)
        self.assertTrue(set(shelves.SLIDE_KEYS) <= set(pop[0]))
        self.assertNotIn(("movie", 5), [(x["kind"], x["id"]) for x in pop])  # no popularity: not in the Spotlight
        m1 = next(x for x in pop if x["kind"] == "movie" and x["id"] == 1)
        self.assertEqual((m1["rating"], m1["genres"], m1["overview"]), (7.2, ["Drama"], ""))

    async def test_validation(self):
        for sid in ("svc:Netflix Kids:new", "svc:Uncategorized:pop", "svc:Tiny:new", "svc:Netflix:top",
                    "svc:Nope:new", "svc:Off:new", "svc:", "svc:Netflix", "svc::new"):
            self.assertIsNone(await self.sh.body(sid, 0, 0), sid)

    async def test_cache_and_bump(self):
        b = self.sh.services()
        self.assertIs(self.sh.services(), b)
        r = await self.sh.body("svc:Hulu:new", 0, 0)
        self.assertIs(await self.sh.body("svc:Hulu:new", 0, 0), r)
        self.conn.execute("DELETE FROM movie_cats WHERE cat = 3")
        self.conn.commit()
        self.m._bump(True)
        self.assertIn("Hulu", self.names())  # list kept until an index build
        self.m.built_at += 1
        self.assertNotIn("Hulu", self.names())
        self.assertIsNone(await self.sh.body("svc:Hulu:new", 0, 0))


class Layout(unittest.TestCase):
    def test_old_seen_dropped(self):
        # the Catalog All tab has no service boxes any more: an old saved "seen" list is dropped
        from zapp.main import _layout
        lay = _layout({"order": ["a", "svc:Hulu"], "seen": ["svc:Netflix", "svc:Hulu"], "locked": True})
        self.assertEqual(lay, {"order": ["a", "svc:Hulu"], "sizes": {}, "locked": True})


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

    async def test_warm_after_bump(self):
        self.play("movie", 1, None, NOW - 100, 4000)
        self.tm.cache[("movie", 101)] = [102, 9001]
        await self.get("because")
        with mock.patch.object(shelves, "WARM_DELAY", 0):
            self.m._bump(True)
            self.s._bump(True)  # one warm run for the burst
            t = self.sh.warm_task
            self.assertIsNotNone(t)
            self.m._bump(True)
            self.assertIs(self.sh.warm_task, t)
            await t
        stamp = (self.m.gen, self.s.gen, self.sh.recs_gen)
        got = self.sh.lists.get(("because", (0, 1)))  # per-profile row: (seed, profile) in the key
        self.assertEqual(got[0][:3], stamp)  # rebuilt for the new generation before anyone asked
        hit = self.sh.bodies.get(("because", 0, (0, 1)))
        self.assertIs(await self.sh.body("because", 0, 0), hit[1])

    async def test_tmdb_off(self):
        self.tm.on = False
        self.play("movie", 4, None, NOW, 4000)
        d = await self.get("because")
        self.assertEqual(d["seed"]["id"], 4)
        self.assertIsNone(self.sh.task)
        self.assertTrue(d["items"])


if __name__ == "__main__":
    unittest.main()
