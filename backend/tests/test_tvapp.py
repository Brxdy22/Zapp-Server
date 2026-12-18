"""1.1-dev4: TV app (APK) store + update routes: upload validation, size cap, traversal, admin only, device scope,
Range download, requested lifecycle, status, 204 when not newer, older() with the stored version, kid unaffected."""
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from zapp import auth, db, devices, kids, main, tvapp
from zapp.dispatcharr import LoginError
from zapp.settings import Settings

import apkfix

APK = apkfix.apk(code=31, name="1.1")  # 1.1-dev13: a tiny real zip with a binary manifest (1.1 / 31)
_DEF = object()


def apk_for(name, code):
    """A fixture APK whose manifest says name / code (fallback: APK)."""
    try:
        return APK if (name, str(code)) == ("1.1", "31") else apkfix.apk(code=int(code), name=str(name))
    except Exception:  # bad values on purpose (validation tests): any zip
        return APK


def form(name="1.1", code="31", data=_DEF, filename="zapp-tv.apk", extra=None):
    if data is _DEF:
        data = apk_for(name, code)
    files = {"file": (filename, data, "application/vnd.android.package-archive")} if data is not None else None
    f = {"versionName": name, "versionCode": code, **(extra or {})}
    return {"data": {k: v for k, v in f.items() if v is not None}, "files": files}


class Store(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "tvapp"
        self.root.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, st, name, code, data=APK):
        t = self.root / ".up-x"
        t.write_bytes(data)
        return st.commit(t, name, code, len(data), hashlib.sha256(data).hexdigest())

    def test_keep_newest_and_previous(self):
        st = tvapp.Store(self.root)
        self.assertEqual(st.view(), {"current": None, "previous": None})
        self.put(st, "1.1", 31)
        self.put(st, "1.2", 32)
        self.put(st, "1.3", 33)
        self.assertEqual((st.current["versionName"], st.previous["versionName"]), ("1.3", "1.2"))
        names = sorted(p.name for p in self.root.iterdir())
        self.assertEqual(names, ["meta.json", "zapp-tv-1.2.apk", "zapp-tv-1.2.sha256", "zapp-tv-1.3.apk",
                                 "zapp-tv-1.3.sha256"])
        side = (self.root / "zapp-tv-1.3.sha256").read_text()
        self.assertEqual(side, f"{hashlib.sha256(APK).hexdigest()}  zapp-tv-1.3.apk\n")
        self.put(st, "1.3", 34)  # same name: replaced, previous kept
        self.assertEqual((st.current["versionCode"], st.previous["versionName"]), (34, "1.2"))
        again = tvapp.Store(self.root)  # reload from meta.json
        self.assertEqual(again.view(), st.view())
        meta = json.loads((self.root / "meta.json").read_text())
        self.assertEqual(set(meta), {"versionName", "versionCode", "size", "sha256", "uploaded", "previous"})
        st.clear()
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), [])
        self.assertEqual(tvapp.Store(self.root).view(), {"current": None, "previous": None})

    def test_bad_meta_and_leftovers(self):
        (self.root / "meta.json").write_text('{"versionName": "../../etc", "versionCode": 1, "size": 1, '
                                             '"sha256": "' + "0" * 64 + '", "uploaded": 1}')
        (self.root / ".up-dead").write_bytes(b"x")
        st = tvapp.Store(self.root)
        self.assertIsNone(st.current)
        self.assertFalse((self.root / ".up-dead").exists())
        (self.root / "meta.json").write_text("{nope")
        self.assertIsNone(tvapp.Store(self.root).current)
        st = tvapp.Store(self.root / "missing")  # no dir yet: fine
        self.assertIsNone(st.current)

    def test_apk_name_safe(self):
        self.assertEqual(tvapp.apk_name("1.1.1"), "zapp-tv-1.1.1.apk")
        for bad in ("../1.1", "1.1/../x", "1", "1.1.1.1.1", "1.a", "", None, "1.1\n", "1.1-rc1"):
            with self.assertRaises(ValueError, msg=bad):
                tvapp.apk_name(bad)

    def test_older_with_stored(self):
        self.assertTrue(devices.older("1.0", "1.1"))
        self.assertTrue(devices.older("1.1-rc1", "1.1"))
        self.assertFalse(devices.older("1.1", "1.1.0"))
        self.assertFalse(devices.older("1.2", "1.1.9"))
        self.assertFalse(devices.older(None, "1.1"))


