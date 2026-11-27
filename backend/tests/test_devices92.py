"""dev92: Server tab leaves out paired devices not seen for STALE_DAYS (counted, never revoked)."""
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from zapp import db, devices


class Stale(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.d = devices.Devices(self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def pair(self, name):
        code, _ = self.d.start()
        return self.d.approve(code, name)["id"]

    def test_hidden_not_revoked(self):
        now = time.time()
        fresh, old, never = self.pair("Living room"), self.pair("Old TV"), self.pair("Never used")
        self.d.seen(fresh, now - 3600, raw=b"ZappTV/0.7.0")
        self.d.seen(old, now - (devices.STALE_DAYS + 1) * 86400, raw=b"ZappTV/0.5.0")
        self.d.meta[never]["created"] = now - (devices.STALE_DAYS + 2) * 86400
        apps, stale = self.d.apps(now=now)
        self.assertEqual([a["name"] for a in apps], ["Living room"])
        self.assertEqual(stale, 2)
        self.assertEqual(len(self.d.list()), 3)  # Settings > Devices: all of them, Revoke there
        self.d.seen(old, now, raw=b"ZappTV/0.7.0")  # back in use: shown again
        self.assertEqual(self.d.apps(now=now)[1], 1)

    def test_new_pairing_not_stale(self):
        self.pair("New")
        self.assertEqual(self.d.apps(), ([{"name": "New", "app": None, "old": False}], 0))

    def test_stats_body(self):
        from zapp.stats import Stats
        self.pair("tv")
        tv = Stats._tv(SimpleNamespace(s=SimpleNamespace(devices=self.d)))
        self.assertEqual((tv["stale"], tv["stale_days"], len(tv["devices"])), (0, devices.STALE_DAYS, 1))
        tv = Stats._tv(SimpleNamespace(s=SimpleNamespace()))
        self.assertEqual((tv["devices"], tv["stale"]), ([], 0))


if __name__ == "__main__":
    unittest.main()
