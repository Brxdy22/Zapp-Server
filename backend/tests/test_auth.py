"""Optional PIN lock: off = unchanged, on = 401 without a session, login, rate limit, change/disable. No network."""
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from starlette.testclient import TestClient

from zapp import auth, db, main
from zapp.settings import Settings


class Unit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_valid_pin(self):
        for ok in ("1234", "000000000000", "98765"):
            self.assertTrue(auth.valid_pin(ok), ok)
        for bad in ("123", "1234567890123", "12a4", "１２３４", 1234, None, "", " 1234"):
            self.assertFalse(auth.valid_pin(bad), bad)

    def test_hash_only_and_persist(self):
        a = auth.Auth(self.conn)
        self.assertFalse(a.enabled)
        a.set_pin("4321")
        raw = self.conn.execute("SELECT value FROM meta WHERE key=?", (auth.PIN_KEY,)).fetchone()[0]
        self.assertNotIn("4321", raw)
        b = auth.Auth(self.conn)  # restart: same PIN + secret from the DB
        self.assertTrue(b.enabled)
        self.assertTrue(b.verify("4321", "x"))
        self.assertTrue(b.valid(a.token()))

    def test_token(self):
        a = auth.Auth(self.conn)
        a.set_pin("1111")
        t = a.token()
        self.assertTrue(a.valid(t))
        self.assertTrue(a.check(f"foo=1; {auth.COOKIE}={t}; bar=2"))
        self.assertFalse(a.valid(t[:-1] + ("0" if t[-1] != "0" else "1")))
        self.assertFalse(a.valid(a.token(now=time.time() - auth.MAX_AGE - 5)))  # expired
        for bad in ("", "abc", "1.2", "x.y", None):
            self.assertFalse(a.valid(bad))
        a.set_pin("2222")  # change rotates the secret: old sessions die
        self.assertFalse(a.valid(t))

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


class Api(unittest.TestCase):
    """Through main.app (the real outer ASGI wrapper + routes); lifespan not run, state set by hand."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        st = main._inner.state
        st.db = self.conn
        st.settings = Settings(self.conn)
        st.auth = self.a = auth.Auth(self.conn)
        self.c = TestClient(main.app)

    def tearDown(self):
        for k in ("db", "settings", "auth"):
            delattr(main._inner.state, k)
        self.conn.close()
        self.tmp.cleanup()

    def enable(self, pin="1234"):
        r = self.c.post("/api/auth/pin", json={"pin": pin})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"enabled": True, "ok": True})
        return r

    def test_off_unchanged(self):
        self.assertEqual(self.c.get("/api/settings").status_code, 200)
        self.assertEqual(self.c.get("/api/auth/status").json(), {"enabled": False, "ok": True})
        self.assertEqual(self.c.post("/api/auth/login", json={"pin": "x"}).status_code, 200)

    def test_on_needs_cookie(self):
        self.enable()
        self.assertIn(auth.COOKIE, self.c.cookies)  # enabling browser stays in
        self.assertEqual(self.c.get("/api/settings").status_code, 200)
        other = TestClient(main.app)
        r = other.get("/api/settings")
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.headers["x-zapp-locked"], "1")
        for p in ("/api/live/1/index.m3u8", "/api/logo/1", "/api/vod/poster/1", "/api/vod/movies/1/play",
                  "/api/channels", "/api/nope"):
            self.assertEqual(other.get(p).status_code, 401, p)
        # open paths: auth, health, SPA, local ffmpeg link (own key -> 403, not 401)
        self.assertEqual(other.get("/api/auth/status").json(), {"enabled": True, "ok": False})
        self.assertEqual(other.get("/api/health").status_code, 200)
        self.assertNotEqual(other.get("/").status_code, 401)
        main._inner.state.vod = SimpleNamespace(key="good")
        try:
            self.assertEqual(other.get("/api/vod/src/1?k=bad").status_code, 403)
        finally:
            del main._inner.state.vod

    def test_login_wrong_and_right(self):
        self.enable()
        other = TestClient(main.app)
        r = other.post("/api/auth/login", json={"pin": "9999"})
        self.assertEqual(r.status_code, 401)
        self.assertNotIn(auth.COOKIE, other.cookies)
        r = other.post("/api/auth/login", json={"pin": "1234"})
        self.assertEqual(r.status_code, 200)
        sc = r.headers["set-cookie"].lower()
        self.assertIn("httponly", sc)
        self.assertIn("samesite=lax", sc)
        self.assertNotIn("1234", r.text + r.headers["set-cookie"])
        self.assertEqual(other.get("/api/settings").status_code, 200)
        other.post("/api/auth/logout")
        self.assertEqual(other.get("/api/settings").status_code, 401)
        for bad in ({}, {"pin": 1234}, [1], "x"):
            self.assertEqual(other.post("/api/auth/login", json=bad).status_code, 401, bad)

    def test_rate_limit(self):
        self.enable()
        other = TestClient(main.app)
        codes = [other.post("/api/auth/login", json={"pin": "0000"}).status_code for _ in range(5)]
        self.assertEqual(codes[:4], [401] * 4)
        self.assertEqual(codes[4], 429)
        r = other.post("/api/auth/login", json={"pin": "1234"})  # right PIN still waits
        self.assertEqual(r.status_code, 429)
        self.assertIn("retry-after", r.headers)
        self.a.per_ip.fails.clear()
        self.assertEqual(other.post("/api/auth/login", json={"pin": "1234"}).status_code, 200)

    def test_global_limit(self):
        self.enable()
        self.a.glob.fail("*", time.time())
        for _ in range(25):
            self.a.glob.fail("*", time.time())
        other = TestClient(main.app)
        self.assertEqual(other.post("/api/auth/login", json={"pin": "1234"}).status_code, 429)

    def test_change_and_disable(self):
        self.enable("1234")
        self.assertEqual(self.c.post("/api/auth/pin", json={"pin": "12"}).status_code, 400)
        self.assertEqual(self.c.post("/api/auth/pin", json={"pin": "5678", "current": "0000"}).status_code, 401)
        self.assertEqual(self.c.post("/api/auth/pin", json={"pin": None}).status_code, 401)  # no current
        # a browser without a session cannot change it even with the right PIN
        other = TestClient(main.app)
        self.assertEqual(other.post("/api/auth/pin", json={"pin": "5678", "current": "1234"}).status_code, 401)
        r = self.c.post("/api/auth/pin", json={"pin": "5678", "current": "1234"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.c.get("/api/settings").status_code, 200)  # fresh cookie for this browser
        self.assertFalse(self.a.verify("1234", "t"))
        self.assertTrue(self.a.verify("5678", "t"))
        r = self.c.post("/api/auth/pin", json={"pin": None, "current": "5678"})
        self.assertEqual(r.json(), {"enabled": False, "ok": True})
        self.assertEqual(TestClient(main.app).get("/api/settings").status_code, 200)
        self.assertIsNone(self.conn.execute("SELECT 1 FROM meta WHERE key=?", (auth.PIN_KEY,)).fetchone())

    def test_check_is_cheap(self):
        self.enable()
        h = f"{auth.COOKIE}={self.a.token()}"
        t = time.perf_counter()
        for _ in range(10000):
            self.a.check(h)
        self.assertLess((time.perf_counter() - t) / 10000, 50e-6)  # well under 50 us per request


if __name__ == "__main__":
    unittest.main()
