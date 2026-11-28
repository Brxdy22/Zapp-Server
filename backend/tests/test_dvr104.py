"""0.6-dev104 DVR stage S8: disk guard. Fake shutil.disk_usage (no real disk), fake Dispatcharr (test_dvr103.FakeR):
- free space read once per DISK_TTL s for every caller (status, Recordings header, write checks);
- POST /api/dvr/record, POST /api/dvr/rules and POST /api/dvr/{id}/extend refuse with 409 {error: disk_low, free_gb,
  min_gb} below dvrMinFreeGb, nothing written; confirm_disk=true goes on; above the threshold nothing changes;
- unknown free space (disk unreadable) never refuses; running recordings are never stopped or deleted;
- GET /api/dvr/status gains low / min_gb / warn_gb, the Recordings body too (main profile only); kids 403;
- T-90 watchdog logs a warning when below dvrWarnFreeGb (no action);
- settings dvrMinFreeGb / dvrWarnFreeGb: ints only, clamped 1..2000, warn never below min."""
import asyncio
import logging
import sqlite3
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from zapp import dvr, settings
from zapp import main

import test_dvr97 as t97
import test_dvr103 as t103
import test_kids as tk
from test_dvrslots96 import FakeSettings

GB = 1024 ** 3
NOW = int(time.time())


def usage(free_gb):
    return SimpleNamespace(total=1000 * GB, used=(1000 - free_gb) * GB, free=int(free_gb * GB))


class Disk:
    """Counting fake for shutil.disk_usage."""

    def __init__(self, free_gb):
        self.free_gb = free_gb
        self.calls = 0

    def __call__(self, path):
        self.calls += 1
        if self.free_gb is None:
            raise OSError("no disk")
        return usage(self.free_gb)


def run(co):
    return asyncio.run(co)


class Cache(unittest.TestCase):
    def test_one_disk_usage_call_per_ttl(self):
        d = dvr.Dvr(t103.FakeR(), "/nonexistent", ttl=0)
        disk = Disk(300)
        mono = [1000.0]
        with mock.patch.object(dvr.shutil, "disk_usage", disk), \
                mock.patch.object(dvr.time, "monotonic", lambda: mono[0]):
            for _ in range(50):
                self.assertEqual(d.free_gb(), 300.0)
                run(d.free())
                run(d.disk_facts())
                run(d.status())
            self.assertEqual(disk.calls, 1)
            mono[0] += dvr.DISK_TTL - 1
            disk.free_gb = 10
            self.assertEqual(run(d.free()), 300.0)  # still cached
            self.assertEqual(disk.calls, 1)
            mono[0] += 2
            self.assertEqual(run(d.free()), 10.0)
            self.assertEqual(disk.calls, 2)

    def test_unreadable_disk_never_refuses(self):
        d = dvr.Dvr(t103.FakeR(), "/nonexistent", ttl=0)
        with mock.patch.object(dvr.shutil, "disk_usage", Disk(None)):
            self.assertIsNone(run(d.disk_refuse()))
            f = run(d.disk_facts())
            self.assertEqual((f["free_gb"], f["low"]), (None, False))

    def test_refuse_and_limits(self):
        d = dvr.Dvr(t103.FakeR(), "/nonexistent", ttl=0)
        d.settings = FakeSettings(dvrMinFreeGb=30, dvrWarnFreeGb=80)
        with mock.patch.object(dvr.shutil, "disk_usage", Disk(29.5)):
            r = run(d.disk_refuse())
            self.assertEqual((r["error"], r["free_gb"], r["min_gb"]), ("disk_low", 29.5, 30))
            self.assertIn("29.5 GB free", r["message"])
            self.assertIsNone(run(d.disk_refuse(confirm=True)))
            f = run(d.disk_facts())
            self.assertEqual((f["low"], f["min_gb"], f["warn_gb"]), (True, 30, 80))
            d.settings.s["dvrMinFreeGb"] = 10  # memo until limits_changed (settings PUT)
            self.assertIsNotNone(run(d.disk_refuse()))
            d.limits_changed()
            self.assertIsNone(run(d.disk_refuse()))
            d.settings.s["dvrWarnFreeGb"] = 5  # warn below min: lifted to min
            d.limits_changed()
            self.assertEqual(d.limits(), (10, 10))


