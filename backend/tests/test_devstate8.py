"""1.1-dev8: Settings > Devices shows the true state. Server-side reconciliation (a requested / waiting run whose
device already reports the target closes as installed, on list / updates / re-report / offer fetch), final states
are never active, orphan runs / hist / batch ids of revoked or re-paired devices are dropped on load and revoke,
updates() carries last_seen, GET /api/devices carries now."""
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from zapp import auth, db, devices, main, settings, tvapp

from test_tvapp import form


class FakeStore:
    def __init__(self, v):
        self.v = v

    def version(self):
        return self.v


def mk(conn=None, stored="1.1.1"):
    conn = conn or sqlite3.connect(":memory:", check_same_thread=False)
    d = devices.Devices(conn)
    d.tvapp = FakeStore(stored)
    return d


def pair(d, name="TV", app=None, now=None):
    code, _ = d.start(now=now)
    did = d.approve(code, name, now=now)["id"]
    if app:
        d.seen(did, now=now, raw=f"ZappTV/{app}".encode())
    return did


class Reconcile(unittest.TestCase):
    def test_requested_run_closes_when_stored_version_meets_target(self):
        d = mk()
        did = pair(d, app="1.1")
        self.assertTrue(d.request_update(did, now=100))
        self.assertEqual(d.ustat[did]["state"], "requested")
        d.meta[did]["app"] = "1.1.1"  # e.g. written by an earlier report the run missed
        out = d.list(now=200)
        st = out[0]["status"]
        self.assertEqual(st["state"], "installed")
        self.assertEqual(st["via"], "version")
        self.assertFalse(out[0]["requested"])
        self.assertEqual(d.uhist[did][0]["result"], "installed")

    def test_waiting_run_closes_on_updates_poll(self):
        d = mk()
        did = pair(d, app="1.1")
        d.request_update(did, now=100)
        d.acked(did, True, now=110)
        self.assertEqual(d.ustat[did]["state"], "waiting")
        d.meta[did]["app"] = "1.2"  # newer than the target counts too
        u = d.updates(now=200)
        self.assertEqual(u["active"], 0)
        self.assertEqual(u["stale"], 0)
        self.assertEqual(u["devices"][0]["status"]["state"], "installed")

    def test_downloading_run_is_left_to_the_tv(self):
        d = mk()
        did = pair(d, app="1.1")
        d.request_update(did, now=100)
        d.set_status(did, "downloading", pct=10, now=110)
        d.meta[did]["app"] = "1.1.1"
        d.list(now=120)
        self.assertEqual(d.ustat[did]["state"], "downloading")

    def test_older_version_keeps_the_run(self):
        d = mk()
        did = pair(d, app="1.1")
        d.request_update(did, now=100)
        self.assertEqual(d.reconcile(now=200), 0)
        self.assertEqual(d.ustat[did]["state"], "requested")

    def test_rereport_of_same_version_closes(self):
        # adb installed 1.1.1 while the server already stored app 1.1.1 (e.g. from an earlier boot) but a run
        # was open: the TV's next request carries the same version and the run closes.
        d = mk()
        did = pair(d, app="1.1")
        d.request_update(did, now=100)
        d.meta[did]["app"] = "1.1.1"
        d.raw.pop(did, None)
        d.ustat[did]["state"] = "permission"  # not covered by reconcile: only a re-report closes it
        d.seen(did, now=150, raw=b"ZappTV/1.1.1")
        self.assertEqual(d.ustat[did]["state"], "installed")

    def test_new_version_report_closes(self):
        d = mk()
        did = pair(d, app="1.0")
        d.request_update(did, now=100)
        d.seen(did, now=150, raw=b"ZappTV/1.1.1")
        self.assertEqual(d.ustat[did]["result"], "installed")
        self.assertEqual(d.meta[did]["app"], "1.1.1")
        self.assertEqual(d.meta[did]["last_seen"], 150)

    def test_leftover_request_flag_dropped(self):
        d = mk()
        did = pair(d, app="1.1.1")
        d.upd[did] = True  # no run, nothing newer stored
        d.list(now=100)
        self.assertNotIn(did, d.upd)

    def test_reconcile_survives_restart(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "z.db"
            c = sqlite3.connect(p, check_same_thread=False)
            d = mk(c)
            did = pair(d, app="1.1")
            d.request_update(did, now=100)
            c.execute("UPDATE devices SET app='1.1.1' WHERE id=?", (did,))
            c.commit()
            d2 = mk(c)
            self.assertEqual(d2.list(now=200)[0]["status"]["state"], "installed")
            d3 = mk(c)
            self.assertEqual(d3.ustat[did]["state"], "installed")
            c.close()


class FinalNeverActive(unittest.TestCase):
    def test_final_states(self):
        for s in ("installed", "failed", "cancelled", "bogus"):
            self.assertFalse(devices.Devices._active({"state": s, "finished": None}), s)
        self.assertTrue(devices.Devices._active({"state": "waiting", "finished": None}))
        self.assertFalse(devices.Devices._active({"state": "waiting", "finished": 5}))

    def test_cancelled_counts_in_updates_and_batch(self):
        d = mk()
        a, b = pair(d, "A", app="1.0"), pair(d, "B", app="1.0")
        self.assertEqual(d.update_all(now=100), 2)
        d.cancel_update(a, now=110)
        d.cancel_update(b, now=110)
        u = d.updates(now=120)
        self.assertEqual((u["active"], u["stale"]), (0, 0))
        self.assertEqual(u["batch"]["active"] + u["batch"]["stale"], 0)
        self.assertEqual(u["batch"]["cancelled"], 2)
        for x in u["devices"]:
            self.assertFalse(x["requested"])
            self.assertFalse(x["status"]["stale"])

    def test_saved_final_without_finished_is_not_active(self):
        with tempfile.TemporaryDirectory() as t:
            c = sqlite3.connect(Path(t) / "z.db", check_same_thread=False)
            d = mk(c)
            did = pair(d, app="1.0")
            blob = {"runs": {str(did): {"state": "cancelled", "finished": None, "at": 1, "heard": 1}},
                    "upd": [did], "hist": {}, "batch": {"at": time.time(), "ids": [did]}}
            c.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (devices.UPD_KEY, json.dumps(blob)))
            c.commit()
            d2 = mk(c)
            self.assertNotIn(did, d2.upd)
            u = d2.updates()
            self.assertEqual((u["active"], u["stale"]), (0, 0))
            self.assertFalse(u["devices"][0]["status"]["stale"])
            c.close()


