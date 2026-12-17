"""1.1.4-dev1 TV barebones phase 1: server-pushed TV config (all-TVs default + per-TV override, DB v12, /api/device/me
tv_config, admin-only edit routes) and device tokens never doing more than a non-admin web user (admin-only writes
refused, the two own-profile clear buttons allowed)."""
import tempfile
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from zapp import auth, db, devices, main
from zapp.dispatcharr import LoginError
from zapp.settings import Settings

import test_devices


class Unit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.d = devices.Devices(self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def add(self, name="tv"):
        code, _ = self.d.start()
        return self.d.approve(code, name)["id"]

    def test_clean(self):
        c = devices.cfg_clean
        self.assertEqual(c(None), {})
        self.assertEqual(c({}), {})
        self.assertEqual(c({"engine": "web", "ok_fullscreen": False}), {"engine": "web", "ok_fullscreen": False})
        for bad in ({"engine": "vlc"}, {"nope": 1}, {"ok_fullscreen": 1}, {"ok_fullscreen": "true"}, {"afr": True},
                    [], "web", 3):
            self.assertIsNone(c(bad), bad)
        self.assertEqual(c({"engine": "vlc", "afr": "all", "x": 1}, strict=False), {"afr": "all"})
        self.assertEqual(c("junk", strict=False), {})

    def test_builtin_native_first(self):
        self.assertEqual(devices.TVCFG_BUILTIN,
                         {"engine": "native", "passthrough": "auto", "afr": "vod", "ok_fullscreen": True})

    def test_merge_and_persist(self):
        a, b = self.add("a"), self.add("b")
        self.assertEqual(self.d.tv_config(a), devices.TVCFG_BUILTIN)
        self.assertEqual(self.d.set_default_cfg({"afr": "all"})["afr"], "all")
        self.assertIsNone(self.d.set_default_cfg({"afr": "sometimes"}))
        self.assertEqual(self.d.set_cfg(a, {"engine": "web"}), {"engine": "web"})
        self.assertIsNone(self.d.set_cfg(a, {"engine": 1}))
        self.assertIs(self.d.set_cfg(999, {}), False)
        self.assertEqual(self.d.tv_config(a), {**devices.TVCFG_BUILTIN, "afr": "all", "engine": "web"})
        self.assertEqual(self.d.tv_config(b), {**devices.TVCFG_BUILTIN, "afr": "all"})
        d2 = devices.Devices(self.conn)  # restart: both read back
        self.assertEqual(d2.tv_config(a), self.d.tv_config(a))
        self.assertEqual(d2.tv_config(b), self.d.tv_config(b))
        self.assertEqual([x["tvcfg"] for x in d2.list() if x["id"] == a], [{"engine": "web"}])
        self.d.set_cfg(a, None)  # back to the default
        self.assertIsNone(self.conn.execute("SELECT tvcfg FROM devices WHERE id=?", (a,)).fetchone()[0])
        self.assertEqual(devices.Devices(self.conn).tv_config(a)["engine"], "native")

    def test_bad_stored_json_ignored(self):
        a = self.add()
        self.conn.execute("UPDATE devices SET tvcfg='{not json' WHERE id=?", (a,))
        self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (devices.TVCFG_KEY, '{"engine":"x"}'))
        self.conn.commit()
        self.assertEqual(devices.Devices(self.conn).tv_config(a), devices.TVCFG_BUILTIN)

    def test_migration_v12(self):
        self.assertGreaterEqual(db.VERSION, 12)
        self.assertIn("tvcfg", db._cols(self.conn, "devices"))
        self.conn.execute("ALTER TABLE devices DROP COLUMN tvcfg")  # a 1.1.3 (v11) shaped DB
        self.conn.execute("PRAGMA user_version = 11")
        self.conn.commit()
        self.assertEqual(db.migrate(self.conn), db.VERSION)
        self.assertIn("tvcfg", db._cols(self.conn, "devices"))

    def test_device_rule(self):
        den = devices.denied
        for m, p in (("PUT", "/api/sync/mode"), ("POST", "/api/sync/parts"), ("PUT", "/api/profiles/pin"),
                     ("PUT", "/api/profiles/slock"), ("PUT", "/api/profiles/kid/2"), ("POST", "/api/profiles"),
                     ("PUT", "/api/profiles/2"), ("POST", "/api/settings/action/reindex"), ("GET", "/api/settings"),
                     ("GET", "/api/devices/config"), ("PUT", "/api/devices/config")):
            self.assertTrue(den(p, m), (m, p))
        for m, p in (("POST", "/api/settings/action/clear-continue"), ("POST", "/api/settings/action/clear-history"),
                     ("POST", "/api/profiles/switch"), ("POST", "/api/profiles/pin/check"), ("PUT", "/api/profiles/prefs"),
                     ("GET", "/api/sync/parts"), ("POST", "/api/sync"), ("GET", "/api/profiles"), ("GET", "/api/device/me"),
                     ("POST", "/api/hidden"), ("GET", "/api/channels")):
            self.assertFalse(den(p, m), (m, p))
        self.assertTrue(den("/api/settings/osubs"))  # old one-argument form still works (GET)


