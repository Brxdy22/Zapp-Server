"""Dispatcharr login: gate, login / logout, Remember me vs session cookie, sliding expiry, hashed + revocable
sessions, rate limits, Dispatcharr client (token + users/me, real client IP, no password kept), LOGIN=off.
No network: Dispatcharr is faked or an httpx.MockTransport."""
import asyncio
import json
import logging
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import httpx
from starlette.testclient import TestClient

from zapp import auth, db, devices, main, profiles
from zapp.dispatcharr import Dispatcharr, LoginError
from zapp.settings import Settings

PW = "correct horse battery"  # test-only password
USERS = {"alice": (PW, 2, 1), "boss": (PW, 3, 10)}


class Fake:
    """Stand-in for Dispatcharr.user_login / user_lookup."""

    def __init__(self):
        self.calls = []
        self.mode = None  # None | 403 | 429 | 503
        self.gone = set()

    async def verify(self, user, pw, ip):
        self.calls.append((user, ip))
        if self.mode:
            raise LoginError(self.mode, 30 if self.mode == 429 else 0)
        x = USERS.get(user)
        if x is None or x[0] != pw:
            raise LoginError(401)
        return {"uid": x[1], "username": user, "level": x[2]}

    async def lookup(self, uid):
        if uid in self.gone:
            return None
        return {"username": next(u for u, x in USERS.items() if x[1] == uid), "level": 1}


def login_on(client, conn, user="boss"):
    """Turn the login on for main.app and sign `client` in (fake Dispatcharr; boss = admin, alice = not).
    For the other test modules."""
    f = Fake()
    main._inner.state.auth = a = auth.Auth(conn, f.verify, f.lookup)
    r = client.post("/api/auth/login", json={"username": user, "password": PW})
    assert r.status_code == 200, r.text
    return a


class Unit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_hash_only_and_persist(self):
        a = auth.Auth(self.conn)
        tok = a.create({"uid": 2, "username": "alice", "level": 1}, True, "UA")
        raw = json.dumps(self.conn.execute("SELECT * FROM sessions").fetchall())
        self.assertNotIn(tok, raw)
        self.assertIn(auth._h(tok), raw)
        b = auth.Auth(self.conn)  # restart: the session is still there
        self.assertIsNotNone(b.session(tok))
        self.assertTrue(b.check(f"foo=1; {auth.COOKIE}={tok}; bar=2"))
        self.assertFalse(b.check(f"{auth.COOKIE}={tok[:-1]}x"))
        for bad in ("", None, "x" * 200):
            self.assertIsNone(b.session(bad))

    def test_sliding_expiry(self):
        a = auth.Auth(self.conn)
        now = time.time()
        t_short = a.create({"uid": 2, "username": "alice", "level": 1}, False, now=now)
        t_long = a.create({"uid": 2, "username": "alice", "level": 1}, True, now=now)
        # use keeps them alive: each check slides the expiry
        later = now + auth.SESSION_TTL - 10
        self.assertIsNotNone(a.session(t_short, later))
        self.assertIsNotNone(a.session(t_short, later + auth.SESSION_TTL - 10))
        # idle past the TTL: gone, also from the DB
        sid = a.by_hash[auth._h(t_long)]
        self.assertIsNone(a.session(t_short, later + 3 * auth.SESSION_TTL))
        self.assertIsNotNone(a.session(t_long, now + auth.REMEMBER_TTL - 10))
        self.assertIsNone(a.session(t_long, now + 3 * auth.REMEMBER_TTL))
        self.assertNotIn(sid, a.meta)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)

    def test_expired_dropped_at_start(self):
        a = auth.Auth(self.conn)
        a.create({"uid": 2, "username": "alice", "level": 1}, False, now=time.time() - 2 * auth.SESSION_TTL)
        b = auth.Auth(self.conn)
        self.assertEqual(b.meta, {})
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)

    def test_cap(self):
        a = auth.Auth(self.conn)
        orig = auth.MAX_SESSIONS
        auth.MAX_SESSIONS = 3
        try:
            toks = [a.create({"uid": 2, "username": "alice", "level": 1}, True, now=time.time() + i) for i in range(5)]
        finally:
            auth.MAX_SESSIONS = orig
        self.assertEqual(len(a.meta), 3)
        self.assertIsNone(a.session(toks[0]))
        self.assertIsNotNone(a.session(toks[4]))

    def test_limiter(self):
        lim = auth.Limiter(5)
        now = 1000.0
        for _ in range(4):
            lim.fail("ip", now)
        self.assertEqual(lim.wait("ip", now), 0)
        lim.fail("ip", now)
        self.assertGreater(lim.wait("ip", now), 0)
        w5 = lim.wait("ip", now)
        lim.fail("ip", now)
        self.assertGreater(lim.wait("ip", now), w5)  # escalates
        for _ in range(20):
            lim.fail("ip", now)
        self.assertLessEqual(lim.wait("ip", now), 300)
        lim.ok("ip")
        self.assertEqual(lim.wait("ip", now), 0)

    def test_check_is_cheap(self):
        a = auth.Auth(self.conn)
        h = f"zapp_p=2; {auth.COOKIE}={a.create({'uid': 2, 'username': 'alice', 'level': 1}, True)}"
        t = time.perf_counter()
        for _ in range(10000):
            a.check(h)
        self.assertLess((time.perf_counter() - t) / 10000, 50e-6)  # well under 50 us per request

    def test_revalidate_follows_dispatcharr(self):
        f = Fake()
        a = auth.Auth(self.conn, f.verify, f.lookup)
        tok = a.create({"uid": 2, "username": "old-name", "level": 10}, True)
        sid = a.session(tok)

        async def go():
            await a.revalidate(sid)
            self.assertIsNone(a.revalidate(sid))  # at most every REVALIDATE_EVERY s
            self.assertEqual((a.meta[sid]["user"], a.meta[sid]["level"]), ("alice", 1))
            f.gone.add(2)
            a.checked.clear()
            await a.revalidate(sid)

        asyncio.run(go())
        self.assertIsNone(a.session(tok))  # user deleted in Dispatcharr: session ended
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)


