"""1.1-dev5: TV app fetch from GitHub Releases (tvfetch.py), fake HTTP only (httpx.MockTransport, no network):
release parse (draft / pre-release skipped), asset pick, sha256 required + must match, versionCode from the json
asset or the notes, redirect host allow-list, size cap, no downgrade, one fetch at a time, ETag, auto modes,
admin only + device token 403, settings validation."""
import asyncio
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import httpx
from starlette.testclient import TestClient

from zapp import auth, db, devices, kids, main, settings, tvapp, tvfetch
from zapp.dispatcharr import LoginError
from zapp.settings import Settings

import apkfix

APK = apkfix.apk(code=31, name="1.1")  # 1.1-dev13: real tiny zip + binary manifest (1.1 / 31)


def apk_for(v, code):
    return APK if (v, code) == ("1.1", 31) else apkfix.apk(code=code, name=v)
REPO = tvfetch.DEFAULT_REPO
DL = "https://github.com/" + REPO + "/releases/download/v{v}/{n}"


def rel(v="1.1", code=31, data=None, sha=True, meta=True, body="", tag=None, extra=None, size=None, **kw):
    data = apk_for(v, code) if data is None else data
    a = [{"name": f"zapp-tv-{v}.apk", "browser_download_url": DL.format(v=v, n=f"zapp-tv-{v}.apk"),
          "size": len(data) if size is None else size}]
    if sha:
        a.append({"name": f"zapp-tv-{v}.apk.sha256", "browser_download_url": DL.format(v=v, n=f"zapp-tv-{v}.apk.sha256"),
                  "size": 90})
    if meta:
        a.append({"name": f"zapp-tv-{v}.json", "browser_download_url": DL.format(v=v, n=f"zapp-tv-{v}.json"), "size": 50})
    return {"tag_name": tag or f"v{v}", "draft": False, "prerelease": False, "body": body, "assets": a + (extra or []),
            **kw}


class Fake:
    """Routes: the API answer + asset bodies; asset URLs redirect once to a githubusercontent host."""

    def __init__(self, release, files=None, redirect="https://objects.githubusercontent.com/x/{n}"):
        self.release, self.files, self.redirect = release, dict(files or {}), redirect
        self.calls, self.etag, self.gate = [], '"e1"', None

    async def __call__(self, req):
        self.calls.append(str(req.url))
        assert req.headers["user-agent"] == "zapp"
        assert "authorization" not in req.headers
        u = req.url
        if u.host == "api.github.com":
            if self.release is None:
                return httpx.Response(404, json={"message": "Not Found"})
            if isinstance(self.release, httpx.Response):
                return self.release
            if req.headers.get("if-none-match") == self.etag:
                return httpx.Response(304)
            return httpx.Response(200, json=self.release, headers={"etag": self.etag})
        if u.host == "github.com":
            n = u.path.rsplit("/", 1)[1]
            return httpx.Response(302, headers={"location": self.redirect.format(n=n)})
        n = u.path.rsplit("/", 1)[1]
        if self.gate is not None:
            await self.gate.wait()
        if n not in self.files:
            return httpx.Response(404)
        return httpx.Response(200, content=self.files[n])


def files(v="1.1", code=31, data=None, sha=None):
    data = apk_for(v, code) if data is None else data
    return {f"zapp-tv-{v}.apk": data,
            f"zapp-tv-{v}.apk.sha256": f"{sha or hashlib.sha256(data).hexdigest()}  zapp-tv-{v}.apk\n".encode(),
            f"zapp-tv-{v}.json": json.dumps({"versionName": v, "versionCode": code}).encode()}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.st = tvapp.Store(Path(self.tmp.name) / "tvapp")
        self.set = Settings(self.conn)
        self.d = devices.Devices(self.conn)
        self.d.tvapp = self.st

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def fetcher(self, fake):
        return tvfetch.Fetcher(self.st, self.d, self.set, httpx.MockTransport(fake))

    def go(self, f, **kw):
        return asyncio.run(f.run(**kw))