class Settings(unittest.TestCase):
    def test_defaults_clamps_and_types(self):
        self.assertEqual((settings.DEFAULTS["dvrMinFreeGb"], settings.DEFAULTS["dvrWarnFreeGb"]), (20, 50))
        self.assertEqual(settings.clean({"dvrMinFreeGb": 0}), {"dvrMinFreeGb": 1})
        self.assertEqual(settings.clean({"dvrMinFreeGb": 99999}), {"dvrMinFreeGb": 2000})
        self.assertEqual(settings.clean({"dvrWarnFreeGb": -3}), {"dvrWarnFreeGb": 1})
        for bad in ("20", 20.5, True, None):
            self.assertIsNone(settings.clean({"dvrMinFreeGb": bad}), bad)
            self.assertIsNone(settings.clean({"dvrWarnFreeGb": bad}), bad)
        self.assertEqual(settings.clean({"dvrMinFreeGb": 60, "dvrWarnFreeGb": 40}),
                         {"dvrMinFreeGb": 60, "dvrWarnFreeGb": 60})
        self.assertEqual(settings.disk_limits({"dvrMinFreeGb": 60, "dvrWarnFreeGb": 40}), (60, 60))
        self.assertEqual(settings.disk_limits({}), (20, 50))
        s = settings.Settings(sqlite3.connect(":memory:"))
        s.put(settings.clean({"dvrMinFreeGb": 5000}))
        self.assertEqual(s.get()["settings"]["dvrMinFreeGb"], 2000)
        self.assertEqual(s.get()["settings"]["dvrWarnFreeGb"], 50)


class Watchdog(unittest.TestCase):
    def tick(self, free):
        clock = t97.Clock(t97.T0 - 60)  # inside the T-90 window
        g, d, dc, _, _ = t97.setup(t97.CHANS, {"channels": []}, {}, clock)
        dc.add(40, t97.T0, t97.T0 + 1800, "scheduled", program={"title": "Doc"})
        with mock.patch.object(dvr.shutil, "disk_usage", Disk(free)):
            with self.assertLogs("zapp.dvrslots", logging.INFO) as cm:
                run(g.tick(clock.t))
        return [m for m in cm.output if "GB free" in m], dc

    def test_warns_below_warn_only(self):
        w, dc = self.tick(40)
        self.assertEqual(len(w), 1)
        self.assertIn("40.0 GB free", w[0])
        self.assertFalse([c for c in dc.calls if c[0] in ("DELETE",)])  # warning only
        w, _ = self.tick(400)
        self.assertEqual(w, [])


