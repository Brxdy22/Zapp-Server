"""dev77 unified sync extras: group ids (hidden_groups, kid live groups) by name, channel collection uuids by
tvg_id, kid profile follow of an old VOD id, cached answers of remapped ids dropped, the Settings sync panel
(dwatch per-part times, Sync now, parts()), POST /api/vod/remap. Fakes only, no network."""
import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from zapp import db, dwatch, kidvod, main, remap
from zapp.backstop import Backstop
from zapp.channels import GKEYS, Channels, remap_groups, remap_uuids
from zapp.chancolls import SCHEMA as CC_SCHEMA
from zapp.hidden import SCHEMA as HID_SCHEMA
from zapp.kids import Kids

from test_backstop76 import Arms, move, put
from test_dwatch import DC, FakeSync, Part
from test_dwatch74 import FakeCat, page

MOV, SER = dwatch.VOD_PATHS["movie"], dwatch.VOD_PATHS["series"]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.c = db.connect(Path(self.tmp.name))
        for st in [x for x in HID_SCHEMA.split(";") if x.strip()] + list(CC_SCHEMA):
            self.c.execute(st)
        self.c.commit()

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()


def ch(i, uuid, gid, tvg=None):
    return {"id": i, "uuid": uuid, "group_id": gid, "tvg_id": tvg, "name": f"C{i}", "number": i}


class Pure(unittest.TestCase):
    def test_groups_by_name(self):
        gs = [{"id": 20, "name": "Sports"}, {"id": 21, "name": "News"}, {"id": 22, "name": "news "}]
        self.assertEqual(remap_groups({10: "sports", 11: "News", 12: "Kids"}, gs), {10: 20})  # news ambiguous
        self.assertEqual(remap_groups({20: "Sports"}, gs), {})  # same id: no move
        self.assertEqual(remap_groups({10: "Émissions"}, [{"id": 5, "name": "emissions"}]), {10: 5})

    def test_uuids_by_tvg(self):
        chans = [ch(1, "n1", 1, "a"), ch(2, "n2", 1, "b"), ch(3, "n3", 1, "b")]
        self.assertEqual(remap_uuids({"o1", "o2", "o3"}, {"o1": "a", "o2": "b", "o3": None}, chans), {"o1": "n1"})