class Parse(unittest.TestCase):
    def test_release(self):
        r = tvfetch.parse_release(rel("1.2.3"))
        self.assertEqual((r["version"], r["apk"]["size"]), ("1.2.3", len(apk_for("1.2.3", 31))))
        self.assertTrue(r["sha"].endswith("zapp-tv-1.2.3.apk.sha256"))
        for bad in (rel(draft=True), rel(prerelease=True), [], None, {"tag_name": "v1.1", "assets": []}):
            with self.assertRaises(tvfetch.Fail):
                tvfetch.parse_release(bad)

    def test_asset_pick(self):
        # tag not a plain version: the single zapp-tv-<ver>.apk asset wins; others ignored
        r = tvfetch.parse_release(rel("1.4", tag="TV 1.4", extra=[
            {"name": "notes.txt", "browser_download_url": DL.format(v="1.4", n="notes.txt"), "size": 3},
            {"name": "zapp-tv-../x.apk", "browser_download_url": DL.format(v="1.4", n="x"), "size": 3}]))
        self.assertEqual(r["version"], "1.4")
        two = rel("1.4", tag="latest", extra=[{"name": "zapp-tv-1.5.apk", "browser_download_url": DL.format(v="1", n="a"),
                                               "size": 9}])
        with self.assertRaises(tvfetch.Fail):
            tvfetch.parse_release(two)
        with self.assertRaisesRegex(tvfetch.Fail, "sha256"):
            tvfetch.parse_release(rel(sha=False))
        with self.assertRaisesRegex(tvfetch.Fail, "80 MB"):
            tvfetch.parse_release(rel(size=tvapp.MAX_APK + 1))
        evil = rel()
        evil["assets"][0]["browser_download_url"] = "https://evil.example.com/zapp-tv-1.1.apk"
        with self.assertRaisesRegex(tvfetch.Fail, "github"):
            tvfetch.parse_release(evil)

    def test_code_from(self):
        self.assertEqual(tvfetch.code_from(b'{"versionName": "1.1", "versionCode": 31}', "", "1.1"), 31)
        self.assertIsNone(tvfetch.code_from(b'{"versionName": "1.2", "versionCode": 31}', "", "1.1"))
        self.assertIsNone(tvfetch.code_from(b'{"versionName": "1.1", "versionCode": "31"}', "", "1.1"))
        self.assertEqual(tvfetch.code_from(None, "Notes\n\n- versionCode: 32\nmore", "1.1"), 32)
        self.assertEqual(tvfetch.code_from(None, "versionCode = `33`", "1.1"), 33)
        self.assertIsNone(tvfetch.code_from(None, "versionCode: 1\nversionCode: 2", "1.1"))  # ambiguous
        self.assertIsNone(tvfetch.code_from(None, "no code here", "1.1"))
        self.assertIsNone(tvfetch.code_from(None, "versionCode: 0", "1.1"))

    def test_allowed_hosts(self):
        for u in ("https://github.com/a", "https://api.github.com/x", "https://objects.githubusercontent.com/y",
                  "https://release-assets.githubusercontent.com/z", "https://github.com:443/a"):
            self.assertTrue(tvfetch.allowed(u), u)
        for u in ("http://github.com/a", "https://github.com.evil.com/a", "https://evilgithub.com/a",
                  "https://user@github.com/a", "https://github.com:8443/a", "https://githubusercontent.com.x/a",
                  "ftp://github.com/a", "", None, "https://127.0.0.1/a", "https://10.0.0.1/"):
            self.assertFalse(tvfetch.allowed(u), u)

    def test_repo_setting(self):
        for ok in (REPO, "a/b", "some-org/repo.name_x"):
            self.assertTrue(tvfetch.ok_repo(ok), ok)
        for bad in ("", "a", "a/b/c", "../x", "a/..", "a/.", "-a/b", "a b/c", "https://github.com/a/b", 5, None,
                    "a/" + "x" * 101):
            self.assertFalse(tvfetch.ok_repo(bad), bad)
        self.assertEqual(settings.clean({"tvAppAuto": "update", "tvAppRepo": "a/b"}),
                         {"tvAppAuto": "update", "tvAppRepo": "a/b"})
        for bad in ({"tvAppAuto": "on"}, {"tvAppAuto": True}, {"tvAppRepo": "x"}, {"tvAppRepo": "a/../b/c"}):
            self.assertIsNone(settings.clean(bad), bad)
        self.assertEqual((settings.DEFAULTS["tvAppAuto"], settings.DEFAULTS["tvAppRepo"]), ("off", REPO))


