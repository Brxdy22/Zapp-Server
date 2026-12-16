"""1.1-dev11 scheduled TV app update: tvAppSchedule validation, due-slot logic (once per slot, restart, missed slot,
catch-up window), fixed time zones, via auto decision table, skip rules, approve flag, persistence, Run now
(admin only; device token / kid / non-admin refused), no stored APK."""
import json
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from starlette.testclient import TestClient

from zapp import auth, db, devices, helper, kids, main, settings, tvapp, tvsched
from zapp.dispatcharr import LoginError
from zapp.settings import Settings

from test_tvapp import form

EST = timezone(timedelta(hours=-5), "EST")
RUN = "/api/tvapp/schedule/run"


def at(y, mo, d, h, mi, tz=EST):
    return datetime(y, mo, d, h, mi, tzinfo=tz).timestamp()


class Validation(unittest.TestCase):
    def test_ok_and_bad(self):
        good = [{}, {"mode": "off"}, {"mode": "daily", "time": "00:00"}, {"mode": "daily", "time": "23:59"},
                {"mode": "weekly", "days": [0, 6], "time": "03:00"}, {"via": "helper", "approve": False},
                {"mode": "daily", "days": [1]}]
        bad = [None, [], "daily", {"mode": "hourly"}, {"time": "24:00"}, {"time": "3:00"}, {"time": "03:60"},
               {"time": 300}, {"via": "adb"}, {"approve": 1}, {"approve": "true"}, {"mode": "weekly"},
               {"mode": "weekly", "days": []}, {"mode": "weekly", "days": [7]}, {"mode": "weekly", "days": [-1]},
               {"mode": "weekly", "days": [1, 1]}, {"mode": "weekly", "days": [True]}, {"mode": "weekly", "days": "1"},
               {"mode": "daily", "extra": 1}, {"mode": "weekly", "days": list(range(8))}]
        for v in good:
            self.assertTrue(tvsched.ok(v), v)
        for v in bad:
            self.assertFalse(tvsched.ok(v), v)

    def test_fix_and_settings_clean(self):
        self.assertEqual(tvsched.fix({"mode": "weekly", "days": [4, 0]})["days"], [0, 4])
        self.assertEqual(tvsched.fix({"mode": "daily", "days": [4]})["days"], [])
        self.assertEqual(settings.clean({"tvAppSchedule": {"mode": "daily"}})["tvAppSchedule"],
                         {"mode": "daily", "time": "03:00", "days": [], "via": "auto", "approve": True})
        self.assertIsNone(settings.clean({"tvAppSchedule": {"mode": "x"}}))
        self.assertIsNone(settings.clean({"tvAppSchedule": {"time": "x" * 300}}))


