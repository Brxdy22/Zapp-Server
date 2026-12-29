"""dev75 VOD id remap (remap.py, DB v10): match tiers, ambiguity, every keyed user table, idempotency, orphan
rescue, pending titles, the build integration, the episode relink, migration v9 -> v10, the daily rebuild gate."""
import asyncio
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from zapp import db, dwatch, remap
from zapp.catalog import Catalog, _sname

OLD, NEW = 100.0, 200.0  # seen stamps: stale rows, rows of this build


def put(c, table, i, name, year=None, tmdb=None, seen=NEW, q=None):
    c.execute(f"INSERT OR REPLACE INTO {table} (id, name, sname, year, tmdb_id, q, seen) VALUES (?,?,?,?,?,?,?)",
              (i, name, _sname(name, year), year, tmdb, q, seen))


def rows(c, sql, *a):
    return c.execute(sql, a).fetchall()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.c = db.connect(Path(self.tmp.name))

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()

    def run_(self, kind="movie", rescue=None):
        return remap.run(self.c, kind, NEW, rescue)


class Tiers(Base):
    def test_tmdb_tier(self):
        put(self.c, "movies", 1, "Sandreach", 2021, 10, OLD)
        put(self.c, "movies", 101, "Sandreach", 2021, 10)
        put(self.c, "movies", 102, "Other", 2021, 11)
        st = self.run_()
        self.assertEqual((st["tmdb"], st["mapped"]), (1, 1))
        self.assertEqual(rows(self.c, "SELECT old, new, how FROM vod_remap"), [(1, 101, "tmdb")])

    def test_tmdb_copies_narrowed_by_name_then_quality(self):
        put(self.c, "movies", 1, "Sandreach 4K", 2021, 10, OLD, q="4K")
        put(self.c, "movies", 2, "Sandreach", 2021, 10, OLD)
        put(self.c, "movies", 101, "Sandreach 4K", 2021, 10, q="4K")
        put(self.c, "movies", 102, "Sandreach", 2021, 10)
        put(self.c, "movies", 103, "Sandreach Part Two", 2021, 10)  # other name, same tmdb (bad Dispatcharr match)
        self.run_()
        self.assertEqual(dict(rows(self.c, "SELECT old, new FROM vod_remap")), {1: 101, 2: 102})

    def test_tmdb_ambiguous_skips_and_never_falls_to_name(self):
        put(self.c, "movies", 1, "Sandreach", 2021, 10, OLD)
        put(self.c, "movies", 101, "Sandreach", 2021, 10)
        put(self.c, "movies", 102, "Sandreach", 2021, 10)
        self.c.execute("INSERT INTO watchlater (profile_id, kind, id, added) VALUES (1, 'movie', 1, 5)")
        st = self.run_()
        self.assertEqual((st["ambiguous"], st["mapped"], st["pending"]), (1, 0, 1))
        self.assertEqual(rows(self.c, "SELECT id FROM watchlater"), [(1,)])  # kept, never guessed
        self.assertEqual(rows(self.c, "SELECT old, new, how FROM vod_remap"), [(1, None, "pending")])

    def test_name_year_tier(self):
        put(self.c, "movies", 1, "Kettle", 1995, None, OLD)
        put(self.c, "movies", 2, "Kettle", 1986, None, OLD)
        put(self.c, "movies", 101, "KETTLE", 1995)
        put(self.c, "movies", 102, "Kettle", 2023)  # remake: other year, no match for 2
        self.run_()
        self.assertEqual(dict(rows(self.c, "SELECT old, new FROM vod_remap WHERE new IS NOT NULL")), {1: 101})

    def test_name_tier_never_takes_another_tmdb_title(self):
        put(self.c, "movies", 1, "Kettle", 1995, 949, OLD)
        put(self.c, "movies", 101, "Kettle", 1995, 5555)
        put(self.c, "movies", 102, "Kettle", 1995, None)
        self.run_()  # 101 (tmdb 5555) is another film; 102 (no tmdb id) can be this one
        self.assertEqual(rows(self.c, "SELECT old, new, how FROM vod_remap"), [(1, 102, "name")])
        self.c.execute("DELETE FROM vod_remap")
        put(self.c, "movies", 102, "Kettle", 1995, None, seen=1)  # gone: only the other-tmdb title is left
        self.run_()
        self.assertNotIn(1, dict(rows(self.c, "SELECT old, new FROM vod_remap")))

    def test_name_ambiguous_skips(self):
        put(self.c, "series", 1, "Show", 2010, None, OLD)
        put(self.c, "series", 101, "Show", 2010)
        put(self.c, "series", 102, "Show", 2010)
        self.c.execute("INSERT INTO watchlater (profile_id, kind, id, added) VALUES (1, 'series', 1, 5)")
        st = self.run_("series")
        self.assertEqual((st["ambiguous"], st["mapped"]), (1, 0))
        self.assertEqual(rows(self.c, "SELECT id FROM watchlater"), [(1,)])

    def test_keys(self):
        self.assertEqual(remap.nkey(_sname("Captain.Blue.The.Riddle.2023"), 2023), "captain blue the riddle")
        self.assertEqual(remap.nkey(_sname("Captain Blue: The Riddle", 2023), 2023), "captain blue the riddle")
        self.assertEqual(remap.nkey(_sname("Chrome Courier 2061", 2017), 2017), "chrome courier 2061")
        self.assertEqual(remap.nkey(_sname("1791", 2019), 2019), "1791")
        self.assertEqual(remap.name_keys("Captain.Blue.The.Riddle.2023"),
                         [("captain blue the riddle", 2023), ("captain blue the riddle 2023", None)])


