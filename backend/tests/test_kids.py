"""Kid profiles + household PIN + Settings lock (kids.py): hash / verify, PIN parsing, backoff, server-side
refusals for a kid profile, live group filter, switch out with the PIN (web session lock + TV device), Settings
lock, profile delete cleanup, PIN reset env. No network."""
import asyncio
import os
import unittest
from types import SimpleNamespace

from starlette.exceptions import HTTPException

from zapp import kids, main
from zapp.hidden import Hidden
from zapp.kids import Kids, clean_pin, hash_pin, verify_pin

from test_auth import login_on
import test_profiles as tp

PIN = "UUDDLR"  # test-only
DATA = {"channels": [{"id": 1, "group_id": 10, "name": "News 1", "number": 1},
                     {"id": 3, "group_id": 20, "name": "Toons", "number": 3}],
        "groups": [{"id": 10, "name": "News"}, {"id": 20, "name": "Kids"}]}


class Pure(unittest.TestCase):
    def test_hash_verify(self):
        h = hash_pin(PIN)
        self.assertNotIn(PIN, h)
        self.assertTrue(h.startswith("scrypt$"))
        self.assertTrue(verify_pin(PIN, h))
        self.assertFalse(verify_pin("UUDDLL", h))
        self.assertNotEqual(h, hash_pin(PIN))  # salted
        for bad in ("", "x$y", "md5$1$1$1$00$00", "scrypt$a$b$c$zz$00"):
            self.assertFalse(verify_pin(PIN, bad))

    def test_clean_pin(self):
        self.assertEqual(clean_pin("udlr"), "UDLR")
        self.assertEqual(clean_pin(["U", "D", "L", "R", "U"]), "UDLRU")
        self.assertEqual(clean_pin("UDLRUD"), "UDLRUD")  # 6: the longest
        for bad in ("UDL", "UDLRUDL", "UDLRUDLRU", "1234", "UDLX", None, 1234, ["UD", 1]):
            self.assertIsNone(clean_pin(bad), bad)

    def test_refuse_rules(self):
        k = Kids.__new__(Kids)
        k.cfg, k.allow, k.ranks = {}, {}, {}
        k._put(2, {"groups": [20], "mcap": None, "tcap": None})
        k._put(3, {"groups": [], "mcap": "PG", "tcap": None})
        k._put(4, {"groups": [], "mcap": None, "tcap": "TV-Y7"})
        self.assertEqual((k.ranks[3], k.ranks[4]), ((2, 0), (0, 2)))
        r = k.refuse
        self.assertFalse(r(1, "/api/settings/action/x", "POST"))  # normal profile: never
        for p, m in (("/api/settings", "PUT"), ("/api/settings/action/clear-history", "POST"), ("/api/stats", "GET"),
                     ("/api/dashboard/layout", "GET"), ("/api/state/export", "GET"),
                     ("/api/devices", "GET"), ("/api/device/pair/approve", "POST"), ("/api/profiles", "POST"),
                     ("/api/profiles/2", "PUT"), ("/api/profiles/pin", "PUT"), ("/api/profiles/kid/2", "PUT"),
                     ("/api/vod/movies", "GET"), ("/api/history", "GET"), ("/api/sync", "POST"),
                     ("/api/auth/sessions", "DELETE"), ("/api/hidden/group/1", "PUT")):
            self.assertTrue(r(2, p, m), (p, m))
        for p, m in (("/api/settings", "GET"), ("/api/profiles", "GET"), ("/api/profiles/switch", "POST"),
                     ("/api/profiles/pin/check", "POST"), ("/api/channels", "GET"), ("/api/live/3/index.m3u8", "GET"),
                     ("/api/favourites/3", "PUT"), ("/api/vod/src/abc", "GET"), ("/api/playback", "GET"), ("/api/auth/logout", "POST")):
            self.assertFalse(r(2, p, m), (p, m))
        self.assertFalse(r(3, "/api/vod/movies", "GET"))  # movie cap set
        self.assertFalse(r(3, "/api/vod/movies/5/play", "GET"))
        self.assertFalse(r(3, "/api/vod/shelf", "GET"))
        self.assertTrue(r(3, "/api/vod/series", "GET"))  # no series cap
        self.assertTrue(r(3, "/api/vod/episodes/7/play", "GET"))
        self.assertFalse(r(4, "/api/vod/episodes/7/play", "GET"))
        self.assertTrue(r(4, "/api/vod/movies/5/details", "GET"))
        self.assertTrue(r(3, "/api/stats", "GET"))

    def test_hidden_allow(self):
        k = SimpleNamespace(allow={2: frozenset({20}), 4: frozenset()})
        h = Hidden.__new__(Hidden)
        h.cache, h.memo, h.kids = {1: (frozenset(), frozenset()), 2: (frozenset(), frozenset()),
                                   4: (frozenset(), frozenset())}, {}, k
        self.assertIs(h.view(DATA, 1), DATA)
        v = h.view(DATA, 2)
        self.assertEqual(([c["id"] for c in v["channels"]], [g["id"] for g in v["groups"]]), ([3], [20]))
        self.assertIs(h.view(DATA, 2), v)  # memo
        k.allow[2] = frozenset({10, 20})
        self.assertEqual(len(h.view(DATA, 2)["channels"]), 2)  # new allow set: rebuilt
        self.assertEqual(h.view(DATA, 4)["channels"], [])  # empty list: no live