class Slots(unittest.TestCase):
    def test_daily_fixed_tz(self):
        cfg = tvsched.fix({"mode": "daily", "time": "03:00"})
        now = at(2026, 12, 16, 2, 59)
        self.assertEqual(tvsched.next_slot(cfg, now, EST), at(2026, 12, 16, 3, 0))
        self.assertEqual(tvsched.last_slot(cfg, now, EST), at(2026, 12, 15, 3, 0))
        now = at(2026, 12, 16, 3, 0)
        self.assertEqual(tvsched.last_slot(cfg, now, EST), now)
        self.assertEqual(tvsched.next_slot(cfg, now, EST), at(2026, 12, 17, 3, 0))
        # same instant, other zone: other wall time
        self.assertNotEqual(tvsched.next_slot(cfg, now, timezone.utc), tvsched.next_slot(cfg, now, EST))
        self.assertEqual(tvsched.iso(at(2026, 12, 17, 3, 0), EST), "2026-12-17T03:00-05:00")

    def test_weekly(self):
        cfg = tvsched.fix({"mode": "weekly", "time": "22:30", "days": [0, 3]})  # Mon, Thu
        now = at(2026, 12, 16, 12, 0)  # Wednesday
        self.assertEqual(tvsched.next_slot(cfg, now, EST), at(2026, 12, 17, 22, 30))
        self.assertEqual(tvsched.last_slot(cfg, now, EST), at(2026, 12, 14, 22, 30))

    def test_off(self):
        cfg = tvsched.fix({})
        self.assertIsNone(tvsched.next_slot(cfg, time.time()))
        self.assertIsNone(tvsched.last_slot(cfg, time.time()))

    def test_real_zone(self):
        try:
            from zoneinfo import ZoneInfo
            z = ZoneInfo("America/Chicago")
        except Exception:
            self.skipTest("no zone database")
        cfg = tvsched.fix({"mode": "daily", "time": "03:00"})
        # DST start 2027-03-14: 03:00 local exists (02:00-03:00 is skipped); the slot is 03:00 CDT
        nx = tvsched.next_slot(cfg, datetime(2027, 3, 14, 1, 0, tzinfo=z).timestamp(), z)
        self.assertEqual(datetime.fromtimestamp(nx, z).strftime("%H:%M %Z"), "03:00 CDT")
        self.assertEqual(tvsched.tz_name(z), "America/Chicago")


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
        st.tvsched = self.sc = tvsched.Scheduler(self.conn, self.d, self.set, self.h, EST)
        self.web = TestClient(main.app)
        self.cli = TestClient(main.app, raise_server_exceptions=False)

    def tearDown(self):
        for k in ("db", "settings", "auth", "devices", "tvapp", "kids", "helper", "tvsched"):
            if hasattr(main._inner.state, k):
                delattr(main._inner.state, k)
        self.conn.close()
        self.tmp.cleanup()

    def store(self):
        self.assertEqual(self.web.post("/api/tvapp", **form()).status_code, 200)  # stored 1.1

    def pair(self, name="TV", app="1.0", seen=None):
        code, _ = self.d.start()
        did = self.d.approve(code, name)["id"]
        tok = next(e["token"] for e in self.d.pending.values() if e["id"] == did)
        h = {"Authorization": f"Bearer {tok}", "X-Zapp-App": f"ZappTV/{app}"}
        self.cli.get("/api/device/me", headers=h)
        if seen is not None:
            self.d.meta[did]["last_seen"] = seen
        return did, h

    def put(self, **v):
        r = self.web.put("/api/settings", json={"tvAppSchedule": v})
        return r

    def helper_on(self, tvs, now=None):
        r = self.web.post("/api/helper/token")
        hh = {"Authorization": f"Bearer {r.json()['token']}"}
        self.assertEqual(self.cli.post("/api/helper/hello", headers=hh, json={
            "version": "t", "tvs": [{"device_id": i, "reachable": True, "last_adb_ok": None} for i in tvs]}).status_code,
            204)
        return hh


class Due(Base):
    def test_put_validates_and_get_shows(self):
        self.assertEqual(self.put(mode="hourly").status_code, 400)
        self.assertEqual(self.put(mode="weekly", days=[]).status_code, 400)
        self.assertEqual(self.put(mode="daily", time="04:15").status_code, 200)
        j = self.web.get("/api/tvapp").json()
        self.assertEqual(j["schedule"]["mode"], "daily")
        self.assertEqual(j["schedule"]["time"], "04:15")
        self.assertEqual(j["next_run"]["tz"], "EST")
        self.assertTrue(j["next_run"]["at"].endswith("04:15-05:00"))
        self.assertIsNone(j["last_run"])
        d = self.web.get("/api/devices").json()
        self.assertEqual(d["schedule"]["mode"], "daily")
        self.assertEqual(d["schedule"]["next_run"]["ts"], j["next_run"]["ts"])
        self.assertEqual(self.set.get()["settings"]["tvAppSchedule"]["time"], "04:15")

    def test_once_per_slot_and_missed(self):
        self.store()
        self.pair(seen=time.time())
        self.set.put({"tvAppSchedule": tvsched.fix({"mode": "daily", "time": "03:00"})})
        t0 = at(2026, 12, 16, 2, 0)
        self.sc.changed(t0)  # baseline = 15th 03:00
        self.assertIsNone(self.sc.tick(t0))
        self.assertIsNone(self.sc.tick(at(2026, 12, 16, 2, 59)))
        r = self.sc.tick(at(2026, 12, 16, 3, 0, ))
        self.assertIsNotNone(r)
        self.assertEqual(r["trigger"], "schedule")
        self.assertIsNone(self.sc.tick(at(2026, 12, 16, 3, 1)))  # same slot: once
        self.assertIsNone(self.sc.tick(at(2026, 12, 16, 9, 0)))
        # restart (new Scheduler, same db): the slot is not repeated
        sc2 = tvsched.Scheduler(self.conn, self.d, self.set, self.h, EST)
        self.assertEqual(sc2.slot, at(2026, 12, 16, 3, 0))
        self.assertIsNone(sc2.tick(at(2026, 12, 16, 3, 5)))
        self.assertEqual(sc2.last["at"], r["at"])
        # down over the next slot, back within 6 h: runs once
        sc3 = tvsched.Scheduler(self.conn, self.d, self.set, self.h, EST)
        self.assertIsNotNone(sc3.tick(at(2026, 12, 17, 8, 59)))
        self.assertIsNone(sc3.tick(at(2026, 12, 17, 9, 0)))
        # down over the next slot, back after more than 6 h: skipped, no run
        sc4 = tvsched.Scheduler(self.conn, self.d, self.set, self.h, EST)
        last = sc4.last
        self.assertIsNone(sc4.tick(at(2026, 12, 18, 9, 1)))
        self.assertEqual(sc4.slot, at(2026, 12, 18, 3, 0))
        self.assertEqual(sc4.last, last)

    def test_new_schedule_never_fires_for_past_time(self):
        self.store()
        self.pair(seen=time.time())
        now = at(2026, 12, 16, 4, 0)
        self.set.put({"tvAppSchedule": tvsched.fix({"mode": "daily", "time": "03:00"})})
        self.sc.changed(now)
        self.assertIsNone(self.sc.tick(now))
        self.assertIsNotNone(self.sc.tick(at(2026, 12, 17, 3, 0)))

    def test_no_saved_state_starts_from_next(self):
        self.set.put({"tvAppSchedule": tvsched.fix({"mode": "daily", "time": "03:00"})})
        sc = tvsched.Scheduler(self.conn, self.d, self.set, self.h, EST)
        self.assertIsNone(sc.slot)
        self.assertIsNone(sc.tick(at(2026, 12, 16, 4, 0)))
        self.assertEqual(sc.slot, at(2026, 12, 16, 3, 0))

    def test_off_never_runs(self):
        self.store()
        self.pair()
        for h in range(0, 48, 3):
            self.assertIsNone(self.sc.tick(at(2026, 12, 16, 0, 0) + h * 3600))