class ChanRemap(Base):
    def make(self, kids=None):
        c = Channels(None, self.c)
        c.kids = kids
        self.calls = 0

        def cb():
            self.calls += 1
        c.on_remap = cb
        return c

    def test_hidden_group_follows_name(self):
        cs = self.make()
        cs._remap([ch(1, "u1", 10)], [{"id": 10, "name": "Sports"}])  # first look: names kept
        self.c.execute("INSERT INTO hidden_groups VALUES (1, 10), (2, 10)")
        cs._remap([ch(1, "u1", 30)], [{"id": 30, "name": "Sports"}])
        self.assertEqual(sorted(self.c.execute("SELECT * FROM hidden_groups")), [(1, 30), (2, 30)])
        self.assertEqual((self.calls, cs.moved["groups"]), (1, 1))
        keys = json.loads(self.c.execute("SELECT value FROM meta WHERE key = ?", (GKEYS,)).fetchone()[0])
        self.assertEqual(keys, {"30": "Sports"})  # 10 no longer used: dropped

    def test_unknown_or_ambiguous_kept(self):
        cs = self.make()
        cs._remap([ch(1, "u1", 10)], [{"id": 10, "name": "News"}])
        self.c.execute("INSERT INTO hidden_groups VALUES (1, 10), (1, 99)")
        cs._remap([ch(1, "u1", 30), ch(2, "u2", 31)], [{"id": 30, "name": "News"}, {"id": 31, "name": "NEWS"}])
        self.assertEqual(sorted(self.c.execute("SELECT * FROM hidden_groups")), [(1, 10), (1, 99)])
        self.assertEqual(self.calls, 0)
        keys = json.loads(self.c.execute("SELECT value FROM meta WHERE key = ?", (GKEYS,)).fetchone()[0])
        self.assertEqual(keys["10"], "News")  # still used: its name stays for a later refresh

    def test_seeds_names_from_cached_list(self):
        self.c.execute("INSERT INTO cache (key, value, fetched) VALUES ('channels.v2', ?, 1)",
                       (json.dumps({"channels": [], "groups": [{"id": 10, "name": "Movies"}], "ord": 1}),))
        self.c.execute("INSERT INTO hidden_groups VALUES (1, 10)")
        cs = self.make()
        cs._remap([ch(1, "u1", 40)], [{"id": 40, "name": "Movies"}])
        self.assertEqual(list(self.c.execute("SELECT * FROM hidden_groups")), [(1, 40)])

    def test_already_hidden_under_new_id(self):
        cs = self.make()
        cs._remap([], [{"id": 10, "name": "A"}])
        self.c.execute("INSERT INTO hidden_groups VALUES (1, 10), (1, 30)")
        cs._remap([], [{"id": 30, "name": "A"}])
        self.assertEqual(list(self.c.execute("SELECT * FROM hidden_groups")), [(1, 30)])

    def test_kid_groups_follow(self):
        k = Kids(self.c)
        k.set_cfg(5, {"groups": [10, 11], "mcap": None, "tcap": None})
        cs = self.make(k)
        cs._remap([], [{"id": 10, "name": "Kids"}, {"id": 11, "name": "Toons"}])
        cs._remap([], [{"id": 50, "name": "Kids"}, {"id": 11, "name": "Toons"}])
        self.assertEqual(k.cfg[5]["groups"], [11, 50])
        self.assertEqual(k.allow[5], frozenset({11, 50}))
        self.assertEqual(Kids(self.c).cfg[5]["groups"], [11, 50])  # stored

    def test_no_change_no_meta_write(self):
        cs = self.make()
        cs._remap([], [{"id": 1, "name": "A"}])
        self.c.execute("UPDATE meta SET value = 'x' WHERE key = ?", (GKEYS,))  # marker
        cs.gkeys = {1: "A"}
        cs._remap([], [{"id": 1, "name": "A"}])
        self.assertEqual(self.c.execute("SELECT value FROM meta WHERE key = ?", (GKEYS,)).fetchone()[0], "x")

    def test_collection_uuid_follows_tvg(self):
        cs = self.make()
        cs._remap([ch(1, "old", 1, "tvg.a"), ch(2, "keep", 1, "tvg.b")], [])
        self.c.execute("INSERT INTO chan_colls VALUES (1, 1, 'Fav', 0)")
        self.c.execute("INSERT INTO chan_coll_items VALUES (1, 1, 'old', 0), (1, 1, 'keep', 1), (1, 1, 'lost', 2)")
        cs._remap([ch(7, "new", 1, "tvg.a"), ch(2, "keep", 1, "tvg.b")], [])
        rows = list(self.c.execute("SELECT uuid, pos FROM chan_coll_items ORDER BY pos"))
        self.assertEqual(rows, [("new", 0), ("keep", 1), ("lost", 2)])  # unknown kept (shown as gone)
        self.assertEqual((cs.moved["uuids"], self.calls), (1, 1))

    def test_collection_dupe_drops_old(self):
        cs = self.make()
        cs._remap([ch(1, "old", 1, "t")], [])
        self.c.execute("INSERT INTO chan_coll_items VALUES (1, 1, 'old', 0), (1, 1, 'new', 1)")
        cs._remap([ch(7, "new", 1, "t")], [])
        self.assertEqual(list(self.c.execute("SELECT uuid FROM chan_coll_items")), [("new",)])

    def test_nothing_gone_cheap(self):
        cs = self.make()
        cs._remap([ch(1, "u", 1, "t")], [{"id": 1, "name": "A"}])
        self.c.execute("INSERT INTO chan_coll_items VALUES (1, 1, 'u', 0)")
        self.c.execute("INSERT INTO hidden_groups VALUES (1, 1)")
        cs._remap([ch(1, "u", 1, "t")], [{"id": 1, "name": "A"}])
        self.assertEqual(self.calls, 0)


class FakeShowsEp:
    def __init__(self, eps=None, lists=None):
        self.eps = eps or {}
        self.lists = lists or {}

    async def episode(self, i):
        if i in self.eps:
            return self.eps[i]
        raise RuntimeError("404")

    async def _info(self, sid):
        return {"eps": self.lists.get(sid, [])}


