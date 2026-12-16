"""1.1-dev9 ADB helper: token hashed at rest + rotate/revoke, helper token scope (403 elsewhere), device/web tokens
refused on helper paths, bad-token rate limit, job lifecycle + invalid transitions + idempotent final, APK sha pin 409,
deadline + helper-verified rules, reconcile via X-Zapp-App, cancel propagation, heartbeat allow-list, orphan jobs."""
import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from zapp import auth, db, devices, helper, kids, main, settings, tvapp
from zapp.dispatcharr import LoginError
from zapp.settings import Settings

from test_tvapp import APK, form

J = "/api/helper/jobs"


class Base(unittest.TestCase):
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
        st.helper = self.h = helper.Helper(self.conn, self.d, self.set)
        self.web = TestClient(main.app)
        self.cli = TestClient(main.app, raise_server_exceptions=False)
        self.assertEqual(self.web.post("/api/tvapp", **form()).status_code, 200)  # stored 1.1

    def tearDown(self):
        for k in ("db", "settings", "auth", "devices", "tvapp", "kids", "helper"):
            if hasattr(main._inner.state, k):
                delattr(main._inner.state, k)
        self.conn.close()
        self.tmp.cleanup()

    def pair(self, name="Living room", app="1.0"):
        code, _ = self.d.start()
        did = self.d.approve(code, name)["id"]
        tok = next(e["token"] for e in self.d.pending.values() if e["id"] == did)
        h = {"Authorization": f"Bearer {tok}", "X-Zapp-App": f"ZappTV/{app}"}
        self.cli.get("/api/device/me", headers=h)
        return did, h

    def token(self):
        r = self.web.post("/api/helper/token")
        self.assertEqual(r.status_code, 200)
        return {"Authorization": f"Bearer {r.json()['token']}"}

    def hello(self, hh, tvs, **kw):
        return self.cli.post("/api/helper/hello", headers=hh, json={"version": "1.1-dev9", "tvs": tvs, **kw})

    def queue(self, did):
        r = self.web.post(f"/api/devices/{did}/helper-update")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["device"]

    def jobs(self, hh):
        r = self.cli.get(J, headers=hh)
        return r.json()["jobs"] if r.status_code == 200 else []

    def rep(self, hh, jid, state, code=204, **kw):
        r = self.cli.post(f"{J}/{jid}/status", headers=hh, json={"state": state, **kw})
        self.assertEqual(r.status_code, code, (state, r.text))

    def run_of(self, did):
        return next(x for x in self.web.get("/api/devices/updates").json()["devices"] if x["id"] == did)["status"]


class Token(Base):
    def test_hashed_at_rest_rotate_revoke(self):
        hh = self.token()
        secret = hh["Authorization"][7:]
        blob = self.conn.execute("SELECT value FROM meta WHERE key=?", (helper.TOKEN_KEY,)).fetchone()[0]
        self.assertNotIn(secret, blob)
        self.assertEqual(json.loads(blob)["hash"], hashlib.sha256(secret.encode()).hexdigest())
        self.assertEqual(self.cli.get(J, headers=hh).status_code, 204)
        hh2 = self.token()  # rotate
        self.assertEqual(self.cli.get(J, headers=hh).status_code, 401)
        self.assertEqual(self.cli.get(J, headers=hh2).status_code, 204)
        # reload from DB: same hash, still works
        self.assertTrue(helper.Helper(self.conn, None).is_token(hh2["Authorization"][7:]))
        self.assertEqual(self.web.delete("/api/helper/token").status_code, 204)
        self.assertEqual(self.cli.get(J, headers=hh2).status_code, 401)
        v = self.web.get("/api/helper").json()
        self.assertFalse(v["token"]["exists"])

    def test_view_never_has_secret(self):
        hh = self.token()
        self.assertNotIn(hh["Authorization"][7:], self.web.get("/api/helper").text)
        self.assertNotIn(hh["Authorization"][7:], self.web.get("/api/devices").text)

    def test_deadline_setting(self):
        self.assertEqual(settings.DEFAULTS["helperDeadlineHours"], 24)
        for bad in (0, 73, "24", 2.5, True, None):
            self.assertIsNone(settings.clean({"helperDeadlineHours": bad}), bad)
        self.assertEqual(self.web.put("/api/settings", json={"helperDeadlineHours": 2}).status_code, 200)
        self.assertEqual(self.h.deadline_hours(), 2)
        self.assertEqual(self.web.put("/api/settings", json={"helperDeadlineHours": 99}).status_code, 400)


