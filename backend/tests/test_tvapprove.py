"""1.1-dev7: approve the TV app install from Zapp. awaiting-approval state, approved + run in /me and the offer,
Settings tvAppApprove on/off, POST approve / cancel / approve-all (409s, admin only, device 403, kid blocked),
implicit approval on later states (TV's own Install now), old TV 1.1 flow untouched, run id per Update / Retry."""
import tempfile
import time
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from zapp import auth, db, devices, kids, main, settings, tvapp, tvfetch
from zapp.dispatcharr import LoginError
from zapp.settings import Settings

from test_tvapp import form

S = "/api/device/app-update/status"


class Approve(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        st = main._inner.state
        st.db = self.conn
        st.settings = self.set = Settings(self.conn)
        st.auth = self.a = auth.Auth(self.conn, required=False)
        st.devices = self.d = devices.Devices(self.conn)
        self.d.settings = self.set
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

    def me(self, h):
        return self.tv.get("/api/device/me", headers=h).json()["app_update"]

    def st(self, did):
        return next(x for x in self.web.get("/api/devices/updates").json()["devices"] if x["id"] == did)["status"]

    def to_approval(self, h):
        self.post(h, state="downloading", detail="1.1", pct=0)
        self.post(h, state="verifying", detail="1.1")
        self.post(h, state="awaiting-approval", detail="1.1")

    def test_settings_key(self):
        self.assertEqual(settings.DEFAULTS["tvAppApprove"], "on")
        self.assertEqual(settings.clean({"tvAppApprove": "off"}), {"tvAppApprove": "off"})
        for bad in ("yes", True, None, 1, "ON"):
            self.assertIsNone(settings.clean({"tvAppApprove": bad}))
        self.assertEqual(self.set.value("tvAppApprove"), "on")
        self.assertEqual(self.web.put("/api/settings", json={"tvAppApprove": "off"}).status_code, 200)
        self.assertEqual(self.set.value("tvAppApprove"), "off")
        self.assertEqual(tvfetch.Fetcher(self.s, self.d, self.set).view()["auto"]["approve"], "off")
        self.assertEqual(self.web.get("/api/devices").json()["approve"], "off")
        self.assertEqual(self.web.get("/api/devices/updates").json()["approve"], "off")

    def test_approve_lifecycle(self):
        did, h = self.pair()
        self.assertEqual(self.web.post(f"/api/devices/{did}/approve").status_code, 409)  # no run
        self.web.post(f"/api/devices/{did}/update")
        o = self.me(h)
        self.assertEqual((o["requested"], o["approved"], o["run"]), (True, False, 1))
        self.assertEqual(self.web.post(f"/api/devices/{did}/approve").status_code, 409)  # not waiting yet
        self.to_approval(h)
        st = self.st(did)
        self.assertEqual((st["state"], st["approved"], st["stale"]), ("awaiting-approval", False, False))
        self.assertEqual(self.tv.get("/api/device/app-update", headers=h).json()["approved"], False)
        r = self.web.post(f"/api/devices/{did}/approve")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["device"]["status"]["approved"])
        self.assertEqual(self.web.post(f"/api/devices/{did}/approve").status_code, 200)  # idempotent
        o = self.me(h)
        self.assertEqual((o["approved"], o["run"]), (True, 1))
        self.assertTrue(self.tv.get("/api/device/app-update", headers=h).json()["approved"])
        self.post(h, state="installing")
        self.post(h, state="installed", detail="1.1")
        st = self.st(did)
        self.assertEqual((st["state"], st["result"]), ("installed", "installed"))
        self.assertEqual(self.web.post(f"/api/devices/{did}/approve").status_code, 409)  # run over
        self.assertEqual(self.web.post("/api/devices/999/approve").status_code, 404)

    def test_poll_is_heartbeat(self):
        did, h = self.pair()
        self.web.post(f"/api/devices/{did}/update")
        self.me(h)
        self.to_approval(h)
        r = self.d.ustat[did]
        r["heard"] = r["at"] = time.time() - devices.STALE["awaiting-approval"] - 5
        self.assertTrue(self.st(did)["stale"])
        self.me(h)  # the TV's 5 s poll while it waits
        self.assertFalse(self.st(did)["stale"])
        self.assertEqual(self.web.get("/api/devices/updates").json()["active"], 1)  # web polls 2 s meanwhile

    def test_approval_off(self):
        did, h = self.pair()
        self.set.put({"tvAppApprove": "off"})
        self.web.post(f"/api/devices/{did}/update")
        self.assertTrue(self.me(h)["approved"])
        self.to_approval(h)
        self.assertTrue(self.me(h)["approved"])
        self.assertTrue(self.tv.get("/api/device/app-update", headers=h).json()["approved"])
        self.set.put({"tvAppApprove": "on"})
        self.assertFalse(self.me(h)["approved"])
        # no Settings wired (unit use): approval is on
        self.assertTrue(devices.Devices(self.conn).approval_on())

    def test_implicit_approval_tv_button(self):
        did, h = self.pair()
        self.web.post(f"/api/devices/{did}/update")
        self.me(h)
        self.to_approval(h)
        self.post(h, state="awaiting-confirm")  # Install now on the TV
        self.assertTrue(self.d.ustat[did]["approved"])
        self.assertTrue(self.me(h)["approved"])
        self.assertEqual(self.web.post(f"/api/devices/{did}/approve").status_code, 409)  # nothing to wait for
        for state in ("installing",):
            did2, h2 = self.pair("Kitchen")
            self.web.post(f"/api/devices/{did2}/update")
            self.to_approval(h2)
            self.post(h2, state=state)
            self.assertTrue(self.st(did2)["approved"])
        did3, h3 = self.pair("Den")
        self.web.post(f"/api/devices/{did3}/update")
        self.to_approval(h3)
        self.post(h3, state="installed", detail="1.1")
        self.assertEqual(self.st(did3)["result"], "installed")
        # TV started on its own (no request): a run appears, approve works on it too
        did4, h4 = self.pair("Hall")
        self.to_approval(h4)
        self.assertEqual(self.st(did4)["state"], "awaiting-approval")
        self.assertFalse(self.me(h4)["requested"])
        self.assertEqual(self.web.post(f"/api/devices/{did4}/approve").status_code, 200)

    def test_cancel(self):
        did, h = self.pair()
        self.assertEqual(self.web.post(f"/api/devices/{did}/cancel").status_code, 409)
        self.assertEqual(self.web.post("/api/devices/999/cancel").status_code, 404)
        self.web.post(f"/api/devices/{did}/update")
        self.me(h)
        self.to_approval(h)
        self.web.post(f"/api/devices/{did}/approve")
        r = self.web.post(f"/api/devices/{did}/cancel")
        self.assertEqual(r.status_code, 200)
        dv = r.json()["device"]
        self.assertEqual((dv["requested"], dv["status"]["state"], dv["status"]["last"], dv["status"]["approved"]),
                         (False, "cancelled", "awaiting-approval", False))
        self.assertEqual((dv["hist"][0]["result"], dv["hist"][0]["via"]), ("cancelled", "admin"))
        o = self.me(h)
        self.assertEqual((o["requested"], o["approved"]), (False, False))
        self.assertEqual(self.web.post(f"/api/devices/{did}/cancel").status_code, 409)  # already over
        self.post(h, state="awaiting-approval")  # report that crossed the Cancel: ignored
        self.post(h, state="failed", detail="cancelled")
        self.assertEqual(self.st(did)["state"], "cancelled")
        self.assertEqual(len(self.d.uhist[did]), 1)
        self.assertEqual(self.web.get("/api/devices/updates").json()["active"], 0)  # web poll stops
        # cancel a run still in requested (TV never heard): request gone
        self.web.post(f"/api/devices/{did}/update")
        self.assertEqual(self.web.post(f"/api/devices/{did}/cancel").status_code, 200)
        self.assertFalse(self.me(h)["requested"])
        self.d.ustat[did]["finished"] -= 300  # long after: a TV-started run counts again
        self.post(h, state="downloading", pct=10)
        self.assertEqual(self.st(did)["state"], "downloading")

    def test_cancel_in_batch(self):
        a, ha = self.pair("A")
        b, hb = self.pair("B")
        self.web.post("/api/devices/update-all")
        self.web.post(f"/api/devices/{a}/cancel")
        bt = self.d.batch_view()
        self.assertEqual((bt["total"], bt["cancelled"], bt["active"]), (2, 1, 1))

    def test_approve_all(self):
        a, ha = self.pair("A")
        b, hb = self.pair("B")
        c, hc = self.pair("C")
        self.assertEqual(self.web.post("/api/devices/approve-all").json(), {"approved": 0})
        self.web.post("/api/devices/update-all")
        self.to_approval(ha)
        self.to_approval(hb)
        self.post(hc, state="downloading", pct=5)
        self.assertEqual(self.web.post("/api/devices/approve-all").json(), {"approved": 2})
        self.assertEqual((self.me(ha)["approved"], self.me(hb)["approved"], self.me(hc)["approved"]),
                         (True, True, False))

    def test_run_id_on_retry(self):
        did, h = self.pair()
        self.web.post(f"/api/devices/{did}/update")
        self.assertEqual(self.me(h)["run"], 1)
        self.web.post(f"/api/devices/{did}/update")  # same active run: same id
        self.assertEqual(self.me(h)["run"], 1)
        self.post(h, state="failed", detail="sha256 mismatch")
        self.assertFalse(self.me(h)["requested"])
        self.web.post(f"/api/devices/{did}/update")  # Retry
        o = self.me(h)
        self.assertEqual((o["requested"], o["run"], o["approved"]), (True, 2, False))
        r = self.d.ustat[did]
        r["heard"] = r["at"] = time.time() - 4000  # silent run: Update asks afresh
        self.web.post(f"/api/devices/{did}/update")
        self.assertEqual(self.me(h)["run"], 3)
        self.web.post(f"/api/devices/{did}/cancel")
        self.web.post(f"/api/devices/{did}/update")
        self.assertEqual(self.me(h)["run"], 4)
        d2 = devices.Devices(self.conn)  # persisted
        self.assertEqual(d2.run_id(did), 4)

    def test_old_tv_flow_unchanged(self):
        """TV 1.1: never sends awaiting-approval, ignores approved: requested -> installed with approval on."""
        did, h = self.pair()
        self.web.post(f"/api/devices/{did}/update")
        o = self.me(h)
        self.assertTrue(o["requested"])
        self.assertEqual(set(o) >= {"version", "code", "sha256", "size", "requested"}, True)
        self.post(h, state="downloading", detail="1.1", pct=0)
        self.post(h, state="verifying", detail="1.1")
        self.post(h, state="awaiting-confirm")
        self.tv.get("/api/device/me", headers={**h, "X-Zapp-App": "ZappTV/1.1"})
        st = self.st(did)
        self.assertEqual((st["result"], st["via"]), ("installed", "version"))
        # the APK stays downloadable without approval (the server never holds back what 1.1 needs)
        did2, h2 = self.pair("B")
        self.web.post(f"/api/devices/{did2}/update")
        self.assertEqual(self.tv.get("/api/device/app-apk", headers=h2).status_code, 200)

    def test_auth(self):
        did, h = self.pair()
        for p in (f"/api/devices/{did}/approve", f"/api/devices/{did}/cancel", "/api/devices/approve-all"):
            self.assertEqual(self.tv.post(p, headers=h).status_code, 403, p)  # device token

        async def verify(user, pw, ip):
            if user not in ("alice", "boss") or pw != "test-pass":
                raise LoginError(401)
            return {"uid": 2 if user == "alice" else 3, "username": user, "level": 1 if user == "alice" else 10}

        main._inner.state.auth = auth.Auth(self.conn, verify)
        anon, alice, boss = TestClient(main.app), TestClient(main.app), TestClient(main.app)
        alice.post("/api/auth/login", json={"username": "alice", "password": "test-pass"})
        boss.post("/api/auth/login", json={"username": "boss", "password": "test-pass"})
        for p in (f"/api/devices/{did}/approve", f"/api/devices/{did}/cancel", "/api/devices/approve-all"):
            self.assertEqual(anon.post(p).status_code, 401, p)
            r = alice.post(p)
            self.assertEqual((r.status_code, r.json().get("code")), (403, "admin"), p)
        self.assertEqual(boss.post("/api/devices/approve-all").status_code, 200)
        self.assertEqual(boss.post(f"/api/devices/{did}/approve").status_code, 409)
        self.assertEqual(alice.put("/api/settings", json={"tvAppApprove": "off"}).status_code, 403)
        k = kids.Kids(self.conn)
        k.cfg[7] = {"groups": [1]}
        k.ranks[7] = (0, 0)
        for p in (f"/api/devices/{did}/approve", f"/api/devices/{did}/cancel", "/api/devices/approve-all"):
            self.assertTrue(k.refuse(7, p, "POST"), p)


if __name__ == "__main__":
    unittest.main()