def seed_user(c):
    """User rows of every keyed table pointing at old movie 1, old series 5 (two profiles)."""
    c.execute("INSERT INTO profiles (id, name, color, emoji, created) VALUES (2, 'Kids', '#fff', '', 1)")
    for pid in (1, 2):
        c.execute("INSERT INTO watchlater (profile_id, kind, id, added) VALUES (?, 'movie', 1, 5)", (pid,))
        c.execute("INSERT INTO watchlater (profile_id, kind, id, added) VALUES (?, 'series', 5, 6)", (pid,))
    c.execute("INSERT INTO liked (profile_id, kind, id, added) VALUES (1, 'movie', 1, 5), (1, 'series', 5, 5)")
    c.execute("INSERT INTO resume (profile_id, kind, item, sid, name, pos, dur, updated) VALUES "
              "(1, 'movie', 1, NULL, 'Sandreach', 50, 100, 30), (1, 'movie', 101, NULL, 'Sandreach', 10, 100, 20), "
              "(2, 'movie', 1, NULL, 'Sandreach', 70, 100, 10), (2, 'movie', 101, NULL, 'Sandreach', 20, 100, 40), "
              "(1, 'episode', 900, 5, 'Show · S1 E2 · Two', 5, 50, 30)")
    c.execute("INSERT INTO plays (kind, item, name, start, stop, secs, sid, profile_id) VALUES "
              "('movie', '1', 'Sandreach', 1, 2, 60, NULL, 1), ('episode', '900', 'Show · S1 E2 · Two', 1, 2, 60, 5, 1), "
              "('live', '1', 'Chan 1', 1, 2, 60, NULL, 1)")
    c.execute("INSERT INTO history_hidden (profile_id, kind, item, at) VALUES (1, 'movie', 1, 9)")
    c.execute("INSERT INTO meta (key, value) VALUES ('cw.hidden', ?)",
              (json.dumps({"movie:1": 3, "series:5": 4, "movie:77": 1, "episode:900": 2}),))
    c.execute("INSERT INTO meta (key, value) VALUES ('p2/cw.hidden', ?)", (json.dumps({"movie:1": 8}),))
    c.execute("INSERT INTO vod_quality (kind, id, flags, probed) VALUES ('movie', 1, '4K', 1), ('series', 5, 'DV', 1), "
              "('episode', 900, 'HDR10', 1)")
    c.execute("INSERT INTO ep_keys (id, sid, season, ep, at) VALUES (900, 5, 1, 2, 1)")
    c.execute("INSERT INTO aerio_progress (kind, item, sid, season, ep, pos, dur, updated, done) VALUES "
              "('episode', 900, 5, 1, 2, 5, 50, 30, 0)")
    c.commit()


