"""Android TV launcher rows + external player links (tvrows.py, 0.6-dev53): device only, rows per PROFILE (TVs on
the same profile get the same rows), kid filtering (rating cap + allowed groups), ETag, signed link expiry /
tamper / wrong title / revoked / kid rules on mint and on use. No network."""
import time
import unittest
from types import SimpleNamespace

from starlette.testclient import TestClient

from zapp import main, tvrows

import test_kids as tk

CARDS = [
    {"kind": "movie", "id": 1, "name": "Toon Movie", "pos": 600, "dur": 5400, "updated": 300,
     "backdrop": "/api/vod/image/backdrop/a.jpg", "poster": "/api/vod/poster/5"},
    {"kind": "movie", "id": 2, "name": "Grown Movie", "pos": 60, "dur": 6000, "updated": 200,
     "poster": "/api/vod/poster/6"},
    {"kind": "episode", "id": 70, "sid": 8, "name": "Toon Show", "sub": "S1E2 · The Cave", "pos": 0, "dur": 1300,
     "next": True, "updated": 100},
    {"kind": "episode", "id": 71, "sid": 9, "name": "Grown Show", "sub": "S3E4", "pos": 10, "dur": 3000,
     "updated": 50},
]


class Rows(unittest.TestCase):
    KEYS = tk.Routes.KEYS
    add = tk.Routes.add

    def setUp(self):
        tk.Routes.setUp(self)
        st = main._inner.state
        self.asked = []

        async def resume_list(pid=1):
            self.asked.append(pid)
            return [dict(c) for c in CARDS] if pid == 1 else [dict(CARDS[0])]

        st.playback = SimpleNamespace(_changed=lambda: None, resume_list=resume_list,
                                      resume_of=lambda kind, i, pid=1: {"pos": 600, "dur": 5400} if i == 1 else None)

        async def aallowed(kind, cap):
            return frozenset({1}) if kind == "movie" else frozenset({8})

        st.certs = SimpleNamespace(gen=1, wake=lambda: None, aallowed=aallowed)

        async def episode(eid):
            return None

        st.shows = SimpleNamespace(eps={70: {"sid": 8, "sname": "Toon Show", "s": 1, "n": 2, "name": "The Cave"},
                                        71: {"sid": 9, "sname": "Grown Show", "s": 3, "n": 4, "name": ""}},
                                   episode=episode)
        self.conn.execute("CREATE TABLE IF NOT EXISTS movies (id INTEGER PRIMARY KEY, name TEXT, year INTEGER)")
        self.conn.execute("INSERT INTO movies (id, name, year) VALUES (1, 'Toon Movie', 2001), (2, 'Grown Movie', NULL)")
        for cid in (1, 3):
            self.c.put(f"/api/favourites/{cid}")  # default profile: both channels
        self.loose = TestClient(main.app, raise_server_exceptions=False)  # play routes hit missing vod state

    def tearDown(self):
        for x in ("certs", "shows"):
            if hasattr(main._inner.state, x):
                delattr(main._inner.state, x)
        tvrows._active.clear()
        tk.Routes.tearDown(self)

    def tv(self, profile=1, name="TV"):
        code, poll = self.dv.start()
        r = self.c.post("/api/device/pair/approve", json={"code": code, "name": name, "profile": profile})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["device"]["id"], {"Authorization": f"Bearer {self.dv.poll(poll)[1]}"}

    def kid_on(self):
        r = self.c.put(f"/api/profiles/kid/{self.kid}", json={"kid": True, "groups": [20], "mcap": "PG", "tcap": "TV-Y7"})
        self.assertEqual(r.status_code, 200, r.text)

    def test_device_only(self):
        self.assertEqual(self.c.get("/api/tv/rows").json()["code"], "device")
        self.assertEqual(self.c.post("/api/tv/handoff", json={"kind": "movie", "id": 1}).json()["code"], "device")
        self.assertEqual(self.c.get("/api/tv/rows", headers={"Authorization": "Bearer nope"}).status_code, 401)

    def test_rows_main_profile_shared(self):
        _, a = self.tv(name="onn")
        _, b = self.tv(name="Sony")
        ra, rb = self.c.get("/api/tv/rows", headers=a), self.c.get("/api/tv/rows", headers=b)
        self.assertEqual(ra.content, rb.content)  # same profile = same rows, never per device
        d = ra.json()
        self.assertEqual((d["p"], d["kid"]), (1, False))
        self.assertEqual([(w["k"], w["id"]) for w in d["watch"]], [("movie", 1), ("movie", 2), ("episode", 70), ("episode", 71)])
        w0, w2 = d["watch"][0], d["watch"][2]
        self.assertEqual((w0["img"], w0["ar"], w0["pos"], w0["dur"], w0["u"]), ("/api/vod/image/card/a.jpg", 0, 600, 5400, 300))
        self.assertEqual(d["watch"][1]["ar"], 1)
        self.assertEqual((w2["s"], w2["e"], w2["sub"], w2["next"], w2["sid"]), (1, 2, "The Cave", 1, 8))
        self.assertNotIn("sub", d["watch"][3])
        self.assertEqual([(f["id"], f["n"], f["num"]) for f in d["fav"]], [(1, "News 1", 1), (3, "Toons", 3)])
        tag = ra.headers["etag"]
        r = self.c.get("/api/tv/rows", headers={**a, "If-None-Match": tag})
        self.assertEqual((r.status_code, r.content), (304, b""))
        self.assertLess(len(ra.content), 1500)

    def test_rows_kid_filtered(self):
        self.kid_on()
        did, h = self.tv(self.kid)
        d = self.c.get("/api/tv/rows", headers=h).json()
        self.assertEqual((d["p"], d["kid"]), (self.kid, True))
        self.assertEqual([(w["k"], w["id"]) for w in d["watch"]], [("movie", 1)])  # resume list of the kid
        self.assertEqual(d["fav"], [])  # kid has no favourites of its own
        self.conn.execute("INSERT INTO favourites (profile_id, channel_id, pos) VALUES (?, 1, 0), (?, 3, 1)",
                          (self.kid, self.kid))
        d = self.c.get("/api/tv/rows", headers=h).json()
        self.assertEqual([f["id"] for f in d["fav"]], [3])  # channel 1 is outside the kid's groups
        # same kid filter on main-profile style data: the full card list through the judge
        st = main._inner.state

        async def all_cards(pid=1):
            return [dict(c) for c in CARDS]

        st.playback.resume_list = all_cards
        d = self.c.get("/api/tv/rows", headers=h).json()
        self.assertEqual([(w["k"], w["id"]) for w in d["watch"]], [("movie", 1), ("episode", 70)])
        # kid without VOD caps: no Watch Next items at all
        self.c.put(f"/api/profiles/kid/{self.kid}", json={"mcap": None, "tcap": None})
        self.assertEqual(self.c.get("/api/tv/rows", headers=h).json()["watch"], [])

    def test_profile_switch_changes_rows(self):
        self.kid_on()
        did, h = self.tv()
        self.assertEqual(self.c.get("/api/tv/rows", headers=h).json()["p"], 1)
        self.dv.set_profile(did, self.kid)
        d = self.c.get("/api/tv/rows", headers=h).json()
        self.assertEqual((d["p"], d["kid"]), (self.kid, True))  # APK clears all rows when p changes

    def test_handoff_and_signed_link(self):
        did, h = self.tv()
        r = self.c.post("/api/tv/handoff", headers=h, json={"kind": "movie", "id": 1})
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertEqual((d["title"], d["pos"], d["ttl"]), ("Toon Movie (2001)", 600, tvrows.TTL))
        self.assertTrue(d["path"].startswith("/api/vod/movies/1/play?mode=direct&st="))
        tok = h["Authorization"][7:]
        self.assertNotIn(tok, d["path"])  # the device token never goes into the link
        ok = self.loose.get(d["path"])
        self.assertNotIn(ok.status_code, (401, 403))  # accepted (the fake app has no vod: 500)
        st = d["path"].split("st=")[1]
        bad = st[:-1] + ("A" if st[-1] != "A" else "B")
        for p in (f"/api/vod/movies/1/play?mode=direct&st={bad}",  # tampered
                  f"/api/vod/movies/2/play?mode=direct&st={st}",  # other title
                  f"/api/vod/episodes/1/play?mode=direct&st={st}"):  # other kind
            self.assertIn(self.loose.get(p).status_code, (401, 404), p)
        self.assertEqual(self.loose.get(f"/api/vod/movies/1/play?mode=remux&st={st}").status_code, 401)  # direct only
        e = self.c.post("/api/tv/handoff", headers=h, json={"kind": "episode", "id": 70}).json()
        self.assertEqual(e["title"], "Toon Show S1E2 · The Cave")
        for bad in ({"kind": "series", "id": 8}, {"kind": "movie", "id": "1"}, {"kind": "movie", "id": 99}):
            self.assertIn(self.c.post("/api/tv/handoff", headers=h, json=bad).status_code, (400, 404))
        # revoked device: the link dies at once
        self.dv.revoke(did)
        self.assertEqual(self.loose.get(d["path"]).status_code, 401)

    def test_expiry_and_sliding(self):
        now = 1_000_000.0
        st = tvrows.mint(5, "movie", 1, now)
        path = "/api/vod/movies/1/play"
        alive = lambda d: d == 5  # noqa: E731
        self.assertIsNone(tvrows.check(st, path, lambda d: False, now))  # unknown / revoked device
        self.assertIsNone(tvrows.check(st, path, alive, now + tvrows.TTL + 1))  # never started: expired
        st2 = tvrows.mint(5, "movie", 1, now)
        self.assertEqual(tvrows.check(st2, path, alive, now + 10), 5)  # started in the window
        t = now + 10
        for _ in range(5):  # keeps working while the player reads
            t += tvrows.IDLE - 60
            self.assertEqual(tvrows.check(st2, path, alive, t), 5)
        self.assertIsNone(tvrows.check(st2, path, alive, t + tvrows.IDLE + 1))  # idle too long
        st3 = tvrows.mint(5, "movie", 1, now)
        t = now + 1
        while t < now + tvrows.MAX_LIFE - tvrows.IDLE:
            self.assertEqual(tvrows.check(st3, path, alive, t), 5)
            t += tvrows.IDLE / 2
        self.assertIsNone(tvrows.check(st3, path, alive, now + tvrows.MAX_LIFE + 10))  # hard end
        self.assertIsNone(tvrows.check("x" * 200, path, alive, now))
        self.assertIsNone(tvrows.check("5.m1.1.short", path, alive, now))

    def test_kid_rules_on_mint_and_use(self):
        self.kid_on()
        did, h = self.tv()
        grown = self.c.post("/api/tv/handoff", headers=h, json={"kind": "movie", "id": 2}).json()["path"]
        self.dv.set_profile(did, self.kid)  # TV moved to the kid profile after the mint
        self.assertEqual(self.loose.get(grown).status_code, 403)  # runs as the device's current profile
        self.assertEqual(self.c.post("/api/tv/handoff", headers=h, json={"kind": "movie", "id": 2}).json()["code"], "kid")
        self.assertEqual(self.c.post("/api/tv/handoff", headers=h, json={"kind": "episode", "id": 71}).json()["code"], "kid")
        r = self.c.post("/api/tv/handoff", headers=h, json={"kind": "movie", "id": 1})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(self.loose.get(r.json()["path"]).status_code, (401, 403))
        self.assertEqual(self.c.post("/api/tv/handoff", headers=h, json={"kind": "episode", "id": 70}).status_code, 200)

    def test_kid_403_vod_sources_and_handoff(self):
        """dev105: a kid profile gets 403 on POST /api/vod/<movies|episodes>/<id>/sources and /api/tv/handoff for
        titles outside its caps; kid-allowed titles keep working; no ratings memo = no title at all."""
        self.kid_on()
        st = main._inner.state
        picks = []

        async def state(key):
            return {"sources": [], "current": None, "pick": None}

        async def set_pick(key, a):
            picks.append((key, a))

        st.sources = SimpleNamespace(state=state, set_pick=set_pick)
        h = {"X-Zapp-Profile": str(self.kid)}
        try:
            for p in ("/api/vod/movies/2/sources", "/api/vod/episodes/71/sources"):
                self.assertEqual(self.c.post(p, headers=h, json={"account": 5}).status_code, 403, p)
            self.assertEqual(picks, [])
            for p, k in (("/api/vod/movies/1/sources", 1), ("/api/vod/episodes/70/sources", "e70")):
                self.assertEqual(self.c.post(p, headers=h, json={"account": None}).status_code, 200, p)
            self.assertEqual(self.c.post("/api/vod/movies/2/sources", json={"account": 5}).status_code, 200)  # main
            _, th = self.tv(self.kid)
            self.assertEqual(self.c.post("/api/tv/handoff", headers=th, json={"kind": "movie", "id": 2}).status_code, 403)
            self.assertEqual(self.c.post("/api/tv/handoff", headers=th, json={"kind": "movie", "id": 1}).status_code, 200)
            del st.certs
            self.assertEqual(self.c.post("/api/vod/movies/1/sources", headers=h, json={}).status_code, 403)
            self.assertEqual(self.c.post("/api/tv/handoff", headers=th, json={"kind": "movie", "id": 1}).status_code, 403)
        finally:
            if hasattr(st, "sources"):
                del st.sources

    def test_log_filter_drops_links(self):
        rec = SimpleNamespace(args=("1.2.3.4", "GET", "/api/vod/movies/1/play?mode=direct&st=1.m1.2.x", "1.1", 200))
        self.assertFalse(main._NoLiveAccess().filter(rec))

    def test_rows_cost(self):
        _, h = self.tv()
        self.c.get("/api/tv/rows", headers=h)
        t = time.perf_counter()
        for _ in range(50):
            self.c.get("/api/tv/rows", headers=h)
        self.ms = (time.perf_counter() - t) / 50 * 1000
        print(f"\n/api/tv/rows via TestClient: {self.ms:.2f} ms per call")
        self.assertLess(self.ms, 50)
        import asyncio

        async def bench():
            st = main._inner.state
            t = time.perf_counter()
            for _ in range(500):
                await tvrows.build(st, 1)
            return (time.perf_counter() - t) / 500 * 1000

        print(f"tvrows.build: {asyncio.run(bench()):.3f} ms per call")


if __name__ == "__main__":
    unittest.main()
