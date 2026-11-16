"""Theme search (themes.py): query expansion, FTS index build/sync, ranking (title first, then theme
matches), typo pass, accents, people, 'why' chips, grid relevance order, /api/search groups, TMDB text
trim + background fill (fake TMDB, no network)."""
import asyncio
import json
import tempfile
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace

from zapp import db
from zapp import themes as th
from zapp.catalog import Catalog
from zapp.search import Search, fold
from zapp.themes import Themes, _osa, plan, synonyms


PIDS = {}


def ppl(*names):
    return json.dumps([[PIDS.setdefault(n, 1000 + len(PIDS)), n, f"/p{i}abcd.jpg", "d" if n.startswith("Dir ") else "a"]
                       for i, n in enumerate(names)])


class PlanTest(unittest.TestCase):
    def test_expansion_and_prefix(self):
        p = plan("Christmas")
        self.assertEqual(p.fq, "christmas")
        self.assertIn('"xmas"', p.wide)
        self.assertIn('"santa claus"', p.wide)
        self.assertIn('"christmas"*', p.wide)  # as-you-type prefix on the last word
        self.assertNotIn("xmas", p.exact)
        self.assertIn("santa claus", p.terms)

    def test_phrase_stopwords_and_plurals(self):
        p = plan("feel good movies about zombies")
        self.assertNotIn("movies", p.wide)
        self.assertNotIn("about", p.wide)
        self.assertIn('"feel good"', p.exact)  # known phrase stays one unit
        self.assertIn('"heartwarming"', p.wide)
        self.assertIn('"zombie"', p.exact)  # singular of the typed plural
        self.assertIsNone(plan("  ..!  "))
        self.assertEqual(plan("the").fq, "the")  # only stopwords: kept as typed

    def test_accents_fold(self):
        self.assertEqual(plan("AMÉLIE").fq, "amelie")
        self.assertEqual(plan("Ærø").fq, "aero")

    def test_dictionary_clean(self):
        syn = synonyms()
        self.assertGreater(len(syn), 100)
        for k, v in syn.items():
            self.assertEqual(k, fold(k))
            self.assertNotIn(k, v)
            self.assertTrue(all(x == fold(x) for x in v))

    def test_osa(self):
        self.assertEqual(_osa("christmsa", "christmas", 2), 1)  # transposition
        self.assertEqual(_osa("batmn", "batman", 1), 1)
        self.assertEqual(_osa("abc", "xyz", 1), 2)  # bounded: d + 1


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.m = Catalog(None, self.conn, None)
        self.s = Catalog(None, self.conn, None, kind="series")
        for c in (self.m, self.s):
            c.loop.cancel()
            c.built_at = 1.0
        self.t = Themes(self.conn, None, {"movie": self.m, "series": self.s})
        ins = "INSERT INTO movies (id, name, sname, fname, year, tmdb_id, pop, genres, added) VALUES (?,?,?,?,?,?,?,?,?)"
        self.conn.executemany(ins, [
            (1, "Christmas Vacation", "christmas vacation", "christmas vacation", 1989, 101, 30, "|Comedy|", 5),
            (2, "Silent Night Story", "silent night story", "silent night story", 2010, 102, 10, "|Drama|", 4),
            (3, "Sleigh Ride", "sleigh ride", "sleigh ride", 2015, 103, 50, "|Family|", 3),
            (4, "Shark Bay", "shark bay", "shark bay", 1995, 104, 90, "|Horror|", 2),
            (5, "Amélie", "amélie", fold("Amélie"), 2001, 105, 20, "|Romance|", 1),
            (6, "Big Money", "big money", "big money", 2000, 106, 5, "|Crime|", 6),
            (7, "No Text Here", "no text here", "no text here", 1999, None, 1, "|Drama|", 7),
        ])
        self.conn.execute("INSERT INTO series (id, name, sname, fname, year, tmdb_id, pop, genres) VALUES "
                          "(10, 'Elf Town', 'elf town', 'elf town', 2020, 201, 3, '|Kids|')")
        text = "INSERT INTO tmdb_text (kind, tmdb_id, ok, fetched, alt, keywords, people, coll, plot) VALUES (?,?,1,1,?,?,?,?,?)"
        self.conn.executemany(text, [
            ("movie", 101, "", "holiday|family", ppl("Chevy Chase", "Dir Jeremiah"), "Vacation Collection", "A family trip."),
            ("movie", 102, "", "christmas|snow", ppl("Ann Lee"), "", "A quiet town on a winter night."),
            ("movie", 103, "Reindeer Run", "santa claus", ppl("Tom Hanks"), "", "Kids race across the sky."),
            ("movie", 104, "", "shark attack", ppl("Tom Hanks", "Dir Ann Lee"), "", "A beach town in terror."),
            ("movie", 105, "", "paris", ppl("Audrey Star"), "", "A shy waitress changes lives."),
            ("movie", 106, "", "heist|bank robbery", ppl("Rob Ber"), "", "They plan the big one."),
            ("tv", 201, "", "christmas|elf", ppl("Tom Hanks"), "", "Elves at work."),
        ])
        self.conn.commit()

    async def asyncTearDown(self):
        await self.t.close()
        self.conn.close()
        self.tmp.cleanup()

    def names(self, kind, q):
        rk = self.t.ranked(kind, q)
        cat = self.m if kind == "movie" else self.s
        nm = dict(self.conn.execute(f"SELECT id, name FROM {cat.k.table}").fetchall())
        return [nm[i] for i in rk[1]], rk[2]