class Tables(Base):
    def setUp(self):
        super().setUp()
        put(self.c, "movies", 1, "Sandreach", 2021, 10, OLD)
        put(self.c, "movies", 101, "Sandreach", 2021, 10)
        put(self.c, "series", 5, "Show", 2010, 77, OLD)
        put(self.c, "series", 105, "Show", 2010, 77)
        seed_user(self.c)

    def snapshot(self):
        c = self.c
        return {t: rows(c, f"SELECT * FROM {t} ORDER BY 1, 2, 3") for t in
                ("watchlater", "liked", "resume", "plays", "history_hidden", "vod_quality", "ep_keys", "aerio_progress",
                 "vod_remap")} | {"meta": rows(c, "SELECT key, value FROM meta WHERE key LIKE '%cw.hidden' ORDER BY 1")}

    def test_every_keyed_table(self):
        sm, ss = self.run_("movie"), self.run_("series")
        c = self.c
        self.assertEqual(rows(c, "SELECT profile_id, kind, id FROM watchlater ORDER BY 1, 2"),
                         [(1, "movie", 101), (1, "series", 105), (2, "movie", 101), (2, "series", 105)])
        self.assertEqual(rows(c, "SELECT kind, id FROM liked ORDER BY 1"), [("movie", 101), ("series", 105)])
        # resume: the newer row wins a clash with a row already at the new id
        self.assertEqual(rows(c, "SELECT profile_id, item, pos, updated FROM resume WHERE kind='movie' ORDER BY 1"),
                         [(1, 101, 50.0, 30.0), (2, 101, 20.0, 40.0)])
        self.assertEqual(rows(c, "SELECT item, sid FROM resume WHERE kind='episode'"), [(900, 105)])
        self.assertEqual(rows(c, "SELECT kind, item, sid FROM plays ORDER BY id"),
                         [("movie", "101", None), ("episode", "900", 105), ("live", "1", None)])
        self.assertEqual(rows(c, "SELECT kind, item FROM history_hidden"), [("movie", 101)])
        self.assertEqual(rows(c, "SELECT kind, id FROM vod_quality ORDER BY 1"),
                         [("episode", 900), ("movie", 101), ("series", 105)])
        self.assertEqual(rows(c, "SELECT id, sid FROM ep_keys"), [(900, 105)])
        self.assertEqual(json.loads(rows(c, "SELECT value FROM meta WHERE key='cw.hidden'")[0][0]),
                         {"movie:101": 3, "series:105": 4, "movie:77": 1, "episode:900": 2})
        self.assertEqual(json.loads(rows(c, "SELECT value FROM meta WHERE key='p2/cw.hidden'")[0][0]), {"movie:101": 8})
        self.assertEqual(rows(c, "SELECT sid FROM aerio_progress"), [(5,)])  # AerioTV: never written (read side)
        self.assertEqual(sm["rows"]["watchlater"], 2)
        self.assertGreaterEqual(ss["rows"]["resume"], 1)
        self.assertEqual(rows(c, "SELECT kind, old, new FROM vod_remap ORDER BY 1"),
                         [("movie", 1, 101), ("series", 5, 105)])

    def test_idempotent(self):
        self.run_("movie"), self.run_("series")
        before = self.snapshot()
        st = self.run_("movie")
        self.assertEqual((st["mapped"], st["rows"]), (1, {}))  # the stale row still maps, nothing left to move
        self.run_("series")
        after = self.snapshot()
        drop_at = lambda s: {k: [r for r in v] if k != "vod_remap" else [r[:4] for r in v] for k, v in s.items()}
        self.assertEqual(drop_at(before), drop_at(after))

    def test_no_delete_of_unmatched(self):
        self.c.execute("DELETE FROM movies WHERE id = 101")
        self.c.commit()
        st = self.run_("movie")
        self.assertEqual((st["mapped"], st["nomatch"], st["pending"]), (0, 1, 1))
        self.assertEqual(rows(self.c, "SELECT count(*) FROM watchlater WHERE kind='movie' AND id=1"), [(2,)])
        self.assertEqual(rows(self.c, "SELECT count(*) FROM resume WHERE kind='movie' AND item=1"), [(2,)])

    def test_noop_run(self):
        c = db.connect(Path(self.tmp.name) / "empty")
        try:
            put(c, "movies", 1, "Sandreach", 2021, 10)
            st = remap.run(c, "movie", NEW)
            self.assertEqual((st["stale"], st["mapped"], st["rows"]), (0, 0, {}))
            self.assertEqual(rows(c, "SELECT count(*) FROM vod_remap"), [(0,)])
        finally:
            c.close()