class Api(unittest.TestCase):
    """Through main.app (the real outer ASGI wrapper + routes); lifespan not run, state set by hand."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.f = Fake()
        st = main._inner.state
        st.db = self.conn
        st.settings = Settings(self.conn)
        st.profiles = self.pr = profiles.Profiles(self.conn)
        st.auth = self.a = auth.Auth(self.conn, self.f.verify, self.f.lookup)
        self.c = TestClient(main.app)

    def tearDown(self):
        for k in ("db", "settings", "auth", "profiles"):
            delattr(main._inner.state, k)
        self.conn.close()
        self.tmp.cleanup()

    def login(self, client=None, user="alice", pw=PW, remember=False):
        return (client or self.c).post("/api/auth/login", json={"username": user, "password": pw,
                                                                 "remember": remember})

    def test_gate(self):
        r = self.c.get("/api/settings")
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.headers["x-zapp-locked"], "1")
        for p in ("/api/live/1/index.m3u8", "/api/logo/1", "/api/vod/poster/1", "/api/vod/movies/1/play",
                  "/api/channels", "/api/profiles", "/api/devices", "/api/nope"):
            self.assertEqual(self.c.get(p).status_code, 401, p)
        # open: auth, health, SPA, local ffmpeg link (own key -> 403, not 401), TV pairing start
        self.assertEqual(self.c.get("/api/auth/status").json(),
                         {"enabled": True, "ok": False, "user": None, "remember": False})
        self.assertEqual(self.c.get("/api/health").status_code, 200)
        self.assertNotEqual(self.c.get("/").status_code, 401)
        main._inner.state.vod = SimpleNamespace(key="good")
        try:
            self.assertEqual(self.c.get("/api/vod/src/1?k=bad").status_code, 403)
            self.assertEqual(self.c.get("/api/vod/src/1").status_code, 403)  # dev105: hmac.compare_digest, no key
            self.assertTrue(main._key_ok("good", "good"))
            self.assertFalse(main._key_ok(None, "good") or main._key_ok("good", "") or main._key_ok("goo", "good"))
        finally:
            del main._inner.state.vod
        # an old PIN-era cookie opens nothing
        self.c.cookies.set("zapp_s", "123.abc")
        self.assertEqual(self.c.get("/api/settings").status_code, 401)

    def test_login_session_cookie(self):
        r = self.login()
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertEqual(d["user"], {"name": "alice", "level": 1, "admin": False})
        self.assertFalse(d["remember"])
        sc = r.headers["set-cookie"].lower()
        self.assertIn(auth.COOKIE, sc)
        self.assertIn("httponly", sc)
        self.assertIn("samesite=lax", sc)
        self.assertNotIn("max-age", sc)  # browser-session cookie
        self.assertNotIn("expires", sc)
        self.assertNotIn("secure", sc)  # plain http
        self.assertNotIn(PW, r.text + r.headers["set-cookie"])
        self.assertEqual(self.c.get("/api/settings").status_code, 200)
        st = self.c.get("/api/auth/status")
        self.assertEqual(st.json()["user"]["name"], "alice")
        self.assertNotIn("set-cookie", st.headers)  # no renewal for a session cookie
        self.assertEqual(self.f.calls, [("alice", "testclient")])  # real client IP handed on

    def test_remember_me(self):
        r = self.login(remember=True)
        sc = r.headers["set-cookie"].lower()
        self.assertIn(f"max-age={auth.REMEMBER_TTL}", sc)
        self.assertTrue(r.json()["remember"])
        # app start: status renews the persistent cookie (sliding expiry)
        st = self.c.get("/api/auth/status")
        self.assertEqual(st.json()["ok"], True)
        self.assertIn(f"max-age={auth.REMEMBER_TTL}", st.headers["set-cookie"].lower())
        # a returning browser (same cookie, after a restart of Zapp) is not asked again
        main._inner.state.auth = auth.Auth(self.conn, self.f.verify, self.f.lookup)
        self.assertEqual(self.c.get("/api/settings").status_code, 200)

    def test_secure_behind_tls_proxy(self):
        r = self.c.post("/api/auth/login", json={"username": "alice", "password": PW, "remember": True},
                        headers={"X-Forwarded-Proto": "https"})
        self.assertEqual(r.status_code, 200)
        # TestClient's peer is "testclient", not a trusted proxy: header ignored, no Secure
        self.assertNotIn("secure", r.headers["set-cookie"].lower())
        req = SimpleNamespace(url=SimpleNamespace(scheme="https"), cookies={})
        resp = SimpleNamespace(set_cookie=lambda *a, **kw: setattr(resp, "kw", kw))
        auth._cookie(req, resp, "t", True)
        self.assertTrue(resp.kw["secure"])
        self.assertEqual((resp.kw["httponly"], resp.kw["samesite"]), (True, "lax"))

    def test_wrong_and_bad_body(self):
        r = self.login(pw="nope")
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.json()["code"], "bad_credentials")
        self.assertNotIn(auth.COOKIE, self.c.cookies)
        self.assertEqual(self.login(user="mallory").status_code, 401)
        for bad in ({}, {"username": "alice"}, {"username": "", "password": "x"}, {"username": 1, "password": "x"},
                    {"username": "a" * 200, "password": "x"}, [1], "x"):
            self.assertEqual(self.c.post("/api/auth/login", json=bad).status_code, 400, bad)
        # a cross-site form post (no JSON type) is refused before Dispatcharr is asked
        n = len(self.f.calls)
        r = self.c.post("/api/auth/login", content=json.dumps({"username": "alice", "password": PW}),
                        headers={"Content-Type": "text/plain"})
        self.assertEqual(r.status_code, 415)
        self.assertEqual(len(self.f.calls), n)
        self.assertEqual(self.c.get("/api/settings").status_code, 401)

    def test_password_never_logged(self):
        with self.assertLogs("zapp.auth", level=logging.INFO) as cm:
            self.login(pw="s3cret-typo")
            self.login(user=PW)  # a password typed into the username field
            self.login()
        txt = "\n".join(cm.output)
        self.assertNotIn("s3cret-typo", txt)
        self.assertNotIn(PW, txt)
        self.assertIn("login user=alice", txt)

    def test_upstream_errors(self):
        for mode, status in ((403, 403), (429, 429), (503, 503)):
            self.f.mode = mode
            r = self.login()
            self.assertEqual(r.status_code, status, mode)
            if mode == 429:
                self.assertEqual(r.headers["retry-after"], "31")
        self.f.mode = None
        self.assertEqual(self.login().status_code, 200)  # upstream trouble is not counted as a wrong password
        self.assertEqual(self.a.per_ip.fails, {})

    def test_rate_limit(self):
        codes = [self.login(pw="bad").status_code for _ in range(5)]
        self.assertEqual(codes[:4], [401] * 4)
        self.assertEqual(codes[4], 429)
        n = len(self.f.calls)
        r = self.login()  # the right password still waits, and Dispatcharr is not even asked
        self.assertEqual(r.status_code, 429)
        self.assertIn("retry-after", r.headers)
        self.assertEqual(len(self.f.calls), n)
        self.a.per_ip.fails.clear()
        self.assertEqual(self.login().status_code, 429)  # per-username limiter too
        self.a.per_user.fails.clear()
        self.assertEqual(self.login().status_code, 200)

    def test_global_limit(self):
        for _ in range(25):
            self.a.glob.fail("*", time.time())
        self.assertEqual(self.login().status_code, 429)

    def test_logout_revokes(self):
        self.login(remember=True)
        tok = self.c.cookies.get(auth.COOKIE)
        r = self.c.post("/api/auth/logout")
        self.assertEqual(r.status_code, 200)
        self.assertIn(f"{auth.COOKIE}=", r.headers["set-cookie"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)
        other = TestClient(main.app)
        other.cookies.set(auth.COOKIE, tok)  # a stolen copy of the cookie dies with the logout
        self.assertEqual(other.get("/api/settings").status_code, 401)

    def test_sessions_list_and_revoke(self):
        a2, b1 = TestClient(main.app), TestClient(main.app)
        self.login(remember=True)
        self.login(a2)
        self.login(b1, user="boss")
        rows = self.c.get("/api/auth/sessions").json()["sessions"]
        self.assertEqual(len(rows), 2)  # alice sees her own two only
        self.assertEqual(sum(r["current"] for r in rows), 1)
        self.assertTrue(all("hash" not in r for r in rows))
        self.assertEqual(len(b1.get("/api/auth/sessions").json()["sessions"]), 3)  # an admin sees all
        boss = next(i for i, m in self.a.meta.items() if m["user"] == "boss")
        self.assertEqual(self.c.delete(f"/api/auth/sessions/{boss}").status_code, 404)  # not hers
        other = next(r["id"] for r in rows if not r["current"])
        self.assertEqual(self.c.delete(f"/api/auth/sessions/{other}").status_code, 204)
        self.assertEqual(a2.get("/api/settings").status_code, 401)
        self.login(a2)
        self.assertEqual(self.c.delete("/api/auth/sessions").json(), {"revoked": 1})  # everyone else of hers
        self.assertEqual(a2.get("/api/settings").status_code, 401)
        self.assertEqual(self.c.get("/api/settings").status_code, 200)
        self.assertEqual(b1.get("/api/settings").status_code, 200)
        me = next(r["id"] for r in self.c.get("/api/auth/sessions").json()["sessions"] if r["current"])
        self.assertEqual(self.c.delete(f"/api/auth/sessions/{me}").status_code, 204)
        self.assertEqual(self.c.get("/api/settings").status_code, 401)
        self.assertEqual(TestClient(main.app).get("/api/auth/sessions").status_code, 401)

    def test_profile_by_name(self):
        self.assertIsNone(self.login().json()["profile"])  # no match: plain picker
        boss = TestClient(main.app)
        self.login(boss, user="boss")  # profile create: admin only
        pid = boss.post("/api/profiles", json={"name": "Alice"}).json()["profile"]["id"]
        self.assertEqual(self.login(TestClient(main.app)).json()["profile"], pid)

    def test_admin_only(self):
        """Settings changes, Data buttons (bar the two clear ones), profile edits, devices, backup: Dispatcharr admins (level 10+) only."""
        main._inner.state.devices = devices.Devices(self.conn, self.pr)
        boss = TestClient(main.app)
        self.login()
        self.login(boss, user="boss")
        admin = (("PUT", "/api/settings", {"skipStep": 15}), ("POST", "/api/settings/action/nope", None),
                 ("POST", "/api/settings/action/reindex", None), ("POST", "/api/settings/action/clear-posters", None),
                 ("POST", "/api/profiles", {"name": "Kids"}), ("PUT", "/api/profiles/1", {"name": "Main"}),
                 ("DELETE", "/api/profiles/99", None), ("GET", "/api/devices", None),
                 ("DELETE", "/api/devices", None), ("PUT", "/api/devices/9", {"profile": 1}),
                 ("DELETE", "/api/devices/9", None), ("GET", "/api/state/export", None),
                 ("POST", "/api/state/import", None))
        try:
            for m, p, body in admin:
                r = self.c.request(m, p, json=body)
                self.assertEqual(r.status_code, 403, (m, p))
                self.assertEqual(r.json(), {"error": "admin only", "code": "admin"})
                self.assertNotIn("x-zapp-locked", r.headers)  # signed in: no reload to the sign-in page
                if not p.startswith(("/api/state/", "/api/settings/action/r", "/api/settings/action/c")):
                    # backup as admin: test_state (login_on signs in boss); real Data buttons: test_settings
                    self.assertNotEqual(boss.request(m, p, json=body).status_code, 403, (m, p))
            self.assertEqual(boss.put("/api/settings", json={"skipStep": 15}).status_code, 200)
            self.assertEqual(boss.get("/api/devices").status_code, 200)
            # what every signed-in user keeps: settings read, profile list, own sessions, pairing approval
            for p in ("/api/settings", "/api/profiles", "/api/auth/sessions", "/api/auth/status"):
                self.assertEqual(self.c.get(p).status_code, 200, p)
            self.assertEqual(self.c.post("/api/device/pair/approve", json={"code": "AAAAAA"}).status_code, 404)
            self.assertEqual(self.c.get("/api/settings").json()["settings"]["skipStep"], 15)
            # a level change seen by the Dispatcharr user check applies at once
            sid = next(i for i, m in self.a.meta.items() if m["user"] == "alice")
            self.a.meta[sid]["level"] = 10
            self.assertEqual(self.c.get("/api/devices").status_code, 200)
            self.assertTrue(auth.admin_only("/api/settings", "PUT"))
            self.assertFalse(auth.admin_only("/api/settings", "GET"))
            self.assertTrue(auth.admin_only("/api/sync/mode", "PUT"))  # Dispatcharr sync interval: admins (and TVs)
            self.assertFalse(auth.admin_only("/api/sync", "POST"))  # Sync now: everyone
            self.assertFalse(auth.admin_only("/api/device/pair/approve", "POST"))
            for name in ("clear-continue", "clear-history"):  # own active profile only: every signed-in user
                self.assertFalse(auth.admin_only("/api/settings/action/" + name, "POST"))
            for name in ("reindex", "tmdb-refill", "clear-posters", "clear-continue/x"):
                self.assertTrue(auth.admin_only("/api/settings/action/" + name, "POST"))
        finally:
            del main._inner.state.devices

    def test_admin_only_login_off(self):
        main._inner.state.auth = auth.Auth(self.conn, self.f.verify, required=False)
        self.assertEqual(self.c.put("/api/settings", json={"skipStep": 20}).status_code, 200)
        self.assertEqual(self.c.post("/api/profiles", json={"name": "Kids"}).status_code, 200)

    def test_login_off(self):
        main._inner.state.auth = auth.Auth(self.conn, self.f.verify, required=False)
        self.assertEqual(self.c.get("/api/settings").status_code, 200)
        self.assertEqual(self.c.get("/api/auth/status").json()["enabled"], False)
        self.assertEqual(self.login().json(), {"enabled": False, "ok": True})
        self.assertEqual(self.f.calls, [])


class Client(unittest.IsolatedAsyncioTestCase):
    """Dispatcharr.user_login / user_lookup against a mock Dispatcharr."""

    async def asyncSetUp(self):
        self.seen = []

        def handler(req):
            self.seen.append(req)
            p = req.url.path
            if p == "/api/accounts/token/":
                d = json.loads(req.content)
                if d.get("username") == "throttled":
                    return httpx.Response(429, headers={"Retry-After": "42"})
                if d.get("username") == "lan-only":
                    return httpx.Response(403, json={"error": "Forbidden"})
                if d.get("username") == "broken":
                    return httpx.Response(500)
                if d == {"username": "alice", "password": PW} or d == {"username": "nome", "password": PW}:
                    return httpx.Response(200, json={"access": "user-access", "refresh": "user-refresh"})
                return httpx.Response(401, json={"detail": "No active account"})
            if p == "/api/accounts/users/me/":
                if req.headers.get("authorization") == "Bearer user-access" and self.me_ok:
                    return httpx.Response(200, json={"id": 2, "username": "Alice", "user_level": 1,
                                                     "api_key": "zzz", "password": "hash"})
                return httpx.Response(500)
            if p == "/api/accounts/users/":
                if self.users is None:
                    return httpx.Response(404)  # an endpoint this Dispatcharr does not have
                return httpx.Response(200, json=self.users)
            return httpx.Response(404)

        self.me_ok = True
        self.users = [{"id": 2, "username": "Alice", "user_level": 10, "api_key": "zzz"},
                      {"id": 5, "username": "off", "user_level": 1, "is_active": False}]
        self.dc =Dispatcharr("http://dc", "svc", "svc-pass", transport=httpx.MockTransport(handler))
        self.dc._access, self.dc._exp = "svc-access", time.time() + 3600

    async def asyncTearDown(self):
        await self.dc.close()

    async def test_ok_and_ip(self):
        u = await self.dc.user_login("alice", PW, "192.0.2.7")
        self.assertEqual(u, {"uid": 2, "username": "Alice", "level": 1})  # api_key etc. never taken
        tok = self.seen[0]
        self.assertEqual((tok.headers["x-real-ip"], tok.headers["x-forwarded-for"]), ("192.0.2.7", "192.0.2.7"))
        self.assertNotIn("authorization", tok.headers)  # not the service account
        self.assertEqual(self.dc._access, "svc-access")  # the user's tokens are not kept
        self.assertNotIn("user-access", json.dumps(vars(self.dc), default=str))

    async def test_me_fails_keeps_name(self):
        self.me_ok = False
        self.assertEqual(await self.dc.user_login("nome", PW, None), {"uid": None, "username": "nome", "level": None})
        self.assertNotIn("x-real-ip", self.seen[0].headers)

    async def test_errors(self):
        for user, status in (("alice-typo", 401), ("throttled", 429), ("lan-only", 403), ("broken", 503)):
            with self.assertRaises(LoginError) as cm:
                await self.dc.user_login(user, "wrong " + PW, "192.0.2.7")
            self.assertEqual(cm.exception.status, status, user)
            self.assertNotIn(PW, repr(cm.exception) + str(cm.exception.args))
        with self.assertRaises(LoginError) as cm:
            await self.dc.user_login("throttled", PW)
        self.assertEqual(cm.exception.retry, 42)

    async def test_unreachable(self):
        def boom(req):
            raise httpx.ConnectError("down")

        dc = Dispatcharr("http://dc", "svc", "x", transport=httpx.MockTransport(boom))
        with self.assertRaises(LoginError) as cm:
            await dc.user_login("alice", PW)
        self.assertEqual(cm.exception.status, 503)
        self.assertIsNone(cm.exception.__cause__)
        await dc.close()

    async def test_lookup(self):
        self.assertEqual(await self.dc.user_lookup(2), {"username": "Alice", "level": 10})
        self.assertIsNone(await self.dc.user_lookup(9))  # not in the list: deleted
        self.assertIsNone(await self.dc.user_lookup(5))  # disabled
        self.assertEqual(self.seen[-1].headers["authorization"], "Bearer svc-access")
        for odd in (None, [], {"detail": "x"}):  # no endpoint / empty / odd: never "gone"
            self.users = odd
            with self.assertRaises(Exception):
                await self.dc.user_lookup(2)


if __name__ == "__main__":
    unittest.main()
