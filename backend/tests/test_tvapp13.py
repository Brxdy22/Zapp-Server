"""1.1-dev13: APK-only upload (version read from the manifest, optional overrides must match, package must be the
Zapp TV app), GitHub release list (cache, ETag, refresh throttle, rate limit) and fetch of a picked release (tag
validation, verified download path, sha256, redirect allow-list, no downgrade 409, busy), admin only. Fake HTTP only."""
import asyncio
import hashlib
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

import httpx
from starlette.testclient import TestClient

from zapp import auth, db, devices, kids, main, tvapp, tvfetch
from zapp.dispatcharr import LoginError
from zapp.settings import Settings

import apkfix
from test_tvapp import form

REPO = tvfetch.DEFAULT_REPO
DL = "https://github.com/" + REPO + "/releases/download/{t}/{n}"
BUILD = Path(__file__).resolve().parents[3]  # folder holding zapp, zapp-androidtv, zapp-tools
REAL = str(BUILD / "zapp-tools/tv-test/zapp-tv-1.2.1.apk")


def release(v, code, tag=None, pre=False, draft=False, sha=True, apk=True, meta=False, data=None, pub="2026-12-16"):
    tag = tag or f"v{v}"
    data = data if data is not None else apkfix.apk(code=code, name=v)
    a = []
    if apk:
        a.append({"name": f"zapp-tv-{v}.apk", "browser_download_url": DL.format(t=tag, n=f"zapp-tv-{v}.apk"),
                  "size": len(data)})
    if sha:
        a.append({"name": f"zapp-tv-{v}.apk.sha256", "size": 90,
                  "browser_download_url": DL.format(t=tag, n=f"zapp-tv-{v}.apk.sha256")})
    if meta:
        a.append({"name": f"zapp-tv-{v}.json", "size": 40, "browser_download_url": DL.format(t=tag, n=f"zapp-tv-{v}.json")})
    files = {f"zapp-tv-{v}.apk": data,
             f"zapp-tv-{v}.apk.sha256": f"{hashlib.sha256(data).hexdigest()}  zapp-tv-{v}.apk\n".encode(),
             f"zapp-tv-{v}.json": json.dumps({"versionName": v, "versionCode": code}).encode()}
    return {"tag_name": tag, "name": f"Zapp TV {v}", "draft": draft, "prerelease": pre, "body": "",
            "published_at": f"{pub}T10:00:00Z", "assets": a}, files


class GH:
    """api.github.com list + tag routes (ETag), github.com asset 302 -> objects.githubusercontent.com."""

    def __init__(self, rels, redirect="https://objects.githubusercontent.com/x/{n}"):
        self.rels, self.files, self.redirect = [], {}, redirect
        for r, f in rels:
            self.rels.append(r)
            self.files.update(f)
        self.calls, self.etag, self.api = [], '"L1"', None

    async def __call__(self, req):
        self.calls.append(str(req.url))
        assert req.headers["user-agent"] == "zapp"
        assert "authorization" not in req.headers
        u = req.url
        if u.host == "api.github.com":
            if self.api is not None:
                return self.api
            if u.path.endswith("/releases"):
                if req.headers.get("if-none-match") == self.etag:
                    return httpx.Response(304)
                return httpx.Response(200, json=self.rels, headers={"etag": self.etag})
            tag = u.path.rsplit("/", 1)[1]
            r = next((x for x in self.rels if x["tag_name"] == tag), None)
            return httpx.Response(200, json=r) if r else httpx.Response(404, json={"message": "Not Found"})
        n = u.path.rsplit("/", 1)[1]
        if u.host == "github.com":
            return httpx.Response(302, headers={"location": self.redirect.format(n=n)})
        return httpx.Response(200, content=self.files[n]) if n in self.files else httpx.Response(404)


class Base(unittest.TestCase):
    rels = ()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        st = main._inner.state
        st.db = self.conn
        st.settings = self.set = Settings(self.conn)
        st.auth = self.a = auth.Auth(self.conn, required=False)
        st.devices = self.d = devices.Devices(self.conn)
        st.tvapp = self.d.tvapp = self.s = tvapp.Store(Path(self.tmp.name) / "tvapp")
        self.gh = GH(self.rels or [release("1.3", 36), release("1.2.1", 35, pre=True), release("1.2", 34),
                                   release("1.1", 31, sha=False), release("1.0", 30, draft=True)])
        st.tvfetch = self.f = tvfetch.Fetcher(self.s, self.d, self.set, httpx.MockTransport(self.gh))
        self.web = TestClient(main.app)
        self.tv = TestClient(main.app, raise_server_exceptions=False)

    def tearDown(self):
        for k in ("db", "settings", "auth", "devices", "tvapp", "tvfetch", "kids"):
            if hasattr(main._inner.state, k):
                delattr(main._inner.state, k)
        self.conn.close()
        self.tmp.cleanup()

    def store(self, v, code):
        r = self.web.post("/api/tvapp", files={"file": ("a.apk", apkfix.apk(code=code, name=v), tvapp.APK_TYPE)})
        self.assertEqual(r.status_code, 200, r.text)