class Rescue(Base):
    def test_orphans_by_name_once_and_known(self):
        c = self.c
        put(c, "movies", 101, "Captain Blue: The Riddle", 2023)
        put(c, "movies", 102, "The Fox in the Box", 2003)
        put(c, "movies", 103, "The Fox in the Box", 1971)
        put(c, "movies", 104, "Lattice", 1999)
        put(c, "series", 205, "Gravelmoor", 2022)
        c.execute("INSERT INTO resume (profile_id, kind, item, sid, name, pos, dur, updated) VALUES "
                  "(1, 'movie', 1, NULL, 'Captain.Blue.The.Riddle.2023', 5, 50, 1), "
                  "(1, 'movie', 2, NULL, 'The Fox in the Box', 5, 50, 1), "
                  "(1, 'episode', 900, 55, 'Gravelmoor · S3 E1 · Lockpicker', 5, 50, 1)")
        c.execute("INSERT INTO watchlater (profile_id, kind, id, added) VALUES (1, 'movie', 3, 1), (1, 'movie', 4, 1)")
        c.execute("INSERT INTO cache (key, value, fetched) VALUES ('vodinfo:3', ?, 1)",
                  (json.dumps({"id": 3, "name": "The Lattice", "year": 1999}),))
        c.commit()
        st = self.run_("movie")
        self.assertEqual((st["orphans"], st["rescued"]), (4, 2))  # 1 by name+year, 3 by the info cache
        self.assertEqual(rows(c, "SELECT item FROM resume WHERE kind='movie' ORDER BY 1"), [(2,), (101,)])  # 2: 2 films
        self.assertEqual(rows(c, "SELECT id FROM watchlater ORDER BY 1"), [(4,), (104,)])
        self.assertEqual(self.run_("series")["rescued"], 1)
        self.assertEqual(rows(c, "SELECT sid FROM resume WHERE kind='episode'"), [(205,)])
        # once: a later orphan is not rescued by name...
        c.execute("INSERT INTO resume (profile_id, kind, item, sid, name, pos, dur, updated) VALUES "
                  "(1, 'movie', 6, NULL, 'Lattice', 5, 50, 1)")
        c.commit()
        self.assertEqual(self.run_("movie")["rescued"], 0)
        # ...but an id the remap knows is (a stale client wrote the old id again)
        c.execute("INSERT INTO watchlater (profile_id, kind, id, added) VALUES (2, 'movie', 1, 1)")
        c.commit()
        st = self.run_("movie")
        self.assertEqual(st["known"], 1)
        self.assertEqual(rows(c, "SELECT id FROM watchlater WHERE profile_id = 2"), [(101,)])

    def test_pending_title_matched_later(self):
        c = self.c
        put(c, "movies", 1, "Sandreach", 2021, 10, OLD)
        c.execute("INSERT INTO watchlater (profile_id, kind, id, added) VALUES (1, 'movie', 1, 1)")
        c.commit()
        self.assertEqual(self.run_()["pending"], 1)
        c.execute("DELETE FROM movies WHERE seen < ?", (NEW,))  # the build deletes the stale row
        c.commit()
        put(c, "movies", 300, "Sandreach", 2021, 10, seen=300.0)  # a later build: back under a new id
        st = remap.run(c, "movie", 300.0)
        self.assertEqual(st["tmdb"], 1)
        self.assertEqual(rows(c, "SELECT id FROM watchlater"), [(300,)])
        self.assertEqual(rows(c, "SELECT old, new, how FROM vod_remap"), [(1, 300, "tmdb")])