class Api(unittest.TestCase):
    """test_devices.Api's app wiring and pair() (borrowed, so its own tests do not run twice)."""
    setUp, tearDown, pair, H = (test_devices.Api.setUp, test_devices.Api.tearDown, test_devices.Api.pair,
                                test_devices.Api.H)

    def test_config_routes_lock_off(self):
        tok, dev = self.pair()
        me = self.tv.get("/api/device/me", headers=self.H(tok)).json()
        self.assertEqual(me["tv_config"], devices.TVCFG_BUILTIN)
        r = self.web.get("/api/devices/config").json()
        self.assertEqual(r["default"]["engine"], "native")
        self.assertEqual(r["fields"]["engine"], ["native", "web"])
        self.assertEqual(self.web.put("/api/devices/config", json={"engine": "fast"}).status_code, 400)
        self.assertEqual(self.web.put("/api/devices/config", json={"passthrough": "off"}).json()["default"]["passthrough"],
                         "off")
        r = self.web.put(f"/api/devices/{dev['id']}", json={"config": {"engine": "web"}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["tv_config"]["engine"], "web")
        self.assertEqual(self.web.put(f"/api/devices/{dev['id']}", json={"config": {"afr": 2}}).status_code, 400)
        self.assertEqual(self.web.put(f"/api/devices/{dev['id']}", json={}).status_code, 400)
        self.assertEqual(self.web.put("/api/devices/999", json={"config": None}).status_code, 404)
        me = self.tv.get("/api/device/me", headers=self.H(tok)).json()
        self.assertEqual((me["tv_config"]["engine"], me["tv_config"]["passthrough"]), ("web", "off"))
        lst = self.web.get("/api/devices").json()
        self.assertEqual(lst["devices"][0]["tvcfg"], {"engine": "web"})
        self.assertEqual(lst["tv_config"]["default"]["passthrough"], "off")
        # profile + config in one PUT; config null = follow the default again
        r = self.web.put(f"/api/devices/{dev['id']}", json={"profile": 1, "config": None}).json()
        self.assertEqual(r["tv_config"]["engine"], "native")
        # the TV itself never edits it
        for m, p in (("GET", "/api/devices/config"), ("PUT", "/api/devices/config"), ("PUT", f"/api/devices/{dev['id']}")):
            self.assertEqual(self.tv.request(m, p, headers=self.H(tok), json={"engine": "web"}).status_code, 403, (m, p))
        st = self.tv.get("/api/auth/status", headers=self.H(tok)).json()
        self.assertIs(st["device"], True)  # the web UI reads this as "not an admin"

    def test_device_admin_writes_refused(self):
        tok, dev = self.pair()
        for m, p, body in (("PUT", "/api/sync/mode", {"mode": "off"}), ("POST", "/api/sync/parts", None),
                           ("PUT", "/api/profiles/pin", {"pin": "UUDD"}), ("PUT", "/api/profiles/slock", {"on": True}),
                           ("POST", "/api/profiles", {"name": "x"}), ("POST", "/api/settings/action/clear-posters", None),
                           ("POST", "/api/settings/action/reindex", None)):
            self.assertEqual(self.tv.request(m, p, headers=self.H(tok), json=body).status_code, 403, (m, p))
        # own-profile clear buttons: not refused (handler state is missing here: 500 = reached)
        for p in ("/api/settings/action/clear-continue", "/api/settings/action/clear-history"):
            self.assertNotIn(self.tv.post(p, headers=self.H(tok)).status_code, (401, 403), p)
            self.assertEqual(self.tv.get(p, headers=self.H(tok)).status_code, 403, p)

    def test_config_admin_only_login_on(self):
        async def verify(user, pw, ip):
            if user not in ("alice", "boss") or pw != "test-pass":
                raise LoginError(401)
            return {"uid": 2 if user == "alice" else 3, "username": user, "level": 1 if user == "alice" else 10}

        main._inner.state.auth = self.a = auth.Auth(self.conn, verify)
        self.assertEqual(self.web.post("/api/auth/login", json={"username": "alice", "password": "test-pass"}).status_code,
                         200)
        tok, dev = self.pair()  # alice (non-admin) may approve the QR code
        for m, p in (("GET", "/api/devices/config"), ("PUT", "/api/devices/config"), ("PUT", f"/api/devices/{dev['id']}")):
            r = self.web.request(m, p, json={"config": None} if "/config" not in p else {"engine": "web"})
            self.assertEqual(r.status_code, 403, (m, p))
        boss = TestClient(main.app)
        boss.post("/api/auth/login", json={"username": "boss", "password": "test-pass"})
        self.assertEqual(boss.put("/api/devices/config", json={"engine": "web"}).status_code, 200)
        self.assertEqual(self.tv.get("/api/device/me", headers=self.H(tok)).json()["tv_config"]["engine"], "web")
        # the device token still works with the lock on, and still has no admin rights
        self.assertEqual(self.tv.put("/api/sync/mode", headers=self.H(tok), json={"mode": "off"}).status_code, 403)


if __name__ == "__main__":
    unittest.main()