class Upload(Base):
    def test_file_only(self):
        r = self.web.post("/api/tvapp", files={"file": ("x.apk", apkfix.apk(code=35, name="1.2.1"), tvapp.APK_TYPE)})
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertEqual(j["upload"], {"package": "com.brxdy22.zapp", "versionCode": 35, "versionName": "1.2.1"})
        self.assertEqual((j["current"]["versionName"], j["current"]["versionCode"]), ("1.2.1", 35))
        self.assertNotIn("upload", self.web.get("/api/tvapp").json())

    def test_overrides(self):
        self.assertEqual(self.web.post("/api/tvapp", **form("1.1", "31")).status_code, 200)  # matching: fine
        for name, code, want in (("1.2", "31", "versionName 1.2 does not match the APK (1.1)"),
                                 ("1.1", "32", "versionCode 32 does not match the APK (31)")):
            r = self.web.post("/api/tvapp", **form(name, code, data=apkfix.apk(code=31, name="1.1")))
            self.assertEqual(r.status_code, 400)
            self.assertIn(want, r.json()["error"])
        r = self.web.post("/api/tvapp", **form(None, "32", data=apkfix.apk(code=32, name="1.1.1")))  # one override
        self.assertEqual((r.status_code, r.json()["current"]["versionName"]), (200, "1.1.1"))

    def test_rejects(self):
        for data, want in ((apkfix.apk(package="com.example.other"), "expected com.brxdy22.zapp"),
                           (apkfix.apk(name="1.2-beta"), "not like 1.1"),
                           (apkfix.apk(name="../../x"), "not like 1.1"),
                           (apkfix.apk(manifest=b"<manifest/>"), "not binary XML"),
                           (b"PK\x03\x04" + bytes(500), "cannot read the APK")):
            r = self.web.post("/api/tvapp", files={"file": ("x.apk", data, tvapp.APK_TYPE)})
            self.assertEqual(r.status_code, 400, r.text)
            self.assertIn(want, r.json()["error"])
            self.assertIsNone(self.s.current)
            self.assertEqual(list(self.s.root.iterdir()), [])  # temp file dropped
            self.assertFalse(self.s.busy)
        self.store("1.2", 34)
        r = self.web.post("/api/tvapp", files={"file": ("x.apk", apkfix.apk(code=33, name="1.1.9"), tvapp.APK_TYPE)})
        self.assertEqual(r.status_code, 409)

    def test_real_apk(self):
        if not os.path.exists(REAL):
            self.skipTest(f"{REAL} not present")
        data = Path(REAL).read_bytes()
        r = self.web.post("/api/tvapp", files={"file": ("zapp-tv-1.2.1.apk", data, tvapp.APK_TYPE)})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["current"]["versionName"], r.json()["current"]["versionCode"],
                          r.json()["current"]["sha256"]), ("1.2.1", 35, hashlib.sha256(data).hexdigest()))


