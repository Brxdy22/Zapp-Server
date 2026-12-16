"""1.1-dev6: TV app update progress: run lifecycle with step times, waiting (TV fetched the request), permission
(not final), success from the version report (TV killed by the install), late duplicate 'installed', stale = no
response (never failed), history cap, persistence in meta (no pct-tick writes), Update all batch line,
GET /api/devices/updates admin only (device token 403, non-admin 403, kid refused)."""
import json
import tempfile
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from zapp import auth, db, devices, kids, main, tvapp
from zapp.dispatcharr import LoginError
from zapp.settings import Settings

from test_tvapp import form

S = "/api/device/app-update/status"


class Upd(unittest.TestCase):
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
        self.assertEqual(self.web.post("/api/tvapp", **form()).status_code, 200)  # stored 1.1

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

    def post(self, h, **b):
        self.assertEqual(self.tv.post(S, headers=h, json=b).status_code, 204, b)

    def upd(self, did=None):
        j = self.web.get("/api/devices/updates").json()
        return j if did is None else next(x for x in j["devices"] if x["id"] == did)

    def blob(self):
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (devices.UPD_KEY,)).fetchone()
        return row[0] if row else None

    def test_lifecycle_report(self):
        did, h = self.pair()
        self.assertIsNone(self.upd(did)["status"])
        self.assertEqual(self.upd()["active"], 0)
        self.web.post(f"/api/devices/{did}/update")
        st = self.upd(did)["status"]
        self.assertEqual((st["state"], st["target"], st["from"], st["started"], st["finished"], st["stale"]),
                         ("requested", "1.1", "1.0", None, None, False))
        self.assertIsNotNone(st["requested_at"])
        self.assertEqual(self.upd()["active"], 1)
        self.assertTrue(self.tv.get("/api/device/me", headers=h).json()["app_update"]["requested"])
        self.assertEqual(self.upd(did)["status"]["state"], "waiting")  # the TV knows, waits for idle
        self.post(h, state="downloading", detail="1.1", pct=0)
        before = self.blob()
        for p in (25, 50, 75):
            self.post(h, state="downloading", detail="1.1", pct=p)
        self.assertEqual(self.blob(), before)  # pct ticks are memory only
        st = self.upd(did)["status"]
        self.assertEqual((st["state"], st["pct"]), ("downloading", 75))
        self.assertIsNotNone(st["started"])
        self.post(h, state="verifying", detail="1.1")
        self.assertIsNone(self.upd(did)["status"]["pct"])
        self.post(h, state="awaiting-confirm", detail="1.1")
        self.assertNotEqual(self.blob(), before)
        self.post(h, state="installed", detail="1.1")
        u = self.upd(did)
        self.assertEqual((u["status"]["result"], u["status"]["via"], u["status"]["pct"], u["requested"]),
                         ("installed", "report", 100, False))
        self.assertEqual([(x["result"], x["target"], x["from"]) for x in u["hist"]], [("installed", "1.1", "1.0")])
        self.assertEqual(self.upd()["active"], 0)

    def test_success_from_version_report(self):
        did, h = self.pair()
        self.web.post(f"/api/devices/{did}/update")
        self.post(h, state="downloading", pct=0)
        self.post(h, state="verifying")
        self.post(h, state="awaiting-confirm")
        # the install kills the TV app before it can say so; the restarted app talks with its new version
        self.tv.get("/api/device/me", headers={**h, "X-Zapp-App": "ZappTV/1.1"})
        u = self.upd(did)
        self.assertEqual((u["status"]["state"], u["status"]["via"], u["requested"], u["app"]),
                         ("installed", "version", False, "1.1"))
        self.post({**h, "X-Zapp-App": "ZappTV/1.1"}, state="installed", detail="1.1")  # late duplicate
        self.assertEqual(len(self.upd(did)["hist"]), 1)
        self.assertEqual(self.upd(did)["status"]["via"], "version")

    def test_permission_not_final_failure_ends_retry(self):
        did, h = self.pair()
        self.web.post(f"/api/devices/{did}/update")
        self.post(h, state="failed", detail=devices.PERM_DETAIL)
        u = self.upd(did)
        self.assertEqual((u["status"]["state"], u["status"]["finished"], u["requested"], u["hist"]),
                         ("permission", None, True, []))
        self.post(h, state="downloading", pct=0)
        self.post(h, state="failed", detail="sha256 mismatch")
        u = self.upd(did)
        self.assertEqual((u["status"]["state"], u["status"]["detail"], u["requested"]),
                         ("failed", "sha256 mismatch", False))
        self.assertEqual(u["hist"][0]["result"], "failed")
        self.assertFalse(self.tv.get("/api/device/app-update", headers=h).json()["requested"])
        r = self.web.post(f"/api/devices/{did}/update")  # Retry
        self.assertEqual(r.json()["device"]["status"]["state"], "requested")
        u = self.upd(did)
        self.assertEqual((u["requested"], u["status"]["detail"], len(u["hist"])), (True, None, 1))

    def test_stale_is_no_response_not_failed(self):
        did, h = self.pair()
        self.d.request_update(did, now=1000)
        self.assertFalse(self.d.view_run(did, 1000 + devices.STALE["requested"])["stale"])
        v = self.d.view_run(did, 1001 + devices.STALE["requested"])
        self.assertEqual((v["stale"], v["state"], v["result"]), (True, "requested", None))
        self.d.acked(did, now=5000)  # the TV checks /me again: heard
        self.assertFalse(self.d.view_run(did, 5000 + devices.STALE["waiting"])["stale"])
        self.d.set_status(did, "downloading", pct=25, now=6000)
        self.assertFalse(self.d.view_run(did, 6000 + devices.STALE["downloading"])["stale"])
        self.assertTrue(self.d.view_run(did, 6001 + devices.STALE["downloading"])["stale"])
        u = self.d.updates(now=6001 + devices.STALE["downloading"])
        self.assertEqual((u["active"], u["stale"]), (0, 1))
        self.assertTrue(self.d.upd.get(did))  # still asked: it may answer later
        self.d.set_status(did, "installed", now=99999)
        self.assertFalse(self.d.view_run(did, 10 ** 9)["stale"])  # finished never stale

    def test_history_cap_and_tv_started_run(self):
        did, h = self.pair()
        for i in range(7):
            self.post(h, state="downloading", pct=0)  # started on the TV itself: no request
            self.assertIsNone(self.upd(did)["status"]["requested_at"])
            self.post(h, state="failed", detail=f"try {i}")
        hist = self.upd(did)["hist"]
        self.assertEqual(len(hist), devices.HIST_MAX)
        self.assertEqual([x["detail"] for x in hist], [f"try {i}" for i in range(6, 1, -1)])

    def test_persisted_over_restart(self):
        a, ha = self.pair("A")
        b, hb = self.pair("B")
        self.web.post("/api/devices/update-all")
        self.post(ha, state="downloading", pct=50)
        self.post(hb, state="failed", detail="declined on the TV")
        d2 = devices.Devices(self.conn)  # a restart
        self.assertEqual(d2.ustat[a]["state"], "downloading")
        self.assertEqual(d2.upd, {a: True})
        self.assertEqual(d2.uhist[b][0]["detail"], "declined on the TV")
        self.assertEqual(d2.batch["ids"], self.d.batch["ids"])
        self.conn.execute("UPDATE meta SET value='{nope' WHERE key=?", (devices.UPD_KEY,))
        self.assertEqual(devices.Devices(self.conn).ustat, {})  # unreadable: ignored, no crash
        self.d.revoke(b)
        self.assertNotIn(str(b), json.loads(self.blob())["hist"])

    def test_batch_line(self):
        a, ha = self.pair("A")
        b, hb = self.pair("B")
        c, hc = self.pair("C", "1.1")  # already current: not in the batch
        self.assertEqual(self.web.post("/api/devices/update-all").json(), {"requested": 2})
        bt = self.upd()["batch"]
        self.assertEqual((bt["total"], bt["active"], bt["installed"], bt["failed"]), (2, 2, 0, 0))
        self.post(ha, state="installed")
        self.post(hb, state="failed", detail="install status 1")
        bt = self.upd()["batch"]
        self.assertEqual((bt["total"], bt["active"], bt["installed"], bt["failed"]), (2, 0, 1, 1))
        self.assertIsNone(self.d.batch_view(now=bt["at"] + devices.BATCH_KEEP + 1))

    def test_endpoint_admin_only(self):
        did, h = self.pair()
        self.assertEqual(self.tv.get("/api/devices/updates", headers=h).status_code, 403)  # device token
        r = self.web.get("/api/devices/updates")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["cache-control"], "no-store")
        self.assertEqual(set(r.json()), {"now", "stored", "active", "stale", "batch", "approve", "helper", "devices"})
        self.assertNotIn("name", r.json()["devices"][0])  # light: names come from GET /api/devices

        async def verify(user, pw, ip):
            if user not in ("alice", "boss") or pw != "test-pass":
                raise LoginError(401)
            return {"uid": 2 if user == "alice" else 3, "username": user, "level": 1 if user == "alice" else 10}

        main._inner.state.auth = auth.Auth(self.conn, verify)
        self.assertEqual(TestClient(main.app).get("/api/devices/updates").status_code, 401)
        alice = TestClient(main.app)
        alice.post("/api/auth/login", json={"username": "alice", "password": "test-pass"})
        r = alice.get("/api/devices/updates")
        self.assertEqual((r.status_code, r.json().get("code")), (403, "admin"))
        boss = TestClient(main.app)
        boss.post("/api/auth/login", json={"username": "boss", "password": "test-pass"})
        self.assertEqual(boss.get("/api/devices/updates").status_code, 200)
        k = kids.Kids(self.conn)
        k.cfg[7] = {"groups": [1]}
        k.ranks[7] = (0, 0)
        self.assertTrue(k.refuse(7, "/api/devices/updates", "GET"))

    def test_extra_states_accepted(self):
        did, h = self.pair()
        self.web.post(f"/api/devices/{did}/update")
        self.post(h, state="waiting")
        self.post(h, state="installing")
        self.assertEqual(self.upd(did)["status"]["state"], "installing")


if __name__ == "__main__":
    unittest.main()