class Scope(Base):
    def test_helper_token_403_elsewhere(self):
        hh = self.token()
        did, _ = self.pair()
        for m, p in (("GET", "/api/devices"), ("GET", "/api/devices/updates"), ("GET", "/api/settings"),
                     ("PUT", "/api/settings"), ("GET", "/api/tvapp"), ("GET", "/api/device/me"),
                     ("GET", "/api/device/app-update"), ("GET", "/api/device/app-apk"), ("GET", "/api/helper"),
                     ("POST", "/api/helper/token"), ("DELETE", "/api/helper/token"), ("GET", "/api/auth/status"),
                     ("POST", f"/api/devices/{did}/helper-update"), ("GET", "/api/channels"),
                     ("GET", "/api/live/1/index.m3u8"), ("GET", "/api/helper/jobs/1"),
                     ("GET", "/api/helper/jobsx"),
                     ("GET", "/api/tvapp/releases"), ("POST", "/api/tvapp/fetch")):  # 1.1-dev13
            r = self.cli.request(m, p, headers=hh, json={})
            self.assertEqual(r.status_code, 403, (m, p))
        self.assertTrue(self.web.get("/api/helper").json()["token"]["exists"])  # nothing changed

    def test_device_and_web_refused_on_helper_paths(self):
        self.token()
        did, dh = self.pair()
        for m, p in (("GET", J), ("GET", "/api/helper/apk?job=1"), ("POST", f"{J}/1/status"),
                     ("POST", "/api/helper/hello"), ("GET", "/api/helper"), ("POST", "/api/helper/token")):
            self.assertEqual(self.cli.request(m, p, headers=dh, json={"state": "queued"}).status_code, 403, p)
            self.assertEqual(self.web.request(m, p, json={"state": "queued", "tvs": []}).status_code,
                             403 if helper.principal(p.split("?")[0]) else 200, p)

    def test_login_on(self):
        async def verify(user, pw, ip):
            if user not in ("alice", "boss") or pw != "test-pass":
                raise LoginError(401)
            return {"uid": 2 if user == "alice" else 3, "username": user, "level": 1 if user == "alice" else 10}

        hh = self.token()
        main._inner.state.auth = auth.Auth(self.conn, verify)
        anon, alice, boss = TestClient(main.app), TestClient(main.app), TestClient(main.app)
        alice.post("/api/auth/login", json={"username": "alice", "password": "test-pass"})
        boss.post("/api/auth/login", json={"username": "boss", "password": "test-pass"})
        for p in ("/api/helper", J):
            self.assertEqual(anon.get(p).status_code, 401, p)
            self.assertEqual(alice.get(p).status_code, 403, p)
        self.assertEqual(boss.get("/api/helper").status_code, 200)
        self.assertEqual(boss.get(J).status_code, 403)  # admin session is not the helper
        self.assertEqual(alice.post("/api/helper/token").status_code, 403)
        self.assertEqual(anon.get(J, headers=hh).status_code, 204)  # the helper needs no login session
        k = kids.Kids(self.conn)
        k.cfg[7] = {"groups": [1]}
        k.ranks[7] = (0, 0)
        for p in ("/api/helper", "/api/helper/token", "/api/devices/1/helper-update"):
            self.assertTrue(k.refuse(7, p, "POST"), p)

    def test_bad_token_rate_limit(self):
        hh = self.token()
        bad = {"Authorization": "Bearer nope-" + "x" * 30}
        codes = [self.cli.get(J, headers=bad).status_code for _ in range(helper.BAD_PER_MIN + 2)]
        self.assertEqual(codes[:helper.BAD_PER_MIN], [401] * helper.BAD_PER_MIN)
        self.assertEqual(codes[-1], 429)
        self.assertEqual(self.cli.get(J, headers=hh).status_code, 429)  # same IP blocked for the minute
        self.h.bad.clear()
        self.assertEqual(self.cli.get(J, headers=hh).status_code, 204)

    def test_principal_paths(self):
        for p in (J, "/api/helper/apk", "/api/helper/hello", f"{J}/12/status"):
            self.assertTrue(helper.principal(p), p)
        for p in ("/api/helper", "/api/helper/token", f"{J}/x/status", f"{J}/1", "/api/helper/jobs/", "/api/devices"):
            self.assertFalse(helper.principal(p), p)