class Releases(Base):
    def test_list_and_flags(self):
        self.store("1.2", 34)
        r = self.web.get("/api/tvapp/releases")
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertEqual((j["repo"], j["cached"], j["throttled"]), (REPO, False, False))
        it = {i["tag"]: i for i in j["items"]}
        self.assertEqual(list(it), ["v1.3", "v1.2.1", "v1.2", "v1.1"])  # draft skipped, order kept
        self.assertEqual({k: (i["latest"], i["prerelease"], i["stored"], i["newer"]) for k, i in it.items()},
                         {"v1.3": (True, False, False, True), "v1.2.1": (False, True, False, True),
                          "v1.2": (False, False, True, False), "v1.1": (False, False, False, False)})
        self.assertEqual((it["v1.1"]["has_sha"], it["v1.1"]["note"]), (False, "no .sha256 asset"))
        self.assertEqual((it["v1.3"]["version"], it["v1.3"]["published"], it["v1.3"]["note"]),
                         ("1.3", "2026-12-16T10:00:00Z", ""))
        self.assertEqual(len(self.gh.calls), 1)
        # cached: no GitHub call
        self.assertTrue(self.web.get("/api/tvapp/releases").json()["cached"])
        self.assertEqual(len(self.gh.calls), 1)
        # refresh inside 30 s: throttled, served from cache
        j = self.web.get("/api/tvapp/releases?refresh=1").json()
        self.assertEqual((j["cached"], j["throttled"]), (True, True))
        self.assertEqual(len(self.gh.calls), 1)
        # after 30 s: conditional request (304)
        self.f.rel_cache["mono"] -= tvfetch.REFRESH_GAP + 1
        j = self.web.get("/api/tvapp/releases?refresh=1").json()
        self.assertEqual((j["cached"], j["throttled"], len(j["items"])), (False, False, 4))
        self.assertEqual(len(self.gh.calls), 2)
        # TTL over: refetch
        self.f.rel_cache["mono"] -= tvfetch.LIST_TTL + 1
        self.web.get("/api/tvapp/releases")
        self.assertEqual(len(self.gh.calls), 3)
        self.assertTrue(all("per_page=30" in c for c in self.gh.calls))

    def test_errors_clean(self):
        for resp, code, want in ((httpx.Response(403, headers={"x-ratelimit-remaining": "0"}), 429,
                                  "GitHub rate limit reached; try later"),
                                 (httpx.Response(429), 429, "GitHub rate limit reached; try later"),
                                 (httpx.Response(500, text="Traceback secret"), 502, "GitHub HTTP 500"),
                                 (httpx.Response(200, text="{nope"), 502, "bad answer from GitHub"),
                                 (httpx.Response(200, json={"a": 1}), 502, "bad answer from GitHub")):
            self.gh.api = resp
            self.f.rel_cache = None
            r = self.web.get("/api/tvapp/releases")
            self.assertEqual((r.status_code, r.json()), (code, {"error": want}))

        async def boom(req):
            raise httpx.ConnectError("token=abc at secret-host.invalid")

        main._inner.state.tvfetch = tvfetch.Fetcher(self.s, self.d, self.set, httpx.MockTransport(boom))
        r = self.web.get("/api/tvapp/releases")
        self.assertEqual((r.status_code, r.json()), (502, {"error": "GitHub unreachable (ConnectError)"}))