class Selection(Base):
    def test_nothing_stored(self):
        self.pair()
        r = self.sc.run()
        self.assertEqual(r["note"], "no stored app")
        self.assertEqual(r["requested"], 0)

    def test_nothing_behind(self):
        self.store()
        self.pair(app="1.1")
        r = self.sc.run()
        self.assertEqual(r["note"], "nothing to do")

    def test_via_auto_table(self):
        self.store()
        now = time.time()
        on, _ = self.pair("on", seen=now - 60)
        hel, _ = self.pair("helper", seen=now - 3600)
        off, _ = self.pair("off", seen=now - 3600)
        unk, _ = self.pair("unknown", app="")
        self.d.meta[unk]["app"] = None
        self.helper_on([hel])
        self.d.meta[hel]["last_seen"] = now - 3600
        self.d.meta[off]["last_seen"] = now - 3600
        r = self.sc.run(now)
        self.assertEqual(r["via"], {"app": 1, "helper": 1, "queued": 1})
        self.assertEqual(r["requested"], 3)
        self.assertEqual(r["skipped"].get("no path (waits for the TV to open)"), 1)
        self.assertEqual(r["skipped"].get("app version unknown"), 1)
        self.assertTrue(self.d.upd.get(on) and self.d.upd.get(off))
        self.assertEqual(self.d.ustat[hel]["via"], "helper")
        self.assertIsNotNone(self.h.open_job(hel))
        self.assertIsNone(self.h.open_job(on))
        self.assertEqual(sorted(self.d.batch["ids"]), sorted([on, hel, off]))

    def test_via_auto_helper_offline_queues(self):
        self.store()
        now = time.time()
        a, _ = self.pair(seen=now - 7200)
        self.helper_on([a])
        self.h.last_seen = now - 600  # heartbeat stale
        self.d.meta[a]["last_seen"] = now - 7200
        r = self.sc.run(now)
        self.assertEqual(r["via"]["queued"], 1)
        self.assertIsNone(self.h.open_job(a))

    def test_via_forced(self):
        self.store()
        now = time.time()
        a, _ = self.pair(seen=now - 7200)
        self.d.meta[a]["last_seen"] = now - 7200
        self.set.put({"tvAppSchedule": tvsched.fix({"via": "helper"})})
        self.sc.changed(now)
        r = self.sc.run(now)
        self.assertEqual(r["skipped"], {"helper not set up": 1})
        self.helper_on([])  # helper knows no TV
        r = self.sc.run(now)
        self.assertEqual(r["requested"], 0)
        self.assertTrue(any(k.startswith("helper: ") for k in r["skipped"]), r)
        self.h.last_seen = now - 600
        self.assertEqual(self.sc.run(now)["skipped"], {"helper offline": 1})
        self.set.put({"tvAppSchedule": tvsched.fix({"via": "app"})})
        self.sc.changed(now)
        r = self.sc.run(now)
        self.assertEqual(r["via"]["app"], 1)

    def test_skip_rules(self):
        self.store()
        now = time.time()
        busy, _ = self.pair("busy", seen=now)
        failed, _ = self.pair("failed", seen=now)
        oldfail, _ = self.pair("oldfail", seen=now)
        self.assertTrue(self.d.request_update(busy, now))
        for did, ago in ((failed, 600), (oldfail, 7200)):
            self.d.request_update(did, now - ago)
            self.d.set_status(did, "failed", "boom", now=now - ago)
        r = self.sc.run(now)
        self.assertEqual(r["skipped"].get("update already running"), 1)
        self.assertEqual(r["skipped"].get("failed less than 1 h ago"), 1)
        self.assertEqual(r["requested"], 1)
        self.assertTrue(self.d._active(self.d.ustat[oldfail]))
        self.assertEqual(self.d.ustat[failed]["result"], "failed")

    def test_approve_flag(self):
        self.store()
        now = time.time()
        a, h = self.pair(seen=now)
        self.set.put({"tvAppApprove": "on"})
        self.sc.run(now)
        self.assertTrue(self.d.ustat[a]["approved"])
        self.assertEqual(self.d.ustat[a]["approved_by"], "schedule")
        me = self.cli.get("/api/device/me", headers=h).json()
        self.assertTrue(me["app_update"]["approved"])
        self.assertTrue(me["app_update"]["requested"])
        # the TV reaches awaiting-approval: already approved, nothing to wait for
        self.d.set_status(a, "awaiting-approval", now=now + 5)
        self.assertTrue(self.d.approved(a))
        # approve false: left to the admin
        self.d.cancel_update(a)
        self.set.put({"tvAppSchedule": tvsched.fix({"approve": False})})
        self.sc.changed(now)
        self.sc.run(now + 10)
        self.assertFalse(self.d.ustat[a]["approved"])
        self.assertFalse(self.cli.get("/api/device/me", headers=h).json()["app_update"]["approved"])

    def test_manual_updates_keep_tvappapprove(self):
        self.store()
        a, h = self.pair(seen=time.time())
        self.set.put({"tvAppApprove": "on"})
        self.assertEqual(self.web.post(f"/api/devices/{a}/update").status_code, 200)
        self.assertFalse(self.cli.get("/api/device/me", headers=h).json()["app_update"]["approved"])

    def test_persisted_last_run(self):
        self.store()
        self.pair(seen=time.time())
        self.sc.run()
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (tvsched.KEY,)).fetchone()
        j = json.loads(row[0])
        self.assertEqual(j["last"]["requested"], 1)
        self.assertEqual(tvsched.Scheduler(self.conn, self.d, self.set, self.h, EST).last["requested"], 1)