class KidFollow(Base):
    def st(self, shows=None):
        return SimpleNamespace(db=self.c, backstop=Backstop(self.c, Arms(), shows), shows=shows)

    def test_movie_old_id_follows_allowed(self):
        put(self.c, "movies", 20)
        move(self.c, "movie", 10, 20)
        ok = asyncio.run(kidvod.moved_ok(self.st(), "movies", 10, frozenset({20}), frozenset()))
        self.assertTrue(ok)

    def test_new_id_not_allowed_stays_403(self):
        put(self.c, "movies", 20)
        move(self.c, "movie", 10, 20)
        self.assertFalse(asyncio.run(kidvod.moved_ok(self.st(), "movies", 10, frozenset({5}), frozenset())))

    def test_listed_id_is_real_refusal(self):
        put(self.c, "series", 10)
        put(self.c, "series", 20)
        move(self.c, "series", 10, 20)
        self.assertFalse(asyncio.run(kidvod.moved_ok(self.st(), "series", 10, frozenset(), frozenset({20}))))

    def test_no_remap_row(self):
        self.assertFalse(asyncio.run(kidvod.moved_ok(self.st(), "movies", 10, frozenset({20}), frozenset())))

    def test_episode_follows(self):
        move(self.c, "episode", 5, 6)
        sh = FakeShowsEp(eps={6: {"sid": 200}})
        self.assertTrue(asyncio.run(kidvod.moved_ok(self.st(sh), "episodes", 5, frozenset(), frozenset({200}))))
        self.assertFalse(asyncio.run(kidvod.moved_ok(self.st(sh), "episodes", 5, frozenset(), frozenset({300}))))

    def test_known_episode_of_refused_series(self):
        move(self.c, "episode", 5, 6)
        sh = FakeShowsEp(eps={5: {"sid": 300}, 6: {"sid": 200}})
        sh.eps_mem = None
        st = self.st(sh)
        st.shows.eps = {5: {"sid": 300}}
        self.assertFalse(asyncio.run(kidvod.moved_ok(st, "episodes", 5, frozenset(), frozenset({200}))))

    def test_handle_lets_old_id_through(self):
        put(self.c, "movies", 20)
        move(self.c, "movie", 10, 20)

        class Certs:
            gen = 0

            def wake(self):
                pass

            async def aallowed(self, kind, rank):
                return frozenset({20}) if kind == "movie" else frozenset()
        st = self.st()
        st.kids = SimpleNamespace(ranks={5: (3, 0)})
        st.certs = Certs()
        seen = []

        async def call(scope, receive, send):
            seen.append(scope["path"])
        sent = []

        async def send(m):
            sent.append(m)
        scope = {"path": "/api/vod/movies/10/play", "state": {"profile": 5}}
        asyncio.run(kidvod.handle(st, scope, None, send, call))
        self.assertEqual((seen, sent), (["/api/vod/movies/10/play"], []))
        scope = {"path": "/api/vod/movies/11/play", "state": {"profile": 5}}
        asyncio.run(kidvod.handle(st, scope, None, send, call))
        self.assertEqual(sent[0]["status"], 403)


class Drop(Base):
    def test_remap_stat_has_old_ids(self):
        from zapp.catalog import _sname
        self.c.execute("INSERT INTO movies (id, name, sname, year, tmdb_id, seen) VALUES (10, 'A', ?, 2020, 7, 1)",
                       (_sname("A", 2020),))
        self.c.execute("INSERT INTO movies (id, name, sname, year, tmdb_id, seen) VALUES (20, 'A', ?, 2020, 7, 5)",
                       (_sname("A", 2020),))
        self.c.execute("INSERT INTO watchlater (profile_id, kind, id, added) VALUES (1, 'movie', 10, 1)")
        self.c.commit()
        st = remap.run(self.c, "movie", 5)
        self.assertEqual((st["ids"], st["mapped"]), ([10], 1))
        self.assertGreater(st["at"], 0)

    def test_tmdb_drop(self):
        from zapp.tmdb import Tmdb
        t = Tmdb.__new__(Tmdb)
        t.dmov = {10: (time.time(), {}), 11: (time.time(), {})}
        t.bodies = {"d10": (0, None), "d11": (0, None), "p3": (0, None)}
        self.assertEqual(t.drop_moved([10]), 1)
        self.assertEqual((sorted(t.dmov), sorted(t.bodies)), ([11], ["d11", "p3"]))

    def test_shows_drop(self):
        from zapp.shows import Shows
        s = Shows.__new__(Shows)
        s.infos = {100: (time.time(), {}), 101: (time.time(), {})}
        s.eps = {1: {"sid": 100}, 2: {"sid": 101}}
        s.bodies = {"s100": 1}
        self.assertEqual(s.drop_moved([100]), 1)
        self.assertEqual((sorted(s.infos), sorted(s.eps), s.bodies), ([101], [2], {}))

    def test_vod_drop_keeps_playing(self):
        from zapp.vod import Vod
        v = Vod.__new__(Vod)
        v.db = self.c
        v.owner, v.probing, v.sources = {}, {}, {(11, "x"): 1}
        v.meta = {10: 1, 11: 1, "e5": 1}
        for k in ("vodinfo:10", "vodinfo:10@3", "vodinfo:11", "vodinfo:e5", "vodinfo:100", "other:10"):
            self.c.execute("INSERT INTO cache (key, value, fetched) VALUES (?, '{}', 1)", (k,))
        self.assertEqual(v.drop_moved([10, 11, "e5"]), 3)
        left = sorted(r[0] for r in self.c.execute("SELECT key FROM cache"))
        self.assertEqual(left, ["other:10", "vodinfo:100", "vodinfo:11"])
        self.assertEqual(sorted(map(str, v.meta)), ["11"])