class IndexTest(Base):
    async def test_build_and_incremental_sync(self):
        self.assertFalse(self.t.ready("movie"))
        self.assertIsNone(self.t.ranked("movie", "christmas"))  # not built: callers use the old LIKE search
        n = self.t.sync()
        self.assertGreater(n, 8)
        self.assertTrue(self.t.ready("movie") and self.t.ready("series"))
        self.assertEqual(self.t.sync(), 0)  # nothing changed: nothing written
        g = self.t.gen
        self.conn.execute("UPDATE tmdb_text SET keywords = 'christmas' WHERE tmdb_id = 104")
        self.conn.execute("DELETE FROM movies WHERE id = 6")
        self.conn.commit()
        self.assertEqual(self.t.sync(), 3)  # one doc rewritten, one dropped, Rob Ber gone from people
        self.assertGreater(self.t.gen, g)
        self.assertIn("Shark Bay", self.names("movie", "christmas")[0])
        self.assertEqual(self.t.ranked("movie", "heist")[1], [])
        # a new Themes on the same file sees the built index at once
        self.assertTrue(Themes(self.conn, None, {}).ready("movie"))


class RankTest(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.t.sync()

    async def test_christmas_theme_matches(self):
        names, tiers = self.names("movie", "christmas")
        self.assertEqual(names[0], "Christmas Vacation")  # title match first
        self.assertEqual(tiers[0], 0)
        # keyword 'christmas' (exact word) before 'santa claus' (synonym only); titles lack the word
        self.assertLess(names.index("Silent Night Story"), names.index("Sleigh Ride"))
        self.assertEqual(tiers[1:], [3, 4])  # 3: the word itself (keyword), 4: related terms only
        self.assertNotIn("Shark Bay", names)
        self.assertEqual(self.names("series", "xmas")[0], ["Elf Town"])

    async def test_prefix_cast_genre_year(self):
        self.assertIn("Christmas Vacation", self.names("movie", "chri")[0])
        self.assertEqual(set(self.names("movie", "tom hanks")[0]), {"Sleigh Ride", "Shark Bay"})
        self.assertIn("Shark Bay", self.names("movie", "scary")[0])  # mood word -> horror genre
        self.assertIn("Shark Bay", self.names("movie", "90s")[0])  # decade
        self.assertIn("Christmas Vacation", self.names("movie", "1989")[0])
        self.assertIn("Big Money", self.names("movie", "robbery")[0])
        self.assertIn("Christmas Vacation", self.names("movie", "vacation collection")[0])
        self.assertIn("Sleigh Ride", self.names("movie", "reindeer run")[0])  # alternative title

    async def test_accents_and_typos(self):
        self.assertEqual(self.names("movie", "amelie")[0][0], "Amélie")
        self.assertEqual(self.names("movie", "AMÉLIE")[0][0], "Amélie")
        names, _ = self.names("movie", "christmsa")  # typo pass: swapped for 'christmas'
        self.assertIn("Silent Night Story", names)
        self.assertIn("Shark Bay", self.names("movie", "sharck")[0])
        self.assertEqual(self.names("movie", "qqqqzzzz")[0], [])

    async def test_bad_query_syntax_is_safe(self):
        for q in ['"', 'a"b', "NOT", "AND OR", "x*", "(", "near(", "^"]:
            self.t.ranked("movie", q)  # no exception

    async def test_people(self):
        total, items = self.t.people("hanks")
        self.assertEqual(total, 1)
        self.assertEqual(items[0]["name"], "Tom Hanks")
        self.assertEqual(items[0]["n"], 3)  # two movies + one series
        self.assertTrue(items[0]["photo"].startswith("/api/vod/image/profile/"))
        self.assertEqual(self.t.people("ann")[1][0]["dept"], "a")
        self.assertEqual(self.t.people("zzz"), (0, []))

    async def test_grid_relevance_and_filters(self):
        b = json.loads(self.m.list(sort="relevance", q="christmas").raw)
        self.assertEqual([i["name"] for i in b["items"]][0], "Christmas Vacation")
        self.assertEqual(b["count"], 3)
        b = json.loads(self.m.list(sort="relevance", q="christmas", genres=("Drama",)).raw)
        self.assertEqual([i["name"] for i in b["items"]], ["Silent Night Story"])
        self.assertEqual(b["count"], 1)
        b = json.loads(self.m.list(sort="added", q="christmas").raw)  # other sorts: same members, that order
        self.assertEqual([i["name"] for i in b["items"]], ["Christmas Vacation", "Silent Night Story", "Sleigh Ride"])
        b = json.loads(self.m.list(sort="relevance").raw)  # no query: added order
        self.assertEqual(b["items"][0]["name"], "No Text Here")


class FakeChannels:
    data = {"channels": [], "groups": []}

    async def get(self):
        return self.data


class EndpointTest(Base):
    async def test_search_body_groups_and_chips(self):
        self.t.sync()
        st = SimpleNamespace(catalog=self.m, series=self.s, themes=self.t, channels=FakeChannels())
        se = Search(st)
        d = json.loads((await se.body("christmas")).raw)
        movies = d["movies"]["items"]
        self.assertEqual(d["movies"]["total"], 3)
        self.assertEqual(movies[0]["name"], "Christmas Vacation")
        self.assertNotIn("why", movies[0])  # title match: no chip
        why = {i["name"]: i.get("why") for i in movies}
        self.assertEqual(why["Silent Night Story"], {"t": "kw", "v": "christmas"})
        self.assertEqual(why["Sleigh Ride"], {"t": "alt", "v": "Reindeer Run"})  # 'reindeer': a christmas term
        self.assertEqual(d["series"]["items"][0]["name"], "Elf Town")
        self.assertEqual(d["people"], {"total": 0, "items": []})
        d = json.loads((await se.body("tom han")).raw)
        self.assertEqual(d["people"]["items"][0]["name"], "Tom Hanks")
        self.assertEqual({i["why"]["t"] for i in d["movies"]["items"]}, {"cast"})
        d = json.loads((await se.body("dir ann")).raw)
        self.assertEqual(d["movies"]["items"][0]["why"], {"t": "dir", "v": "Dir Ann Lee"})
        b1 = await se.body("christmas")
        self.assertIs(b1, await se.body("Christmas"))  # cached per query
        self.conn.execute("UPDATE tmdb_text SET keywords = 'nothing' WHERE tmdb_id = 102")
        self.conn.commit()
        self.t.sync()
        self.assertIsNot(b1, await se.body("christmas"))  # new index gen: new answer

    async def test_without_index_old_search(self):
        st = SimpleNamespace(catalog=self.m, series=self.s, themes=self.t, channels=FakeChannels())
        d = json.loads((await Search(st).body("christmas")).raw)
        self.assertEqual([i["name"] for i in d["movies"]["items"]], ["Christmas Vacation"])


class FakeResp:
    def __init__(self, code, body=None, headers=None):
        self.status_code, self._b, self.headers = code, body, headers or {}

    def json(self):
        return self._b


class FakeApi:
    def __init__(self):
        self.calls = []

    async def get(self, path, params=None):
        self.calls.append((path, params))
        tid = int(path.rsplit("/", 1)[1])
        if tid == 104:
            return FakeResp(404)
        if path.startswith("/tv/"):
            return FakeResp(200, {"name": "Elf Town", "original_name": "Elfenstadt", "overview": "Elves.",
                                  "keywords": {"results": [{"name": "christmas"}]},
                                  "created_by": [{"id": 9, "name": "Maker One", "profile_path": "/m.jpg"}],
                                  "credits": {"cast": [{"id": 8, "name": "Cast One"}]},
                                  "alternative_titles": {"results": [{"title": "Elf Town"}, {"title": "Elf City"}]}})
        return FakeResp(200, {"title": f"T{tid}", "original_title": f"T{tid}", "overview": "Plot.", "tagline": "Tag.",
                              "keywords": {"keywords": [{"name": "snow"}, {"name": "x|y"}]},
                              "belongs_to_collection": {"id": 777, "name": "Saga"},
                              "credits": {"cast": [{"id": i, "name": f"A{i}"} for i in range(1, 13)],
                                          "crew": [{"id": 50, "name": "D One", "job": "Director"},
                                                   {"id": 51, "name": "W One", "job": "Writer"}]},
                              "alternative_titles": {"titles": [{"title": "Other Name"}]}})


class FakeTmdb:
    on = True

    def __init__(self):
        self.api = FakeApi()
        self.slots = 0

    async def slot(self, rate):
        self.slots += 1

    def backoff(self, wait):
        pass


class FillTest(Base):
    def test_trim(self):
        a = FakeApi()
        d = asyncio.run(a.get("/movie/1")).json()
        alt, kw, people, coll, plot = Themes.trim("movie", d)
        self.assertEqual(alt, "Other Name")
        self.assertEqual(kw, "snow|x y")
        p = json.loads(people)
        self.assertEqual(len(p), th.CAST_N + 1)
        self.assertEqual(p[-1], [50, "D One", "", "d"])
        self.assertEqual((coll, plot), ("Saga", "Plot. Tag."))
        alt, kw, people, coll, plot = Themes.trim("tv", asyncio.run(a.get("/tv/2")).json())
        self.assertEqual((alt, kw, coll), ("Elfenstadt|Elf City", "christmas", ""))
        self.assertEqual(json.loads(people)[-1][3], "c")

    async def test_fill_resumable(self):
        tm = FakeTmdb()
        t = Themes(self.conn, tm, {"movie": self.m, "series": self.s})
        self.conn.execute("DELETE FROM tmdb_text")
        self.conn.commit()
        for c in (self.m, self.s):
            c.busy = lambda: False
        self.assertEqual(t.progress("movie")["done"], 0)
        await t._fill()
        self.assertEqual(len(tm.api.calls), 7)
        self.assertIn("keywords,credits,alternative_titles", tm.api.calls[0][1]["append_to_response"])
        self.assertEqual(tm.api.calls[0][0], "/movie/104")  # most popular first
        rows = dict(self.conn.execute("SELECT tmdb_id, ok FROM tmdb_text").fetchall())
        self.assertEqual(rows[104], 0)
        self.assertEqual(rows[201], 1)
        ids = dict(self.conn.execute("SELECT tmdb_id, coll_id FROM tmdb_text").fetchall())
        self.assertEqual(ids[101], 777)  # collection id captured going forward
        self.assertIsNone(ids[201])  # tv: none
        self.assertIsNone(ids[104])  # 404
        t._stat = (0.0, None)
        self.assertEqual(t.progress("movie")["pct"], 100.0)
        await t._fill()  # resumable: nothing left, no request
        self.assertEqual(len(tm.api.calls), 7)
        await t.close()



SUF = "%06x" % (zlib.crc32(b"Vacation: Collection") & 0xFFFFFF)


class CollectionsTest(Base):
    def test_coll_id(self):
        self.assertEqual(Themes.coll_id("movie", {"belongs_to_collection": {"id": 5, "name": "X"}}), 5)
        self.assertIsNone(Themes.coll_id("movie", {"belongs_to_collection": None}))
        self.assertIsNone(Themes.coll_id("movie", {}))
        self.assertIsNone(Themes.coll_id("tv", {"belongs_to_collection": {"id": 5}}))

    async def test_built_in_sync(self):
        c = self.conn
        # Vacation Collection: 101 + 106 + a second provider copy of 101 (id 8); Shark: only one part (not listed);
        # a different name with the same slug; a failed (ok = 0) row is ignored
        c.execute("UPDATE tmdb_text SET coll = 'Vacation Collection', coll_id = 42 WHERE tmdb_id = 106")
        c.execute("UPDATE tmdb_text SET coll = 'Shark Collection' WHERE tmdb_id = 104")
        c.execute("UPDATE tmdb_text SET coll = 'Vacation: Collection' WHERE tmdb_id IN (102, 103)")
        c.execute("INSERT INTO movies (id, name, sname, fname, year, tmdb_id, pop) VALUES "
                  "(8, 'Christmas Vacation', 'christmas vacation', 'christmas vacation', 1989, 101, 80)")
        c.execute("INSERT INTO movies (id, name, sname, fname, year, tmdb_id, pop) VALUES (9, 'Z', 'z', 'z', 2020, 109, 99)")
        c.execute("INSERT INTO tmdb_text (kind, tmdb_id, ok, fetched, coll) VALUES ('movie', 109, 0, 1, 'Vacation Collection')")
        c.commit()
        self.t.sync()
        rows = c.execute("SELECT key, name, n, y0, y1, art, pop, coll_id FROM collections ORDER BY key").fetchall()
        self.assertEqual(rows, [("vacation-collection", "Vacation Collection", 2, 1989, 2000, 101, 80.0, 42),
                                (f"vacation-collection-{SUF}", "Vacation: Collection", 2, 2010, 2015, 103, 50.0, None)])
        self.assertEqual(self.t._collections(dbm_reader(c), c, False), 0)  # unchanged: nothing written
        c.execute("UPDATE tmdb_text SET coll = '' WHERE tmdb_id = 106")
        c.commit()
        self.t.sync()
        # no clash left: the other name owns the plain slug now (dev44 lookups also accept the name)
        self.assertEqual([r[:2] for r in c.execute("SELECT key, name FROM collections")],
                         [("vacation-collection", "Vacation: Collection")])

    async def test_index_build_writes_q(self):
        from zapp import catalog as cm
        self.assertEqual(cm._qual("4K-NF - Dune", 2021), "4K")
        self.assertEqual(cm._qual("Alien 4K", 1979), "4K")
        self.assertIsNone(cm._qual("Arrival", 2016))
        self.assertIsNone(cm._qual(None))


def dbm_reader(c):
    return db.reader(c)


if __name__ == "__main__":
    unittest.main()