class Routes(unittest.TestCase):
    KEYS, add, setup_kid = tk.Routes.KEYS, tk.Routes.add, tk.Routes.setup_kid

    def setUp(self):
        tk.Routes.setUp(self)
        st = main._inner.state
        data = {"channels": [{"id": 1, "group_id": 10, "name": "News 1", "uuid": "u1", "tvg_id": "news.1"},
                             {"id": 3, "group_id": 20, "name": "Toons", "uuid": "u3"}], "groups": tk.DATA["groups"]}
        by_id = {c["id"]: c for c in data["channels"]}

        async def get():
            return data

        async def find(cid):
            return by_id.get(cid)

        st.channels = SimpleNamespace(get=get, find=find, data=data, by_id=by_id)
        self.dc = t103.FakeR()
        self.dc.progs = [t103.epg(1, "Quiz", t103.T1, new=True)]
        st.dvr = self.d = dvr.Dvr(self.dc, "/nonexistent", ttl=0)
        self.d.settings = FakeSettings()
        st.dvrguard = SimpleNamespace(poke=lambda: None, on=lambda: False, forget=lambda rid: None)
        self.disk = Disk(10)
        p = mock.patch.object(dvr.shutil, "disk_usage", self.disk)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        for x in ("dvr", "dvrguard", "guide"):
            if hasattr(main._inner.state, x):
                delattr(main._inner.state, x)
        tk.Routes.tearDown(self)

    def fresh(self, free):
        self.disk.free_gb = free
        self.d.dfree = (float("-inf"), None)

    def test_record_low_confirm_and_above(self):
        body = {"ch": 1, "start": NOW + 3600, "end": NOW + 5400, "program": {"title": "Late"}}
        r = self.c.post("/api/dvr/record", json=body)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual({k: r.json()[k] for k in ("error", "free_gb", "min_gb")},
                         {"error": "disk_low", "free_gb": 10.0, "min_gb": 20})
        self.assertNotIn("/data", r.text)
        self.assertEqual(self.dc.recs, {})
        for bad in ({**body, "confirm_disk": 1}, {**body, "confirm_disk": "yes"}):
            self.assertEqual(self.c.post("/api/dvr/record", json=bad).status_code, 400)
        r = self.c.post("/api/dvr/record", json={**body, "confirm_disk": True})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(self.dc.recs), 1)
        self.fresh(25)
        r = self.c.post("/api/dvr/record", json={"ch": 3, "start": NOW + 3600, "end": NOW + 5400})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(self.dc.recs), 2)

    def test_existing_row_answered_even_when_low(self):
        rid = self.dc.add(1, NOW + 3600, NOW + 5400, "scheduled")
        r = self.c.post("/api/dvr/record", json={"ch": 1, "start": NOW + 3600, "end": NOW + 5400})
        self.assertEqual((r.status_code, r.json()["existing"], r.json()["item"]["id"]), (200, True, rid))

    def test_rules_path(self):
        r = self.c.post("/api/dvr/rules", json={"title": "Quiz", "ch": 1})
        self.assertEqual((r.status_code, r.json()["error"]), (409, "disk_low"))
        self.assertEqual(self.dc.rules, [])
        self.assertEqual(self.c.post("/api/dvr/rules", json={"title": "Quiz", "ch": 1, "confirm_disk": "x"})
                         .status_code, 400)
        r = self.c.post("/api/dvr/rules", json={"title": "Quiz", "ch": 1, "confirm_disk": True})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(self.dc.rules), 1)
        # preview / list / evaluate never refused (no new booking by the user)
        self.assertEqual(self.c.post("/api/dvr/rules/preview", json={"title": "Quiz", "ch": 1}).status_code, 200)
        self.assertEqual(self.c.get("/api/dvr/rules").status_code, 200)

    def test_extend_refused_running_untouched(self):
        rid = self.dc.add(1, NOW - 60, NOW + 600, "recording")
        n = len(self.dc.calls)
        r = self.c.post(f"/api/dvr/{rid}/extend", json={"extra_minutes": 30})
        self.assertEqual((r.status_code, r.json()["error"], r.json()["min_gb"]), (409, "disk_low", 20))
        self.assertEqual(len(self.dc.calls), n)  # nothing sent: not extended, not stopped, not deleted
        self.assertEqual(self.dc.recs[rid]["custom_properties"]["status"], "recording")
        self.assertEqual(self.c.get("/api/dvr/recordings").json()["items"][0]["status"], "recording")
        r = self.c.post(f"/api/dvr/{rid}/extend", json={"extra_minutes": 30, "confirm_disk": True})
        self.assertEqual(r.status_code, 200, r.text)
        self.fresh(500)
        self.assertEqual(self.c.post(f"/api/dvr/{rid}/extend", json={"extra_minutes": 5}).status_code, 200)
        self.assertEqual(self.c.post("/api/dvr/0/extend", json={"extra_minutes": 5}).status_code, 400)

    def test_status_and_recordings_fields(self):
        st = self.c.get("/api/dvr/status").json()
        self.assertEqual({k: st[k] for k in ("free_gb", "low", "min_gb", "warn_gb", "disk")},
                         {"free_gb": 10.0, "low": True, "min_gb": 20, "warn_gb": 50, "disk": "data"})
        b = self.c.get("/api/dvr/recordings").json()
        self.assertEqual((b["free_gb"], b["low"], b["min_gb"], b["warn_gb"]), (10.0, True, 20, 50))
        self.fresh(60)
        self.assertFalse(self.c.get("/api/dvr/status").json()["low"])

    def test_settings_put_applies_at_once(self):
        self.d.settings = main._inner.state.settings  # the app's real Settings (test_profiles.Api)
        self.d.limits_changed()
        self.assertEqual(self.c.post("/api/dvr/rules", json={"title": "Quiz", "ch": 1}).status_code, 409)
        r = self.c.put("/api/settings", json={"dvrMinFreeGb": 5, "dvrWarnFreeGb": 8})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.c.post("/api/dvr/rules", json={"title": "Quiz", "ch": 1}).status_code, 200)
        self.assertEqual(self.c.get("/api/dvr/status").json()["warn_gb"], 8)

    def test_kids_403(self):
        self.setup_kid()
        h = {"X-Zapp-Profile": str(self.kid)}
        for m, p, b in (("GET", "/api/dvr/status", None), ("POST", "/api/dvr/record", {"ch": 1, "confirm_disk": True}),
                        ("POST", "/api/dvr/rules", {"title": "Quiz", "ch": 1, "confirm_disk": True}),
                        ("POST", "/api/dvr/5/extend", {"extra_minutes": 5, "confirm_disk": True})):
            self.assertEqual(self.c.request(m, p, json=b, headers=h).status_code, 403, (m, p))
        b = self.c.get("/api/dvr/recordings", headers=h).json()
        self.assertNotIn("free_gb", b)
        self.assertNotIn("low", b)


if __name__ == "__main__":
    unittest.main()