class Episodes(Base):
    def test_relink_by_ep_keys_and_names(self):
        c = self.c
        c.execute("INSERT INTO resume (profile_id, kind, item, sid, name, pos, dur, updated) VALUES "
                  "(1, 'episode', 900, 5, NULL, 5, 50, 1), (1, 'episode', 901, 5, 'Show · S1 E3 · x', 5, 50, 1), "
                  "(1, 'episode', 902, 5, 'Show · S9 E9 · gone', 5, 50, 1), (1, 'episode', 2000, 5, NULL, 1, 50, 1)")
        c.execute("INSERT INTO plays (kind, item, name, start, stop, secs, sid, profile_id) VALUES "
                  "('episode', '900', 'Show · S1 E2 · y', 1, 2, 60, 5, 1)")
        c.execute("INSERT INTO ep_keys (id, sid, season, ep, at) VALUES (900, 5, 1, 2, 1)")
        c.execute("INSERT INTO meta (key, value) VALUES ('cw.hidden', ?)", (json.dumps({"episode:901": 1}),))
        c.commit()
        eps = [{"id": 1000, "s": 1, "n": 2}, {"id": 1001, "s": 1, "n": 3}, {"id": 2000, "s": 1, "n": 4}]
        self.assertEqual(remap.episodes(c, 5, eps), {900: 1000, 901: 1001})
        self.assertEqual(rows(c, "SELECT item FROM resume ORDER BY 1"), [(902,), (1000,), (1001,), (2000,)])
        self.assertEqual(rows(c, "SELECT item FROM plays"), [("1000",)])
        self.assertEqual(rows(c, "SELECT id, sid FROM ep_keys"), [(1000, 5)])
        self.assertEqual(json.loads(rows(c, "SELECT value FROM meta WHERE key='cw.hidden'")[0][0]), {"episode:1001": 1})
        self.assertEqual(remap.episodes(c, 5, eps), {})  # again: nothing

    def test_heal_uses_vod_remap(self):
        from zapp.shows import Shows

        c = self.c
        put(c, "series", 9, "Renamed Show", 2010)
        c.execute("INSERT INTO vod_remap (kind, old, new, how, at) VALUES ('series', 5, 9, 'tmdb', 1)")
        c.execute("INSERT INTO watchlater (profile_id, kind, id, added) VALUES (1, 'series', 5, 1)")
        c.commit()
        sh = Shows(None, c, None, None)

        async def info(sid):
            return {"eps": []}
        sh._info = info
        self.assertEqual(asyncio.run(sh.heal(5)), 9)  # no play name at all: the remap row answers
        self.assertEqual(rows(c, "SELECT id FROM watchlater"), [(9,)])


class FakeDc:
    def __init__(self):
        self.rows = []

    async def get(self, path, params=None, **kw):
        if "categories" in path:
            body = []
        else:
            size, page = params.get("page_size", 100), params.get("page", 1)
            body = {"count": len(self.rows), "results": self.rows[(page - 1) * size:page * size]}
        return SimpleNamespace(status_code=200, json=lambda: body)


