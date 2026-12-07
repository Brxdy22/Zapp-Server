"""Provider picker (0.5 C2): source order, player pick, failure fallback, the Settings key, the routes,
and the Vod hooks (_meta choice, probe cache per source). No network: a fake Dispatcharr."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from zapp import db, sources, vod as zvod
from zapp.settings import Settings, clean
from zapp.sources import Sources, ok_order, rank


def rel(acct, ext="mp4", name=None, stream=None, quality=None):
    r = {"m3u_account": {"id": acct, "name": name or f"Provider {acct}", "password": "secret",
                         "server_url": "http://example.invalid"},
         "container_extension": ext, "stream_id": stream or str(acct * 100), "id": acct * 10}
    if quality:
        r["quality_info"] = {"quality": quality}
    return r


class Resp:
    def __init__(self, code, data):
        self.status_code = code
        self._d = data

    def json(self):
        return self._d


class FakeDc:
    def __init__(self, data):
        self.data = data  # path -> json
        self.calls = []

    async def get_json(self, path, **kw):
        self.calls.append(path)
        if path not in self.data:
            raise RuntimeError("404 " + path)
        return self.data[path]

    async def get(self, path, params=None, **kw):
        self.calls.append((path, (params or {}).get("relation_id")))
        d = self.data.get((path, (params or {}).get("relation_id")))
        return Resp(200, d) if d is not None else Resp(404, {})


class FakeShows:
    def __init__(self, eps):
        self.eps = eps

    async def episode(self, eid):
        return self.eps.get(eid)


class FakeVod:
    def __init__(self):
        self.meta = {}
        self.forgot = []

    async def forget(self, key, account=None):
        self.forgot.append(key)
        self.meta.pop(key, None)


def make(dc_data=None, eps=None, order=None):
    tmp = tempfile.TemporaryDirectory()
    conn = db.connect(Path(tmp.name))
    st = Settings(conn)
    if order is not None:
        st.put({"providerOrder": order})
    v = FakeVod()
    s = Sources(FakeDc(dc_data or {}), st, FakeShows(eps or {}), v)
    return s, v, st, tmp, conn


AUTO = {"account": 1, "stream_id": "100", "ext": "mp4", "id": 10, "exts": ["mkv", "mp4"]}


class Pure(unittest.TestCase):
    def test_ok_order(self):
        self.assertTrue(ok_order([]))
        self.assertTrue(ok_order([3, 1, 2]))
        for bad in ([1, 1], ["1"], [True], [0], [-2], [1.5], "1,2", None, list(range(1, 60))):
            self.assertFalse(ok_order(bad), bad)

    def test_settings_key(self):
        self.assertEqual(clean({"providerOrder": [2, 1]}), {"providerOrder": [2, 1]})
        self.assertIsNone(clean({"providerOrder": [2, 2]}))
        self.assertIsNone(clean({"providerOrder": "x"}))

    def test_rank(self):
        lst = [{"account": 1, "ext": "mkv"}, {"account": 2, "ext": "mp4"}, {"account": 3, "ext": "mkv"}]
        self.assertEqual([s["account"] for s in rank(lst, [])], [2, 1, 3])  # auto-best: mp4, then Dispatcharr order
        self.assertEqual([s["account"] for s in rank(lst, [3])], [3, 2, 1])  # listed first, rest auto-best
        self.assertEqual([s["account"] for s in rank(lst, [1, 3, 2])], [1, 3, 2])

    def test_norm_has_no_secrets(self):
        n = sources.norm(rel(4, quality="1080p"))
        self.assertEqual(set(n), {"account", "name", "stream_id", "ext", "quality"})
        self.assertEqual(n["quality"], "1080p")
        self.assertNotIn("secret", repr(n))
        self.assertIsNone(sources.norm({"m3u_account": {}}))


class Choose(unittest.TestCase):
    def run_(self, coro):
        return asyncio.run(coro)

    def test_default_path_untouched(self):
        s, v, st, tmp, conn = make()
        out = self.run_(s.choose(5, [rel(1), rel(2)], AUTO))
        self.assertEqual(out["account"], 1)
        self.assertEqual(out["auto"], 1)
        self.assertEqual(s.dc.calls, [])  # movie relations reused, no request
        conn.close(), tmp.cleanup()

    def test_order_wins(self):
        s, v, st, tmp, conn = make(order=[2])
        out = self.run_(s.choose(5, [rel(1), rel(2, "mkv", stream="77")], AUTO))
        self.assertEqual((out["account"], out["stream_id"], out["ext"], out["auto"]), (2, "77", "mkv", 1))
        self.assertEqual(out["exts"], ["mkv", "mp4"])
        conn.close(), tmp.cleanup()

    def test_order_for_missing_account(self):
        s, v, st, tmp, conn = make(order=[9])
        out = self.run_(s.choose(5, [rel(1), rel(2)], AUTO))
        self.assertEqual(out["account"], 1)
        conn.close(), tmp.cleanup()

    def test_pick_then_auto(self):
        s, v, st, tmp, conn = make(order=[1])
        self.run_(s.set_pick(5, 2))
        self.assertEqual(v.forgot, [5])
        self.assertEqual(self.run_(s.choose(5, [rel(1), rel(2)], AUTO))["account"], 2)
        self.run_(s.set_pick(5, None))
        self.assertEqual(self.run_(s.choose(5, [rel(1), rel(2)], AUTO))["account"], 1)
        conn.close(), tmp.cleanup()

    def test_fallback(self):
        s, v, st, tmp, conn = make({"/api/vod/movies/5/providers/": [rel(1), rel(2), rel(3, "mkv")]})
        v.meta[5] = ({}, {"account": 1})
        self.assertTrue(self.run_(s.fallback(5)))  # 1 failed: 2 and 3 left
        self.assertEqual(self.run_(s.choose(5, [rel(1), rel(2), rel(3, "mkv")], AUTO))["account"], 2)
        self.assertTrue(self.run_(s.fallback(5, 2)))
        self.assertFalse(self.run_(s.fallback(5, 3)))  # all failed
        # everything failed: plays the first again rather than nothing
        self.assertEqual(self.run_(s.choose(5, [rel(1), rel(2), rel(3, "mkv")], AUTO))["account"], 1)
        # a manual pick clears the failures
        self.run_(s.set_pick(5, 3))
        self.assertEqual(s._failed(5), set())
        conn.close(), tmp.cleanup()

    def test_again_clears_failed_for_a_new_round(self):
        s, v, st, tmp, conn = make({"/api/vod/movies/5/providers/": [rel(1), rel(2)]})
        v.meta[5] = ({}, {"account": 1})
        self.run_(s.fallback(5, 1))
        self.assertFalse(self.run_(s.fallback(5, 2)))  # all failed
        v.forgot.clear()
        v.meta[5] = ({}, {"account": 2})
        self.run_(s.again(5))
        self.assertEqual(s._failed(5), set())  # every source gets tried again
        self.assertEqual(v.forgot, [5])  # no session open: the round starts at the top of the order
        self.assertEqual(self.run_(s.choose(5, [rel(1), rel(2)], AUTO))["account"], 1)
        conn.close(), tmp.cleanup()

    def test_again_keeps_another_viewers_session(self):
        s, v, st, tmp, conn = make()
        s.failed[5] = {1: 9e12}
        v._keys = lambda k: [(5, "other")]  # another player of the title plays
        self.run_(s.again(5))
        self.assertEqual(s._failed(5), set())
        self.assertEqual(v.forgot, [])  # its stream and choice stay
        conn.close(), tmp.cleanup()

    def test_fallback_single_source(self):
        s, v, st, tmp, conn = make({"/api/vod/movies/5/providers/": [rel(1)]})
        self.assertFalse(self.run_(s.fallback(5, 1)))
        self.assertEqual(v.forgot, [])
        conn.close(), tmp.cleanup()

    def test_failed_expires(self):
        s, v, st, tmp, conn = make()
        s.failed[5] = {1: 0.0}
        self.assertEqual(s._failed(5), set())
        conn.close(), tmp.cleanup()

    def test_episode(self):
        eps = {7: {"id": 7, "sid": 3, "account": 1, "ext": "mkv"}}
        data = {
            "/api/vod/series/3/providers/": [{"id": 31, "m3u_account": {"id": 1, "name": "A"}},
                                             {"id": 32, "m3u_account": {"id": 2, "name": "B"}},
                                             {"id": 33, "m3u_account": {"id": 4, "name": "D"}}],
            ("/api/vod/series/3/provider-info/", 32): {"episodes": {"1": [{"id": 7, "container_extension": "MP4"}]}},
            ("/api/vod/series/3/provider-info/", 33): {"episodes": {"1": [{"id": 8}]}},
        }
        ep_auto = {"account": 1, "stream_id": None, "ext": "mkv", "exts": ["mkv"]}
        s, v, st, tmp, conn = make(data, eps, order=[1])
        self.assertEqual(self.run_(s.choose("e7", None, ep_auto)), {**ep_auto, "auto": 1})
        self.assertEqual(s.dc.calls, [])  # preferred = the one Dispatcharr gave: no lookups
        st.put({"providerOrder": [4, 2]})  # 4 lacks the episode: skipped
        out = self.run_(s.choose("e7", None, ep_auto))
        self.assertEqual((out["account"], out["ext"], out["auto"]), (2, "mp4", 1))
        lst = self.run_(s.list("e7"))
        self.assertEqual([(x["account"], x["ext"]) for x in lst], [(1, "mkv"), (2, ""), (4, "")])
        conn.close(), tmp.cleanup()

    def test_accounts(self):
        data = {"/api/m3u/accounts/": [
            {"id": 1, "name": "One", "is_active": True, "account_type": "XC", "priority": 1, "password": "x"},
            {"id": 2, "name": "Two", "is_active": True, "account_type": "XC", "priority": 5},
            {"id": 3, "name": "Off", "is_active": False, "account_type": "XC"},
            {"id": 4, "name": "Plain", "is_active": True, "account_type": "STD"}]}
        s, v, st, tmp, conn = make(data)
        self.assertEqual(self.run_(s.accounts()), [{"id": 2, "name": "Two"}, {"id": 1, "name": "One"}])
        conn.close(), tmp.cleanup()


class Routes(unittest.TestCase):
    def setUp(self):
        self.s, self.v, self.st, self.tmp, self.conn = make(
            {"/api/vod/movies/5/providers/": [rel(1, "mkv"), rel(2, quality="4K")],
             "/api/m3u/accounts/": [{"id": 1, "name": "One", "account_type": "XC"}]})
        app = Starlette(routes=[Route(p, f, methods=m) for p, f, m in sources.ROUTES])
        app.state.sources = self.s
        self.c = TestClient(app)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_get_and_pick(self):
        r = self.c.get("/api/vod/movies/5/sources")
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual([x["account"] for x in d["sources"]], [2, 1])  # play order: mp4 first
        self.assertEqual(d["sources"][0]["quality"], "4K")
        self.assertNotIn("secret", r.text)
        self.assertNotIn("example.invalid", r.text)
        r = self.c.post("/api/vod/movies/5/sources", json={"account": 1})
        self.assertEqual(r.json()["pick"], 1)
        self.assertEqual(self.v.forgot, [5])
        r = self.c.post("/api/vod/movies/5/sources", json={"account": None})
        self.assertIsNone(r.json()["pick"])

    def test_failed(self):
        r = self.c.post("/api/vod/movies/5/sources", json={"failed": 2})
        self.assertTrue(r.json()["left"])
        self.assertTrue(next(x for x in r.json()["sources"] if x["account"] == 2)["failed"])
        r = self.c.post("/api/vod/movies/5/sources", json={"failed": None})  # nothing playing: no-op
        self.assertFalse(r.json()["left"])

    def test_bad(self):
        for body in ({"account": "1"}, {"failed": "x"}, [1]):
            self.assertEqual(self.c.post("/api/vod/movies/5/sources", json=body).status_code, 400)
        self.assertEqual(self.c.post("/api/vod/movies/5/sources", content=b"x" * 400).status_code, 413)

    def test_accounts(self):
        self.assertEqual(self.c.get("/api/vod/providers").json(), {"providers": [{"id": 1, "name": "One"}]})


class SettingsPut(unittest.TestCase):
    def test_order_change_keeps_playing_title(self):
        from zapp import main
        tmp = tempfile.TemporaryDirectory()
        conn = db.connect(Path(tmp.name))
        app = Starlette(routes=[Route("/api/settings", main.settings_get_put, methods=["GET", "PUT"])])
        app.state.settings = Settings(conn)
        app.state.vod = SimpleNamespace(meta={5: ({}, {"account": 1}), 6: ({}, {"account": 1})}, sources={5: SimpleNamespace(mid=5)})
        r = TestClient(app).put("/api/settings", json={"providerOrder": [2, 1]})
        self.assertEqual(r.json()["settings"]["providerOrder"], [2, 1])
        self.assertEqual(list(app.state.vod.meta), [5])
        conn.close()
        tmp.cleanup()


class VodHooks(unittest.TestCase):
    """Vod._meta asks sources.py; the probe cache only counts for the source that plays now."""

    def test_meta_and_cache(self):
        async def go():
            tmp = tempfile.TemporaryDirectory()
            conn = db.connect(Path(tmp.name))
            st = Settings(conn)
            st.put({"providerOrder": [2]})
            dc = FakeDc({"/api/vod/movies/5/": {"id": 5, "uuid": "u5", "name": "A Movie"},
                         "/api/vod/movies/5/providers/": [rel(1), rel(2, "mkv")]})
            v = zvod.Vod(dc, conn, Path(tmp.name) / "vod", 0)
            try:
                s = Sources(dc, st, FakeShows({}), v)
                m, r = await v._meta(5)
                self.assertEqual((r["account"], r["auto"], r["ext"]), (2, 1, "mkv"))
                self.assertTrue(await v._fits(5, {"acct": 2}))
                self.assertFalse(await v._fits(5, {"acct": 1}))
                self.assertFalse(await v._fits(5, {}))  # old entry = auto-best (1), 2 plays now
                await s.set_pick(5, 1)
                self.assertNotIn(5, v.meta)
                self.assertTrue(await v._fits(5, {}))
                src = await v.source(5)
                self.assertIn("m3u_account_id=1", src.base)
            finally:
                await v.close()
                conn.close()
                tmp.cleanup()

        asyncio.run(go())

    def test_probe_falls_back(self):
        async def go():
            tmp = tempfile.TemporaryDirectory()
            conn = db.connect(Path(tmp.name))
            st = Settings(conn)
            dc = FakeDc({"/api/vod/movies/5/": {"id": 5, "uuid": "u5", "name": "A Movie"},
                         "/api/vod/movies/5/providers/": [rel(1), rel(2)]})
            v = zvod.Vod(dc, conn, Path(tmp.name) / "vod", 0)
            tried = []

            async def probe(mid):
                _, r = await v._meta(mid)
                tried.append(r["account"])
                if r["account"] == 1:
                    raise RuntimeError("probe failed")
                return {"id": mid, "acct": r["account"], "auto": "direct"}

            v._probe = probe
            try:
                Sources(dc, st, FakeShows({}), v)
                info = await v.info(5)
                self.assertEqual(tried, [1, 2])
                self.assertEqual(info["acct"], 2)
            finally:
                await v.close()
                conn.close()
                tmp.cleanup()

        asyncio.run(go())

    def test_cache_needs_tracks_and_acct(self):
        """Cached probe: rows without tracks re-probe once; rows without acct count as the auto-best source."""
        async def go():
            tmp = tempfile.TemporaryDirectory()
            conn = db.connect(Path(tmp.name))
            st = Settings(conn)
            dc = FakeDc({"/api/vod/movies/5/": {"id": 5, "uuid": "u5", "name": "A Movie"},
                         "/api/vod/movies/5/providers/": [rel(1), rel(2)]})
            v = zvod.Vod(dc, conn, Path(tmp.name) / "vod", 0)
            probes = []

            async def probe(mid):
                _, r = await v._meta(mid)
                probes.append(r["account"])
                info = {"id": mid, "acct": r["account"], "auto": "direct", "tracks": {"audio": [], "subs": []}}
                conn.execute("INSERT OR REPLACE INTO cache (key, value, fetched) VALUES (?, ?, 0)",
                             (f"vodinfo:{mid}", json.dumps(info)))
                return info

            def put(row):
                conn.execute("INSERT OR REPLACE INTO cache (key, value, fetched) VALUES (?, ?, 0)",
                             ("vodinfo:5", json.dumps(row)))

            v._probe = probe
            try:
                s = Sources(dc, st, FakeShows({}), v)
                put({"id": 5, "acct": 1, "auto": "direct"})  # C2 row, no tracks: probe once
                await v.info(5)
                await v.info(5)
                self.assertEqual(probes, [1])
                put({"id": 5, "auto": "direct", "tracks": {}})  # no acct = auto-best (1): cache hit
                self.assertNotIn("acct", await v.info(5))
                self.assertEqual(probes, [1])
                await s.set_pick(5, 2)  # another source now: the acct-less row does not fit
                self.assertEqual((await v.info(5))["acct"], 2)
                self.assertEqual(probes, [1, 2])
            finally:
                await v.close()
                conn.close()
                tmp.cleanup()

        asyncio.run(go())


class Switching(unittest.TestCase):
    """Switching sources while a probe or the previous stream is still busy (live test: "switch does not
    seem to work sometimes")."""

    def setup(self, eps=None, data=None):
        tmp = tempfile.TemporaryDirectory()
        conn = db.connect(Path(tmp.name))
        st = Settings(conn)
        dc = FakeDc(data or {"/api/vod/movies/5/": {"id": 5, "uuid": "u5", "name": "A Movie"},
                             "/api/vod/movies/5/providers/": [rel(1), rel(2), rel(3)]})
        v = zvod.Vod(dc, conn, Path(tmp.name) / "vod", 0)
        s = Sources(dc, st, FakeShows(eps or {}), v)
        return s, v, conn, tmp

    def test_switch_while_probing(self):
        """A pick during a slow probe: the new source probes at once (not the old probe's result or error),
        and the old probe stopped by the switch marks nothing failed and keeps the pick."""
        async def go():
            s, v, conn, tmp = self.setup()
            gate = asyncio.Event()
            tried = []

            async def probe(mid):
                _, r = await v._meta(mid)
                tried.append(r["account"])
                if r["account"] == 1:
                    await gate.wait()  # slow source, then cut off by the switch
                    raise RuntimeError("probe failed: source stopped")
                return {"id": mid, "acct": r["account"], "auto": "direct", "tracks": {}}

            v._probe = probe
            try:
                old = asyncio.create_task(v.info(5))
                for _ in range(5):
                    await asyncio.sleep(0)
                self.assertEqual(tried, [1])
                await s.set_pick(5, 2)
                new = await asyncio.wait_for(v.info(5), 2)
                self.assertEqual(new["acct"], 2)
                gate.set()
                with self.assertRaises(RuntimeError):
                    await old
                self.assertEqual(s._failed(5), set())  # the switch's own stop is no source failure
                self.assertEqual(s.pick.get(5), 2)
                self.assertEqual(v.meta[5][1]["account"], 2)
                self.assertEqual(tried, [1, 2])
            finally:
                await v.close()
                conn.close()
                tmp.cleanup()

        asyncio.run(go())

    def test_late_failure_report_keeps_new_source(self):
        """The old stream errors after the switch (player reports it): that source is marked, the new
        source's stream and choice stay."""
        async def go():
            s, v, conn, tmp = self.setup()
            try:
                await s.set_pick(5, 2)
                await v._meta(5)
                g = v.gen.get(5, 0)
                self.assertTrue(await s.fallback(5, 1))  # report for the source played before the switch
                self.assertEqual(v.meta[5][1]["account"], 2)
                self.assertEqual(v.gen.get(5, 0), g)  # nothing forgotten
                self.assertEqual(s.pick.get(5), 2)
                # dev132: the hand-picked one playing now failed: no silent switch (the player shows an error)
                self.assertFalse(await s.fallback(5, 2))
                self.assertEqual(v.meta[5][1]["account"], 2)
                self.assertEqual(s.pick.get(5), 2)
                self.assertNotIn(2, s._failed(5))
                await s.set_pick(5, None)  # back to Auto: the user's own move, the source is chosen again
                self.assertNotIn(5, v.meta)
            finally:
                await v.close()
                conn.close()
                tmp.cleanup()

        asyncio.run(go())

    def test_switch_back_uses_cache(self):
        async def go():
            s, v, conn, tmp = self.setup()
            probes = []

            async def probe(mid):
                _, r = await v._meta(mid)
                probes.append(r["account"])
                info = {"id": mid, "acct": r["account"], "auto": "direct", "tracks": {"audio": [], "subs": []}}
                for k in (f"vodinfo:{mid}", f"vodinfo:{mid}@{r['account']}"):
                    conn.execute("INSERT OR REPLACE INTO cache (key, value, fetched) VALUES (?, ?, 0)",
                                 (k, json.dumps(info)))
                return info

            v._probe = probe
            try:
                self.assertEqual((await v.info(5))["acct"], 1)
                await s.set_pick(5, 2)
                self.assertEqual((await v.info(5))["acct"], 2)
                await s.set_pick(5, None)
                self.assertEqual((await v.info(5))["acct"], 1)  # back: cached row of source 1
                await s.set_pick(5, 2)
                self.assertEqual((await v.info(5))["acct"], 2)
                self.assertEqual(probes, [1, 2])
            finally:
                await v.close()
                conn.close()
                tmp.cleanup()

        asyncio.run(go())

    def test_forget_kills_probe(self):
        async def go():
            s, v, conn, tmp = self.setup()
            killed = []
            v.procs[5] = SimpleNamespace(returncode=None, kill=lambda: killed.append(1))
            try:
                await v.forget(5)
                self.assertEqual(killed, [1])
                self.assertNotIn(5, v.procs)
            finally:
                await v.close()
                conn.close()
                tmp.cleanup()

        asyncio.run(go())


class SeriesPick(unittest.TestCase):
    """An episode pick (title page or player) holds for the whole series."""

    def test_pick_holds_for_series(self):
        eps = {7: {"id": 7, "sid": 3, "account": 1, "ext": "mkv"}, 8: {"id": 8, "sid": 3, "account": 1, "ext": "mkv"}}
        data = {
            "/api/vod/series/3/providers/": [{"id": 31, "m3u_account": {"id": 1, "name": "A"}},
                                             {"id": 32, "m3u_account": {"id": 2, "name": "B"}}],
            ("/api/vod/series/3/provider-info/", 32): {"episodes": {"1": [{"id": 7, "container_extension": "mp4"},
                                                                          {"id": 8, "container_extension": "mp4"}]}},
        }
        ep_auto = {"account": 1, "stream_id": None, "ext": "mkv", "exts": ["mkv"]}
        s, v, st, tmp, conn = make(data, eps)
        run = asyncio.run
        v.meta["e8"] = ({}, ep_auto)  # cached choice of another episode: dropped by the pick
        run(s.set_pick("e7", 2))
        self.assertEqual(s.pick, {"s3": 2})
        self.assertNotIn("e8", v.meta)
        self.assertEqual(run(s.choose("e7", None, ep_auto))["account"], 2)
        self.assertEqual(run(s.choose("e8", None, ep_auto))["account"], 2)  # next episode: same provider
        st_ = run(s.state("e8"))
        self.assertEqual(st_["pick"], 2)
        self.assertEqual([(x["account"], x["ext"]) for x in st_["sources"]], [(1, "mkv"), (2, "mp4")])
        run(s.fallback("e7", 2))
        self.assertEqual(s.pick, {"s3": 2})  # one episode failing keeps the series pick
        run(s.set_pick("e8", None))
        self.assertEqual(s.pick, {})
        conn.close(), tmp.cleanup()

    def test_pick_route_for_episode(self):
        eps = {7: {"id": 7, "sid": 3, "account": 1, "ext": "mkv"}}
        data = {"/api/vod/series/3/providers/": [{"id": 31, "m3u_account": {"id": 1, "name": "A"}},
                                                 {"id": 32, "m3u_account": {"id": 2, "name": "B"}}]}
        s, v, st, tmp, conn = make(data, eps)
        app = Starlette(routes=[Route(p, f, methods=m) for p, f, m in sources.ROUTES])
        app.state.sources = s
        c = TestClient(app)
        self.assertEqual(c.post("/api/vod/episodes/7/sources", json={"account": 2}).json()["pick"], 2)
        self.assertEqual(c.get("/api/vod/episodes/7/sources").json()["pick"], 2)
        conn.close(), tmp.cleanup()


if __name__ == "__main__":
    unittest.main()


class Duplicates(unittest.TestCase):
    """A provider can carry a title twice (two categories): one source per account, picks still work."""

    def run_(self, coro):
        return asyncio.run(coro)

    def test_movie_dup_accounts(self):
        data = {"/api/vod/movies/5/providers/": [rel(1, "mkv", stream="a"), rel(1, "mp4", stream="b"),
                                                 rel(2, ""), rel(1, None, stream="c")]}
        s, v, st, tmp, conn = make(data)
        d = self.run_(s.state(5))
        self.assertEqual([(x["account"], x["ext"]) for x in d["sources"]], [(1, "mp4"), (2, "")])
        self.run_(s.set_pick(5, 2))
        out = self.run_(s.choose(5, data["/api/vod/movies/5/providers/"], AUTO))
        self.assertEqual((out["account"], out["ext"]), (2, ""))  # missing ext: still picked
        self.run_(s.set_pick(5, 1))
        out = self.run_(s.choose(5, data["/api/vod/movies/5/providers/"], {**AUTO, "account": 2}))
        self.assertEqual((out["account"], out["stream_id"]), (1, "b"))  # the account's best entry
        conn.close(), tmp.cleanup()

    def test_movie_one_account_twice_is_one_source(self):
        data = {"/api/vod/movies/6/providers/": [rel(1, "mkv"), rel(1, "mp4")]}
        s, v, st, tmp, conn = make(data)
        self.assertEqual(len(self.run_(s.state(6))["sources"]), 1)
        self.assertFalse(self.run_(s.fallback(6, 1)))  # nothing else to try
        conn.close(), tmp.cleanup()

    def test_episode_dup_series_relations(self):
        eps = {7: {"id": 7, "sid": 3, "account": 1, "ext": "mkv"}}
        data = {
            "/api/vod/series/3/providers/": [{"id": 31, "m3u_account": {"id": 1, "name": "A"}},
                                             {"id": 34, "m3u_account": {"id": 1, "name": "A"}},
                                             {"id": 32, "m3u_account": {"id": 2, "name": "B"}},
                                             {"id": 35, "m3u_account": {"id": 1, "name": "A"}}],
            ("/api/vod/series/3/provider-info/", 32): {"episodes": {"1": [{"id": 7}]}},  # no ext
        }
        s, v, st, tmp, conn = make(data, eps)
        app = Starlette(routes=[Route(p, f, methods=m) for p, f, m in sources.ROUTES])
        app.state.sources = s
        c = TestClient(app)
        d = c.get("/api/vod/episodes/7/sources").json()
        self.assertEqual([x["account"] for x in d["sources"]], [1, 2])
        r = c.post("/api/vod/episodes/7/sources", json={"account": 2})
        self.assertEqual((r.status_code, r.json()["pick"]), (200, 2))
        self.assertEqual(s.pick, {"s3": 2})  # held for the series
        ep_auto = {"account": 1, "stream_id": None, "ext": "mkv", "exts": ["mkv"]}
        out = self.run_(s.choose("e7", None, ep_auto))
        self.assertEqual((out["account"], out["ext"]), (2, ""))
        r = c.post("/api/vod/episodes/7/sources", json={"account": None})
        self.assertIsNone(r.json()["pick"])
        conn.close(), tmp.cleanup()

    def test_pick_of_unknown_account_plays_auto(self):
        data = {"/api/vod/movies/5/providers/": [rel(1), rel(2, "mkv")]}
        s, v, st, tmp, conn = make(data)
        self.run_(s.set_pick(5, 99))
        out = self.run_(s.choose(5, data["/api/vod/movies/5/providers/"], AUTO))
        self.assertEqual(out["account"], 1)
        conn.close(), tmp.cleanup()
