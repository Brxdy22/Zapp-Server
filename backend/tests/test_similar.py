"""More like this (similar.py + shelf id similar:<kind>:<id>): text / genre / cached TMDB recommendation ranking,
the title itself and provider copies left out, same kind only, genre fallback without the theme index, row
paging + caching, per-profile order (watched last), background TMDB ask, cache drop on an index bump. No network."""
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from zapp import db, similar
from zapp.catalog import Catalog
from zapp.playback import Playback
from zapp.shelves import Shelves
from zapp.stats import SCHEMA as STATS_SCHEMA
from zapp.themes import Themes

NOW = time.time()


class FakeTmdb:
    def __init__(self):
        self.on = True
        self.cache = {}
        self.calls = []

    def recs_cached(self, kind, tid):
        return self.cache.get((kind, tid))

    async def recs(self, kind, tid):
        self.calls.append((kind, tid))
        return self.cache.setdefault((kind, tid), False)

    async def slot(self, rate):
        pass


class FakeStats:
    def __init__(self, path):
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.executescript(STATS_SCHEMA)
        self.dblock = threading.Lock()
        self.pieces = {}
        self.s = SimpleNamespace(shows=SimpleNamespace(eps={}, infos={}), vod=SimpleNamespace(sources={}))


def ppl(*names):
    return json.dumps([[5000 + i, n, "", "a"] for i, n in enumerate(names)])


SCI, ROM = "|Science Fiction|Adventure|", "|Romance|"


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.tm = FakeTmdb()
        self.m = Catalog(None, self.conn, self.tm)
        self.s = Catalog(None, self.conn, self.tm, kind="series")
        for c in (self.m, self.s):
            c.loop.cancel()
            c.built_at = 1.0
        self.th = Themes(self.conn, None, {"movie": self.m, "series": self.s})
        ins = ("INSERT INTO movies (id, name, sname, fname, year, tmdb_id, pop, genres, rating, few) "
               "VALUES (?,?,?,?,?,?,?,?,?,?)")
        self.conn.executemany(ins, [
            (1, "Space Trek", "space trek", "space trek", 2000, 101, 50, SCI, 7.5, 0),
            (2, "Space Trek II", "space trek ii", "space trek ii", 2003, 102, 40, SCI, 7.0, 0),
            (3, "Space Trek", "space trek", "space trek", 2000, None, 1, SCI, None, 0),  # copy: other provider
            (4, "Alien Planet", "alien planet", "alien planet", 2010, 104, 30, "|Science Fiction|", 6.0, 0),
            (5, "Alien Planet", "alien planet", "alien planet", 2010, None, 2, "|Science Fiction|", None, 0),  # copy
            (6, "Love Story", "love story", "love story", 1970, 106, 90, ROM, 8.0, 0),
            (7, "Star Cop", "star cop", "star cop", 2001, 107, 5, "|Crime|", 5.0, 0),
            (8, "Quiet Fields", "quiet fields", "quiet fields", 2005, 108, 1, SCI, 6.5, 0),
        ])
        self.conn.execute("INSERT INTO series (id, name, sname, fname, year, tmdb_id, pop, genres) VALUES "
                          "(10, 'Space Trek Show', 'space trek show', 'space trek show', 2001, 201, 9, ?)", (SCI,))
        text = ("INSERT INTO tmdb_text (kind, tmdb_id, ok, fetched, alt, keywords, people, coll, plot) "
                "VALUES (?,?,1,1,'',?,?,?,?)")
        self.conn.executemany(text, [
            ("movie", 101, "spaceship|alien|woman director", ppl("Kirk Star"), "Space Trek Collection",
             "Captain Zorblax flies the starship."),
            ("movie", 102, "spaceship", ppl("Kirk Star"), "Space Trek Collection", "Zorblax returns."),
            ("movie", 104, "alien", ppl("Nobody"), "", "A planet of strange beings."),
            ("movie", 106, "woman director|love", ppl("Jane Doe"), "", "Two people in love."),
            ("movie", 107, "police", ppl("Kirk Star"), "", "A cop on patrol."),
            ("tv", 201, "spaceship", ppl("Kirk Star"), "", "Zorblax on TV."),
        ])
        self.conn.commit()
        self.cc = self.m._ccols()

    async def asyncTearDown(self):
        await self.th.close()
        for c in (self.m, self.s):
            await c.close()
        self.conn.close()
        self.tmp.cleanup()

    def ids(self, kind, mid, recs=None, ready=True):
        cat = self.m if kind == "movie" else self.s
        return [r[0] for r in similar.rank(self.conn, kind, mid, cat._ccols(), ready, recs)]