class Build(unittest.IsolatedAsyncioTestCase):
    async def test_build_remaps_before_delete(self):
        with tempfile.TemporaryDirectory() as d:
            conn = db.connect(Path(d))
            try:
                dc = FakeDc()
                cat = Catalog(dc, conn, SimpleNamespace(on=False), kind="movie")
                await cat.close()
                seen = []
                cat.on_remap.append(lambda k, st: seen.append((k, st["mapped"])))
                dc.rows = [{"id": 1, "name": "Sandreach", "year": 2021, "tmdb_id": "10"},
                           {"id": 2, "name": "Kettle", "year": 1995}]
                await cat._build()
                conn.execute("INSERT INTO watchlater (profile_id, kind, id, added) VALUES (1, 'movie', 1, 1), "
                             "(1, 'movie', 2, 2)")
                conn.commit()
                dc.rows = [{"id": 11, "name": "Sandreach", "year": 2021, "tmdb_id": "10"},
                           {"id": 12, "name": "Kettle", "year": 1995}]
                await cat._build()
                self.assertEqual(rows(conn, "SELECT id FROM movies ORDER BY 1"), [(11,), (12,)])
                self.assertEqual(rows(conn, "SELECT id FROM watchlater ORDER BY 1"), [(11,), (12,)])
                self.assertEqual(rows(conn, "SELECT old, new, how FROM vod_remap ORDER BY 1"),
                                 [(1, 11, "tmdb"), (2, 12, "name")])
                self.assertEqual(seen, [("movie", 2)])
                await cat._build()  # same ids again: nothing to do
                self.assertEqual(cat.remap_stat["mapped"], 0)
            finally:
                conn.close()

    async def test_daily_rebuild_through_dwatch_only_while_active(self):
        with tempfile.TemporaryDirectory() as d:
            conn = db.connect(Path(d))
            try:
                dc = FakeDc()
                dc.down_since = None
                cat = Catalog(dc, conn, SimpleNamespace(on=False), kind="movie")
                await cat.close()
                dc.rows = [{"id": 1, "name": "Sandreach", "year": 2021}]
                await cat._build()
                w = dwatch.DWatch(dc, conn, catalogs={"movie": cat})
                cat.daily = w.daily
                cat.built_at = time.time() - 2 * 86400  # BUILD_TTL passed
                w.active = time.monotonic() - dwatch.IDLE - 5  # nobody here
                cat.ensure()
                self.assertIsNone(cat.build_task)
                w.active = time.monotonic()
                cat.ensure()
                self.assertIsNotNone(cat.build_task)
                await cat.build_task
                self.assertGreater(cat.built_at, time.time() - 60)
                await w.close()
            finally:
                conn.close()


class CatsDc:
    """Titles per category, movable between them (a plugin re-sorting after a refresh)."""
    def __init__(self, where):
        self.where = where  # movie id -> category name

    async def get(self, path, params=None, **kw):
        names = ["Netflix", "|EN| CLASSIC"]
        if "categories" in path:
            body = [{"id": i + 1, "name": n, "category_type": "movie", "m3u_accounts": []} for i, n in enumerate(names)]
        else:
            want = (params.get("category") or "").rsplit("|", 1)[0]
            ids = [m for m, c in self.where.items() if not want or c == want]
            size, page = params.get("page_size", 100), params.get("page", 1)
            body = {"count": len(ids), "results": [{"id": m, "name": f"M{m}"} for m in ids[(page - 1) * size:page * size]]}
        return SimpleNamespace(status_code=200, json=lambda: body)


