"""0.6-dev42 catch-up: per-channel is_catchup / catchup_days kept from the one channel list call,
counted once per refresh for the Server tab. No schema change (lives in the channels cache JSON). No network."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from zapp import db
from zapp.channels import KEY, Channels, catchup, catchup_count


class Flags(unittest.TestCase):
    def test_off_adds_nothing(self):
        for c in ({}, {"is_catchup": False, "catchup_days": 7}, {"is_catchup": None}):
            row = {}
            catchup(row, c)
            self.assertEqual(row, {})  # payload stays lean while no provider sends archive

    def test_on(self):
        row = {}
        catchup(row, {"is_catchup": True, "catchup_days": 3})
        self.assertEqual(row, {"is_catchup": True, "catchup_days": 3})
        row = {}
        catchup(row, {"is_catchup": True, "catchup_days": "5"})
        self.assertEqual(row, {"is_catchup": True, "catchup_days": 5})

    def test_on_bad_or_no_days(self):
        for d in (None, 0, "x", -2, [1]):
            row = {}
            catchup(row, {"is_catchup": True, "catchup_days": d})
            self.assertEqual(row, {"is_catchup": True})

    def test_count(self):
        self.assertEqual(catchup_count([]), {"channels": 0, "days": 0})
        chans = [{"id": 1}, {"id": 2, "is_catchup": True}, {"id": 3, "is_catchup": True, "catchup_days": 7},
                 {"id": 4, "is_catchup": True, "catchup_days": 2}]
        self.assertEqual(catchup_count(chans), {"channels": 3, "days": 7})


class Refresh(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_refresh_keeps_flags_no_extra_calls(self):
        calls = []
        chans = [{"id": 1, "uuid": "u1", "name": "A", "is_catchup": True, "catchup_days": 4},
                 {"id": 2, "uuid": "u2", "name": "B", "is_catchup": False, "catchup_days": 0}]

        class Dc:
            async def get_json(self, path, **kw):
                calls.append(path)
                return chans if "channels/channels" in path else [{"id": 0, "name": "G"}]

        ch = Channels(Dc(), self.conn)
        asyncio.run(ch.refresh())
        self.assertEqual(len(calls), 2)  # sync cost unchanged: channels + groups only
        self.assertEqual(ch.by_id[1]["is_catchup"], True)
        self.assertEqual(ch.by_id[1]["catchup_days"], 4)
        self.assertNotIn("is_catchup", ch.by_id[2])
        self.assertEqual(ch.catchup, {"channels": 1, "days": 4})
        cached = json.loads(self.conn.execute("SELECT value FROM cache WHERE key=?", (KEY,)).fetchone()[0])
        self.assertTrue(cached["channels"][0]["is_catchup"])  # survives restart via the cache JSON

    def test_old_cache_counts_zero(self):
        # dev41 cache row (no flags): load works, count 0 until the next refresh
        data = {"channels": [{"id": 1, "uuid": "u1", "name": "A"}], "groups": [], "ord": 1}
        self.conn.execute("INSERT INTO cache (key, value, fetched) VALUES (?, ?, ?)",
                          (KEY, json.dumps(data), 9e12))
        self.conn.commit()

        class Dc:
            async def get_json(self, path, **kw):
                raise AssertionError("fresh cache: no Dispatcharr call")

        ch = Channels(Dc(), self.conn)
        asyncio.run(ch.get())
        self.assertEqual(ch.catchup, {"channels": 0, "days": 0})


if __name__ == "__main__":
    unittest.main()
