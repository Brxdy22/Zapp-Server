"""TV device pairing + device tokens: start, poll, approve, token use, scope, revoke, expiry, rate limits, lock on/off.
No network: stream/image routes are not reached for real (their state is missing), so "allowed" = not 401/403."""
import tempfile
import time
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from zapp import auth, db, devices, main
from zapp.dispatcharr import LoginError
from zapp.settings import Settings


class Unit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.d = devices.Devices(self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_code_shape(self):
        for _ in range(devices.MAX_PENDING):
            code, pid = self.d.start()
            self.assertEqual(len(code), 6)
            self.assertTrue(set(code) <= set(devices.ALPHABET))
            self.assertGreaterEqual(len(pid), 40)
        self.assertIsNone(self.d.start())  # cap on outstanding requests
        self.assertEqual(len({e["code"] for e in self.d.pending.values()}), devices.MAX_PENDING)
        for bad in "0O1IL":
            self.assertNotIn(bad, devices.ALPHABET)

    def test_flow_and_hash_only(self):
        code, pid = self.d.start()
        self.assertEqual(self.d.poll(pid), ("pending", None))
        self.assertIsNone(self.d.approve("ZZZZZZ" if code != "ZZZZZZ" else "YYYYYY", "x"))
        dev = self.d.approve(code.lower()[:3] + "-" + code.lower()[3:], "Living room")  # case + dash tolerant
        self.assertEqual(dev["name"], "Living room")
        self.assertIsNone(self.d.approve(code, "again"))  # single use
        st, tok = self.d.poll(pid)
        self.assertEqual(st, "approved")
        self.assertEqual(self.d.poll(pid), ("expired", None))  # token handed out once, then forgotten
        self.assertEqual(self.d.check(tok), dev["id"])
        raw = self.conn.execute("SELECT hash FROM devices").fetchone()[0]
        self.assertNotIn(tok, raw)
        self.assertEqual(devices.Devices(self.conn).check(tok), dev["id"])  # restart: loaded from DB
        self.assertTrue(self.d.revoke(dev["id"]))
        self.assertIsNone(self.d.check(tok))
        self.assertIsNone(self.d.check(""))
        self.assertIsNone(self.d.check("x" * 500))

    def test_expiry(self):
        now = 1_000_000.0
        code, pid = self.d.start(now)
        self.assertEqual(self.d.poll(pid, now + devices.CODE_TTL + 1), ("expired", None))
        self.assertIsNone(self.d.approve(code, "late", now + devices.CODE_TTL + 1))
        # approved but never collected: device dropped when the entry expires
        code, pid = self.d.start(now)
        dev = self.d.approve(code, "tv", now + 10)
        self.assertIn(dev["id"], self.d.meta)
        self.d.outstanding(now + devices.CODE_TTL + devices.COLLECT_GRACE + 20)
        self.assertNotIn(dev["id"], self.d.meta)
        self.assertEqual(self.d.poll(pid), ("expired", None))
        # approved near the end of the window: still COLLECT_GRACE to poll
        code, pid = self.d.start(now)
        self.d.approve(code, "tv", now + devices.CODE_TTL - 1)
        self.assertEqual(self.d.poll(pid, now + devices.CODE_TTL + 60)[0], "approved")

    def test_seen_throttled(self):
        code, pid = self.d.start()
        did = self.d.approve(code, "tv")["id"]
        self.d.seen(did, 5000.0)
        self.assertEqual(self.conn.execute("SELECT last_seen FROM devices").fetchone()[0], 5000.0)
        self.d.seen(did, 5100.0)  # within SEEN_EVERY: memory only
        self.assertEqual(self.conn.execute("SELECT last_seen FROM devices").fetchone()[0], 5000.0)
        self.assertEqual(self.d.meta[did]["last_seen"], 5100.0)
        self.d.seen(did, 5000.0 + devices.SEEN_EVERY + 1)
        self.assertEqual(self.conn.execute("SELECT last_seen FROM devices").fetchone()[0], 5000.0 + devices.SEEN_EVERY + 1)

    def test_app_version(self):
        # dev68: X-Zapp-App header first, else the ZappTV/<v> user agent; stored once per change
        self.assertEqual(devices.app_of(b"ZappTV/0.6.0"), "0.6.0")
        self.assertEqual(devices.app_of(b"Mozilla/5.0 (Linux; Android 14) Chrome/157 Mobile Safari/537.36 ZappTV/0.5.0"), "0.5.0")
        self.assertEqual(devices.app_of(b"ZappTV/1.0-rc1"), "1.0-rc1")
        for raw in (None, b"", b"VLC/3.0.20", b"ZappTV/", b"ZappTV/x.y", b"Mozilla/5.0"):
            self.assertIsNone(devices.app_of(raw), raw)
        sc = {"headers": [(b"user-agent", b"Mozilla ZappTV/0.5.0"), (b"x-zapp-app", b"ZappTV/0.6.0")]}
        self.assertEqual(devices.app_raw(sc), b"ZappTV/0.6.0")
        self.assertEqual(devices.app_raw({"headers": [(b"user-agent", b"Mozilla ZappTV/0.5.0")]}), b"Mozilla ZappTV/0.5.0")
        self.assertIsNone(devices.app_raw({"headers": []}))
        self.assertTrue(devices.older("0.5.0", "0.6.0"))
        self.assertTrue(devices.older("0.6", "0.6.1"))
        self.assertFalse(devices.older("0.6.0", "0.6.0"))
        self.assertFalse(devices.older("0.6", "0.6.0"))
        self.assertFalse(devices.older("0.7.0", "0.6.0"))
        self.assertFalse(devices.older("1.0-rc1", "0.6.0"))
        self.assertFalse(devices.older(None, "0.6.0"))
        self.assertFalse(devices.older("junk", "0.6.0"))

        code, _ = self.d.start()
        did = self.d.approve(code, "tv")["id"]
        self.assertEqual(self.d.list()[0]["app"], None)
        self.assertFalse(self.d.list()[0]["old"])
        self.d.seen(did, 5000.0, raw=b"Mozilla ZappTV/0.5.0")
        self.assertEqual(self.conn.execute("SELECT app FROM devices").fetchone()[0], "0.5.0")
        self.assertEqual((self.d.list()[0]["app"], self.d.list()[0]["old"]), ("0.5.0", devices.older("0.5.0")))
        self.conn.execute("UPDATE devices SET app='x'")  # same raw again: no parse, no write
        self.d.seen(did, 5001.0, raw=b"Mozilla ZappTV/0.5.0")
        self.assertEqual(self.conn.execute("SELECT app FROM devices").fetchone()[0], "x")
        self.d.seen(did, 5002.0, raw=b"VLC/3.0")  # external player: keeps the app version
        self.assertEqual(self.d.meta[did]["app"], "0.5.0")
        self.d.seen(did, 5003.0, raw=b"ZappTV/0.6.0")
        self.assertEqual(self.conn.execute("SELECT app FROM devices").fetchone()[0], "0.6.0")
        self.assertEqual(devices.Devices(self.conn).meta[did]["app"], "0.6.0")  # survives a restart
        self.assertEqual(self.d.apps(now=5003.0), ([{"name": "tv", "app": "0.6.0", "old": devices.older("0.6.0")}], 0))

    def test_tag_playlist(self):
        pl = b"#EXTM3U\n#EXTINF:4.0,\nhls/remux/0.ts\n#EXTINF:4.0,\n12.ts?vid=a\n#EXT-X-ENDLIST\n"
        out = devices.tag_playlist(pl, "TOK").decode().split("\n")
        self.assertIn("hls/remux/0.ts?dt=TOK", out)
        self.assertIn("12.ts?vid=a&dt=TOK", out)
        self.assertIn("#EXT-X-ENDLIST", out)

    def test_base_url(self):
        class R:
            def __init__(self, h, scheme="http", host="10.0.0.2", port=8080, proxied=False):
                self.headers = h
                self.scope = {"state": {"proxied": True}} if proxied else {}
                self.url = type("U", (), {"scheme": scheme, "hostname": host, "port": port})()
        self.assertEqual(devices.base_url(R({"host": "zapp.lan:8080"})), "http://zapp.lan:8080")
        fwd = {"host": "x", "x-forwarded-proto": "https", "x-forwarded-host": "z.example"}
        self.assertEqual(devices.base_url(R(fwd, proxied=True)), "https://z.example")
        self.assertEqual(devices.base_url(R(fwd)), "http://x")  # not from a trusted proxy: headers ignored
        self.assertEqual(devices.base_url(R({"host": "x"}, scheme="https")), "https://x")
        self.assertEqual(devices.base_url(R({"host": "bad host/<x>"})), "http://10.0.0.2:8080")


class Api(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        st = main._inner.state
        st.db = self.conn
        st.settings = Settings(self.conn)
        st.auth = self.a = auth.Auth(self.conn, required=False)  # LOGIN=off; test_login_on turns it on
        st.devices = self.d = devices.Devices(self.conn)
        self.web = TestClient(main.app)
        self.tv = TestClient(main.app, raise_server_exceptions=False)  # TV routes hit missing state: 500 = allowed

    def tearDown(self):
        for k in ("db", "settings", "auth", "devices"):
            delattr(main._inner.state, k)
        self.conn.close()
        self.tmp.cleanup()

    def pair(self, name="Living room"):
        r = self.tv.post("/api/device/pair/start")
        self.assertEqual(r.status_code, 200)
        s = r.json()
        self.assertTrue(s["approve_url"].endswith(f"/#/pair?code={s['code']}"))
        self.assertEqual(s["expires_in"], devices.CODE_TTL)
        self.assertEqual(self.tv.get("/api/device/pair/poll", params={"poll_id": s["poll_id"]}).json(),
                         {"status": "pending"})
        r = self.web.post("/api/device/pair/approve", json={"code": s["code"], "name": name})
        self.assertEqual(r.status_code, 200, r.text)
        p = self.tv.get("/api/device/pair/poll", params={"poll_id": s["poll_id"]}).json()
        self.assertEqual(p["status"], "approved")
        self.assertEqual(self.tv.get("/api/device/pair/poll", params={"poll_id": s["poll_id"]}).json(),
                         {"status": "expired"})
        return p["token"], r.json()["device"]

    def H(self, tok):
        return {"Authorization": f"Bearer {tok}"}

    def test_flow_lock_off(self):
        tok, dev = self.pair()
        self.assertEqual(self.tv.get("/api/settings", headers=self.H(tok)).status_code, 403)
        me = self.tv.get("/api/device/me", headers=self.H(tok)).json()
        self.assertEqual((me["id"], me["name"]), (dev["id"], "Living room"))
        lst = self.web.get("/api/devices").json()["devices"]
        self.assertEqual([x["name"] for x in lst], ["Living room"])
        self.assertIsNotNone(lst[0]["last_seen"])
        self.assertEqual(self.web.delete(f"/api/devices/{dev['id']}").status_code, 204)
        r = self.tv.get("/api/device/me", headers=self.H(tok))
        self.assertEqual(r.status_code, 401)  # revoked: 401 at once even with the lock off
        self.assertNotIn("x-zapp-locked", r.headers)
        self.assertEqual(self.tv.get("/api/settings", headers=self.H("nope")).status_code, 401)
        self.assertEqual(self.web.delete("/api/devices/999").status_code, 404)

    def test_login_on(self):
        async def verify(user, pw, ip):
            if user not in ("alice", "boss") or pw != "test-pass":
                raise LoginError(401)
            return {"uid": 2 if user == "alice" else 3, "username": user, "level": 1 if user == "alice" else 10}

        main._inner.state.auth = self.a = auth.Auth(self.conn, verify)
        r = self.web.post("/api/auth/login", json={"username": "alice", "password": "test-pass"})
        self.assertEqual(r.status_code, 200)
        stranger = TestClient(main.app)
        # pairing start/poll are open; approve needs a login session
        s = stranger.post("/api/device/pair/start").json()
        self.assertEqual(stranger.post("/api/device/pair/approve", json={"code": s["code"]}).status_code, 401)
        self.assertEqual(stranger.get("/api/devices").status_code, 401)
        tok, dev = self.pair()
        # the TV has no cookie: its token alone opens browse/play/favourites/progress, not settings etc.
        for p in ("/api/live/1/index.m3u8", "/api/logo/1", "/api/vod/poster/1", "/api/vod/movies/1/play",
                  "/api/channels", "/api/favourites", "/api/vod/played", "/api/stats"):
            self.assertNotIn(self.tv.get(p, headers=self.H(tok)).status_code, (401, 403), p)
            self.assertEqual(self.tv.get(p).status_code, 401, p)
        for p in ("/api/live/1/index.m3u8", "/api/logo/1", "/api/vod/movies/1/hls/remux/0.ts"):
            self.assertNotIn(self.tv.get(p, params={"dt": tok}).status_code, (401, 403), p)
        self.assertEqual(self.tv.get("/api/live/1/index.m3u8", params={"dt": "bad"}).status_code, 401)
        self.assertEqual(self.tv.get("/api/channels", params={"dt": tok}).status_code, 401)  # dt: media URLs only
        for m, p, body in (("GET", "/api/settings", None), ("PUT", "/api/settings", {}),
                           ("POST", "/api/settings/action/reindex", None), ("GET", "/api/auth/sessions", None),
                           ("POST", "/api/auth/login", {"username": "alice", "password": "test-pass"}),
                           ("POST", "/api/auth/logout", None), ("GET", "/api/devices", None),
                           ("DELETE", "/api/devices", None), ("DELETE", f"/api/devices/{dev['id']}", None),
                           ("POST", "/api/device/pair/approve", {"code": "AAAAAA"})):
            r = self.tv.request(m, p, headers=self.H(tok), json=body)
            self.assertEqual(r.status_code, 403, (m, p))
        self.assertIn(dev["id"], self.d.meta)
        self.assertTrue(self.a.enabled)
        # a signed-in non-admin approved the pairing above (QR link) but may not list / revoke devices
        for m, p in (("GET", "/api/devices"), ("DELETE", "/api/devices"), ("DELETE", f"/api/devices/{dev['id']}"),
                     ("PUT", f"/api/devices/{dev['id']}")):
            r = self.web.request(m, p, json={"profile": 1} if m == "PUT" else None)
            self.assertEqual(r.status_code, 403, (m, p))
            self.assertEqual(r.json()["code"], "admin")
        self.assertIn(dev["id"], self.d.meta)
        # revoke all from the web, as a Dispatcharr admin
        boss = TestClient(main.app)
        self.assertEqual(boss.post("/api/auth/login", json={"username": "boss", "password": "test-pass"}).status_code,
                         200)
        self.assertEqual(boss.get("/api/devices").status_code, 200)
        self.assertEqual(boss.delete("/api/devices").json(), {"revoked": 1})
        self.assertEqual(self.tv.get("/api/channels", headers=self.H(tok)).status_code, 401)

    def test_cookie_token(self):
        async def verify(user, pw, ip):
            if user != "boss" or pw != "test-pass":
                raise LoginError(401)
            return {"uid": 3, "username": user, "level": 10}

        main._inner.state.auth = self.a = auth.Auth(self.conn, verify)
        boss = TestClient(main.app)
        self.assertEqual(boss.post("/api/auth/login", json={"username": "boss", "password": "test-pass"}).status_code,
                         200)
        self.web = boss
        tok, dev = self.pair()
        C = {"Cookie": f"zapp_p=2; {devices.COOKIE}={tok}"}
        # cookie works on any /api/ path (WebView: img/video cannot set headers)
        for p in ("/api/channels", "/api/favourites", "/api/logo/1", "/api/live/1/index.m3u8", "/api/device/me"):
            self.assertNotIn(self.tv.get(p, headers=C).status_code, (401, 403), p)
        self.assertEqual(self.tv.get("/api/device/me", headers=C).json()["id"], dev["id"])
        # auth/status: the one /api/auth/* a device may call; SPA boots with no login page
        r = self.tv.get("/api/auth/status", headers=C)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"enabled": False, "ok": True, "user": None, "remember": False, "device": True})
        self.assertEqual(self.tv.get("/api/auth/status", headers=self.H(tok)).json()["device"], True)
        for m, p in (("GET", "/api/settings"), ("GET", "/api/auth/sessions"), ("POST", "/api/auth/logout"),
                     ("POST", "/api/auth/status"), ("GET", "/api/devices"), ("POST", "/api/device/pair/approve")):
            self.assertEqual(self.tv.request(m, p, headers=C).status_code, 403, (m, p))
        # header wins over cookie; bad header still 401s at once
        self.assertEqual(self.tv.get("/api/channels", headers={**C, **self.H("nope")}).status_code, 401)
        # bad / revoked cookie: no hard 401 loop, falls to the web login path and the cookie is cleared
        bad = {"Cookie": f"{devices.COOKIE}=nope"}
        r = self.tv.get("/api/auth/status", headers=bad)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["enabled"], True)
        self.assertFalse(r.json()["ok"])
        self.assertIn("zapp_dt=; Max-Age=0", r.headers.get("set-cookie", ""))
        self.assertEqual(self.tv.get("/api/channels", headers=bad).status_code, 401)  # login on, no session
        self.assertNotIn("bad device token", self.tv.get("/api/channels", headers=bad).text)
        # signed-in browser with a stale zapp_dt still works
        boss.cookies.set(devices.COOKIE, "nope")
        r = boss.get("/api/auth/status")
        self.assertTrue(r.json()["ok"])
        self.assertIn("zapp_dt=; Max-Age=0", r.headers.get("set-cookie", ""))
        self.assertNotIn(boss.get("/api/settings").status_code, (401, 403))
        # empty cookie = none sent
        self.assertIsNone(devices.token_of({"headers": [(b"cookie", b"zapp_dt=")]}, "/api/channels"))
        self.assertEqual(devices.token_src({"headers": [(b"cookie", b"a=1; zapp_dt=xyz")]}, "/api/x"), ("xyz", True))

    def test_app_version_api(self):
        tok, dev = self.pair()
        self.tv.get("/api/device/me", headers={**self.H(tok), "X-Zapp-App": "ZappTV/0.1.0"})
        j = self.web.get("/api/devices").json()
        self.assertEqual(j["tv_app"], devices.TV_APP)
        self.assertEqual((j["devices"][0]["app"], j["devices"][0]["old"]), ("0.1.0", True))
        # WebView requests: cookie + user agent only
        self.tv.cookies.set("zapp_dt", tok)
        self.tv.get("/api/auth/status", headers={"User-Agent": f"Mozilla/5.0 ZappTV/{devices.TV_APP}"})
        d0 = self.web.get("/api/devices").json()["devices"][0]
        self.assertEqual((d0["app"], d0["old"]), (devices.TV_APP, False))

    def test_device_self_unpair(self):
        tok, dev = self.pair()
        self.assertEqual(self.tv.delete("/api/device/me", headers=self.H(tok)).status_code, 204)
        self.assertEqual(self.d.list(), [])
        self.assertEqual(self.tv.get("/api/device/me").status_code, 401)

    def test_rate_limits(self):
        for _ in range(devices.START_PER_MIN):
            self.assertEqual(self.tv.post("/api/device/pair/start").status_code, 200)
        r = self.tv.post("/api/device/pair/start")
        self.assertEqual(r.status_code, 429)
        self.assertIn("Retry-After", r.headers)
        # wrong codes on approve back off after 5
        codes = [r.status_code for r in (self.web.post("/api/device/pair/approve", json={"code": "AAAAAA"})
                                         for _ in range(6))]
        self.assertEqual(codes[:4], [404] * 4)
        self.assertEqual(codes[-1], 429)
        # poll: per-IP cap
        st = [self.tv.get("/api/device/pair/poll", params={"poll_id": "x"}).status_code
              for _ in range(devices.POLL_PER_MIN + 1)]
        self.assertEqual(st[-1], 429)
        self.assertEqual(st[0], 200)

    def test_bad_inputs(self):
        self.assertEqual(self.web.post("/api/device/pair/approve", content=b"nope").status_code, 400)
        self.assertEqual(self.tv.get("/api/device/pair/poll").json(), {"status": "expired"})
        self.assertIn(self.tv.get("/api/device/pair/start").status_code, (404, 405))  # POST only

    def test_check_is_cheap(self):
        tok, _ = self.pair()
        for i in range(devices.MAX_DEVICES - 1):
            self.d.by_hash[f"{i:064x}"] = 10_000 + i
        scope = {"headers": [(b"host", b"x"), (b"user-agent", b"tv"), (b"authorization", f"Bearer {tok}".encode())],
                 "query_string": b""}
        t = time.perf_counter()
        for _ in range(10000):
            self.d.check(devices.token_of(scope, "/api/channels"))
        self.assertLess((time.perf_counter() - t) / 10000, 20e-6)  # a few us per request


if __name__ == "__main__":
    unittest.main()