class CategoryMove(unittest.IsolatedAsyncioTestCase):
    async def test_moved_titles_are_seen_and_the_rebuild_clears_it(self):
        with tempfile.TemporaryDirectory() as d:
            conn = db.connect(Path(d))
            try:
                dc = CatsDc({1: "|EN| CLASSIC", 2: "|EN| CLASSIC", 3: "Netflix"})  # indexed before the re-sort
                cat = Catalog(dc, conn, SimpleNamespace(on=False), kind="movie")
                await cat.close()
                self.assertEqual(await cat.cats_moved(), {})  # nothing built yet
                await cat._build()
                self.assertEqual(await cat.cats_moved(), {})
                dc.where = {1: "Netflix", 2: "Netflix", 3: "Netflix"}  # same count, same newest id
                self.assertEqual(await cat.cats_moved(), {"Netflix": 3, "|EN| CLASSIC": 0})
                await cat._build()
                self.assertEqual(await cat.cats_moved(), {})
                self.assertEqual(rows(conn, "SELECT c.name, count(*) FROM movie_cats l JOIN categories c "
                                            "ON c.id = l.cat GROUP BY 1"), [("Netflix", 3)])
            finally:
                conn.close()


class Migration(unittest.TestCase):
    def test_v9_to_v10(self):
        with tempfile.TemporaryDirectory() as d:
            c = sqlite3.connect(Path(d) / "zapp.db")
            self.assertEqual(db.migrate(c, db.MIGRATIONS[:9]), 9)
            have = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertNotIn("vod_remap", have)
            c.execute("INSERT INTO resume (profile_id, kind, item, sid, name, pos, dur, updated) VALUES "
                      "(1, 'episode', 900, 5, 'Show · S2 E7 · x', 1, 2, 3), (1, 'movie', 1, NULL, 'Sandreach', 1, 2, 3)")
            c.execute("INSERT INTO plays (kind, item, name, sid) VALUES ('episode', '901', 'Show · S1 E1 · y', 5)")
            c.execute("INSERT INTO aerio_progress (kind, item, sid, season, ep) VALUES ('episode', 902, 5, 3, 4)")
            c.commit()
            self.assertEqual(db.migrate(c, db.MIGRATIONS[:10]), 10)
            self.assertEqual(rows(c, "SELECT id, sid, season, ep FROM ep_keys ORDER BY 1"),
                             [(900, 5, 2, 7), (901, 5, 1, 1), (902, 5, 3, 4)])
            self.assertEqual(rows(c, "SELECT count(*) FROM vod_remap"), [(0,)])
            self.assertIn("plays_sid", {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='index'")})
            db._m10_remap(c)  # again: no error, no duplicates
            self.assertEqual(rows(c, "SELECT count(*) FROM ep_keys"), [(3,)])
            self.assertEqual(db.migrate(c, db.MIGRATIONS[:9]), 10)  # dev74 code: left alone
            self.assertEqual(rows(c, "SELECT count(*) FROM resume"), [(2,)])  # user rows untouched by the migration
            c.close()


class Perf(Base):
    def test_10k_stale_under_a_second(self):
        c = self.c
        old = [(i, f"Title {i}", _sname(f"Title {i}", 2000 + i % 20), 2000 + i % 20, i if i % 3 else None, None, OLD)
               for i in range(1, 10001)]
        new = [(i + 100000, n, s, y, t, q, NEW) for i, n, s, y, t, q, _ in old]
        keep = [(i, f"Keep {i}", _sname(f"Keep {i}"), 2010, 50000 + i, None, NEW) for i in range(20001, 60001)]
        c.executemany("INSERT INTO movies (id, name, sname, year, tmdb_id, q, seen) VALUES (?,?,?,?,?,?,?)",
                      old + new + keep)
        c.executemany("INSERT INTO watchlater (profile_id, kind, id, added) VALUES (1, 'movie', ?, 1)",
                      [(i,) for i in range(1, 501)])
        c.commit()
        t0 = time.perf_counter()
        st = self.run_()
        dt = time.perf_counter() - t0
        self.assertEqual(st["mapped"], 10000)
        self.assertEqual(rows(c, "SELECT min(id) FROM watchlater"), [(100001,)])
        self.assertLess(dt, 1.0, st)
        self.assertLess(st["tx_ms"], 300, st)


if __name__ == "__main__":
    unittest.main()