class RankTest(Base):
    async def test_text_first_self_and_copies_out(self):
        self.th.sync()
        got = self.ids("movie", 1)
        self.assertEqual(got[0], 2)  # same collection + keyword + cast + plot name
        self.assertNotIn(1, got)
        self.assertNotIn(3, got)  # the title itself on another provider (same name + year)
        self.assertEqual(sum(1 for i in got if i in (4, 5)), 1)  # Alien Planet once, not per provider
        self.assertIn(4, got)  # the copy with TMDB data scores higher
        self.assertIn(7, got)  # shares only the cast: still alike
        self.assertNotIn(6, got)  # only a generic keyword, other genres
        self.assertNotIn(10, got)  # series never in a movie row (id space differs anyway)
        self.assertIn(8, got)  # no TMDB text, same genres

    async def test_genre_fallback_without_index(self):
        got = self.ids("movie", 1, ready=False)
        self.assertNotIn(6, got)
        self.assertNotIn(7, got)  # crime only: no genre in common
        self.assertEqual(set(got), {2, 4, 8})  # genre overlap; copies of 1 and 4 left out

    async def test_cached_recs_boost(self):
        self.th.sync()
        got = self.ids("movie", 1, recs=[106])
        self.assertIn(6, got)  # TMDB says alike: listed though genres differ
        self.assertLess(got.index(6), got.index(8))

    async def test_series_and_unknown(self):
        self.th.sync()
        self.assertEqual(self.ids("series", 10), [])  # one series: nothing alike
        self.assertEqual(self.ids("movie", 999), [])

    async def test_odd_text_is_safe(self):
        self.conn.execute("UPDATE tmdb_text SET keywords = ?, plot = ? WHERE tmdb_id = 101",
                          ('a "quoted" kw|{col}:x|NEAR(', 'Zorblax "AND" OR * ^ NOT'))
        self.conn.commit()
        self.th.sync()
        self.assertIn(2, self.ids("movie", 1))

    async def test_speed_big_library(self):
        rows = [(100 + i, f"Film {i}", f"film {i}", f"film {i}", 1950 + i % 70, 1000 + i, float(i % 500),
                 ("|Action|Thriller|" if i % 3 else SCI), 6.0, 0) for i in range(6000)]
        self.conn.executemany("INSERT INTO movies (id, name, sname, fname, year, tmdb_id, pop, genres, rating, few) "
                              "VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
        self.conn.executemany(
            "INSERT INTO tmdb_text (kind, tmdb_id, ok, fetched, alt, keywords, people, coll, plot) "
            "VALUES ('movie',?,1,1,'',?,?,'',?)",
            [(1000 + i, f"alien|kw{i % 300}|spaceship", ppl(f"Actor {i % 900}"), f"Plot word{i % 700} of film")
             for i in range(6000)])
        self.conn.commit()
        self.th.sync()
        t0 = time.perf_counter()
        for _ in range(10):
            got = self.ids("movie", 1)
        ms = (time.perf_counter() - t0) * 100
        self.assertEqual(got[0], 2)
        self.assertLessEqual(len(got), similar.SIM_N)
        self.assertLess(ms, 150)  # ~10 ms here; real 26k movies ~20 ms median, built once per title


class ShelfTest(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.th.sync()
        self.st = FakeStats(Path(self.tmp.name) / "zapp.db")
        self.state = SimpleNamespace(catalog=self.m, series=self.s, tmdb=self.tm, playback=Playback(self.st),
                                     stats=self.st, themes=self.th, vod=SimpleNamespace(busy=lambda: False))
        self.sh = Shelves(self.state)

    async def asyncTearDown(self):
        self.st.conn.close()
        await super().asyncTearDown()

    async def get(self, sid, page=0, pid=1):
        b = await self.sh.body(sid, page, 0, pid)
        return None if b is None else json.loads(b.raw)

    async def test_row_cached_and_paged(self):
        d = await self.get("similar:movie:1")
        self.assertEqual(d["items"][0]["id"], 2)
        self.assertEqual(set(d["items"][0]) - {"kind", "id", "name", "year", "rating", "poster", "backdrop",
                                               "genres", "tag"}, set())
        self.assertFalse(d["more"])
        b1 = await self.sh.body("similar:movie:1", 0, 0, 1)
        self.assertIs(b1, await self.sh.body("similar:movie:1", 0, 0, 1))  # cached Body
        self.assertEqual((await self.get("similar:movie:1", 1))["items"], [])
        self.assertEqual((await self.get("similar:movie:999"))["items"], [])

    async def test_bad_ids(self):
        for sid in ("similar:", "similar:episode:1", "similar:movie:x", "similar:movie:1:2", "similar:movie:-1"):
            self.assertIsNone(await self.get(sid), sid)

    async def test_watched_last_per_profile(self):
        self.st.conn.execute("INSERT INTO plays (kind, item, name, start, stop, secs, sid, profile_id) "
                             "VALUES ('movie', '2', 'x', ?, ?, 4000, NULL, 2)", (NOW - 100, NOW - 100 + 4000))
        self.st.conn.commit()
        a = [x["id"] for x in (await self.get("similar:movie:1", pid=1))["items"]]
        b = [x["id"] for x in (await self.get("similar:movie:1", pid=2))["items"]]
        self.assertEqual(a[0], 2)
        self.assertEqual(sorted(a), sorted(b))
        self.assertEqual(b[-1], 2)  # profile 2 watched it: still listed, last

    async def test_tmdb_asked_in_background_then_rebuilt(self):
        await self.get("similar:movie:1")
        await self.sh.task
        self.assertEqual(self.tm.calls, [("movie", 101)])
        self.tm.cache[("movie", 101)] = [106]
        self.sh.recs_gen += 1  # what a fetch that got ids does
        self.assertIn(6, [x["id"] for x in (await self.get("similar:movie:1"))["items"]])

    async def test_index_bump_rebuilds(self):
        await self.get("similar:movie:1")
        self.conn.execute("DELETE FROM movies WHERE id = 2")
        self.conn.commit()
        self.m.gen += 1
        self.assertNotIn(2, [x["id"] for x in (await self.get("similar:movie:1"))["items"]])


if __name__ == "__main__":
    unittest.main()