class Fetch(Base):
    def test_stores_new_apk(self):
        fake = Fake(rel(), files())
        f = self.fetcher(fake)
        r = self.go(f)
        self.assertEqual((r["ok"], r["version"], r["stored"], r["error"]), (True, "1.1", True, None))
        self.assertEqual((self.st.current["versionName"], self.st.current["versionCode"]), ("1.1", 31))
        self.assertEqual(self.st.current["sha256"], hashlib.sha256(APK).hexdigest())
        self.assertEqual(self.st.path().read_bytes(), APK)
        self.assertEqual(f.remote, {"version": "1.1", "code": 31})
        self.assertFalse(list(self.st.root.glob(".up-*")))
        self.assertFalse(self.st.busy)
        # again: conditional request (304), same code -> nothing downloaded
        n = len(fake.calls)
        r = self.go(f)
        self.assertEqual((r["ok"], r["stored"]), (True, False))
        self.assertEqual(fake.calls[n:], ["https://api.github.com/repos/" + REPO + "/releases/latest"])

    def test_code_from_notes(self):
        fs = files("1.1", 40)
        del fs["zapp-tv-1.1.json"]
        r = self.go(self.fetcher(Fake(rel("1.1", 40, meta=False, body="TV app\n\nversionCode: 40\n"), fs)))
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.st.current["versionCode"], 40)

    def test_code_from_apk_only(self):  # 1.1-dev13: no .json asset, no notes line: the APK manifest is enough
        fs = files("1.1", 41)
        del fs["zapp-tv-1.1.json"]
        r = self.go(self.fetcher(Fake(rel("1.1", 41, meta=False), fs)))
        self.assertEqual((r["ok"], r["stored"]), (True, True), r)
        self.assertEqual((self.st.current["versionName"], self.st.current["versionCode"]), ("1.1", 41))

    def test_hint_disagrees_with_apk(self):  # 1.1-dev13: .json / notes hint differs from the manifest -> fail
        fs = files("1.1", 41)
        fs["zapp-tv-1.1.json"] = json.dumps({"versionName": "1.1", "versionCode": 40}).encode()
        r = self.go(self.fetcher(Fake(rel("1.1", 41), fs)))
        self.assertFalse(r["ok"])
        self.assertIn("versionCode 40", r["error"])
        self.assertIn("APK has 41", r["error"])
        self.assertIsNone(self.st.current)
        self.assertFalse(list(self.st.root.glob(".up-*")))
        fs = files("1.1", 41)
        del fs["zapp-tv-1.1.json"]
        r = self.go(self.fetcher(Fake(rel("1.1", 41, meta=False, body="versionCode: 39"), fs)))
        self.assertIn("APK has 41", r["error"])

    def test_apk_manifest_checked(self):  # 1.1-dev13: wrong package / version name / no manifest -> not stored
        for data, want in ((apkfix.apk(package="com.example.other", code=31, name="1.1"), "expected com.brxdy22.zapp"),
                           (apkfix.apk(code=31, name="1.9"), "differs from the release version 1.1"),
                           (b"PK\x03\x04" + bytes(300), "cannot read the APK")):
            r = self.go(self.fetcher(Fake(rel(data=data), files(data=data))))
            self.assertFalse(r["ok"])
            self.assertIn(want, r["error"])
            self.assertIsNone(self.st.current)
            self.assertFalse(list(self.st.root.glob(".up-*")))
            self.assertFalse(self.st.busy)

    def test_sha_mismatch_aborts(self):
        r = self.go(self.fetcher(Fake(rel(), files(sha="0" * 64))))
        self.assertEqual((r["ok"], r["error"]), (False, "sha256 mismatch: APK not stored"))
        self.assertIsNone(self.st.current)
        self.assertFalse(list(self.st.root.glob(".up-*")))
        self.assertFalse(self.st.busy)

    def test_missing_or_bad_sha_asset(self):
        r = self.go(self.fetcher(Fake(rel(sha=False), files())))
        self.assertFalse(r["ok"])
        self.assertIn(".sha256", r["error"])
        fs = files()
        fs["zapp-tv-1.1.apk.sha256"] = b"nope"
        r = self.go(self.fetcher(Fake(rel(), fs)))
        self.assertEqual((r["ok"], r["error"]), (False, "bad .sha256 asset"))
        self.assertIsNone(self.st.current)

    def test_redirect_allow_list(self):
        for bad in ("https://evil.example.com/{n}", "http://objects.githubusercontent.com/{n}",
                    "https://127.0.0.1/{n}"):
            fake = Fake(rel(), files(), redirect=bad)
            r = self.go(self.fetcher(fake))
            self.assertEqual((r["ok"], r["error"]), (False, "download left github.com"), bad)
            self.assertFalse(any("evil" in c or "127.0.0.1" in c or c.startswith("http:") for c in fake.calls))
        self.assertIsNone(self.st.current)

    def test_redirect_loop(self):
        fake = Fake(rel(), files(), redirect="https://github.com/loop/{n}")
        r = self.go(self.fetcher(fake))
        self.assertEqual((r["ok"], r["error"]), (False, "too many redirects"))

    def test_size_cap_and_size_check(self):
        big = APK + b"x" * 100
        r = self.go(self.fetcher(Fake(rel(), files(data=big))))  # more bytes than the asset says
        self.assertFalse(r["ok"])
        self.assertIn("bigger", r["error"])
        old = tvapp.MAX_APK
        tvapp.MAX_APK = 300
        try:
            r = self.go(self.fetcher(Fake(rel(size=290), files())))
            self.assertFalse(r["ok"])
            self.assertIn("80 MB", r["error"])
        finally:
            tvapp.MAX_APK = old
        r = self.go(self.fetcher(Fake(rel(size=len(APK) + 5), files())))  # fewer bytes than the asset says
        self.assertEqual((r["ok"], r["error"]), (False, "APK size differs from the release"))
        notzip = b"XX" + APK[2:]
        r = self.go(self.fetcher(Fake(rel(data=notzip), files(data=notzip))))
        self.assertEqual((r["ok"], r["error"]), (False, "not an APK (zip) file"))
        self.assertIsNone(self.st.current)
        self.assertFalse(list(self.st.root.glob(".up-*")))

    def test_no_downgrade(self):
        t = self.st.root
        t.mkdir(parents=True, exist_ok=True)
        (t / ".up-x").write_bytes(APK)
        self.st.commit(t / ".up-x", "1.2", 32, len(APK), hashlib.sha256(APK).hexdigest())
        for code in (31, 32):
            fake = Fake(rel("1.1", code), files("1.1", code))
            r = self.go(self.fetcher(fake))
            self.assertEqual((r["ok"], r["stored"], r["version"]), (True, False, "1.1"))
            self.assertFalse(any(c.endswith((".apk", ".sha256")) for c in fake.calls))  # only the API + json
        self.assertEqual(self.st.current["versionName"], "1.2")

    def test_errors_clean(self):
        for answer, err in ((None, "no release found"), (httpx.Response(500), "GitHub HTTP 500"),
                            (httpx.Response(403, headers={"x-ratelimit-remaining": "0"}), "rate limit"),
                            (httpx.Response(200, content=b"{nope"), "bad answer")):
            r = self.go(self.fetcher(Fake(answer)))
            self.assertFalse(r["ok"])
            self.assertIn(err, r["error"])

        def down(req):
            raise httpx.ConnectError("no route")
        r = self.go(tvfetch.Fetcher(self.st, self.d, self.set, httpx.MockTransport(down)))
        self.assertEqual((r["ok"], r["error"]), (False, "GitHub unreachable (ConnectError)"))

    def test_prerelease_skipped(self):
        r = self.go(self.fetcher(Fake(rel(prerelease=True), files())))
        self.assertFalse(r["ok"])
        self.assertIn("pre-release", r["error"])
        self.assertIsNone(self.st.current)

    def test_one_at_a_time(self):
        fake = Fake(rel(), files())
        f = self.fetcher(fake)

        async def both():
            fake.gate = asyncio.Event()
            a = asyncio.create_task(f.run())
            await asyncio.sleep(0.05)
            self.assertTrue(f.lock.locked())
            b = await f.run()
            fake.gate.set()
            return await a, b
        a, b = asyncio.run(both())
        self.assertTrue(a["stored"])
        self.assertTrue(b.get("busy"))
        self.st.busy = True  # a manual upload runs: the fetch refuses, store untouched
        self.st.clear()
        r = self.go(self.fetcher(Fake(rel("1.3", 33), files("1.3", 33))))
        self.assertEqual((r["ok"], r["error"]), (False, "a fetch or upload is running; try again"))
        self.assertIsNone(self.st.current)

    def test_modes(self):
        did_old = self.d.approve(self.d.start()[0], "Old")["id"]
        did_new = self.d.approve(self.d.start()[0], "New")["id"]
        did_failed = self.d.approve(self.d.start()[0], "Failed")["id"]
        self.d.meta[did_old]["app"] = "1.0"
        self.d.meta[did_new]["app"] = "1.1"
        self.d.meta[did_failed]["app"] = "1.0"
        self.d.ustat[did_failed] = {"state": "failed", "detail": None, "pct": None, "at": 1}
        f = self.fetcher(Fake(rel(), files()))
        self.assertEqual(f.cfg(), ("off", REPO))
        self.set.put({"tvAppAuto": "fetch"})
        self.go(f)
        self.assertEqual(self.st.current["versionName"], "1.1")
        self.assertFalse(self.d.upd)  # fetch: no TV asked
        self.set.put({"tvAppAuto": "update"})
        self.go(f)
        self.assertEqual(self.d.upd, {did_old: True})  # update: only the older TV (failed one left alone)
        v = f.view()["auto"]
        self.assertEqual((v["mode"], v["repo"], v["last"]["ok"]), ("update", REPO, True))

    def test_auto_loop(self):
        fake = Fake(rel(), files())
        f = self.fetcher(fake)
        old = (tvfetch.BOOT_DELAY, tvfetch.WAKE)
        tvfetch.BOOT_DELAY, tvfetch.WAKE = 0, 0.05

        async def loop(mode, kick=None):
            self.set.put({"tvAppAuto": mode})
            orig = tvfetch.random.uniform
            tvfetch.random.uniform = lambda a, b: 0
            try:
                f.start()
                await asyncio.sleep(0.3)
                if kick:
                    self.set.put({"tvAppAuto": kick})
                    f.kick()
                    await asyncio.sleep(0.3)
            finally:
                tvfetch.random.uniform = orig
                await f.close()
        try:
            asyncio.run(loop("off"))
            self.assertEqual(fake.calls, [])  # off: never calls out
            self.assertIsNone(self.st.current)
            asyncio.run(loop("off", kick="fetch"))
            self.assertEqual(self.st.current["versionName"], "1.1")
            self.assertEqual(sum("api.github.com" in c for c in fake.calls), 1)  # once, then daily
        finally:
            tvfetch.BOOT_DELAY, tvfetch.WAKE = old