class Quiet(unittest.TestCase):
    def test_poll_not_in_access_log(self):
        import logging
        f = main._NoLiveAccess()
        for p, keep in (("/api/helper/jobs", False), ("/api/helper/hello", False), ("/api/helper", True)):
            rec = logging.LogRecord("uvicorn.access", 20, "", 0, '%s - "%s %s HTTP/%s" %d', ("ip", "GET", p, "1.1", 200), None)
            self.assertEqual(f.filter(rec), keep, p)


class Jobs(Base):
    def setUp(self):
        super().setUp()
        self.did, self.dh = self.pair()
        self.hh = self.token()
        self.assertEqual(self.hello(self.hh, [{"device_id": self.did, "reachable": False, "last_adb_ok": None,
                                               "kind": "fire"}]).status_code, 204)

    def test_needs_token_newer_apk_no_run(self):
        self.assertEqual(self.web.post("/api/devices/999/helper-update").status_code, 404)
        did2, _ = self.pair("Kitchen")
        r = self.web.post(f"/api/devices/{did2}/helper-update")
        self.assertEqual(r.status_code, 409)  # helper listed only the first TV
        self.assertIn("tvs.json", r.json()["error"])
        did3, _ = self.pair("Den", app="1.1")
        self.h.tvs[did3] = {"reachable": True, "last_adb_ok": None, "kind": None}
        self.assertEqual(self.web.post(f"/api/devices/{did3}/helper-update").status_code, 409)  # up to date
        self.queue(self.did)
        self.assertEqual(self.web.post(f"/api/devices/{self.did}/helper-update").status_code, 409)  # running
        self.assertEqual(self.web.post(f"/api/devices/{self.did}/update").status_code, 409)  # TV path blocked too
        self.web.delete("/api/helper/token")
        self.web.post(f"/api/devices/{self.did}/cancel")
        self.assertEqual(self.web.post(f"/api/devices/{self.did}/helper-update").status_code, 409)  # no token

    def test_lifecycle_and_checkin(self):
        row = self.queue(self.did)
        self.assertEqual(row["status"]["state"], "requested")
        self.assertEqual(row["status"]["detail"], "queued for helper")
        self.assertEqual(row["helper_tv"]["kind"], "fire")
        self.assertFalse(row["requested"])  # the TV itself is not asked
        js = self.jobs(self.hh)
        self.assertEqual(len(js), 1)
        j = js[0]
        self.assertEqual(set(j), {"id", "device_id", "device_name", "target", "deadline", "state", "cancel"})
        self.assertEqual(j["target"]["version"], "1.1")
        self.assertEqual(j["target"]["sha256"], self.s.current["sha256"])
        self.assertAlmostEqual(j["deadline"] - time.time(), 24 * 3600, delta=60)
        etag = self.cli.get(J, headers=self.hh).headers["etag"]
        self.assertEqual(self.cli.get(J, headers={**self.hh, "If-None-Match": etag}).status_code, 304)
        self.assertFalse(self.cli.get("/api/device/me", headers=self.dh).json()["app_update"]["requested"])
        self.rep(self.hh, j["id"], "queued")
        self.rep(self.hh, j["id"], "waking")
        st = self.run_of(self.did)
        self.assertEqual((st["state"], st["detail"]), ("waiting", "waiting-for-tv"))
        self.assertFalse(st["stale"])
        self.rep(self.hh, j["id"], "waiting-for-tv", detail="no route/timeout")
        self.assertEqual(self.run_of(self.did)["detail"], "no route/timeout")
        r = self.cli.get(f"/api/helper/apk?job={j['id']}", headers=self.hh)
        self.assertEqual((r.status_code, r.content, r.headers["etag"]), (200, APK, f'"{self.s.current["sha256"]}"'))
        self.assertIn("no-store", r.headers["cache-control"])
        r = self.cli.get(f"/api/helper/apk?job={j['id']}", headers={**self.hh, "Range": "bytes=0-3"})
        self.assertEqual((r.status_code, r.content), (206, APK[:4]))
        self.rep(self.hh, j["id"], "installing")
        self.assertEqual(self.run_of(self.did)["state"], "installing")
        self.rep(self.hh, j["id"], "installed", detail="1.1")
        st = self.run_of(self.did)
        self.assertEqual(st["state"], "helper-installed")
        self.assertTrue(self.d._active(st))
        self.assertEqual(self.cli.get(J, headers=self.hh).status_code, 204)  # final: no longer listed
        self.rep(self.hh, j["id"], "installed")  # replay: idempotent
        self.rep(self.hh, j["id"], "failed", code=409)  # no leaving a final state
        self.cli.get("/api/device/me", headers={**self.dh, "X-Zapp-App": "ZappTV/1.1"})  # TV checks in
        st = self.run_of(self.did)
        self.assertEqual((st["state"], st["via"]), ("installed", "version"))
        self.assertEqual(self.web.get("/api/devices").json()["devices"][0]["hist"][0]["result"], "installed")

    def test_helper_verified_fallback(self):
        self.queue(self.did)
        j = self.jobs(self.hh)[0]
        self.rep(self.hh, j["id"], "installing")
        self.rep(self.hh, j["id"], "installed")
        self.assertEqual(self.d.reconcile(time.time() + 60), 0)
        self.assertEqual(self.d.reconcile(time.time() + devices.HELPER_VERIFY + 5), 1)
        st = self.d.view_run(self.did)
        self.assertEqual((st["state"], st["via"]), ("installed", "helper-verified"))
        self.assertTrue(st["helper"]["verified"])
        self.assertEqual(self.d.uhist[self.did][0]["via"], "helper-verified")

    def test_deadline(self):
        self.web.put("/api/settings", json={"helperDeadlineHours": 1})
        self.queue(self.did)
        j = self.jobs(self.hh)[0]
        self.assertAlmostEqual(j["deadline"] - time.time(), 3600, delta=60)
        self.rep(self.hh, j["id"], "waiting-for-tv")
        self.assertEqual(self.d.reconcile(j["deadline"] - 10), 0)
        self.assertEqual(self.d.reconcile(j["deadline"] + 1), 1)
        st = self.d.view_run(self.did)
        self.assertEqual((st["state"], st["detail"], st["last"]), ("failed", "TV never came online", "waiting"))
        self.assertTrue(self.h.jobs[j["id"]]["cancel"])  # the helper is told to stop
        js = self.jobs(self.hh)
        self.assertTrue(js[0]["cancel"])
        self.assertEqual(self.cli.get(f"/api/helper/apk?job={j['id']}", headers=self.hh).status_code, 410)
        self.rep(self.hh, j["id"], "failed", detail="TV never came online")
        self.assertEqual(self.cli.get(J, headers=self.hh).status_code, 204)
        # Retry = a new job + run id
        run = self.d.run_id(self.did)
        self.queue(self.did)
        self.assertEqual(self.d.run_id(self.did), run + 1)
        self.assertNotEqual(self.jobs(self.hh)[0]["id"], j["id"])

    def test_installing_grace(self):
        self.queue(self.did)
        j = self.jobs(self.hh)[0]
        self.rep(self.hh, j["id"], "installing")
        self.assertEqual(self.d.reconcile(j["deadline"] + 10), 0)
        self.assertEqual(self.d.reconcile(j["deadline"] + devices.HELPER_GRACE + 1), 1)
        self.assertEqual(self.d.view_run(self.did)["state"], "failed")

    def test_no_timer_stale(self):
        self.queue(self.did)
        self.assertFalse(self.d.view_run(self.did, time.time() + 5000)["stale"])
        self.assertFalse(self.d.view_run(self.did)["helper"]["offline"])
        self.h.last_seen = time.time() - 120
        self.assertTrue(self.d.view_run(self.did)["helper"]["offline"])
        self.assertFalse(self.web.get("/api/devices/updates").json()["helper"]["connected"])

    def test_apk_pin_409(self):
        self.queue(self.did)
        j = self.jobs(self.hh)[0]
        self.assertEqual(self.web.post("/api/tvapp", **form("1.1.1", "32")).status_code, 200)
        self.assertEqual(self.cli.get(f"/api/helper/apk?job={j['id']}", headers=self.hh).status_code, 409)
        self.assertEqual(self.cli.get("/api/helper/apk?job=999", headers=self.hh).status_code, 404)
        self.assertEqual(self.cli.get("/api/helper/apk?job=x", headers=self.hh).status_code, 400)

    def test_cancel_propagation(self):
        self.queue(self.did)
        j = self.jobs(self.hh)[0]
        self.rep(self.hh, j["id"], "waiting-for-tv")
        r = self.web.post(f"/api/devices/{self.did}/cancel")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["device"]["status"]["state"], "cancelled")
        self.assertTrue(self.jobs(self.hh)[0]["cancel"])
        self.rep(self.hh, j["id"], "cancelled")
        self.rep(self.hh, j["id"], "cancelled")  # idempotent
        self.assertEqual(self.cli.get(J, headers=self.hh).status_code, 204)
        self.assertEqual(self.web.post(f"/api/devices/{self.did}/helper-cancel").status_code, 409)
        self.queue(self.did)
        self.assertEqual(self.web.post(f"/api/devices/{self.did}/helper-cancel").status_code, 200)
        self.assertEqual(self.d.view_run(self.did)["state"], "cancelled")
        self.assertTrue(self.jobs(self.hh)[0]["cancel"])

    def test_helper_failed_and_cancelled(self):
        self.queue(self.did)
        j = self.jobs(self.hh)[0]
        self.rep(self.hh, j["id"], "waiting-for-tv")
        self.rep(self.hh, j["id"], "failed", detail="adb not authorized")
        st = self.d.view_run(self.did)
        self.assertEqual((st["state"], st["detail"], st["last"]), ("failed", "adb not authorized", "waiting"))
        self.assertFalse(self.h.jobs[j["id"]]["cancel"])  # its own final: no cancel flag needed
        self.queue(self.did)
        j2 = self.jobs(self.hh)[0]
        self.rep(self.hh, j2["id"], "cancelled")
        self.assertEqual(self.d.view_run(self.did)["state"], "cancelled")

    def test_status_validation(self):
        self.queue(self.did)
        jid = self.jobs(self.hh)[0]["id"]
        p = f"{J}/{jid}/status"
        for b in ({"state": "bogus"}, {"state": "queued", "ip": "192.0.2.1"}, {"state": "queued", "pct": "1"},
                  {"state": "queued", "detail": 5}, [], {"state": "requested"}):
            self.assertEqual(self.cli.post(p, headers=self.hh, json=b).status_code, 400, b)
        self.assertEqual(self.cli.post(f"{J}/999/status", headers=self.hh, json={"state": "queued"}).status_code, 404)
        self.rep(self.hh, jid, "waiting-for-tv", detail="x" * 500 + "\n")
        self.assertEqual(len(self.h.jobs[jid]["detail"]), helper.DETAIL_MAX)

    def test_hello_allow_list(self):
        ok = {"device_id": self.did, "reachable": True, "last_adb_ok": time.time()}
        self.assertEqual(self.hello(self.hh, [ok]).status_code, 204)
        for extra in ({"ip": "192.0.2.10"}, {"host": "192.0.2.10"}, {"mac": "00:00:00:00:00:00"}, {"port": 5555},
                      {"kind": "toaster"}):
            self.assertEqual(self.hello(self.hh, [{**ok, **extra}]).status_code, 400, extra)
        self.assertEqual(self.hello(self.hh, [ok], ip="192.0.2.1").status_code, 400)
        self.assertEqual(self.hello(self.hh, [{**ok, "device_id": "1"}]).status_code, 400)
        self.assertEqual(self.hello(self.hh, [{**ok, "reachable": 1}]).status_code, 400)
        self.assertEqual(self.hello(self.hh, [ok] * 51).status_code, 400)
        self.assertEqual(self.cli.post("/api/helper/hello", headers=self.hh,
                                       json={"version": "1.0; rm -rf", "tvs": []}).status_code, 400)
        self.assertEqual(self.hello(self.hh, [ok, {**ok, "device_id": 999}]).status_code, 204)
        v = self.web.get("/api/helper").json()
        self.assertEqual([t["device_id"] for t in v["helper"]["tvs"]], [self.did])  # unknown ids dropped
        self.assertTrue(v["helper"]["connected"])
        self.assertEqual(v["helper"]["version"], "1.1-dev9")
        self.assertNotIn("192.0.2", json.dumps(v))

    def test_orphan_jobs(self):
        self.queue(self.did)
        jid = self.jobs(self.hh)[0]["id"]
        self.assertEqual(self.web.delete(f"/api/devices/{self.did}").status_code, 204)
        js = self.jobs(self.hh)
        self.assertEqual((js[0]["id"], js[0]["cancel"]), (jid, True))
        self.rep(self.hh, jid, "cancelled")
        self.assertEqual(self.cli.get(J, headers=self.hh).status_code, 204)
        # reload with a job for a device that vanished while down
        did2, _ = self.pair("Kitchen")
        self.h.tvs[did2] = {"reachable": True, "last_adb_ok": None, "kind": None}
        self.queue(did2)
        self.conn.execute("DELETE FROM devices WHERE id=?", (did2,))
        self.conn.commit()
        self.h._write(helper.JOBS_KEY)
        d2 = devices.Devices(self.conn)
        h2 = helper.Helper(self.conn, d2)
        self.assertTrue(all(j["cancel"] for j in h2.listed()))
        self.assertNotIn(did2, d2.ustat)

    def test_persist_across_restart(self):
        self.queue(self.did)
        jid = self.jobs(self.hh)[0]["id"]
        self.rep(self.hh, jid, "waiting-for-tv")
        self.d._write_upd()
        self.h._write(helper.JOBS_KEY)
        d2 = devices.Devices(self.conn)
        d2.tvapp = self.s
        h2 = helper.Helper(self.conn, d2)
        self.assertEqual(h2.listed()[0]["id"], jid)
        self.assertEqual(d2.view_run(self.did)["helper"]["job"], jid)
        self.assertEqual(h2.next_id, jid + 1)

    def test_update_all_skips_helper_run(self):
        did2, _ = self.pair("Kitchen")
        self.queue(self.did)
        self.assertEqual(self.web.post("/api/devices/update-all").json()["requested"], 1)
        self.assertEqual(self.d.view_run(self.did)["via"], "helper")

    def test_admin_view(self):
        self.queue(self.did)
        v = self.web.get("/api/helper").json()
        self.assertEqual(set(v), {"now", "token", "helper", "deadline_hours", "jobs", "keepalive", "busy"})
        self.assertEqual(v["deadline_hours"], 24)
        self.assertEqual(v["jobs"][0]["device_id"], self.did)
        self.assertEqual(self.web.get("/api/devices").json()["helper"]["token"], True)


if __name__ == "__main__":
    unittest.main()