class RunNow(Base):
    def test_run_now_admin(self):
        self.store()
        self.pair(seen=time.time())
        r = self.web.post(RUN)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["result"]["requested"], 1)
        self.assertEqual(r.json()["result"]["trigger"], "manual")
        self.assertEqual(self.web.get("/api/tvapp").json()["last_run"]["requested"], 1)
        self.assertIn(self.web.get(RUN).status_code, (404, 405))  # POST only

    def test_run_now_refused(self):
        self.store()
        _, dh = self.pair()
        self.assertEqual(self.cli.post(RUN, headers=dh).status_code, 403)  # device token

        async def verify(user, pw, ip):
            if user not in ("alice", "boss") or pw != "test-pass":
                raise LoginError(401)
            return {"uid": 2 if user == "alice" else 3, "username": user, "level": 1 if user == "alice" else 10}

        main._inner.state.auth = auth.Auth(self.conn, verify)
        anon, alice, boss = TestClient(main.app), TestClient(main.app), TestClient(main.app)
        alice.post("/api/auth/login", json={"username": "alice", "password": "test-pass"})
        boss.post("/api/auth/login", json={"username": "boss", "password": "test-pass"})
        self.assertEqual(anon.post(RUN).status_code, 401)
        self.assertEqual(alice.post(RUN).status_code, 403)
        self.assertEqual(alice.put("/api/settings", json={"tvAppSchedule": {"mode": "daily"}}).status_code, 403)
        self.assertEqual(boss.post(RUN).status_code, 200)
        k = kids.Kids(self.conn)
        k.cfg[7] = {"groups": [1]}
        k.ranks[7] = (0, 0)
        self.assertTrue(k.refuse(7, RUN, "POST"))


if __name__ == "__main__":
    unittest.main()