class Api(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        st = main._inner.state
        st.db = self.conn
        st.settings = self.set = Settings(self.conn)
        st.auth = self.a = auth.Auth(self.conn, required=False)
        st.devices = self.d = devices.Devices(self.conn)
        st.tvapp = self.d.tvapp = self.s = tvapp.Store(Path(self.tmp.name) / "tvapp")
        self.fake = Fake(rel(), files())
        st.tvfetch = self.f = tvfetch.Fetcher(self.s, self.d, self.set, httpx.MockTransport(self.fake))
        self.web = TestClient(main.app)
        self.tv = TestClient(main.app, raise_server_exceptions=False)

    def tearDown(self):
        for k in ("db", "settings", "auth", "devices", "tvapp", "tvfetch", "kids"):
            if hasattr(main._inner.state, k):
                delattr(main._inner.state, k)
        self.conn.close()
        self.tmp.cleanup()

    def test_check_and_get(self):
        j = self.web.get("/api/tvapp").json()
        self.assertEqual(j["auto"], {"mode": "off", "repo": REPO, "last": None, "running": False,
                                     "approve": "on"})
        self.assertIsNone(j["latest_remote"])
        r = self.web.post("/api/tvapp/check")
        self.assertEqual(r.status_code, 200)
        j = r.json()
        self.assertEqual((j["result"]["ok"], j["result"]["stored"]), (True, True))
        self.assertEqual(j["current"]["versionName"], "1.1")
        self.assertEqual(j["latest_remote"], {"version": "1.1", "code": 31})
        self.assertEqual(self.web.get("/api/tvapp").json()["auto"]["last"]["version"], "1.1")
        self.assertIn(self.web.get("/api/tvapp/check").status_code, (404, 405))
        # settings PUT validated, GET shows the new mode
        self.assertEqual(self.web.put("/api/settings", json={"tvAppAuto": "nope"}).status_code, 400)
        self.assertEqual(self.web.put("/api/settings", json={"tvAppRepo": "x/../../y"}).status_code, 400)
        self.assertEqual(self.web.put("/api/settings", json={"tvAppAuto": "update", "tvAppRepo": "a/b"}).status_code, 200)
        self.assertEqual(self.web.get("/api/tvapp").json()["auto"]["mode"], "update")
        self.assertEqual(self.web.get("/api/tvapp").json()["auto"]["repo"], "a/b")

    def test_device_token_403(self):
        code, _ = self.d.start()
        did = self.d.approve(code, "TV")["id"]
        tok = next(e["token"] for e in self.d.pending.values() if e["id"] == did)
        h = {"Authorization": f"Bearer {tok}", "X-Zapp-App": "ZappTV/1.0"}
        self.tv.get("/api/device/me", headers=h)
        self.assertEqual(self.tv.post("/api/tvapp/check", headers=h).status_code, 403)
        self.assertEqual(self.tv.put("/api/settings", headers=h, json={"tvAppAuto": "update"}).status_code, 403)
        self.assertEqual(self.fake.calls, [])

    def test_admin_only(self):
        async def verify(user, pw, ip):
            if user not in ("alice", "boss") or pw != "test-pass":
                raise LoginError(401)
            return {"uid": 2 if user == "alice" else 3, "username": user, "level": 1 if user == "alice" else 10}

        main._inner.state.auth = auth.Auth(self.conn, verify)
        self.assertEqual(TestClient(main.app).post("/api/tvapp/check").status_code, 401)
        self.web.post("/api/auth/login", json={"username": "alice", "password": "test-pass"})
        r = self.web.post("/api/tvapp/check")
        self.assertEqual((r.status_code, r.json().get("code")), (403, "admin"))
        r = self.web.put("/api/settings", json={"tvAppAuto": "update"})
        self.assertEqual((r.status_code, r.json().get("code")), (403, "admin"))
        self.assertEqual(self.fake.calls, [])
        boss = TestClient(main.app)
        boss.post("/api/auth/login", json={"username": "boss", "password": "test-pass"})
        self.assertEqual(boss.post("/api/tvapp/check").status_code, 200)
        self.assertEqual(self.s.current["versionName"], "1.1")

    def test_kid_refused(self):
        k = kids.Kids(self.conn)
        k.cfg[7] = {"groups": [1]}
        k.ranks[7] = (0, 0)
        self.assertTrue(k.refuse(7, "/api/tvapp/check", "POST"))
        self.assertTrue(devices.denied("/api/tvapp/check"))


if __name__ == "__main__":
    unittest.main()