class Orphans(unittest.TestCase):
    def test_load_drops_unknown_devices(self):
        with tempfile.TemporaryDirectory() as t:
            c = sqlite3.connect(Path(t) / "z.db", check_same_thread=False)
            d = mk(c)
            keep = pair(d, "Keep", app="1.0")
            blob = {"runs": {"9": {"state": "requested", "finished": None, "at": 1}, str(keep): {
                        "state": "cancelled", "finished": 5, "result": "cancelled", "at": 5}},
                    "hist": {"9": [{"result": "cancelled"}], "10": [{"result": "failed"}]},
                    "upd": [9, 10], "batch": {"at": time.time(), "ids": [9, 10, keep]}}
            c.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (devices.UPD_KEY, json.dumps(blob)))
            c.commit()
            d2 = mk(c)
            self.assertEqual(set(d2.ustat), {keep})
            self.assertEqual(d2.uhist, {})
            self.assertEqual(d2.upd, {})
            self.assertEqual(d2.batch["ids"], [keep])
            b = d2.batch_view()
            self.assertEqual((b["total"], b["active"], b["cancelled"]), (1, 0, 1))
            c.close()

    def test_load_drops_batch_of_only_orphans(self):
        with tempfile.TemporaryDirectory() as t:
            c = sqlite3.connect(Path(t) / "z.db", check_same_thread=False)
            mk(c)
            blob = {"runs": {"9": {"state": "waiting", "finished": None}}, "batch": {"at": time.time(), "ids": [9, 10]}}
            c.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (devices.UPD_KEY, json.dumps(blob)))
            c.commit()
            d2 = mk(c)
            self.assertIsNone(d2.batch)
            self.assertIsNone(d2.batch_view())
            self.assertEqual(d2.ustat, {})
            c.close()

    def test_revoke_drops_batch_id_and_repair_starts_clean(self):
        d = mk()
        a, b = pair(d, "A", app="1.0"), pair(d, "B", app="1.0")
        d.update_all(now=100)
        d.revoke(a)
        self.assertEqual(d.batch["ids"], [b])
        self.assertEqual(d.batch_view(now=110)["total"], 1)
        d.revoke(b)
        self.assertIsNone(d.batch)
        c = pair(d, "A again", app="1.1.1")  # re-paired: new id, no run, no history
        row = d.list(now=120)[0]
        self.assertEqual(row["id"], c)
        self.assertIsNone(row["status"])
        self.assertEqual(row["hist"], [])
        self.assertFalse(row["requested"])
        self.assertIsNone(d.batch_view(now=120))


class Http(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        st = main._inner.state
        st.db = self.conn
        st.settings = self.set = settings.Settings(self.conn)
        st.auth = auth.Auth(self.conn, required=False)
        st.devices = self.d = devices.Devices(self.conn)
        self.d.settings = self.set
        st.tvapp = self.d.tvapp = tvapp.Store(Path(self.tmp.name) / "tvapp")
        self.web = TestClient(main.app)
        self.assertEqual(self.web.post("/api/tvapp", **form()).status_code, 200)  # stored 1.1

    def tearDown(self):
        for k in ("db", "settings", "auth", "devices", "tvapp"):
            if hasattr(main._inner.state, k):
                delattr(main._inner.state, k)
        self.conn.close()
        self.tmp.cleanup()

    def test_list_reconciles_and_carries_now_and_last_seen(self):
        code, _ = self.d.start()
        did = self.d.approve(code, "Onn")["id"]
        self.d.seen(did, raw=b"ZappTV/1.0")
        self.assertEqual(self.web.post(f"/api/devices/{did}/update").status_code, 200)
        self.d.meta[did]["app"] = "1.1"
        j = self.web.get("/api/devices").json()
        self.assertIsInstance(j["now"], float)
        row = j["devices"][0]
        self.assertEqual(row["status"]["state"], "installed")
        self.assertIsNotNone(row["last_seen"])
        u = self.web.get("/api/devices/updates").json()
        self.assertIn("last_seen", u["devices"][0])
        self.assertEqual(u["active"], 0)


if __name__ == "__main__":
    unittest.main()