class Backoff(unittest.TestCase):
    def test_wrong_tries_wait(self):
        import sqlite3

        c = sqlite3.connect(":memory:")
        c.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        k = Kids(c)
        self.assertEqual(asyncio.run(k.check("a", "UUUU")), (True, 0))  # no PIN set: free
        k.pin = hash_pin(PIN)
        for _ in range(4):
            self.assertEqual(asyncio.run(k.check("a", "LLLL")), (False, 0))
        ok, w = asyncio.run(k.check("a", "LLLL"))  # 5th: waits start
        self.assertFalse(ok)
        self.assertGreater(w, 0)
        self.assertEqual(asyncio.run(k.check("a", PIN))[0], False)  # right PIN refused while waiting
        self.assertEqual(asyncio.run(k.check("b", PIN)), (True, 0))  # another client still in
        for _ in range(5):
            asyncio.run(k.check("c", "garbage"))  # malformed counts too; global reaches 10
        self.assertGreater(k.wait("d"), 0)  # global limiter: everyone waits
        c.close()


class Routes(unittest.TestCase):
    KEYS = tp.Api.KEYS
    add = tp.Api.add

    def setUp(self):
        tp.Api.setUp(self)
        st = main._inner.state
        by_id = {c["id"]: c for c in DATA["channels"]}

        async def get():
            return DATA

        async def find(cid):
            return by_id.get(cid)

        st.channels = SimpleNamespace(get=get, find=find, data=DATA)
        st.hidden = Hidden(self.conn)
        st.kids = st.hidden.kids = self.k = Kids(self.conn)
        self.kid = self.add("Kid")["id"]

    def tearDown(self):
        for x in ("channels", "hidden", "kids"):
            if hasattr(main._inner.state, x):
                delattr(main._inner.state, x)
        tp.Api.tearDown(self)

    def setup_kid(self, **kw):
        self.assertEqual(self.c.put("/api/profiles/pin", json={"pin": PIN}).status_code, 200)
        r = self.c.put(f"/api/profiles/kid/{self.kid}", json={"kid": True, "groups": [20], **kw})
        self.assertEqual(r.status_code, 200, r.text)

    def test_pin_and_kid_rules(self):
        self.assertEqual(self.c.put("/api/profiles/pin", json={"pin": "123"}).status_code, 400)
        self.setup_kid()
        raw = repr(self.conn.execute("SELECT * FROM meta").fetchall())
        self.assertNotIn(PIN, raw)
        self.assertEqual(self.c.put("/api/profiles/kid/1", json={"kid": True}).status_code, 400)  # default
        self.assertEqual(self.c.put("/api/profiles/kid/99", json={"kid": True}).status_code, 404)
        self.assertEqual(self.c.put(f"/api/profiles/kid/{self.kid}", json={"groups": ["x"]}).status_code, 400)
        for bad in ({"mcap": "TV-PG"}, {"tcap": "PG"}, {"mcap": "X"}, {"mcap": 3}):
            self.assertEqual(self.c.put(f"/api/profiles/kid/{self.kid}", json=bad).status_code, 400, bad)
        r = self.c.put(f"/api/profiles/kid/{self.kid}", json={"mcap": "pg-13", "tcap": "TV-Y7"})
        self.assertEqual(r.json()["kid"], {"groups": [20], "mcap": "PG-13", "tcap": "TV-Y7"})
        self.assertEqual(self.k.ranks[self.kid], (3, 2))
        self.c.put(f"/api/profiles/kid/{self.kid}", json={"mcap": None, "tcap": None})
        self.assertEqual(self.c.put("/api/profiles/pin", json={"pin": "LLLLLLL", "old": PIN}).status_code, 400)  # 7
        # change needs the old PIN
        self.assertEqual(self.c.put("/api/profiles/pin", json={"pin": "LLLL"}).status_code, 403)
        self.assertEqual(self.c.put("/api/profiles/pin", json={"pin": "LLLL", "old": PIN}).status_code, 200)
        d = self.c.get("/api/profiles").json()
        self.assertEqual((d["pin"], d["slock"], d["kids"][str(self.kid)]), (True, False, {"groups": [20], "mcap": None, "tcap": None}))
        self.assertEqual(Kids(self.conn).cfg[self.kid]["groups"], [20])  # stored

    def test_kid_without_pin(self):
        """dev51: the PIN is optional. A kid profile works with no PIN (same limits); leaving it is free."""
        r = self.c.put(f"/api/profiles/kid/{self.kid}", json={"kid": True, "groups": [20]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(self.k.pin)
        h = {"X-Zapp-Profile": str(self.kid)}
        self.assertEqual([c["id"] for c in self.c.get("/api/channels", headers=h).json()["channels"]], [3])
        for m, p in (("PUT", "/api/settings"), ("GET", "/api/stats"), ("GET", "/api/vod/movies")):
            self.assertEqual(self.c.request(m, p, headers=h, json={}).status_code, 403, p)
        d = self.c.get("/api/profiles", headers=h).json()
        self.assertEqual((d["pin"], d["kids"][str(self.kid)]["groups"]), (False, [20]))
        self.assertEqual(self.c.put("/api/profiles/slock", json={"on": True}).json()["code"], "no_pin")  # lock needs one
        # web: the session locks on entry, and leaving needs no PIN
        a = login_on(self.c, self.conn)
        sid = next(iter(a.meta))
        self.c.cookies.set("zapp_p", str(self.kid))
        self.assertEqual(self.c.get("/api/profiles").json()["lock"], self.kid)
        self.assertEqual(self.c.post("/api/profiles/switch", json={"id": 1}).status_code, 200)
        self.c.cookies.set("zapp_p", "1")
        self.assertEqual((self.c.get("/api/profiles").json()["active"], self.k.locks), (1, {}))
        # a PIN set later: an already locked session now needs it to leave
        self.c.cookies.set("zapp_p", str(self.kid))
        self.assertEqual(self.c.get("/api/profiles").json()["lock"], self.kid)
        self.k.unlock(sid)
        self.c.cookies.set("zapp_p", "1")
        self.assertEqual(self.c.put("/api/profiles/pin", json={"pin": PIN}).status_code, 200)
        self.k.locks[sid] = self.kid
        self.assertEqual(self.c.post("/api/profiles/switch", json={"id": 1}).json()["code"], "bad_pin")
        self.assertEqual(self.c.post("/api/profiles/switch", json={"id": 1, "pin": PIN}).status_code, 200)

    def test_device_kid_without_pin(self):
        r = self.c.put(f"/api/profiles/kid/{self.kid}", json={"kid": True, "groups": [20]})
        self.assertEqual(r.status_code, 200, r.text)
        code, poll = self.dv.start()
        r = self.c.post("/api/device/pair/approve", json={"code": code, "name": "TV", "profile": self.kid})
        did = r.json()["device"]["id"]
        h = {"Authorization": f"Bearer {self.dv.poll(poll)[1]}"}
        self.assertEqual(self.c.get("/api/profiles", headers=h).json()["lock"], self.kid)
        self.assertEqual(self.c.get("/api/stats", headers=h).status_code, 403)
        self.assertEqual(self.c.post("/api/profiles/switch", headers=h, json={"id": 1}).status_code, 200)
        self.assertEqual(self.dv.profile_of(did), 1)

    def test_pin_clear_with_kids(self):
        """dev51: clearing the PIN while kid profiles exist is allowed; the Settings lock goes off with it."""
        self.setup_kid()
        self.assertEqual(self.c.put("/api/profiles/slock", json={"on": True}).status_code, 200)
        self.assertEqual(self.c.request("DELETE", "/api/profiles/pin", json={"old": "LLLL"}).status_code, 403)
        r = self.c.request("DELETE", "/api/profiles/pin", json={"old": PIN})
        self.assertEqual(r.status_code, 200, r.text)
        d = self.c.get("/api/profiles").json()
        self.assertEqual((d["pin"], d["slock"], d["kids"][str(self.kid)]["groups"]), (False, False, [20]))
        self.assertEqual((self.k.pin, self.k.slock), (None, False))
        left = {k for (k,) in self.conn.execute("SELECT key FROM meta WHERE key LIKE 'kid.%'")}
        self.assertEqual(left, {kids.K_CFG + str(self.kid)})
        k2 = Kids(self.conn)  # after a restart too
        self.assertEqual((k2.pin, k2.slock, self.kid in k2.cfg), (None, False, True))
        self.assertTrue(k2.pass_ok(("s", 1)))
        h = {"X-Zapp-Profile": str(self.kid)}
        self.assertEqual(self.c.get("/api/stats", headers=h).status_code, 403)  # limits still hold

    def test_kid_server_side_refusals(self):
        self.setup_kid()
        h = {"X-Zapp-Profile": str(self.kid)}
        d = self.c.get("/api/channels", headers=h).json()
        self.assertEqual([c["id"] for c in d["channels"]], [3])
        self.assertEqual(len(self.c.get("/api/channels").json()["channels"]), 2)  # default: all
        self.assertEqual(self.c.get("/api/profiles", headers=h).json()["lock"], self.kid)
        for m, p in (("GET", "/api/vod/movies"), ("GET", "/api/history"), ("PUT", "/api/settings"),
                     ("GET", "/api/stats"), ("POST", "/api/profiles"), ("GET", "/api/devices"),
                     ("POST", "/api/device/pair/approve"), ("PUT", f"/api/profiles/kid/{self.kid}"),
                     ("GET", "/api/live/1/index.m3u8")):
            r = self.c.request(m, p, headers=h, json={})
            self.assertEqual(r.status_code, 403, (m, p))
        self.assertEqual(self.c.get("/api/vod/movies", headers=h).json()["code"], "kid")
        self.assertEqual(self.c.get("/api/settings", headers=h).status_code, 200)  # player prefs
        # allowed channel passes the group check
        req = SimpleNamespace(app=main._inner, path_params={"cid": 3}, scope={"state": {"profile": self.kid}})
        self.assertEqual(asyncio.run(main._channel(req))["id"], 3)
        req.path_params = {"cid": 1}
        with self.assertRaises(HTTPException) as e:
            asyncio.run(main._channel(req))
        self.assertEqual(e.exception.status_code, 403)

    def test_kid_scope_own_profile_only(self):
        self.setup_kid()
        from zapp import profiles

        req = SimpleNamespace(app=main._inner, query_params={"profile": "all"}, scope={"state": {"profile": self.kid}})
        self.assertEqual(profiles.scope_param(req), self.kid)
        req.query_params = {"profile": "1"}
        self.assertEqual(profiles.scope_param(req), self.kid)
        req.scope = {"state": {"profile": 1}}
        self.assertEqual(profiles.scope_param(req), 1)
        req.query_params = {"profile": "all"}
        self.assertEqual(profiles.scope_param(req), "all")

    def test_device_switch_needs_pin(self):
        self.setup_kid()
        code, poll = self.dv.start()
        r = self.c.post("/api/device/pair/approve", json={"code": code, "name": "TV", "profile": self.kid})
        did = r.json()["device"]["id"]
        h = {"Authorization": f"Bearer {self.dv.poll(poll)[1]}"}
        d = self.c.get("/api/profiles", headers=h).json()
        self.assertEqual((d["active"], d["lock"], len(d["profiles"])), (self.kid, self.kid, 2))
        self.assertEqual(self.c.get("/api/vod/movies", headers=h).status_code, 403)
        r = self.c.post("/api/profiles/switch", headers=h, json={"id": 1})
        self.assertEqual(r.json()["code"], "bad_pin")
        # admin routes are web only (a device token skips the admin gate)
        r = self.c.post("/api/profiles/switch", headers=h, json={"id": self.kid})  # same profile: no-op
        self.assertEqual(r.status_code, 200)
        self.dv.set_profile(did, 1)
        for m, p, b in (("PUT", f"/api/profiles/kid/{self.kid}", {"kid": False}), ("PUT", "/api/profiles/slock", {"on": False}),
                        ("PUT", "/api/profiles/pin", {"pin": "LLLL", "old": PIN})):
            self.assertEqual(self.c.request(m, p, headers=h, json=b).status_code, 403, p)
        self.assertIn(self.kid, self.k.cfg)
        self.dv.set_profile(did, self.kid)
        self.assertEqual(self.c.post("/api/profiles/switch", headers=h, json={"id": 1, "pin": "LLLL"}).status_code, 403)
        r = self.c.post("/api/profiles/switch", headers=h, json={"id": 1, "pin": list(PIN)})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.dv.profile_of(did), 1)
        self.assertEqual(self.c.get("/api/profiles", headers=h).json()["lock"], None)
        # into the kid profile: free
        self.assertEqual(self.c.post("/api/profiles/switch", headers=h, json={"id": self.kid}).status_code, 200)
        self.assertEqual(self.dv.profile_of(did), self.kid)
        self.assertEqual(self.c.post("/api/profiles/switch", headers=h, json={"id": 42}).status_code, 404)

    def test_web_session_lock_and_settings_lock(self):
        self.setup_kid()
        self.assertEqual(self.c.put("/api/profiles/slock", json={"on": True}).status_code, 200)
        a = login_on(self.c, self.conn)
        sid = next(iter(a.meta))
        # Settings lock: admin write needs a fresh PIN check
        self.k.passed.clear()
        r = self.c.put("/api/settings", json={})
        self.assertEqual((r.status_code, r.json()["code"]), (403, "pin"))
        self.assertEqual(self.c.post("/api/profiles/pin/check", json={"pin": "LLLL"}).status_code, 403)
        self.assertEqual(self.c.post("/api/profiles/pin/check", json={"pin": PIN}).status_code, 200)
        self.assertNotEqual(self.c.put("/api/settings", json={}).status_code, 403)
        # enter the kid profile: the session locks, a cookie / header change does not leave it
        self.c.cookies.set("zapp_p", str(self.kid))
        self.assertEqual(self.c.get("/api/profiles").json()["active"], self.kid)
        self.assertEqual(self.k.locks, {sid: self.kid})
        self.c.cookies.set("zapp_p", "1")
        d = self.c.get("/api/profiles", headers={"X-Zapp-Profile": "1"}).json()
        self.assertEqual((d["active"], d["lock"]), (self.kid, self.kid))
        self.assertEqual(self.c.get("/api/stats").status_code, 403)
        self.assertEqual(Kids(self.conn).locks, {sid: self.kid})  # survives a restart
        r = self.c.post("/api/profiles/switch", json={"id": 1, "pin": PIN})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.c.get("/api/profiles").json()["active"], 1)
        self.assertEqual(self.k.locks, {})

    def test_delete_cleans_kid_rows(self):
        self.setup_kid()
        self.k.locks[7] = self.kid
        self.k._set(kids.K_LOCK + "7", str(self.kid))
        self.assertEqual(self.c.delete(f"/api/profiles/{self.kid}").status_code, 200)
        left = self.conn.execute("SELECT key FROM meta WHERE key LIKE 'kid.%'").fetchall()
        self.assertEqual(left, [("kid.pin",)])
        self.assertEqual((self.k.cfg, self.k.locks), ({}, {}))
        self.assertIsNone(self.k.allow.get(self.kid))

    def test_pin_reset_env(self):
        self.setup_kid()
        os.environ["ZAPP_PIN_RESET"] = "1"
        try:
            k = Kids(self.conn)
        finally:
            del os.environ["ZAPP_PIN_RESET"]
        self.assertIsNone(k.pin)
        self.assertIn(self.kid, k.cfg)  # kid profiles stay; leaving is free with no PIN
        self.assertEqual(asyncio.run(k.check("x", None)), (True, 0))


if __name__ == "__main__":
    unittest.main()