class Api(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        st = main._inner.state
        st.db = self.conn
        st.settings = Settings(self.conn)
        st.auth = self.a = auth.Auth(self.conn, required=False)
        st.devices = self.d = devices.Devices(self.conn)
        st.tvapp = self.d.tvapp = self.s = tvapp.Store(Path(self.tmp.name) / "tvapp")
        self.web = TestClient(main.app)
        self.tv = TestClient(main.app, raise_server_exceptions=False)

    def tearDown(self):
        for k in ("db", "settings", "auth", "devices", "tvapp", "kids"):
            if hasattr(main._inner.state, k):
                delattr(main._inner.state, k)
        self.conn.close()
        self.tmp.cleanup()

    def pair(self, name="Living room", app="1.0"):
        code, _ = self.d.start()
        did = self.d.approve(code, name)["id"]
        tok = next(e["token"] for e in self.d.pending.values() if e["id"] == did)
        h = {"Authorization": f"Bearer {tok}", "X-Zapp-App": f"ZappTV/{app}"}
        self.tv.get("/api/device/me", headers=h)
        return did, h

    def up(self, **kw):
        return self.web.post("/api/tvapp", **form(**kw))

    def test_upload_and_validation(self):
        self.assertEqual(self.web.get("/api/tvapp").json(), {"current": None, "previous": None})
        for kw, code in (({"name": "1"}, 400), ({"name": "../1.1"}, 400), ({"name": "1.1/.."}, 400),
                         ({"code": "x"}, 400), ({"code": "0"}, 400), ({"code": "-3"}, 400),
                         ({"code": "99999999999"}, 400), ({"data": b"MZ not a zip" * 10}, 400),
                         ({"data": None}, 400), ({"data": b""}, 400)):
            r = self.up(**kw)
            self.assertEqual(r.status_code, code, (kw, r.text))
        self.assertEqual(self.web.post("/api/tvapp", json={"versionName": "1.1"}).status_code, 400)
        self.assertEqual(self.web.post("/api/tvapp", content=b"--x\r\n", headers={
            "content-type": "multipart/form-data; boundary=x"}).status_code, 400)
        r = self.up(filename="../../../etc/passwd")  # the uploaded file name is never used
        self.assertEqual(r.status_code, 200, r.text)
        cur = r.json()["current"]
        self.assertEqual((cur["versionName"], cur["versionCode"], cur["size"], cur["sha256"]),
                         ("1.1", 31, len(APK), hashlib.sha256(APK).hexdigest()))
        names = sorted(p.name for p in self.s.root.iterdir())
        self.assertEqual(names, ["meta.json", "zapp-tv-1.1.apk", "zapp-tv-1.1.sha256"])
        self.assertFalse(any(p.name == "passwd" for p in Path(self.tmp.name).rglob("*")))
        self.assertEqual(self.up(name="1.0", code="30").status_code, 409)  # lower versionCode
        r = self.up(name="1.2", code="32", extra={"note": "ignored"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["current"]["versionName"], r.json()["previous"]["versionName"]), ("1.2", "1.1"))
        self.assertEqual(self.web.delete("/api/tvapp").json(), {"current": None, "previous": None})
        self.assertEqual([p.name for p in self.s.root.iterdir()], [])

    def test_size_cap(self):
        old = tvapp.MAX_APK
        tvapp.MAX_APK = 4096
        try:
            r = self.up(data=apkfix.apk(pad=os.urandom(5000)))
            self.assertEqual(r.status_code, 413)
            r = self.web.post("/api/tvapp", content=b"x", headers={
                "content-type": "multipart/form-data; boundary=x", "content-length": str(4096 + tvapp.SLACK + 1)})
            self.assertEqual(r.status_code, 413)
        finally:
            tvapp.MAX_APK = old
        self.assertEqual([p.name for p in self.s.root.iterdir()], [])  # temp file dropped
        self.assertFalse(self.s.busy)

    def test_big_streamed_upload(self):
        data = apkfix.apk(pad=os.urandom(3 * 1024 * 1024 + 17))  # crosses the 1 MB flush and chunk edges
        r = self.up(data=data)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["current"]["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(self.s.path().read_bytes(), data)

    def test_device_flow(self):
        did, h = self.pair()
        self.assertEqual(self.tv.get("/api/device/app-update", headers=h).status_code, 204)  # nothing stored
        self.assertEqual(self.tv.get("/api/device/app-apk", headers=h).status_code, 404)
        self.assertNotIn("app_update", self.tv.get("/api/device/me", headers=h).json())
        self.assertEqual(self.up().status_code, 200)
        j = self.web.get("/api/devices").json()
        self.assertEqual(j["stored"], "1.1")
        row = j["devices"][0]
        self.assertEqual((row["available"], row["requested"], row["status"], row["old"]), ("1.1", False, None, True))
        r = self.tv.get("/api/device/app-update", headers=h)
        self.assertEqual(r.status_code, 200)
        o = r.json()
        self.assertEqual(o, {"version": "1.1", "code": 31, "sha256": hashlib.sha256(APK).hexdigest(),
                             "size": len(APK), "url": "/api/device/app-apk", "requested": False,
                             "approved": False, "run": 0})  # 1.1-dev7: approval on, no run yet
        me = self.tv.get("/api/device/me", headers=h).json()
        self.assertEqual(me["app_update"], {k: o[k] for k in ("version", "code", "sha256", "size", "requested", "approved", "run")})
        # same or newer than stored: 204
        for v in ("1.1", "1.1.0", "1.2"):
            r = self.tv.get("/api/device/app-update", headers={**h, "X-Zapp-App": f"ZappTV/{v}"})
            self.assertEqual(r.status_code, 204, v)
        self.tv.get("/api/device/me", headers=h)  # back on 1.0
        # download: full, Range, ETag, never gzip
        r = self.tv.get("/api/device/app-apk", headers={**h, "Accept-Encoding": "gzip"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, APK)
        self.assertEqual(r.headers["content-type"], tvapp.APK_TYPE)
        self.assertEqual(r.headers["etag"], f'"{o["sha256"]}"')
        self.assertNotIn("content-encoding", r.headers)
        self.assertEqual(r.headers["accept-ranges"], "bytes")
        r = self.tv.get("/api/device/app-apk", headers={**h, "Range": "bytes=100-", "Accept-Encoding": "gzip"})
        self.assertEqual(r.status_code, 206)
        self.assertEqual(r.content, APK[100:])
        self.assertEqual(r.headers["content-range"], f"bytes 100-{len(APK) - 1}/{len(APK)}")
        self.assertEqual(self.tv.head("/api/device/app-apk", headers=h).status_code, 200)
        # requested lifecycle
        self.assertTrue(self.web.post(f"/api/devices/{did}/update").json()["device"]["requested"])
        self.assertTrue(self.tv.get("/api/device/app-update", headers=h).json()["requested"])
        for b in ({"state": "downloading", "pct": 140}, {"state": "verifying"},
                  {"state": "failed", "detail": "x\n" * 200}):
            self.assertEqual(self.tv.post("/api/device/app-update/status", headers=h, json=b).status_code, 204)
        st = self.web.get("/api/devices").json()["devices"][0]["status"]
        self.assertEqual(st["state"], "failed")
        self.assertLessEqual(len(st["detail"]), tvapp.DETAIL_MAX)
        self.assertNotIn("\n", st["detail"])
        self.d.set_status(did, "downloading", pct=140)
        self.tv.post("/api/device/app-update/status", headers=h, json={"state": "downloading", "pct": 140})
        self.assertEqual(self.web.get("/api/devices").json()["devices"][0]["status"]["pct"], 100)
        for bad in ({"state": "rooted"}, {"state": "failed", "detail": 3}, {"state": "downloading", "pct": "5"},
                    [], {"state": "x" * 3000}):
            self.assertEqual(self.tv.post("/api/device/app-update/status", headers=h, json=bad).status_code, 400, bad)
        self.assertFalse(self.web.get("/api/devices").json()["devices"][0]["requested"])  # 1.1-dev6: failed ends it
        self.tv.post("/api/device/app-update/status", headers=h, json={"state": "installed"})
        row = self.web.get("/api/devices").json()["devices"][0]
        self.assertEqual((row["requested"], row["status"]["state"]), (False, "installed"))
        # requested also clears when the TV reports the stored version
        self.web.post(f"/api/devices/{did}/update")
        self.tv.get("/api/device/me", headers={**h, "X-Zapp-App": "ZappTV/1.1"})
        row = self.web.get("/api/devices").json()["devices"][0]
        # old only from TV_APP now (1.2: TV_APP 1.4 is above this test's stored 1.1), not from the stored APK
        self.assertEqual((row["requested"], row["available"], row["old"]), (False, None, devices.older("1.1")))
        self.assertEqual(self.web.post(f"/api/devices/{did}/update").status_code, 409)  # nothing newer
        self.assertEqual(self.web.post("/api/devices/999/update").status_code, 404)
        # revoke drops the in-memory state
        self.d.upd[did] = True
        self.d.revoke(did)
        self.assertEqual((self.d.upd, self.d.ustat), ({}, {}))

    def test_update_all(self):
        a, ha = self.pair("A", "1.0")
        b, hb = self.pair("B", "1.1")
        c, hc = self.pair("C", "0.9.6")
        self.assertEqual(self.web.post("/api/devices/update-all").json(), {"requested": 0})  # nothing stored
        self.up()
        self.assertEqual(self.web.post("/api/devices/update-all").json(), {"requested": 2})
        self.assertEqual({x["name"]: x["requested"] for x in self.web.get("/api/devices").json()["devices"]},
                         {"A": True, "B": False, "C": True})

    def test_web_routes_need_device(self):
        self.up()
        self.assertEqual(self.web.get("/api/device/app-update").status_code, 401)
        self.assertEqual(self.web.get("/api/device/app-apk").status_code, 401)
        self.assertEqual(self.web.post("/api/device/app-update/status", json={"state": "installed"}).status_code, 401)

    def test_device_scope(self):
        did, h = self.pair()
        self.up()
        for m, p in (("GET", "/api/tvapp"), ("POST", "/api/tvapp"), ("DELETE", "/api/tvapp"),
                     ("GET", "/api/devices"), ("POST", f"/api/devices/{did}/update"),
                     ("POST", "/api/devices/update-all")):
            kw = form() if (m, p) == ("POST", "/api/tvapp") else {}
            r = self.tv.request(m, p, headers=h, **kw)
            self.assertEqual(r.status_code, 403, (m, p))
        self.assertEqual(self.s.current["versionName"], "1.1")
        self.assertFalse(self.d.upd)

    def test_admin_only(self):
        async def verify(user, pw, ip):
            if user not in ("alice", "boss") or pw != "test-pass":
                raise LoginError(401)
            return {"uid": 2 if user == "alice" else 3, "username": user, "level": 1 if user == "alice" else 10}

        main._inner.state.auth = self.a = auth.Auth(self.conn, verify)
        self.assertEqual(TestClient(main.app).get("/api/tvapp").status_code, 401)
        self.assertEqual(self.web.post("/api/auth/login", json={"username": "alice", "password": "test-pass"})
                         .status_code, 200)
        for m, p in (("GET", "/api/tvapp"), ("POST", "/api/tvapp"), ("DELETE", "/api/tvapp"),
                     ("POST", "/api/devices/1/update"), ("POST", "/api/devices/update-all")):
            kw = form() if (m, p) == ("POST", "/api/tvapp") else {}
            r = self.web.request(m, p, **kw)
            self.assertEqual((r.status_code, r.json().get("code")), (403, "admin"), (m, p))
        self.assertIsNone(self.s.current)
        boss = TestClient(main.app)
        boss.post("/api/auth/login", json={"username": "boss", "password": "test-pass"})
        self.assertEqual(boss.post("/api/tvapp", **form()).status_code, 200)
        self.assertEqual(boss.get("/api/tvapp").json()["current"]["versionName"], "1.1")
        did, h = self.pair()  # a TV still pulls with the login on
        self.assertEqual(self.tv.get("/api/device/app-update", headers=h).status_code, 200)

    def test_kid_unaffected(self):
        k = kids.Kids(self.conn)
        k.cfg[7] = {"groups": [1]}
        k.ranks[7] = (0, 0)
        self.assertTrue(k.refuse(7, "/api/tvapp", "GET"))
        self.assertTrue(k.refuse(7, "/api/devices/update-all", "POST"))
        for m, p in (("GET", "/api/device/app-update"), ("GET", "/api/device/app-apk"),
                     ("POST", "/api/device/app-update/status"), ("GET", "/api/device/me")):
            self.assertFalse(k.refuse(7, p, m), p)
        self.assertFalse(k.refuse(1, "/api/tvapp", "POST"))  # a main profile is not a kid


if __name__ == "__main__":
    unittest.main()