class Fetch(Base):
    def post(self, tag):
        return self.web.post("/api/tvapp/fetch", json={"tag": tag})

    def test_happy_path(self):
        self.store("1.2", 34)
        r = self.post("v1.3")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["result"], {"version": "1.3", "code": 36, "stored": True})
        self.assertEqual((self.s.current["versionName"], self.s.current["versionCode"], self.s.previous["versionName"]),
                         ("1.3", 36, "1.2"))
        self.assertTrue(any("releases/tags/v1.3" in c for c in self.gh.calls))  # no list loaded: tag API
        self.assertFalse(list(self.s.root.glob(".up-*")))
        r = self.post("v1.2.1")  # 35 < 36
        self.assertEqual((r.status_code, r.json()["error"]), (409, tvfetch.OLDER))

    def test_prerelease_and_list_cache(self):
        self.web.get("/api/tvapp/releases")
        n = len(self.gh.calls)
        r = self.post("v1.2.1")
        self.assertEqual((r.status_code, self.s.current["versionCode"]), (200, 35))
        self.assertFalse(any("releases/tags" in c for c in self.gh.calls[n:]))  # taken from the cached list

    def test_bad_tags(self):
        for t in ("../../etc", "v1.2/../../x", "v1.2?x=1", "1", "v1.2.3.4.5", "v" + "1" * 30, "1.2 ", "%2e%2e",
                  "v1.2#a", 12, None, ["v1.2"], "v1.2\n"):
            r = self.post(t)
            self.assertEqual(r.status_code, 400, t)
        for body in (b"nope", b"[]", b"", b"x" * 2000):
            self.assertEqual(self.web.post("/api/tvapp/fetch", content=body).status_code, 400)
        self.assertEqual(self.gh.calls, [])

    def test_not_found_and_assets(self):
        self.assertEqual(self.post("v9.9").status_code, 404)
        self.assertEqual(self.post("v1.0").status_code, 404)  # draft
        r = self.post("v1.1")
        self.assertEqual((r.status_code, r.json()["error"]), (400, "release has no zapp-tv-1.1.apk.sha256 asset"))
        self.assertIsNone(self.s.current)

    def test_sha_mismatch(self):
        rel, files = release("1.3", 36)
        files["zapp-tv-1.3.apk.sha256"] = b"0" * 64
        self.gh = GH([(rel, files)])
        main._inner.state.tvfetch = tvfetch.Fetcher(self.s, self.d, self.set, httpx.MockTransport(self.gh))
        r = self.post("v1.3")
        self.assertEqual((r.status_code, r.json()["error"]), (502, "sha256 mismatch: APK not stored"))
        self.assertIsNone(self.s.current)
        self.assertFalse(list(self.s.root.glob(".up-*")))
        self.assertFalse(self.s.busy)

    def test_redirect_off_github(self):
        self.gh.redirect = "https://evil.example.com/{n}"
        r = self.post("v1.3")
        self.assertEqual((r.status_code, r.json()["error"]), (502, "download left github.com"))
        self.assertFalse(any("evil" in c for c in self.gh.calls))
        self.assertIsNone(self.s.current)

    def test_older_by_name_no_download(self):
        self.store("1.3", 36)
        n = len(self.gh.calls)
        for t in ("v1.2", "v1.3"):
            r = self.post(t)
            self.assertEqual((r.status_code, r.json()["error"]), (409, tvfetch.OLDER))
        self.assertFalse(any("objects." in c for c in self.gh.calls[n:]))

    def test_wrong_package(self):
        bad = apkfix.apk(package="com.example.other", code=36, name="1.3")
        self.gh = GH([release("1.3", 36, data=bad)])
        main._inner.state.tvfetch = tvfetch.Fetcher(self.s, self.d, self.set, httpx.MockTransport(self.gh))
        r = self.post("v1.3")
        self.assertEqual(r.status_code, 400)
        self.assertIn("expected com.brxdy22.zapp", r.json()["error"])

    def test_busy(self):
        self.s.busy = True
        r = self.post("v1.3")
        self.assertEqual((r.status_code, r.json()["error"]), (409, "a fetch or upload is running; try again"))
        self.s.busy = False

        async def held():
            async with self.f.lock:
                with self.assertRaises(tvfetch.Fail) as e:
                    await self.f.fetch_tag("v1.3")
                return e.exception.status

        self.assertEqual(asyncio.run(held()), 409)
        self.assertIsNone(self.s.current)


class Access(Base):
    def test_device_and_kid(self):
        code, _ = self.d.start()
        did = self.d.approve(code, "TV")["id"]
        tok = next(e["token"] for e in self.d.pending.values() if e["id"] == did)
        h = {"Authorization": f"Bearer {tok}", "X-Zapp-App": "ZappTV/1.0"}
        self.tv.get("/api/device/me", headers=h)
        self.assertEqual(self.tv.get("/api/tvapp/releases", headers=h).status_code, 403)
        self.assertEqual(self.tv.post("/api/tvapp/fetch", headers=h, json={"tag": "v1.3"}).status_code, 403)
        self.assertEqual(self.gh.calls, [])
        k = kids.Kids(self.conn)
        k.cfg[7] = {"groups": [1]}
        k.ranks[7] = (0, 0)
        self.assertTrue(k.refuse(7, "/api/tvapp/releases", "GET"))
        self.assertTrue(k.refuse(7, "/api/tvapp/fetch", "POST"))

    def test_admin_only(self):
        async def verify(user, pw, ip):
            if user not in ("alice", "boss") or pw != "test-pass":
                raise LoginError(401)
            return {"uid": 2 if user == "alice" else 3, "username": user, "level": 1 if user == "alice" else 10}

        main._inner.state.auth = auth.Auth(self.conn, verify)
        self.assertEqual(TestClient(main.app).get("/api/tvapp/releases").status_code, 401)
        alice = TestClient(main.app)
        alice.post("/api/auth/login", json={"username": "alice", "password": "test-pass"})
        self.assertEqual(alice.get("/api/tvapp/releases").status_code, 403)
        self.assertEqual(alice.post("/api/tvapp/fetch", json={"tag": "v1.3"}).status_code, 403)
        self.assertEqual(self.gh.calls, [])
        boss = TestClient(main.app)
        boss.post("/api/auth/login", json={"username": "boss", "password": "test-pass"})
        self.assertEqual(boss.get("/api/tvapp/releases").status_code, 200)
        self.assertEqual(boss.post("/api/tvapp/fetch", json={"tag": "v1.3"}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