class Panel(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.dc = DC()
        self.dc.data.update({dwatch.ACCTS: [{"id": 1, "status": "success", "updated_at": "t"}],
                             MOV: page(3, 103), SER: page(2, 202)})
        self.cats = {"movie": FakeCat("movies", (101, 102, 103)), "series": FakeCat("series", (201, 202))}
        self.w = dwatch.DWatch(self.dc, self.conn, Part(), Part(), FakeSync(), None, self.cats)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_fast_parts_marked(self):
        w = self.w
        asyncio.run(w.run_once())  # first: base
        p = w.parts()["parts"]
        self.assertGreater(p["ch"]["checked"], 0)
        self.assertEqual(p["ch"]["changed"], 0)
        self.dc.data["/api/epg/sources/"] = [
            {"id": 9, "status": "success", "updated_at": "t2"}]
        asyncio.run(w.run_once())
        p = w.parts()["parts"]
        self.assertGreater(p["epg"]["changed"], 0)
        self.assertEqual(p["ch"]["changed"], 0)

    def test_slow_parts_marked(self):
        w = self.w
        for k in w.due:
            w.due[k] = 0.0
        asyncio.run(w.slow_once())
        p = w.parts()["parts"]
        self.assertGreater(p["acct"]["checked"], 0)
        self.assertGreater(p["movie"]["checked"], 0)
        self.assertEqual(p["movie"]["changed"], 0)
        self.dc.data[MOV] = page(4, 104)
        for _ in range(2):  # settle: two equal probes
            w.due["vod"] = 0.0
            asyncio.run(w.slow_once())
        p = w.parts()["parts"]
        self.assertGreater(p["movie"]["changed"], 0)
        self.assertEqual(p["series"]["changed"], 0)

    def test_sync_now_makes_slow_due_with_gap(self):
        w = self.w
        w.due = {"acct": time.monotonic() + 999, "vod": time.monotonic() + 999}

        async def go():
            await w.sync(now=True)
            if w._slow_task:
                await w._slow_task
        asyncio.run(go())
        self.assertGreater(w.part["acct"][0], 0)
        self.assertGreater(w.part["movie"][0], 0)
        w.due = {"acct": time.monotonic() + 999, "vod": time.monotonic() + 999}
        before = dict(w.due)
        asyncio.run(w.sync(now=True))  # inside NOW_GAP: slow parts not pulled forward
        self.assertEqual(w.due, before)

    def test_parts_titles_and_remap(self):
        self.conn.execute("INSERT INTO vod_remap (kind, old, new, how, at) VALUES ('movie', 1, 2, 'tmdb', 5)")
        self.conn.execute("INSERT INTO vod_remap (kind, old, new, how, at) VALUES ('movie', 3, NULL, 'pending', 5)")
        self.conn.commit()
        self.cats["movie"].remap_stat = {"at": 9.0, "stale": 4, "mapped": 1, "pending": 1, "ambiguous": 0,
                                         "nomatch": 3, "ms": 2.0, "ids": [1], "rows": {}}
        p = self.w.parts()
        self.assertEqual(p["titles"]["movie"], {"pending": 1, "moved": 1})
        self.assertEqual(p["remap"]["movie"]["mapped"], 1)
        self.assertNotIn("ids", p["remap"]["movie"])
        self.assertIsNone(p["remap"]["series"])
        self.assertEqual(p["parts"]["movie"]["changed"], 9.0)  # a build that moved ids counts as a change
        json.dumps(p)  # serialisable

    def test_mvat_from_db_and_bump(self):
        self.conn.execute("INSERT INTO vod_remap (kind, old, new, how, at) VALUES ('movie', 1, 2, 'tmdb', 77)")
        self.conn.commit()
        w = dwatch.DWatch(self.dc, self.conn, Part(), Part(), FakeSync(), None, self.cats)
        self.assertEqual(w.status()["vod"]["mvat"], 77.0)
        w.vod_built(moved=True)
        self.assertGreater(w.status()["vod"]["mvat"], 1e9)


class Req:
    def __init__(self, state, body):
        self.app = SimpleNamespace(state=state)
        self._b = body

    async def body(self):
        return self._b


class RemapRoute(Base):
    def test_lookup(self):
        put(self.c, "series", 200)
        move(self.c, "series", 100, 200)
        move(self.c, "episode", 5, 6)
        st = SimpleNamespace(db=self.c)
        r = asyncio.run(main.vod_remap(Req(st, json.dumps({"series": [100, 101], "episode": [5]}).encode())))
        self.assertEqual(json.loads(r.body), {"movie": {}, "series": {"100": 200}, "episode": {"5": 6}})

    def test_bad(self):
        st = SimpleNamespace(db=self.c)
        for b in (b"[]", json.dumps({"series": ["x"]}).encode(), json.dumps({"movie": list(range(501))}).encode()):
            self.assertEqual(asyncio.run(main.vod_remap(Req(st, b))).status_code, 400)


if __name__ == "__main__":
    unittest.main()
